"""Rebuild the board-specific drivers from the matching Waveshare demo ZIP."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

BASE = Path(__file__).resolve().parent


def prepare(archive):
    changes = json.loads((BASE / "board-changes.json").read_text(encoding="utf8"))
    outputs = {}
    with ZipFile(archive) as demo:
        for name, patch in changes.items():
            suffix = "Arduino/examples/LVGL_Arduino/" + name
            matches = [p for p in demo.namelist() if p == suffix or p.endswith("/"+suffix)]
            if len(matches) != 1 or demo.getinfo(matches[0]).file_size > 256000:
                raise ValueError(f"Cannot identify {suffix} in demo archive")
            data = demo.read(matches[0]).decode("utf8").replace("\r\n", "\n")
            if sha256(data.encode()).hexdigest() != patch["before"]:
                raise ValueError(f"Different vendor source for {name}. Check the demo version.")
            lines = data.splitlines(keepends=True)
            for first, end, replacement in reversed(patch["edits"]):
                lines[first:end] = replacement
            result = "".join(lines).encode()
            if sha256(result).hexdigest() != patch["after"]:
                raise ValueError(f"Unexpected result for {name}")
            target = BASE / "DeskPetFirmware" / name
            if target.exists() and target.read_bytes() != result:
                raise ValueError(f"Move your modified file first: {name}")
            outputs[target] = result
    for path, data in outputs.items():
        path.write_bytes(data)
    print(f"Prepared {len(outputs)} driver files in DeskPetFirmware")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python prepare_board.py ESP32-S3-LCD-2.8C-Demo.zip")
    prepare(sys.argv[1])
