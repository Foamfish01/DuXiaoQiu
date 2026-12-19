"""Create a single, portable HTML demo using only the public site files."""
import base64
import json
from pathlib import Path
import re


def data_url(path, mime):
    return "data:" + mime + ";base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def standalone(docs):
    def text(file):
        return (docs / file).read_text(encoding="utf-8")

    def replace_once(source, old, new):
        if source.count(old) != 1:
            raise ValueError("Check the offline template near " + old)
        return source.replace(old, new)

    html = text("index.html")
    html = replace_once(html, '<meta charset="utf-8">', '''<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'">''')
    html = re.sub(r'<meta property="og:image"[^>]*>', '', html)
    html = re.sub(r'<a id="portable"[^>]*>[^<]*</a>', '', html)
    html = html.replace("在线体验</a>", "离线体验</a>").replace("<title>笃小球 ·", "<title>笃小球离线版 ·")
    html = replace_once(html, 'src="try.svg"', 'src="'+data_url(docs / "try.svg", "image/svg+xml")+'"')
    artwork = {p.stem: data_url(p, "image/png") for p in sorted((docs / "static/art").glob("*.png"))}
    for name in ("happy", "icon"):
        html = html.replace('"static/art/'+name+'.png"', '"'+artwork[name]+'"')
    for name in ("site.css", "tour.css"):
        html = replace_once(html, f'<link rel="stylesheet" href="{name}">', '<style>'+text(name)+'</style>')

    blocks = ["const bundledArt="+json.dumps(artwork, separators=(",", ":"))]
    for path in ("static/face.js", "static/dial.js", "site.js", "tour.js"):
        html = replace_once(html, f'<script defer src="{path}"></script>', '')
        js = text(path)
        if path == "static/face.js":
            js = replace_once(js, "'./static/art/'+key+'.png'", "bundledArt[key]")
        if path == "site.js":
            js = replace_once(js, "'static/art/'+names[i]+'.png'", "bundledArt[names[i]]")
        if "</script" in js.lower():
            raise ValueError("Check closing tag in "+path)
        blocks.append(js.rstrip())
    script = "\n".join("<script>\n" + block + "\n</script>" for block in blocks)
    html = replace_once(html, "</body>", script + "\n</body>")
    if re.search(r'(?:src|href)="(?!#|data:|https://)', html):
        raise ValueError("The demo still refers to external files")
    return html


if __name__ == "__main__":
    site = Path(__file__).resolve().parent / "docs"
    target = site / "offline.html"
    target.write_text(standalone(site), encoding="utf-8", newline="\n")
    print("Built docs/offline.html")
