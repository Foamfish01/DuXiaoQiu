"""Build an unsigned APK. No signing secrets or key-generation steps."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
APP = ROOT / "android"
SDK = Path(os.environ["ANDROID_HOME"])
TOOLS = SDK / "build-tools" / "35.0.0"
ANDROID = SDK / "platforms" / "android-34" / "android.jar"
EXT = ".exe" if os.name == "nt" else ""


def build(work):
    def run(*args):
        subprocess.run([str(arg) for arg in args], cwd=work, check=True)

    for folder in ("classes", "dex", "assets"):
        (work / folder).mkdir()
    shutil.copytree(APP / "res", work / "res")
    shutil.copytree(ROOT / "server/static/art", work / "assets/art")
    shutil.copy(APP / "AndroidManifest.xml", work)
    aapt = TOOLS / ("aapt2" + EXT)
    align = TOOLS / ("zipalign" + EXT)
    run(aapt, "compile", "--dir", "res", "-o", "compiled.zip")
    run(aapt, "link", "-o", "base.apk", "-I", ANDROID, "--manifest",
        "AndroidManifest.xml", "compiled.zip", "-A", "assets")
    run("javac", "-encoding", "UTF-8", "--release", "8", "-cp", ANDROID,
        "-d", "classes", *sorted((APP / "src").rglob("*.java")))
    run("java", "-cp", TOOLS / "lib/d8.jar", "com.android.tools.r8.D8", "--min-api", "21",
        "--lib", ANDROID, "--output", "dex", *sorted((work / "classes").rglob("*.class")))
    with zipfile.ZipFile(work / "base.apk") as src, zipfile.ZipFile(work / "unsigned.apk", "w") as dest:
        for name in src.namelist():
            method = zipfile.ZIP_STORED if name == "resources.arsc" else zipfile.ZIP_DEFLATED
            dest.writestr(name, src.read(name), compress_type=method)
        dest.write(work / "dex/classes.dex", "classes.dex", compress_type=zipfile.ZIP_DEFLATED)
    run(align, "-f", "-p", "4", "unsigned.apk", "aligned.apk")
    run(align, "-c", "4", "aligned.apk")
    shutil.copyfile(work / "aligned.apk", APP / "deskpet-unsigned.apk")
    print("Built android/deskpet-unsigned.apk. Sign it with your own certificate before installing.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="android-", dir=ROOT) as folder:
        build(Path(folder))
