"""Meeting report: one meeting JSON in, the full report (HTML + PDF), the plain copy and the recap mail out.

Usage: report.py <meeting.json> [--out DIR] [--stem NAME] [--no-pdf] [--mail-font NAME] [--font NAME]
       report.py --selftest
--font (or "report_font" in settings.local.json, or "font" in the JSON) puts an installed font first for this report;
without it the report uses the bundled IBM Plex Sans Thai (headings) and IBM Plex Sans Thai Looped (body) from fonts/.
Writes, next to the JSON (or in --out), with <stem> = the JSON's name without "_meeting":
  <stem>_detailed.html   full report, opened in a browser (report_template.html)
  <stem>_report.pdf      the same report as an A4 PDF (headless Edge or Chrome, no paid service)
  <stem>_plain.html      the same content with no design, to copy into Word or a mail
  <stem>_executive.html  the recap mail body (email_template.html); make_email.py turns it into a .eml draft

Whoever writes the summary (the app's Claude run, or a bot from notes in chat) fills only the JSON (schema in SKILL.md);
this file draws it, so every report has the same structure and look. Text fields are plain text: HTML is escaped.
Two marks are allowed in text: **bold** and !!red!! (red only for urgent items or numbers that got worse).
"""
import argparse
import html
import json
import os
import re
import shutil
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
# The report's fonts: IBM Plex Sans Thai for headings, IBM Plex Sans Thai Looped for body text (SIL OFL 1.1, the original
# files from github.com/IBM/plex, unmodified; license in fonts/LICENSE.txt). A font installed on the PC can go first.
FONTS = HERE / "fonts"
FACES = (("IBM Plex Sans Thai", 600, "IBMPlexSansThai-SemiBold"), ("IBM Plex Sans Thai", 700, "IBMPlexSansThai-Bold"),
         ("IBM Plex Sans Thai Looped", 400, "IBMPlexSansThaiLooped-Regular"),
         ("IBM Plex Sans Thai Looped", 600, "IBMPlexSansThaiLooped-SemiBold"))
FALLBACK = "'Leelawadee UI','Thonburi','Tahoma',sans-serif"
THAI_MARKS = re.compile("[\u0E31\u0E34-\u0E3A\u0E47-\u0E4E]")  # vowels and tone marks above or below: no width of their own
REPEAT_MIN = 12  # characters an ask shares with a blank action's task before it counts as asking the same thing twice
STRIP_MAX = {"short": 14, "story": 24}  # visible Thai characters that fit one line of an A4 strip box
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
MAIL_WORDS_NEVER = re.compile(r"^\s*hi\b|hope you are doing well|hope this (e-?mail|message) finds you|\baligned\b", re.I | re.M)
UK_SPELLING = re.compile(r"\b(?:apologis|organis|prioritis|finalis|recognis|realis|summaris|utilis|authoris)\w*"
                         r"|\b(?:colour|favour|behaviour|centre|cheque|programme|labour)s?\b|\bcancell(?:ed|ing)\b", re.I)

# Thai has no spaces, and browsers break some words in the middle (สต็ / อก): these stay on one line.
KEEP_WHOLE = re.compile("(สต็อก|สต๊อก|สต็อค|ล็อต|ออเดอร์|ล่วงหน้า|สิ่งที่ต้องทำ|แพ็กเกจ|โปรเจกต์|โปรเจ็กต์|ซัพพลายเออร์|เวนเดอร์|ดีลเลอร์|อัปเดต"
                        "|เดดไลน์|ฟีดแบ็ก|คอนเฟิร์ม|มาร์จิ้น|มาร์จิน|แคมเปญ|แบรนด์|บัดเจ็ต|โลจิสติกส์|โคเวิร์กกิ้ง)")


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def text(s) -> str:
    """Escaped text with the two allowed marks: **bold** and !!red!!."""
    t = esc(s)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"!!(.+?)!!", r'<span class="down">\1</span>', t)
    t = re.sub(r"(?<=\d) (?=[^\s\d<])", "&nbsp;", t)  # a number stays with the word after it ("3 รอบ", "21 ธ.ค.")
    return KEEP_WHOLE.sub(r'<span class="nb">\1</span>', t)


def font_css(font: str | None = None) -> dict:
    """@font-face rules for the bundled fonts, and the heading / body font stacks (an installed `font` goes first)."""
    faces = "\n".join(f'@font-face{{font-family:"{fam}";font-weight:{w};font-style:normal;font-display:swap;'
                      f'src:local("{name}"),url("{(FONTS / (name + ".woff2")).as_uri()}") format("woff2")}}'
                      for fam, w, name in FACES if (FONTS / (name + ".woff2")).exists())
    name = re.sub(r"[^\w .-]", "", font or "").strip()  # a font name only: no quotes or CSS
    first = f"'{name}'," if name else ""
    return {"FONT_FACE": faces, "FONT_H": f"{first}'IBM Plex Sans Thai',{FALLBACK}",
            "FONT_B": f"{first}'IBM Plex Sans Thai Looped','IBM Plex Sans Thai',{FALLBACK}"}


def tlen(s) -> int:
    """Visible length of Thai text: marks above and below a letter take no space of their own."""
    return len(THAI_MARKS.sub("", no_marks(s or "")))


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
        meta = [(l["date"], esc(d.get("date"))), (l["time"], esc(d.get("time"))), (l["next_meeting"], esc(d.get("next_meeting"))),
                (l["who"], who), (l["source"], esc(d.get("source")))]
        pills = "".join(f"<span>{esc(k)} <b>{v}</b></span>" for k, v in meta if v)
        purpose = f'<p class="purpose"><b>{esc(l["purpose"])}:</b> {text(d["purpose"])}</p>' if d.get("purpose") else ""
        return (f'<header class="mast"><div class="kicker">{esc(l["report"])}{" · " + esc(kind) if kind else ""}{sample}</div>\n'
                f'<h1>{text(d.get("title"))}</h1>\n{purpose}\n<div class="meta">{pills}</div></header>')

    def strip(self) -> str:
        ts = self.strip_topics()
        if not ts:
            return ""
        boxes = "".join(f'<a class="c{self.color[t["id"]]}" href="#{esc(t["id"])}"><span class="n">{i + 1}</span>'
                        f'<b>{esc(t.get("short") or t.get("title"))}</b><small>{text(t.get("story", ""))}</small></a>'
                        for i, t in enumerate(ts))
        return f'<nav class="strip" aria-label="{esc(self.l["strip"])}">{boxes}</nav>'

    def section(self, sid, no, title, body, cls="", band="", unit="") -> str:
        no = no.split(" · ")[0] if no.endswith(f" · {title}") else no  # the label would only repeat the title
        u = f'<span class="unit">{esc(unit)}</span>' if unit else ""
        return (f'<section id="{esc(sid)}" class="{cls}"><div class="band {band}"><span class="no">{esc(no)}</span>'
                f'<h2>{text(title)}</h2>{u}</div>\n<div class="body">{body}</div></section>')

    def summary(self) -> str:
        d, l = self.d, self.l
        parts = []
        for p in d.get("summary") or []:
            n = self.color.get(p.get("topic"))
            parts.append(f'<li class="{"t%d" % n if n else ""}"><b>{text(p.get("label"))}</b>{text(p.get("text"))}</li>')
        body = f'<p class="takeaway">{text(d.get("takeaway"))}</p>' + (f'<ol class="parts">{"".join(parts)}</ol>' if parts else "")
        crit = [a for a in self.actions if a.get("priority") == "critical"]
        if crit:
            items = "".join(f"<li>{text(a.get('task'))} · {esc(a.get('owner') or l['blank'])} · {esc(a.get('due') or l['blank'])}</li>"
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
                           f'<td class="due" data-l="{esc(l["due"])}">{esc(a["due"]) if a.get("due") else blank}</td></tr>' for a in self.actions)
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
                f'<div class="kpi{" alert" if k.get("alert") else ""}"><div class="k">{esc(k.get("k"))}</div><b>{esc(k.get("v"))}</b>'
                f'<div class="d">{text(k.get("d", ""))}</div></div>' for k in b["kpis"]) + "</div>"
        if "table" in b:
            t = b["table"]
            right = set(t.get("right") or [])
            head = "".join(f'<th{" class=r" if i in right else ""}>{esc(c)}</th>' for i, c in enumerate(t.get("cols") or []))
            rows = "".join(f'<tr{" class=hl" if r in (t.get("hl") or []) else ""}>'
                           + "".join(f'<td{" class=r" if i in right else ""}>{text(c)}</td>' for i, c in enumerate(row)) + "</tr>"
                           for r, row in enumerate(t.get("rows") or []))
            return f'<div class="tbl"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'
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
            lv = {"high": l["lv_high"], "medium": l["lv_medium"], "low": l["lv_low"]}
            cards = "".join(f'<div class="{ {"high": "hi", "low": "lo"}.get(r.get("level"), "")}"><span class="lvl">{esc(lv.get(r.get("level"), ""))}'
                            f'</span><strong>{text(r.get("title"))}</strong>{text(r.get("text"))}</div>' for r in risks)
            out.append(self.section("sr", f"{k:02d} · {l['risks']}", self.d.get("risks_title") or l["risks"], f'<div class="risks">{cards}</div>'))
            k += 1
        qs = self.d.get("questions") or []
        if qs:
            out.append(self.section("sq", f"{k:02d} · {l['questions']}", self.d.get("questions_title") or l["questions"],
                                    f'<ol class="q">{"".join(f"<li>{text(q)}</li>" for q in qs)}</ol>'))
        return "\n".join(out)

    def toc(self) -> str:
        l = self.l
        items = [("s1", l["summary"], ""), ("s2", l["decisions"], "")]
        items += [(t["id"], t.get("short") or t.get("title"), f"c{self.color[t['id']]}") for t in self.topics]
        items += [("sr", l["risks"], "")] if self.d.get("risks") else []
        items += [("sq", l["questions"], "")] if self.d.get("questions") else []
        return "\n".join(f'    <li><a href="#{esc(i)}"><i class="{c}"></i>{text(n)}</a></li>' for i, n, c in items)

    def detailed(self, font: str | None = None) -> str:
        page = (HERE / "report_template.html").read_text(encoding="utf-8")
        body = "\n".join([self.summary(), self.decisions(), *(self.topic(i, t) for i, t in enumerate(self.topics)), self.tail()])
        fill = {"LANG": self.lang, "TITLE": esc(no_marks(self.d.get("title"))), "TOC_LABEL": esc(self.l["toc"]), "TOC": self.toc(),
                "HEADER": self.header(), "STRIP": self.strip(), "BODY": body, "FOOTER": "".join(f"<p>{text(s)}</p>" for s in self.sources()),
                **font_css(font or self.d.get("font"))}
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
        out += [f"strip box {t.get(k)!r}: {k} is {tlen(t.get(k))} characters, keep it to {n} so it fits one line"
                for t in self.strip_topics() for k, n in STRIP_MAX.items() if tlen(t.get(k)) > n]
        return out + [f"{where} {q!r} asks again about the action {task!r}, whose blank owner or date is already in the "
                      "still-to-ask list: remove it" for where, q, task in self.repeats()]

    def repeats(self) -> list[tuple]:
        """Asks in still_to_ask or questions that repeat an action with a blank owner or date (report.py already asks those)."""
        tasks = [no_marks(a.get("task")) for a in self.actions if not (a.get("owner") and a.get("due"))]
        out = []
        core = lambda s: re.sub(r"\([^)]*\)", "", s)  # notes in brackets are not what is asked
        for where in ("still_to_ask", "questions"):
            for q in self.d.get(where) or []:
                q = no_marks(q)
                size, t = max(((SequenceMatcher(None, core(q), core(t), autojunk=False).find_longest_match().size, t)
                               for t in tasks), default=(0, ""))
                if size >= REPEAT_MIN:
                    out.append((where, q, t))
        return out


def mail_problems(mail_html: str) -> list[str]:
    """The user's mail rules that a writer can break: never "Hi", "I hope you are doing well" or "aligned"."""
    body = re.sub(r"<[^>]+>", " ", html.unescape(PREVIEW.sub("", mail_html)))
    return ([f"mail says {m.group(0).strip()!r}" for m in MAIL_WORDS_NEVER.finditer(body)]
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


def to_pdf(src: Path, pdf: Path, limit: int = 180) -> bool:
    """Print the report to an A4 PDF with a headless browser on its own profile (never the user's).

    The browser can stay open for minutes after the file is written, so we watch the file and close the
    browser we started (only that process tree) once the PDF stops growing."""
    exe = browser()
    if not exe:
        print("PDF skipped: no Edge or Chrome found (set MEETING_PDF_BROWSER)")
        return False
    try:
        pdf.unlink(missing_ok=True)  # a new file is how we know this run finished
    except OSError:
        print(f"PDF failed: {pdf} is open in another program; close it and run again")
        return False
    prof = Path(tempfile.gettempdir()) / "meeting-summary-pdf-profile"  # reused, empty, never the user's profile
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
    files = {"detailed": out / f"{stem}_detailed.html", "plain": out / f"{stem}_plain.html", "mail": out / f"{stem}_executive.html"}
    files["detailed"].write_text(m.detailed(report_font or s.get("report_font")), encoding="utf-8")
    files["plain"].write_text(m.plain(), encoding="utf-8")
    mail = m.mail(font or s.get("mail_font", MAIL_FONT), s.get("mail_size_pt", MAIL_PT))
    files["mail"].write_text(mail, encoding="utf-8")
    for p in mail_problems(mail):
        print(f"WARNING: {p} (the user's mail rule: never use it)")
    for p in m.gaps():
        print(f"WARNING: {p}")
    if pdf and to_pdf(files["detailed"], out / f"{stem}_report.pdf"):
        files["pdf"] = out / f"{stem}_report.pdf"
    n = len(m.strip_topics())
    print(f"Report: {files['detailed']}  ({len(m.topics)} topics, {'strip of ' + str(n) if n else 'no strip'}, "
          f"{len(m.actions)} actions, {len(m.blanks())} still to ask)")
    return files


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
    assert "{{" not in page and "&lt;x&gt;" in page and "<b>หลัก</b>" in page and 'class="down">แย่ลง' in page
    assert page.count('<a class="c') == 4 and 'href="#t4"' in page and "ตัวอย่างสมมติ" in page
    assert page.index('pri critical') < page.index('pri high') < page.index('pri medium')
    assert '<img src="a b/x.jpg"' in page and '<img src="a b/x.jpg"' in m.plain()
    assert page.count('<footer><p>src</p></footer>') == 1 and "<p>a</p><p>b</p>" in Meeting({**d, "sources": ["a", "b"]}).detailed()
    assert '<span class="nb">สต็อก</span>' in text("กันสต็อกไว้") and '<span class="no">07</span><h2>ความเสี่ยง' in page
    assert page.count('class="blank"') == 3 and '<div class="dir">' in page
    assert Meeting({**d, "topics": d["topics"][:2]}).strip() == "" and Meeting({**d, "topics": d["topics"] * 2}).strip() == ""
    fc = font_css("My Font';x")
    assert fc["FONT_H"].startswith("'My Fontx','IBM Plex Sans Thai',") and "'IBM Plex Sans Thai Looped'" in fc["FONT_B"]
    assert fc["FONT_FACE"].count("@font-face") == len(FACES) and "file:" in fc["FONT_FACE"] and "@font-face" in page
    assert "'Sarabun'," in m.detailed("Sarabun") and "3&nbsp;รอบ" in text("3 รอบ") and "1 2" in text("1 2")
    assert tlen("สต็อก") == 4 and tlen("ที่ประชุม") == 6
    long = Meeting({**d, "topics": [{**t, "story": "ก" * 30} for t in d["topics"]]})
    assert sum("strip" in g for g in long.gaps()) == 4, long.gaps()
    again = Meeting({**d, "actions": [{"priority": "high", "task": "ทำข้อเสนอต่อสัญญาให้ลูกค้า", "due": "8 ม.ค."}],
                     "still_to_ask": ["ใครทำข้อเสนอต่อสัญญา"], "questions": ["จะเพิ่มช่างคนที่ 2 หรือไม่"]})
    assert [w for w, _, _ in again.repeats()] == ["still_to_ask"] and "asks again" in again.gaps()[-1]
    mail = m.mail("Arial", 10)
    assert "{{" not in mail and "<title>Meeting Recap: ทดสอบ &lt;x&gt;</title>" in mail and "font-size:14pt" in mail
    assert "Dear Khun A," in mail and mail.count("To be confirmed") == 3 and "<th" in mail
    assert not mail_problems(mail) and mail_problems("<p>Hi team,</p><p>We are aligned.</p>") == ["mail says 'Hi'", "mail says 'aligned'"]
    assert mail_problems("<p>We apologise.</p>") == ["mail says 'apologise': use American spelling"]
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
        files = build(j, pdf=False)
        assert sorted(f.name for f in files.values()) == ["x_detailed.html", "x_executive.html", "x_plain.html"]
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("json")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--stem")
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--mail-font")
    ap.add_argument("--font", help="an installed font to use for this report instead of IBM Plex Sans Thai")
    a = ap.parse_args()
    src = Path(a.json.strip().strip('"')).expanduser().resolve()
    build(src, a.out, a.stem, not a.no_pdf, a.mail_font, a.font)


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        main()
