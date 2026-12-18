"""Turn the summary HTML into an Outlook draft (.eml) with its slide images embedded inline.

Usage: make_email.py <summary .html> [--attach <file>]...  -> <same name>.eml next to it (repeat --attach)
       make_email.py --standalone <report .html>         -> rewrites it in place with images and fonts as data: URIs
.eml:  Subject = the HTML <title>. Local <img src="relative/path.jpg">
files are attached as inline (cid:) parts, so pictures survive where copy-paste from a browser drops them.
Double-click the .eml: Outlook opens it as an editable unsent draft (X-Unsent: 1).
"""
import argparse
import base64
import html
import mimetypes
import re
import sys
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import make_msgid
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

IMG = re.compile(r'(<img\b[^>]*?\bsrc=")([^":]+)(")', re.I)  # relative paths only: skips http:, data:, cid:
TITLE = re.compile(r"<title>(.*?)</title>", re.I | re.S)
FONT = re.compile(r'(url\(")(file:[^"]+\.woff2)("\))', re.I)  # the report's bundled fonts (report.py font_css)
PREVIEW = re.compile(r"<!--preview-->.*?<!--/preview-->\n?", re.S)  # same marker as report.py: preview-only parts


def local_image(html_path: Path, rel: str) -> Path:
    img = html_path.parent / unquote(rel)  # src may be URL-encoded (spaces -> %20)
    if not img.is_file():
        sys.exit(f"Image not found: {img}")
    return img


def local_font(uri: str) -> Path:
    f = Path(url2pathname(unquote(urlparse(uri).path)))
    if not f.is_file():
        sys.exit(f"Font not found: {f}")
    return f


def standalone(html_path: Path) -> int:
    """Inline every local <img> and bundled font as a data: URI so the single .html file can be attached/forwarded.
    Returns the number of images; the fonts go in too, so the copy someone else opens keeps the report's look."""
    src = html_path.read_text(encoding="utf-8")
    n = 0

    def to_data(m):
        nonlocal n
        n += 1
        img = local_image(html_path, m.group(2))
        mime = mimetypes.guess_type(img.name)[0] or "image/jpeg"
        return f"{m.group(1)}data:{mime};base64,{base64.b64encode(img.read_bytes()).decode()}{m.group(3)}"

    def font_data(m):
        data = base64.b64encode(local_font(m.group(2)).read_bytes()).decode()
        return f"{m.group(1)}data:font/woff2;base64,{data}{m.group(3)}"

    html_path.write_text(FONT.sub(font_data, IMG.sub(to_data, src)), encoding="utf-8")
    return n


def build(html_path: Path, attach: list[Path] = ()) -> bytes:
    src = html_path.read_text(encoding="utf-8")
    cids = {}

    def to_cid(m):
        cids.setdefault(m.group(2), make_msgid())
        return f"{m.group(1)}cid:{cids[m.group(2)][1:-1]}{m.group(3)}"

    body = IMG.sub(to_cid, PREVIEW.sub("", src))  # the "Fictional sample / Subject:" bar is for the preview only
    title = TITLE.search(src)
    msg = EmailMessage()
    msg["Subject"] = html.unescape(title.group(1).strip()) if title else html_path.stem
    msg["X-Unsent"] = "1"
    msg.set_content("This email is formatted in HTML.")
    msg.add_alternative(body, subtype="html")
    html_part = msg.get_payload()[1]
    for rel, cid in cids.items():
        img = local_image(html_path, rel)
        subtype = {"jpg": "jpeg"}.get(img.suffix[1:].lower(), img.suffix[1:].lower())
        html_part.add_related(img.read_bytes(), "image", subtype, cid=cid, filename=img.name)
    for f in attach:  # the MIME type follows the file: the report PDF goes out as application/pdf
        main_t, _, sub_t = (mimetypes.guess_type(f.name)[0] or "application/octet-stream").partition("/")
        msg.add_attachment(f.read_bytes(), main_t, sub_t, filename=f.name)
    return msg.as_bytes(policy=SMTP)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("html")
    ap.add_argument("--attach", action="append", default=[], help="file to attach; repeatable")
    ap.add_argument("--standalone", action="store_true", help="inline images into the .html instead of making an .eml")
    args = ap.parse_args()
    src = Path(args.html.strip().strip('"')).expanduser().resolve()
    if args.standalone:
        n = standalone(src)
        print(f"Standalone report: {src}  ({n} images inlined, {src.stat().st_size / 1e6:.1f} MB)")
        return
    attach = [Path(a.strip().strip('"')).expanduser().resolve() for a in args.attach]
    out = src.with_suffix(".eml")
    out.write_bytes(build(src, attach))
    print(f"Email draft: {out}  ({out.stat().st_size / 1e6:.1f} MB){'  + attached ' + ', '.join(a.name for a in attach) if attach else ''}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "f x").mkdir()
            (d / "f x" / "a.jpg").write_bytes(b"\xff\xd8fake")
            (d / "s.html").write_text('<title>สรุป &amp; Budget</title><img src="f%20x/a.jpg"><img src="f%20x/a.jpg">'
                                      '<img src="https://x/y.png">', encoding="utf-8")
            (d / "r.pdf").write_bytes(b"%PDF-1.4 fake")
            raw = build(d / "s.html", attach=[d / "s.html", d / "f x" / "a.jpg", d / "r.pdf"])
            assert standalone(d / "s.html") == 2
            inlined = (d / "s.html").read_text(encoding="utf-8")
            assert inlined.count("data:image/jpeg;base64,") == 2 and "https://x/y.png" in inlined
            assert standalone(d / "s.html") == 0  # idempotent: data: URIs are skipped
            (d / "f.woff2").write_bytes(b"wOF2fake")
            (d / "font.html").write_text(f'<style>@font-face{{src:local("F"),url("{(d / "f.woff2").as_uri()}") format("woff2")}}</style>',
                                         encoding="utf-8")
            standalone(d / "font.html")
            font = (d / "font.html").read_text(encoding="utf-8")
            assert "data:font/woff2;base64," + base64.b64encode(b"wOF2fake").decode() in font and "file:" not in font
            (d / "m.html").write_text("<title>t</title><!--preview--><p>PREVIEWBAR</p><!--/preview-->\n<p>BODY</p>", encoding="utf-8")
            from email import message_from_bytes
            from email.policy import default
            sent = message_from_bytes(build(d / "m.html"), policy=default).get_body(("html",)).get_content()
            assert "BODY" in sent and "PREVIEWBAR" not in sent  # the sample bar never goes out in the mail
        assert b"X-Unsent: 1" in raw
        assert b'filename="s.html"' in raw and b'filename="a.jpg"' in raw and b"multipart/mixed" in raw
        assert b"Content-Type: application/pdf" in raw and b'filename="r.pdf"' in raw
        assert raw.count(b"Content-ID:") == 1  # same image used twice -> attached once
        assert b"https://x/y.png" in raw and b"f%20x/a.jpg" not in raw.split(b"Content-ID")[0]
        print("selftest ok")
    else:
        main()
