"""Meeting report: one meeting JSON in, the full report (HTML + PDF), the plain copy and the recap mail out.

Usage: report.py <meeting.json> [--out DIR] [--stem NAME] [--no-pdf] [--mail-font NAME] [--font NAME]
       report.py --selftest
The report font: "report_font" in settings.local.json (never in git), or --font, names a font installed on this computer;
it is used for headings, body text, tables and the strip, and the PDF is checked to contain only that font. A font that
is not installed stops the run with a message (no quiet fallback). Without a setting: 'Leelawadee UI','Noto Sans Thai'.
Writes, next to the JSON (or in --out), with <stem> = the JSON's name without "_meeting":
  <stem>_detailed.html   full report, opened in a browser (report_template.html)
  <stem>_report.pdf      the same report as an A4 PDF (headless Edge or Chrome, no paid service)
  <stem>_plain.html      the same content with no design, to copy into Word or a mail
  <stem>_executive.html  the recap mail body (email_template.html); make_email.py turns it into a .eml draft

Whoever writes the summary (the app's Claude run, or a bot from notes in chat) fills only the JSON (schema in SKILL.md);
this file draws it, so every report has the same structure and look. Text fields are plain text: HTML is escaped.
Two marks are allowed in text: **bold** and !!worse!! (a number that got worse: bold, not red; red means Critical).
"""
import argparse
import html
import json
import os
import re
import shutil
import struct
from difflib import SequenceMatcher
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "settings.local.json"  # optional, never in git: {"mail_font": "...", "mail_size_pt": 14}
MAIL_FONT, MAIL_PT = "Arial", 14  # a font every PC and Mac has; the mail is never smaller than 14 pt
MAX_TOPIC_COLORS = 5
# The report font: the template's default is 'Leelawadee UI','Noto Sans Thai',sans-serif. Your own font goes in the
# git-ignored settings ("report_font", optional "report_font_size_adjust") or --font; it must be installed on this computer.
DEFAULT_FONTS = "'Leelawadee UI','Noto Sans Thai',sans-serif"
THAI_MARKS = re.compile("[\u0E31\u0E34-\u0E3A\u0E47-\u0E4E]")  # vowels and tone marks above or below: no width of their own
REPEAT_MIN = 12  # characters an ask shares with a blank action's task before it counts as asking the same thing twice
# Visible Thai characters that fit one line of a strip box, by number of boxes: measured on the narrowest box (A4 PDF,
# and a desktop window 1180 px or wider) with the widest of the default and a size-adjusted report font, minus one.
STRIP_MAX = {3: {"short": 17, "story": 24}, 4: {"short": 12, "story": 16}, 5: {"short": 8, "story": 11}}
KEEP_ROWS = 8  # tables up to this many rows stay on one PDF page
PHRASE_MAX = 14  # a space-separated phrase up to this many Thai characters never breaks inside (headings, takeaway, strip line);
                 # a longer one may break, or it would run off a phone screen
NAME_MAX = 20  # a name from the meeting (customer, person, topic) up to this many Thai characters never breaks inside
PRIORITY = ("critical", "high", "medium")
TYPES = {"th": {"visit": "เยี่ยมลูกค้า / ลงพื้นที่", "finance": "งบประมาณ / การเงิน", "project": "ติดตามโครงการ",
                "strategy": "กลยุทธ์", "general": "ประชุมทีม"},
         "en": {"visit": "Customer / field visit", "finance": "Budget / finance", "project": "Project follow-up",
                "strategy": "Strategy", "general": "Team meeting"}}
L = {
    "th": dict(report="รายงานการประชุม", toc="สารบัญ", sample="ตัวอย่างสมมติ", purpose="วัตถุประสงค์", date="วันที่", time="เวลา", next_meeting="ประชุมครั้งต่อไป",
               who="ผู้เข้าร่วม", source="ที่มา", strip="เรื่องราวของการประชุม", summary="บทสรุปผู้บริหาร",
               urgent="ต้องทำด่วน", decisions="การตัดสินใจและสิ่งที่ต้องทำ", decided="สิ่งที่ตัดสินใจแล้ว",
               none_decided="ยังไม่มีการตัดสินใจ", actions="สิ่งที่ต้องทำ", pri="ความเร่งด่วน", task="งาน", owner="ผู้รับผิดชอบ",
               due="กำหนดเสร็จ", blank="ต้องถามเพิ่ม", ask="ยังต้องถาม", no_owner="ใครรับผิดชอบ", no_due="เสร็จเมื่อไหร่",
               direction="ทิศทาง", risks="ความเสี่ยง", questions="คำถามที่ยังค้าง", topic="หัวข้อ", section="ส่วนที่",
               pri_note="ระดับความเร่งด่วนเป็นข้อเสนอของผู้สรุป", lv_high="High", lv_medium="Medium", lv_low="Low",
               labels={"critical": "Critical", "high": "High", "medium": "Medium"}),
    "en": dict(report="Meeting report", toc="Contents", sample="Fictional sample", purpose="Purpose", date="Date", time="Time", next_meeting="Next meeting",
               who="Attendees", source="Source", strip="The meeting in brief", summary="Executive summary",
               urgent="Urgent", decisions="Decisions and actions", decided="Decided", none_decided="No decision yet",
               actions="Actions", pri="Priority", task="Action", owner="Owner", due="Due", blank="To be confirmed",
               ask="Still to ask", no_owner="who owns it", no_due="by when", direction="Direction", risks="Risks",
               questions="Open questions", topic="Topic", section="Part", pri_note="Priority labels are the writer's suggestion",
               lv_high="High", lv_medium="Medium", lv_low="Low",
               labels={"critical": "Critical", "high": "High", "medium": "Medium"}),
}
ML = {  # mail labels; the mail's own words (greeting name, thanks, points) come from the JSON
    "en": dict(dear="Dear", key="Key points", next="Next steps", num="#", action="Action", owner="Owner", timeline="Timeline",
               blank="To be confirmed", attach="The full report is attached as a PDF and as a web page (HTML).",
               more="{n} more action(s) are listed in the attached report."),
    "th": dict(dear="เรียน", key="ประเด็นสำคัญ", next="ขั้นตอนต่อไป", num="#", action="สิ่งที่ต้องทำ", owner="ผู้รับผิดชอบ",
               timeline="กำหนดเวลา", blank="ต้องยืนยัน", attach="รายงานฉบับเต็มอยู่ในไฟล์แนบ ทั้งแบบ PDF และหน้าเว็บ (HTML)",
               more="อีก {n} รายการอยู่ในรายงานที่แนบ"),
}
PREVIEW = re.compile(r"<!--preview-->.*?<!--/preview-->\n?", re.S)  # shown in the preview HTML only, never in the .eml
# Recap mail only (user, 18 Dec 2026): it opens "Dear <name>," (Thai: "เรียน <name>,") and then thanks the reader for their
# time, with no "Hi" and no "I hope you are doing well". Other mail keeps the group rule ("Dear <name>," then "I hope you are
# doing well."), so these stay private to recap_mail_problems() and no other mail tool uses them.
_RECAP_OPENER = re.compile(r"\s*(?:Dear|เรียน)[ \t\xa0]+[^,\s][^,\n]*,")
_RECAP_WORDS_NEVER = re.compile(r"^\s*hi\b|hope you are doing well|hope this (e-?mail|message) finds you|\baligned\b", re.I | re.M)
UK_SPELLING = re.compile(r"\b(?:apologis|organis|prioritis|finalis|recognis|realis|summaris|utilis|authoris)\w*"
                         r"|\b(?:colour|favour|behaviour|centre|cheque|programme|labour)s?\b|\bcancell(?:ed|ing)\b", re.I)

# Thai has no spaces, and browsers break some words in the middle (สต็ / อก): these stay on one line.
KEEP_WHOLE = re.compile("(สต็อก|สต๊อก|สต็อค|ล็อต|ออเดอร์|ล่วงหน้า|สิ่งที่ต้องทำ|แพ็กเกจ|โปรเจกต์|โปรเจ็กต์|ซัพพลายเออร์|เวนเดอร์|ดีลเลอร์|อัปเดต"
                        "|เดดไลน์|ฟีดแบ็ก|คอนเฟิร์ม|มาร์จิ้น|มาร์จิน|แคมเปญ|แบรนด์|บัดเจ็ต|โลจิสติกส์|โคเวิร์กกิ้ง)")


MONTHS = ("ม.ค.|ก.พ.|มี.ค.|เม.ย.|พ.ค.|มิ.ย.|ก.ค.|ส.ค.|ก.ย.|ต.ค.|พ.ย.|ธ.ค.|มกราคม|กุมภาพันธ์|มีนาคม|เมษายน|พฤษภาคม|มิถุนายน"
          "|กรกฎาคม|สิงหาคม|กันยายน|ตุลาคม|พฤศจิกายน|ธันวาคม|Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?"
          "|July?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?")
# A date ("วันที่ 21 ธ.ค.", "8-10 ม.ค. 2570") or a number with the short word after it ("3 รอบ", "20 กก."): one unit,
# because browsers break "21 / ธ.ค." and inside "วัน / ที่".
UNIT = re.compile(rf"(?P<date>(?:วันที่\s?)?\d{{1,2}}(?:\s?[-–]\s?\d{{1,2}})?\s?(?:{MONTHS.replace('.', r'\.')})(?![A-Za-z])"
                  rf"(?:\s(?:25|20)\d\d(?!\d))?)|(?P<num>\d[\d,.:/]*%?)[ \u00a0](?P<word>[^\s<&\d][^\s<]*)")
UNIT_WORD_MAX = 8  # a longer word after a number only gets a no-break space, so a line can still break inside it


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def units(h: str) -> str:
    """Keep dates and number-plus-unit together in rendered text (tags are left alone)."""
    def one(m):
        if m.group("date"):
            return f'<span class="nb">{m.group("date")}</span>'
        if tlen(html.unescape(m.group("word"))) <= UNIT_WORD_MAX:
            return f'<span class="nb">{m.group("num")} {m.group("word")}</span>'
        return f'{m.group("num")}&nbsp;{m.group("word")}'
    return "".join(p if p.startswith("<") else UNIT.sub(one, p) for p in re.split(r"(<[^>]*>)", h))


def text(s) -> str:
    """Escaped text with the two allowed marks: **bold** and !!worse!!; dates and numbers stay with their unit."""
    t = esc(s)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"!!(.+?)!!", r'<span class="down">\1</span>', t)
    return KEEP_WHOLE.sub(r'<span class="nb">\1</span>', units(t))


class FontMissing(SystemExit):
    """The report font in the settings is not installed, or the PDF did not use it: stop, never fall back quietly."""


def font_dirs() -> list[Path]:
    """Where fonts are installed: for this user first, then for the whole computer (Windows, Mac, Linux)."""
    home = Path.home()
    if os.name == "nt":
        return [Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local") / "Microsoft/Windows/Fonts",
                Path(os.environ.get("WINDIR") or "C:/Windows") / "Fonts"]
    if sys.platform == "darwin":
        return [home / "Library/Fonts", Path("/Library/Fonts"), Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental")]
    return [home / ".local/share/fonts", home / ".fonts", Path("/usr/local/share/fonts"), Path("/usr/share/fonts")]


def sfnt_tables(f, base: int = 0) -> dict:
    f.seek(base + 4)
    n = struct.unpack(">H", f.read(2))[0]
    f.seek(base + 12)
    recs = f.read(16 * n)
    return {recs[i:i + 4]: struct.unpack(">II", recs[i + 8:i + 16]) for i in range(0, len(recs), 16)}


def font_faces(path: Path) -> list[dict]:
    """Family, style, full and PostScript names, weight and outline type of each face in a .ttf/.otf/.ttc file."""
    out = []
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            bases = [0]
            if head[:4] == b"ttcf":
                bases = list(struct.unpack(f">{struct.unpack('>I', head[8:12])[0]}I", f.read(4 * struct.unpack(">I", head[8:12])[0])))
            for base in bases:
                f.seek(base)
                kind = f.read(4)
                tables = sfnt_tables(f, base)
                if b"name" not in tables:
                    continue
                off, ln = tables[b"name"]
                f.seek(off)
                nb = f.read(ln)
                count, so = struct.unpack(">HH", nb[2:6])
                names = {}
                for r in range(count):
                    pid, _, lang, nid, l, o = struct.unpack(">HHHHHH", nb[6 + 12 * r:18 + 12 * r])
                    if pid == 3 and nid in (1, 2, 4, 6, 16, 17) and (nid not in names or lang == 0x409):
                        names[nid] = nb[so + o:so + o + l].decode("utf-16-be", "replace")
                weight, italic = 400, "italic" in names.get(2, "").lower()
                if b"OS/2" in tables:
                    f.seek(tables[b"OS/2"][0] + 4)
                    weight = struct.unpack(">H", f.read(2))[0]
                    f.seek(tables[b"OS/2"][0] + 62)
                    italic = italic or bool(struct.unpack(">H", f.read(2))[0] & 1)
                out.append({"path": path, "base": base, "family": names.get(16) or names.get(1, ""), "family1": names.get(1, ""),
                            "full": names.get(4, ""), "ps": names.get(6, ""), "weight": weight, "italic": italic,
                            "truetype": kind != b"OTTO", "cmap": tables.get(b"cmap")})
    except (OSError, struct.error, ValueError):
        pass
    return out


def find_font(family: str, dirs: list[Path] | None = None) -> dict:
    """{weight: face} of an installed font family, upright faces only. TrueType wins over CFF (.otf) for the same weight:
    Edge embeds TrueType faces by name in the PDF, but may draw CFF bold faces as unnamed Type3 shapes."""
    want, found = family.casefold(), {}
    for d in dirs if dirs is not None else font_dirs():
        if not d.is_dir():
            continue
        for p in (d.rglob("*") if d.name != "Fonts" else d.iterdir()):
            if p.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                continue
            for face in font_faces(p):
                if face["italic"] or want not in (face["family"].casefold(), face["family1"].casefold()):
                    continue
                old = found.get(face["weight"])
                if old is None or (face["truetype"] and not old["truetype"]):
                    found[face["weight"]] = face
    return found


def font_chars(face: dict) -> set[int]:
    """Characters a face can draw (cmap formats 4 and 12)."""
    chars = set()
    with open(face["path"], "rb") as f:
        off, ln = face["cmap"]
        f.seek(off)
        cm = f.read(ln)
    n = struct.unpack(">H", cm[2:4])[0]
    for i in range(n):
        pid, eid, sub = struct.unpack(">HHI", cm[4 + 8 * i:12 + 8 * i])
        fmt = struct.unpack(">H", cm[sub:sub + 2])[0]
        if fmt == 4:
            segs = struct.unpack(">H", cm[sub + 6:sub + 8])[0] // 2
            ends = struct.unpack(f">{segs}H", cm[sub + 14:sub + 14 + 2 * segs])
            starts = struct.unpack(f">{segs}H", cm[sub + 16 + 2 * segs:sub + 16 + 4 * segs])
            for a, b in zip(starts, ends):
                chars.update(range(a, b + 1))
        elif fmt == 12:
            groups = struct.unpack(">I", cm[sub + 12:sub + 16])[0]
            for g in range(groups):
                a, b, _ = struct.unpack(">III", cm[sub + 16 + 12 * g:sub + 28 + 12 * g])
                chars.update(range(a, b + 1))
    chars.discard(0xFFFF)
    return chars


def font_css(font: str | None = None, size_adjust: float = 1.0, dirs: list[Path] | None = None) -> dict:
    """@font-face rules that put an installed font first, as one family 'Report Sans' (Regular, SemiBold, Bold).

    Each face names the installed font (local()) and its file, so the browser draws exactly that file whether the font
    is installed for this user only or for everyone. No font set: the template's default fonts, nothing added."""
    name = re.sub(r"[^\w .-]", "", font or "").strip()  # a font name only: no quotes or CSS
    if not name:
        return {"FONT_FACE": "", "_faces": {}}
    faces = find_font(name, dirs)
    if not faces:
        raise FontMissing(f'Report font "{name}" (report_font in {SETTINGS.name}, or --font) is not installed on this computer. '
                          "Install it (Windows: right-click the font file, Install; Mac: ~/Library/Fonts) or remove "
                          '"report_font" from the settings. Nothing was made.')
    rules = []
    for w, face in sorted(faces.items()):
        weight = "500 600" if w == 600 and 500 not in faces else w
        rules.append(f'@font-face{{font-family:"Report Sans";font-weight:{weight};font-style:normal;'
                     f'src:local("{face["full"]}"),url("{face["path"].resolve().as_uri()}");size-adjust:{size_adjust * 100:g}%}}')
    stack = f"'Report Sans',{DEFAULT_FONTS}"
    rules.append(f":root{{--font-head:{stack};--font-body:{stack}}}")
    return {"FONT_FACE": "\n".join(rules), "_faces": faces}


def pdf_fonts(pdf: Path) -> list[str]:
    """Names of the fonts embedded in a PDF (subset prefixes removed); "Type3" for unnamed drawn glyphs."""
    raw = pdf.read_bytes()
    names = {m.decode("latin-1") for m in re.findall(rb"/BaseFont\s*/(?:[A-Z]{6}\+)?([^\s/\[\]<>()]+)", raw)}
    return sorted(names | ({"Type3"} if b"/Type3" in raw else set()))


def check_pdf_fonts(pdf: Path, faces: dict) -> list[str]:
    """Fonts in the PDF that are not the report font (each one is a fallback the reader would see)."""
    ok = {f["ps"] for f in faces.values()}
    return [n for n in pdf_fonts(pdf) if n not in ok]


def missing_chars(page_html: str, faces: dict) -> list[str]:
    """Characters in the report that the report font cannot draw (the browser would take them from another font)."""
    regular = faces.get(400) or next(iter(faces.values()))
    if not regular.get("cmap"):
        return []
    body = re.sub(r"<style.*?</style>|<[^>]+>", " ", page_html, flags=re.S)
    have = font_chars(regular)
    return sorted({c for c in html.unescape(body) if ord(c) > 32 and ord(c) not in have and c not in "\u00a0\u200b"})


def tlen(s) -> int:
    """Visible length of Thai text: marks above and below a letter take no space of their own."""
    return len(THAI_MARKS.sub("", no_marks(s or "")))


def heading(s) -> str:
    """A heading whose lines break only at spaces: browsers break Thai inside a word ("กันสต็/อก", "คาเฟ่/ใบลม").
    A long run with no space may still break (it would run off a phone screen), and a number keeps its next word ("3 ราย")."""
    words = re.sub(r"(?<!\S)(\d[\d,.:/%-]*) (?=\S)", "\\1\u00a0", no_marks(s)).split(" ")
    return " ".join(f'<span class="nb">{text(w)}</span>' if tlen(w) <= PHRASE_MAX else text(w).replace("\u00a0", "&nbsp;")
                    for w in words if w.strip())


def phrases(h: str, most: int = PHRASE_MAX) -> str:
    """Keep each short space-separated phrase of rendered text whole ("จึงต้อ/งกันสต็อก" on a phone)."""
    return re.sub(r"(?<![^\s>])([^\s<>]+)(?![^\s<])",
                  lambda m: f'<span class="nb">{m.group(1)}</span>' if tlen(html.unescape(m.group(1))) <= most else m.group(1), h)


def keep_names(h: str, names: list[str]) -> str:
    """Never break inside a name from the meeting (a customer, a person, a topic) in the text of a page part."""
    if not names:
        return h
    pat = re.compile("|".join(re.escape(esc(n)) for n in sorted(set(names), key=len, reverse=True)))
    return "".join(part if part.startswith("<") else pat.sub(lambda m: f'<span class="nb">{m.group(0)}</span>', part)
                   for part in re.split(r"(<[^>]+>)", h))


def plain_marks(s) -> str:
    """The same marks for the plain copy and the mail: inline styles, no classes."""
    t = esc(s)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"!!(.+?)!!", r'<span style="color:#C62828;font-weight:bold">\1</span>', t)


def no_marks(s) -> str:
    return re.sub(r"\*\*(.+?)\*\*|!!(.+?)!!", lambda m: m.group(1) or m.group(2), str(s or ""))


class Meeting:
    def __init__(self, d: dict):
        self.d = d
        self.lang = d.get("lang", "th") if d.get("lang") in L else "th"
        self.l = L[self.lang]
        self.topics = d.get("topics") or []
        self.color = {}
        for i, t in enumerate(self.topics):
            t.setdefault("id", f"t{i + 1}")
            self.color[t["id"]] = i % MAX_TOPIC_COLORS + 1  # one color per topic; a 6th topic repeats the first color
        order = {p: i for i, p in enumerate(PRIORITY)}
        self.actions = sorted(d.get("actions") or [], key=lambda a: order.get(a.get("priority"), len(PRIORITY)))

    # --- shared pieces -------------------------------------------------------------------------
    def strip_topics(self) -> list:
        """3 to 5 topics: a shorter or one-topic meeting has no strip (it would only repeat the header)."""
        n = len(self.topics)
        return self.topics if 3 <= n <= 5 and self.d.get("strip", True) else []

    def blanks(self) -> list[str]:
        """The "still to ask" list: every action with no owner or no date, then the writer's own extra asks."""
        out = []
        for a in self.actions:
            miss = [w for k, w in (("owner", self.l["no_owner"]), ("due", self.l["no_due"])) if not a.get(k)]
            if miss:
                out.append(f"{no_marks(a.get('task'))}: {' / '.join(miss)}?")
        return out + list(self.d.get("still_to_ask") or [])

    def sources(self) -> list[str]:
        s = self.d.get("sources") or []
        return [s] if isinstance(s, str) else s

    def tag(self, topic_id) -> str:
        n = self.color.get(topic_id)
        t = next((t for t in self.topics if t["id"] == topic_id), None)
        return f' <span class="tag c{n}">{esc(t.get("short") or t.get("title"))}</span>' if n and t else ""

    # --- the full report -------------------------------------------------------------------------
    def header(self) -> str:
        d, l = self.d, self.l
        kind = TYPES[self.lang].get(d.get("type"), d.get("type") or "")
        sample = f'<span class="sample">{esc(l["sample"])}</span>' if d.get("sample") else ""
        who = ", ".join(f'<span class="nb">{esc(a)}</span>' if len(a) <= 40 else esc(a) for a in d.get("attendees") or [])
        meta = [(l["date"], units(esc(d.get("date")))), (l["time"], units(esc(d.get("time")))), (l["next_meeting"], units(esc(d.get("next_meeting")))),
                (l["who"], who), (l["source"], esc(d.get("source")))]
        pills = "".join(f"<span>{esc(k)} <b>{v}</b></span>" for k, v in meta if v)
        purpose = f'<p class="purpose"><b>{esc(l["purpose"])}:</b> {text(d["purpose"])}</p>' if d.get("purpose") else ""
        return (f'<header class="mast"><div class="kicker">{esc(l["report"])}{" · " + esc(kind) if kind else ""}{sample}</div>\n'
                f'<h1>{heading(d.get("title"))}</h1>\n{purpose}\n<div class="meta">{pills}</div></header>')

    def strip(self) -> str:
        ts = self.strip_topics()
        if not ts:
            return ""
        boxes = "".join(f'<a class="c{self.color[t["id"]]}" href="#{esc(t["id"])}"><span class="n">{i + 1}</span>'
                        f'<b>{heading(t.get("short") or t.get("title"))}</b><small>{phrases(text(t.get("story", "")))}</small></a>'
                        for i, t in enumerate(ts))
        return f'<nav class="strip" aria-label="{esc(self.l["strip"])}">{boxes}</nav>'

    def section(self, sid, no, title, body, cls="", band="", unit="") -> str:
        no = no.split(" · ")[0] if no.endswith(f" · {title}") else no  # the label would only repeat the title
        u = f'<span class="unit">{esc(unit)}</span>' if unit else ""
        return (f'<section id="{esc(sid)}" class="{cls}"><div class="band {band}"><span class="no">{esc(no)}</span>'
                f'<h2>{heading(title)}</h2>{u}</div>\n<div class="body">{body}</div></section>')

    def summary(self) -> str:
        d, l = self.d, self.l
        parts = []
        for p in d.get("summary") or []:
            n = self.color.get(p.get("topic"))
            parts.append(f'<li class="{"t%d" % n if n else ""}"><b>{text(p.get("label"))}</b>{text(p.get("text"))}</li>')
        body = f'<p class="takeaway">{phrases(text(d.get("takeaway")))}</p>' + (f'<ol class="parts">{"".join(parts)}</ol>' if parts else "")
        crit = [a for a in self.actions if a.get("priority") == "critical"]
        if crit:
            items = "".join(f"<li>{text(a.get('task'))} · {esc(a.get('owner') or l['blank'])} · {units(esc(a.get('due') or l['blank']))}</li>"
                            for a in crit)
            body += f'<div class="urgent"><div class="h">{esc(l["urgent"])}</div><ul>{items}</ul></div>'
        return self.section("s1", f"01 · {l['summary']}", d.get("summary_title") or l["summary"], body)

    def decisions(self) -> str:
        l = self.l
        dec = self.d.get("decisions") or []
        body = f"<h3>{esc(l['decided'])}</h3>"
        body += (f'<ol class="dec">{"".join(f"<li>{text(x.get("text"))}{self.tag(x.get("topic"))}</li>" for x in dec)}</ol>'
                 if dec else f"<p>{esc(l['none_decided'])}</p>")
        if self.actions:
            blank = f'<span class="blank">{esc(l["blank"])}</span>'
            rows = "".join(f'<tr><td><span class="pri {esc(a.get("priority", "medium"))}">'
                           f'{esc(l["labels"].get(a.get("priority"), a.get("priority") or ""))}</span></td>'
                           f'<td>{text(a.get("task"))}{self.tag(a.get("topic"))}</td><td data-l="{esc(l["owner"])}">{esc(a["owner"]) if a.get("owner") else blank}</td>'
                           f'<td class="due" data-l="{esc(l["due"])}">{units(esc(a["due"])) if a.get("due") else blank}</td></tr>' for a in self.actions)
            body += (f"<h3>{esc(l['actions'])}</h3><div class=\"tbl acts\"><table><thead><tr><th>{esc(l['pri'])}</th><th>{esc(l['task'])}</th>"
                     f"<th>{esc(l['owner'])}</th><th>{esc(l['due'])}</th></tr></thead><tbody>{rows}</tbody></table></div>"
                     f'<p class="src">{esc(l["pri_note"])}</p>')
        asks = self.blanks()
        if asks:
            body += f'<div class="ask"><div class="h">{esc(l["ask"])}</div><ol>{"".join(f"<li>{text(a)}</li>" for a in asks)}</ol></div>'
        return self.section("s2", f"02 · {l['decisions']}", self.d.get("decisions_title") or l["decisions"], body)

    def block(self, b: dict) -> str:
        if "h" in b:
            return f"<h3>{text(b['h'])}</h3>"
        if "facts" in b:
            lis = "".join(f"<li>{'<b>' + text(f['b']) + ':</b> ' if f.get('b') else ''}{text(f.get('t'))}"
                          + (f"<ul>{''.join(f'<li>{text(s)}</li>' for s in f['sub'])}</ul>" if f.get("sub") else "") + "</li>"
                          for f in (x if isinstance(x, dict) else {"t": x} for x in b["facts"]))
            return f'<ul class="facts">{lis}</ul>'
        if "profile" in b:
            return f'<dl class="profile">{"".join(f"<dt>{esc(k)}</dt><dd>{text(v)}</dd>" for k, v in b["profile"])}</dl>'
        if "kpis" in b:
            return '<div class="kpis">' + "".join(
                f'<div class="kpi{" alert" if k.get("alert") else ""}"><div class="k">{esc(k.get("k"))}</div><b>{units(esc(k.get("v")))}</b>'
                f'<div class="d">{text(k.get("d", ""))}</div></div>' for k in b["kpis"]) + "</div>"
        if "table" in b:
            t = b["table"]
            right = set(t.get("right") or [])
            head = "".join(f'<th{" class=r" if i in right else ""}>{esc(c)}</th>' for i, c in enumerate(t.get("cols") or []))
            cols = t.get("cols") or []
            lab = lambda i: f' data-l="{esc(cols[i])}"' if i < len(cols) and cols[i] else ""  # column name on a phone
            rows = "".join(f'<tr{" class=hl" if r in (t.get("hl") or []) else ""}>'
                           + "".join(f'<td{" class=r" if i in right else ""}{lab(i)}>{text(c)}</td>' for i, c in enumerate(row)) + "</tr>"
                           for r, row in enumerate(t.get("rows") or []))
            keep = " keep" if len(t.get("rows") or []) <= KEEP_ROWS else ""  # a short table is read as one: never split it
            return f'<div class="tbl{keep}"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'
        if "note" in b:
            return f'<div class="note{" red" if b.get("red") else ""}">{text(b["note"])}</div>'
        if "src" in b:
            return f'<p class="src">{esc(self.l["source"])}: {text(b["src"])}</p>'
        if "p" in b:
            return f"<p>{text(b['p'])}</p>"
        if "img" in b:  # a slide frame, relative to the JSON; make_email.py --standalone inlines it
            return (f'<figure><img src="{esc(b["img"])}" alt="{esc(no_marks(b.get("cap", "")))}" loading="lazy">'
                    f'<figcaption>{text(b.get("cap", ""))}</figcaption></figure>')
        raise ValueError(f"unknown block: {sorted(b)}")

    def topic(self, i: int, t: dict) -> str:
        n = self.color[t["id"]]
        body = "".join(self.block(b) for b in t.get("blocks") or [])
        if t.get("direction"):
            body += f'<div class="dir"><span class="h">{esc(self.l["direction"])}</span><p>{text(t["direction"])}</p></div>'
        no = f"{i + 3:02d} · {t.get('short') or self.l['topic']}"
        return self.section(t["id"], no, t.get("title"), body, cls=f"t{n}", band=f"c{n}", unit=t.get("unit", ""))

    def tail(self) -> str:
        l, out, k = self.l, [], len(self.topics) + 3
        risks = self.d.get("risks") or []
        if risks:
            lv = {"critical": l["labels"]["critical"], "high": l["lv_high"], "medium": l["lv_medium"], "low": l["lv_low"]}
            cards = "".join(f'<div class="{ {"critical": "crit", "high": "hi", "low": "lo"}.get(r.get("level"), "")}"><span class="lvl">{esc(lv.get(r.get("level"), ""))}'
                            f'</span><strong>{text(r.get("title"))}</strong>{text(r.get("text"))}</div>' for r in risks)
            out.append(self.section("sr", f"{k:02d} · {l['risks']}", self.d.get("risks_title") or l["risks"], f'<div class="risks">{cards}</div>'))
            k += 1
        qs = self.d.get("questions") or []
        if qs:
            out.append(self.section("sq", f"{k:02d} · {l['questions']}", self.d.get("questions_title") or l["questions"],
                                    f'<ol class="q">{"".join(f"<li>{text(q)}</li>" for q in qs)}</ol>'))
        return "\n".join(out)

    def names(self) -> list[str]:
        """Single-word names from the JSON (topic short names, owners, attendees before any "(role)"), Thai or not."""
        d = self.d
        found = [t.get("short") or "" for t in self.topics] + [a.get("owner") or "" for a in self.actions]
        found += [re.sub(r"\s*\(.*", "", str(x)) for x in d.get("attendees") or []]
        return [n.strip() for n in found if n.strip() and " " not in n.strip() and 2 <= tlen(n.strip()) <= NAME_MAX]

    def toc(self) -> str:
        l = self.l
        items = [("s1", l["summary"], ""), ("s2", l["decisions"], "")]
        items += [(t["id"], t.get("short") or t.get("title"), f"c{self.color[t['id']]}") for t in self.topics]
        items += [("sr", l["risks"], "")] if self.d.get("risks") else []
        items += [("sq", l["questions"], "")] if self.d.get("questions") else []
        return "\n".join(f'    <li><a href="#{esc(i)}"><i class="{c}"></i>{text(n)}</a></li>' for i, n, c in items)

    def detailed(self, font: str | None = None, size_adjust: float = 1.0) -> str:
        page = (HERE / "report_template.html").read_text(encoding="utf-8")
        body = "\n".join([self.summary(), self.decisions(), *(self.topic(i, t) for i, t in enumerate(self.topics)), self.tail()])
        body = keep_names(body, self.names())
        fill = {"LANG": self.lang, "TITLE": esc(no_marks(self.d.get("title"))), "TOC_LABEL": esc(self.l["toc"]), "TOC": self.toc(),
                "HEADER": self.header(), "STRIP": self.strip(), "BODY": body, "FOOTER": "".join(f"<p>{text(s)}</p>" for s in self.sources()),
                **font_css(font, size_adjust)}
        return re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: fill[m.group(1)], page)

    # --- the plain copy: same content, no design ---------------------------------------------------
    def plain(self) -> str:
        d, l = self.d, self.l
        h2 = 'style="font-size:18px;margin:22px 0 8px;border-bottom:1px solid #999;padding-bottom:3px"'
        t = 'border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse;font-size:14px"'
        ul = lambda xs: "<ul>" + "".join(f"<li>{plain_marks(x)}</li>" for x in xs) + "</ul>"
        out = [f"<h1 style=\"font-size:22px\">{plain_marks(d.get('title'))}</h1>"]
        meta = [(l["purpose"], d.get("purpose")), (l["date"], d.get("date")), (l["time"], d.get("time")),
                (l["next_meeting"], d.get("next_meeting")),
                (l["who"], ", ".join(d.get("attendees") or [])), (l["source"], d.get("source"))]
        out.append("<p>" + "<br>".join(f"<b>{esc(k)}:</b> {plain_marks(v)}" for k, v in meta if v) + "</p>")
        out.append(f"<h2 {h2}>1. {esc(l['summary'])}</h2><p><b>{plain_marks(d.get('takeaway'))}</b></p>")
        out.append("<ol>" + "".join(f"<li><b>{plain_marks(p.get('label'))}</b> {plain_marks(p.get('text'))}</li>"
                                    for p in d.get("summary") or []) + "</ol>")
        out.append(f"<h2 {h2}>2. {esc(l['decisions'])}</h2><p><b>{esc(l['decided'])}</b></p>")
        out.append("<ol>" + "".join(f"<li>{plain_marks(x.get('text'))}</li>" for x in d.get("decisions") or []) + "</ol>"
                   if d.get("decisions") else f"<p>{esc(l['none_decided'])}</p>")
        if self.actions:
            rows = "".join(f"<tr><td>{esc(l['labels'].get(a.get('priority'), ''))}</td><td>{plain_marks(a.get('task'))}</td>"
                           f"<td>{esc(a.get('owner') or l['blank'])}</td><td>{esc(a.get('due') or l['blank'])}</td></tr>"
                           for a in self.actions)
            out.append(f"<table {t}><tr><th>{esc(l['pri'])}</th><th>{esc(l['task'])}</th><th>{esc(l['owner'])}</th>"
                       f"<th>{esc(l['due'])}</th></tr>{rows}</table><p><i>{esc(l['pri_note'])}</i></p>")
        if self.blanks():
            out.append(f"<p><b>{esc(l['ask'])}</b></p>" + ul(self.blanks()))
        for i, tp in enumerate(self.topics):
            out.append(f"<h2 {h2}>{i + 3}. {plain_marks(tp.get('title'))}</h2>")
            for b in tp.get("blocks") or []:
                if "h" in b:
                    out.append(f"<p><b>{plain_marks(b['h'])}</b></p>")
                elif "facts" in b:
                    out.append("<ul>" + "".join(
                        f"<li>{'<b>' + plain_marks(f['b']) + ':</b> ' if f.get('b') else ''}{plain_marks(f.get('t'))}"
                        + (ul(f["sub"]) if f.get("sub") else "") + "</li>"
                        for f in (x if isinstance(x, dict) else {"t": x} for x in b["facts"])) + "</ul>")
                elif "profile" in b:
                    out.append(ul(f"**{k}:** {v}" for k, v in b["profile"]))
                elif "kpis" in b:
                    out.append(ul(f"{k.get('k')}: **{k.get('v')}** {k.get('d', '')}" for k in b["kpis"]))
                elif "table" in b:
                    tb = b["table"]
                    out.append(f"<table {t}><tr>" + "".join(f"<th>{esc(c)}</th>" for c in tb.get("cols") or []) + "</tr>"
                               + "".join("<tr>" + "".join(f"<td>{plain_marks(c)}</td>" for c in r) + "</tr>" for r in tb.get("rows") or [])
                               + "</table>")
                elif "note" in b or "p" in b:
                    out.append(f"<p>{plain_marks(b.get('note') or b.get('p'))}</p>")
                elif "src" in b:
                    out.append(f"<p><i>{esc(l['source'])}: {plain_marks(b['src'])}</i></p>")
                elif "img" in b:
                    out.append(f'<p><img src="{esc(b["img"])}" width="680" alt="" style="width:100%;max-width:680px"><br>'
                               f'<i>{plain_marks(b.get("cap", ""))}</i></p>')
            if tp.get("direction"):
                out.append(f"<p><b>{esc(l['direction'])}:</b> {plain_marks(tp['direction'])}</p>")
        k = len(self.topics) + 3
        if d.get("risks"):
            out.append(f"<h2 {h2}>{k}. {esc(l['risks'])}</h2>" + ul(f"**{r.get('title')}** {r.get('text')}" for r in d["risks"]))
            k += 1
        if d.get("questions"):
            out.append(f"<h2 {h2}>{k}. {esc(l['questions'])}</h2>" + "<ol>" + "".join(f"<li>{plain_marks(q)}</li>" for q in d["questions"]) + "</ol>")
        out += [f"<p><i>{plain_marks(s)}</i></p>" for s in self.sources()]
        return (f'<!doctype html><html lang="{self.lang}"><head><meta charset="utf-8"><title>{esc(no_marks(d.get("title")))}</title></head>'
                f'<body style="font-family:Tahoma,\'Leelawadee UI\',sans-serif;font-size:15px;line-height:1.6;max-width:820px;margin:24px">'
                + "\n".join(out) + "</body></html>")

    # --- the recap mail ------------------------------------------------------------------------------
    def mail(self, font: str = MAIL_FONT, pt: int = MAIL_PT) -> str:
        m = self.d.get("mail") or {}
        lang = m.get("lang", "en") if m.get("lang") in ML else "en"
        ml = ML[lang]
        pt = max(int(pt), MAIL_PT)
        steps = m.get("next_steps") or [{"action": no_marks(a.get("task")), "owner": a.get("owner"), "timeline": a.get("due")}
                                        for a in self.actions]
        cell = f"border:1px solid #BFC5CE;padding:6px 8px;font-size:{pt}pt;vertical-align:top"
        rows = "".join(f'<tr><td style="{cell}">{i + 1}</td><td style="{cell}">{plain_marks(s.get("action"))}</td>'
                       f'<td style="{cell};white-space:nowrap">{esc(s.get("owner") or ml["blank"])}</td>'
                       f'<td style="{cell};white-space:nowrap">{esc(s.get("timeline") or ml["blank"])}</td></tr>' for i, s in enumerate(steps))
        if self.left_out():  # never drop actions silently: say how many are only in the report
            rows += f'<tr><td style="{cell}"></td><td colspan="3" style="{cell}"><i>{esc(ml["more"].format(n=self.left_out()))}</i></td></tr>'
        head = "".join(f'<th align="left" style="{cell};background:#EEF0F3">{esc(x)}</th>'
                       for x in (ml["num"], ml["action"], ml["owner"], ml["timeline"]))
        sections = "".join(
            f'<p style="margin:14px 0 4px"><b>{i + 1}. {plain_marks(s.get("label"))}</b></p>'
            f'<ul style="margin:0 0 6px;padding-left:22px">{"".join(f"<li>{plain_marks(p)}</li>" for p in s.get("points") or [])}</ul>'
            for i, s in enumerate(m.get("sections") or []))
        fill = {"LANG": lang, "SUBJECT": esc("Meeting Recap: " + no_marks(m.get("topic") or self.d.get("title"))),
                "FONT": esc(font), "PT": str(pt), "DEAR": esc(ml["dear"]), "TO": esc(m.get("to", "")),
                "THANKS": plain_marks(m.get("thanks", "")), "KEY_LABEL": esc(ml["key"]),
                "KEY_POINTS": "".join(f"<li>{plain_marks(p)}</li>" for p in m.get("key_points") or []),
                "SECTIONS": sections, "NEXT_LABEL": esc(ml["next"]), "NEXT_HEAD": head, "NEXT_ROWS": rows,
                "CLOSING": plain_marks(m.get("closing") or ml["attach"])}
        page = (HERE / "email_template.html").read_text(encoding="utf-8")
        if self.d.get("sample"):  # a preview for the reader: marked as a sample, with the subject in view
            page = page.replace("<p ", f'<!--preview--><p style="margin:0 0 16px;padding:8px 12px;background:#FFF4D6;color:#7A5300;'
                                f'font-size:{pt}pt"><b>{esc(L[lang]["sample"])}</b><br>Subject: {{{{SUBJECT}}}}</p><!--/preview-->\n<p ', 1)
        return re.sub(r"\{\{([A-Z_]+)\}\}", lambda x: fill[x.group(1)], page)

    def left_out(self) -> int:
        """How many report actions the mail's Next steps table does not list (0 when the writer gave none: all are used)."""
        given = (self.d.get("mail") or {}).get("next_steps")
        return max(len(self.actions) - len(given), 0) if given else 0

    def gaps(self) -> list[str]:
        """Writer slips report.py can see: actions left out of the mail, topics with no direction."""
        out = [f"the mail's Next steps lists {len(self.actions) - self.left_out()} of {len(self.actions)} actions; "
               "list them all (a row now says how many are left out)"] if self.left_out() else []
        out += [f"topic {t.get('short') or t.get('title')!r} has no direction (ทิศทาง)" for t in self.topics if not t.get("direction")]
        ts = self.strip_topics()
        out += [f"strip box {t.get(k)!r}: {k} is {tlen(t.get(k))} characters; with {len(ts)} boxes keep it to {n} "
                "so it fits one line (a longer one wraps to a second line)"
                for t in ts for k, n in STRIP_MAX.get(len(ts), {}).items() if tlen(t.get(k)) > n]
        return out + [f"{where} {q!r} asks again about the action {task!r}, whose blank owner or date is already in the "
                      "still-to-ask list: remove it" for where, q, task in self.repeats()]

    def repeats(self) -> list[tuple]:
        """Asks in still_to_ask or questions that repeat an action with a blank owner or date (report.py already asks those)."""
        tasks = [no_marks(a.get("task")) for a in self.actions if not (a.get("owner") and a.get("due"))]
        out = []
        names = re.compile("|".join(re.escape(n) for n in sorted(self.names(), key=len, reverse=True)) or "(?!)")
        core = lambda s: names.sub("", re.sub(r"\([^)]*\)", "", s))  # bracket notes and shared names are not the ask
        for where in ("still_to_ask", "questions"):
            for q in self.d.get(where) or []:
                q = no_marks(q)
                size, t = max(((SequenceMatcher(None, core(q), core(t), autojunk=False).find_longest_match().size, t)
                               for t in tasks), default=(0, ""))
                if size >= REPEAT_MIN:
                    out.append((where, q, t))
        return out


def recap_mail_problems(mail_html: str) -> list[str]:
    """The user's recap mail rules that a writer can break: open with "Dear <name>,"; never "Hi", "I hope you are doing
    well" or "aligned"; American spelling. For the recap mail only (see _RECAP_WORDS_NEVER)."""
    page = re.sub(r"(?is)<!--.*?-->|<head\b.*?</head>", " ", PREVIEW.sub("", mail_html))
    body = html.unescape(re.sub(r"<[^>]+>", " ", page))
    opener = [] if _RECAP_OPENER.match(body) else ['recap mail does not open with "Dear <name>,"']
    return (opener + [f"mail says {m.group(0).strip()!r}" for m in _RECAP_WORDS_NEVER.finditer(body)]
            + [f"mail says {m.group(0)!r}: use American spelling" for m in UK_SPELLING.finditer(body)])


def browser() -> str | None:
    """Edge or Chrome for the PDF; MEETING_PDF_BROWSER overrides. Windows and Mac paths."""
    env = os.environ.get("MEETING_PDF_BROWSER")
    cands = [env] if env else []
    for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES"), os.environ.get("LOCALAPPDATA")):
        if base:
            cands += [Path(base) / "Microsoft/Edge/Application/msedge.exe", Path(base) / "Google/Chrome/Application/chrome.exe"]
    cands += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    cands += [shutil.which(n) for n in ("msedge", "google-chrome", "chromium", "chrome")]
    return next((str(c) for c in cands if c and Path(c).is_file()), None)


def to_pdf(src: Path, pdf: Path, limit: int = 600) -> bool | None:
    """Print the report to an A4 PDF with a headless browser on its own profile (never the user's).

    The browser can stay open for minutes after the file is written, so we watch the file and close the
    browser we started (only that process tree) once the PDF stops growing."""
    exe = browser()
    if not exe:
        print("PDF skipped: no Edge or Chrome found (set MEETING_PDF_BROWSER)")
        return None
    try:
        pdf.unlink(missing_ok=True)  # a new file is how we know this run finished
    except OSError:
        print(f"PDF failed: {pdf} is open in another program; close it and run again")
        return False
    # A new empty profile per run, never the user's: two runs on one profile make the second browser quit at once.
    prof = Path(tempfile.mkdtemp(prefix="meeting-summary-pdf-"))
    cmd = [exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}", "--no-pdf-header-footer",
           "--virtual-time-budget=8000", f"--print-to-pdf={pdf}", src.resolve().as_uri()]
    # No pipes: the browser's helper processes inherit them and would keep a reader waiting.
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end, last = time.monotonic() + limit, -1
    while time.monotonic() < end and proc.poll() is None:
        size = pdf.stat().st_size if pdf.is_file() else -1
        if size > 1000 and size == last:
            break
        last = size
        time.sleep(1)
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            proc.kill()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass  # still closing; the PDF is already complete
    shutil.rmtree(prof, ignore_errors=True)  # whatever a closing helper process still holds is left for the OS temp cleanup
    ok = pdf.is_file() and pdf.stat().st_size > 1000
    print(f"PDF: {pdf}" if ok else f"PDF failed: {pdf} not written")
    return ok


def settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def build(src: Path, out: Path | None = None, stem: str | None = None, pdf: bool = True, font: str | None = None,
          report_font: str | None = None) -> dict:
    d = json.loads(src.read_text(encoding="utf-8"))
    out = out or src.parent
    stem = stem or re.sub(r"_meeting$", "", src.stem)
    m = Meeting(d)
    s = settings()
    report_font = report_font or s.get("report_font")
    fc = font_css(report_font, float(s.get("report_font_size_adjust") or 1.0))  # stops here if the font is not installed
    files = {"detailed": out / f"{stem}_detailed.html", "plain": out / f"{stem}_plain.html", "mail": out / f"{stem}_executive.html"}
    page = m.detailed(report_font, float(s.get("report_font_size_adjust") or 1.0))
    files["detailed"].write_text(page, encoding="utf-8")
    if fc["_faces"]:
        lack = missing_chars(page, fc["_faces"])
        if lack:
            print(f"WARNING: the report font has no {' '.join(lack)}: write it in words (for example \"at least\" / \"ไม่ต่ำกว่า\")")
    files["plain"].write_text(m.plain(), encoding="utf-8")
    mail = m.mail(font or s.get("mail_font", MAIL_FONT), s.get("mail_size_pt", MAIL_PT))
    files["mail"].write_text(mail, encoding="utf-8")
    for p in recap_mail_problems(mail):
        print(f"WARNING: {p} (the user's recap mail rule)")
    for p in m.gaps():
        print(f"WARNING: {p}")
    made = to_pdf(files["detailed"], out / f"{stem}_report.pdf") if pdf else None
    if made is False:
        raise SystemExit(f"PDF failed: {out / (stem + '_report.pdf')} was not written. The HTML files are ready; run again.")
    if made:
        files["pdf"] = out / f"{stem}_report.pdf"
        other = check_pdf_fonts(files["pdf"], fc["_faces"]) if fc["_faces"] else []
        if other:
            raise FontMissing(f"The PDF uses {', '.join(other)} besides the report font {report_font!r}: a character the font "
                              "lacks, or a face the browser could not use. Fix the text or the font install and run again.")
        print(f"PDF fonts: {', '.join(pdf_fonts(files['pdf']))}")
    n = len(m.strip_topics())
    print(f"Report: {files['detailed']}  ({len(m.topics)} topics, {'strip of ' + str(n) if n else 'no strip'}, "
          f"{len(m.actions)} actions, {len(m.blanks())} still to ask)")
    return files


def fake_font(path: Path, family: str, sub: str, weight: int, italic: int, chars: str):
    """A tiny made-up TrueType file (name, OS/2 and cmap tables only) for the self-test."""
    full = family if sub == "Regular" else f"{family} {sub}"
    recs = [(1, family), (2, sub), (4, full), (6, f"{family.replace(' ', '')}-{sub}")]
    strings, rows = b"", b""
    for nid, v in recs:
        b = v.encode("utf-16-be")
        rows += struct.pack(">HHHHHH", 3, 1, 0x409, nid, len(b), len(strings))
        strings += b
    name = struct.pack(">HHH", 0, len(recs), 6 + 12 * len(recs)) + rows + strings
    os2 = struct.pack(">HhH", 4, 500, weight) + bytes(56) + struct.pack(">H", italic) + bytes(32)
    cps = sorted({ord(c) for c in chars}) + [0xFFFF]
    n = len(cps)
    sub4 = (struct.pack(">HHHHHHH", 4, 16 + 8 * n, 0, 2 * n, 0, 0, 0) + struct.pack(f">{n}H", *cps) + b"\0\0"
            + struct.pack(f">{n}H", *cps) + struct.pack(f">{n}H", *([1] * n)) + bytes(2 * n))
    cmap = struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub4
    tables = [(b"OS/2", os2), (b"cmap", cmap), (b"name", name)]
    off, head, body = 12 + 16 * len(tables), struct.pack(">IHHHH", 0x10000, len(tables), 0, 0, 0), b""
    for tag, data in tables:
        head += tag + struct.pack(">III", 0, off + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    path.write_bytes(head + body)


def selftest():
    d = {"title": "ทดสอบ <x>", "type": "visit", "date": "1 ม.ค.", "attendees": ["ก", "ข"], "purpose": "p", "sample": True,
         "takeaway": "สรุป **หลัก** !!แย่ลง!!", "summary": [{"label": "a", "text": "b", "topic": "t2"}],
         "decisions": [{"text": "d1", "topic": "t1"}],
         "actions": [{"priority": "medium", "task": "m", "owner": "ก", "due": "2 ม.ค."}, {"priority": "critical", "task": "c"},
                     {"priority": "high", "task": "h", "owner": "ข"}],
         "topics": [{"short": f"T{i}", "title": f"title {i}", "story": "s", "blocks": [{"facts": ["f", {"b": "x", "t": "y", "sub": ["z"]}]},
                    {"table": {"cols": ["a", "b"], "rows": [["1", "2"]], "right": [1]}}, {"profile": [["k", "v"]]},
                    {"kpis": [{"k": "k", "v": "1"}]}, {"note": "n", "red": True}, {"src": "s"}, {"h": "h"}, {"p": "p"},
                    {"img": "a b/x.jpg", "cap": "c"}],
                    "direction": "go"} for i in range(4)],
         "risks": [{"level": "high", "title": "r", "text": "t"}], "questions": ["q?"], "sources": "src",
         "mail": {"to": "Khun A", "thanks": "Thank you for your time today.", "key_points": ["k"], "sections": [{"label": "L", "points": ["p"]}]}}
    m = Meeting(d)
    assert [a["priority"] for a in m.actions] == ["critical", "high", "medium"]
    assert m.blanks() == ["c: ใครรับผิดชอบ / เสร็จเมื่อไหร่?", "h: เสร็จเมื่อไหร่?"], m.blanks()
    page = m.detailed()
    assert "{{" not in page and "&lt;x&gt;" in page and '<b><span class="nb">หลัก</span></b>' in page and 'class="down"><span class="nb">แย่ลง' in page
    assert page.count('<a class="c') == 4 and 'href="#t4"' in page and "ตัวอย่างสมมติ" in page
    assert page.index('pri critical') < page.index('pri high') < page.index('pri medium')
    assert '<div class="tbl keep">' in page and phrases("ก <b>ขค</b> " + "ง" * 21) == '<span class="nb">ก</span> <b><span class="nb">ขค</span></b> ' + "ง" * 21
    assert keep_names('<p title="ลานนับดาว">ที่ลานนับดาว</p>', ["ลานนับดาว"]) == '<p title="ลานนับดาว">ที่<span class="nb">ลานนับดาว</span></p>'
    assert '<td class=r data-l="b">2</td>' in page and '<img src="a b/x.jpg"' in page and '<img src="a b/x.jpg"' in m.plain()
    assert page.count('<footer><p>src</p></footer>') == 1 and "<p>a</p><p>b</p>" in Meeting({**d, "sources": ["a", "b"]}).detailed()
    assert '<span class="nb">สต็อก</span>' in text("กันสต็อกไว้") and '<span class="no">07</span><h2><span class="nb">ความเสี่ยง' in page
    assert page.count('class="blank"') == 3 and '<div class="dir">' in page
    assert Meeting({**d, "topics": d["topics"][:2]}).strip() == "" and Meeting({**d, "topics": d["topics"] * 2}).strip() == ""
    assert '@font-face{' not in page and '<span class="nb">3 รอบ</span>' in text("3 รอบ") and "1 2" in text("1 2")
    # dates and numbers keep their unit, never "21 / ธ.ค." or "วัน / ที่ 21 ธ.ค." (tags and long words left alone)
    assert '<span class="nb">วันที่ 21 ธ.ค.</span>' in text("ประชุมวันที่ 21 ธ.ค. ที่ร้าน")
    assert '<span class="nb">8-10 ม.ค. 2570</span>' in text("ส่ง 8-10 ม.ค. 2570") and '<span class="nb">21 Dec</span>' in text("by 21 Dec")
    assert '<span class="nb">21 ธ.ค.</span> <span class="nb">10 ครั้ง</span>' in text("21 ธ.ค. 10 ครั้ง")
    assert "3&nbsp;รอบเพราะลูกค้ายังไม่ยืนยัน" in text("3 รอบเพราะลูกค้ายังไม่ยืนยัน")
    assert units('<a href="#t 21 ธ.ค.">5 วัน</a>') == '<a href="#t 21 ธ.ค."><span class="nb">5 วัน</span></a>'
    assert '<span class="nb">ก่อน</span>' not in units("ก่อน 8 ม.ค.") and units("ก่อน 8 ม.ค.") == 'ก่อน <span class="nb">8 ม.ค.</span>'
    assert '<h1><span class="nb">ทดสอบ</span> <span class="nb">&lt;x&gt;</span></h1>' in page and "class=\"hi\"" in page
    assert 'class="crit"' in Meeting({**d, "risks": [{"level": "critical", "title": "r", "text": "t"}]}).detailed()
    with tempfile.TemporaryDirectory() as t:  # a made-up font "Test Sans" in three weights, plus an italic to skip
        for sub, w, it in (("Regular", 400, 0), ("SemiBold", 600, 0), ("Bold", 700, 0), ("Italic", 400, 1)):
            fake_font(Path(t) / f"TestSans-{sub}.ttf", "Test Sans", sub, w, it, "กขabc5")
        faces = find_font("test sans", [Path(t)])
        assert sorted(faces) == [400, 600, 700] and faces[600]["ps"] == "TestSans-SemiBold" and not faces[400]["italic"]
        fc = font_css("Test Sans';", 1.3, [Path(t)])["FONT_FACE"]
        assert fc.count("@font-face") == 3 and 'font-weight:500 600' in fc and 'local("Test Sans Bold"),url("file:' in fc
        assert "size-adjust:130%" in fc and "--font-head:'Report Sans','Leelawadee UI'" in fc and "';" not in fc
        assert missing_chars("<style>≥</style><p>กข abc ≥ 5 ข้อ</p>", faces) == ["อ", "\u0e49", "≥"]
        try:
            font_css("No Such Font", 1, [Path(t)])
            raise AssertionError("a missing font must stop the run")
        except FontMissing as e:
            assert "not installed" in str(e)
        pdf = Path(t) / "x.pdf"
        pdf.write_bytes(b"<</BaseFont/ABCDEF+TestSans-Bold>> <</BaseFont /TimesNewRomanPSMT>> /Subtype/Type3")
        assert check_pdf_fonts(pdf, faces) == ["TimesNewRomanPSMT", "Type3"]
    assert tlen("สต็อก") == 4 and tlen("ที่ประชุม") == 6
    # a heading keeps short phrases whole, lets a long run break (phone width) and ties a number to its next word
    hd = heading("ลูกค้าทั้ง 3 รายต้องโทรถามเองว่าของหรือช่างจะไปถึงเมื่อไหร่")
    assert hd.startswith('<span class="nb">ลูกค้าทั้ง</span> 3&nbsp;ราย') and hd.count('class="nb"') == 1, hd
    assert heading("ส่ง 3 ราย") == '<span class="nb">ส่ง</span> <span class="nb"><span class="nb">3 ราย</span></span>', heading("ส่ง 3 ราย")
    long = Meeting({**d, "topics": [{**t, "story": "ก" * 30} for t in d["topics"]]})
    assert sum("strip" in g for g in long.gaps()) == 4, long.gaps()
    fit4 = Meeting({**d, "topics": [{**t, "story": "ส่งช้า 3 จาก 8 รอบ"} for t in d["topics"][:4]]})  # 16 characters
    fit5 = Meeting({**d, "topics": [{**t, "id": f"x{i}", "story": "ส่งช้า 3 จาก 8 รอบ"} for i, t in enumerate(d["topics"][:4] * 2)][:5]})
    assert not [g for g in fit4.gaps() if "strip" in g] and sum("with 5 boxes" in g for g in fit5.gaps()) == 5, fit5.gaps()
    again = Meeting({**d, "actions": [{"priority": "high", "task": "ทำข้อเสนอต่อสัญญาให้ลูกค้า", "due": "8 ม.ค."}],
                     "still_to_ask": ["ใครทำข้อเสนอต่อสัญญา"], "questions": ["จะเพิ่มช่างคนที่ 2 หรือไม่"]})
    assert [w for w, _, _ in again.repeats()] == ["still_to_ask"] and "asks again" in again.gaps()[-1]
    named = Meeting({**d, "topics": [{**d["topics"][0], "short": "ร้านดอกไม้ทะเลสาบ"}] + d["topics"][1:],
                     "actions": [{"priority": "medium", "task": "ถอดเครื่องที่ร้านดอกไม้ทะเลสาบมาดู"}],
                     "questions": ["รายงานรายเดือนของร้านดอกไม้ทะเลสาบส่งเมื่อไหร่"]})
    assert named.repeats() == [], named.repeats()
    mail = m.mail("Arial", 10)
    assert "{{" not in mail and "<title>Meeting Recap: ทดสอบ &lt;x&gt;</title>" in mail and "font-size:14pt" in mail
    assert "Dear Khun A," in mail and mail.count("To be confirmed") == 3 and "<th" in mail
    assert not recap_mail_problems(mail) and recap_mail_problems("<p>Hi team,</p><p>We are aligned.</p>") == [
        'recap mail does not open with "Dear <name>,"', "mail says 'Hi'", "mail says 'aligned'"]
    assert recap_mail_problems("<p>Dear Khun A,</p><p>I hope you are doing well.</p>") == ["mail says 'hope you are doing well'"]
    assert recap_mail_problems("<p>Dear Khun A,</p><p>We apologise.</p>") == ["mail says 'apologise': use American spelling"]
    assert recap_mail_problems("<p>Dear ,</p><p>Thank you for your time.</p>") == ['recap mail does not open with "Dear <name>,"']
    th = Meeting({**d, "mail": {**d["mail"], "lang": "th", "to": "คุณเอ", "thanks": "ขอบคุณที่สละเวลา"}}).mail()
    assert "เรียน คุณเอ," in th and not recap_mail_problems(th)
    assert recap_mail_problems(Meeting({**d, "mail": {**d["mail"], "to": ""}}).mail()) == ['recap mail does not open with "Dear <name>,"']
    assert "hope you are doing well" not in (HERE / "make_email.py").read_text(encoding="utf-8").lower()  # recap-only rule
    assert "<!--preview-->" in mail and "Fictional sample" in mail and "Fictional sample" not in PREVIEW.sub("", mail)
    assert m.left_out() == 0 and "more action" not in mail and m.gaps() == []  # no next_steps given: every action is used
    short = Meeting({**d, "mail": {**d["mail"], "next_steps": [{"action": "one"}]}, "topics": [{**d["topics"][0], "direction": ""}]})
    assert short.left_out() == 2 and "2 more action(s) are listed in the attached report." in short.mail()
    assert len(short.gaps()) == 2 and "1 of 3 actions" in short.gaps()[0] and "no direction" in short.gaps()[1]
    plain = m.plain()
    assert "<style" not in plain and "<b>หลัก</b>" in plain and plain.count("ต้องถามเพิ่ม") == 3
    with tempfile.TemporaryDirectory() as t:
        j = Path(t) / "x_meeting.json"
        j.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        global SETTINGS
        SETTINGS, keep = Path(t) / "none.json", SETTINGS  # this PC's own settings play no part in the test
        try:
            files = build(j, pdf=False)
        finally:
            SETTINGS = keep
        assert sorted(f.name for f in files.values()) == ["x_detailed.html", "x_executive.html", "x_plain.html"]
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("json")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--stem")
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--mail-font")
    ap.add_argument("--font", help='an installed font for this report (overrides "report_font" in the settings)')
    a = ap.parse_args()
    src = Path(a.json.strip().strip('"')).expanduser().resolve()
    build(src, a.out, a.stem, not a.no_pdf, a.mail_font, a.font)


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        main()
