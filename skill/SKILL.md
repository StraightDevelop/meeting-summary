---
name: meeting-summary
description: Transcribe any meeting recording locally (Typhoon Whisper for Thai, Whisper large-v3-turbo for English/other), or take typed meeting notes (.txt / .md), capture key slides from video, and produce a meeting report (browser HTML + A4 PDF + a plain copy) and a recap mail draft (.eml) for any meeting type (customer/field visit, budget/finance, project follow-up, strategy, team meeting). Use WHENEVER the user gives, pastes, or drags in a path to an audio/video file (.mp4 .mov .mkv .webm .mp3 .m4a .wav) or a notes file, even with no other text, or says "summarize this meeting" / "สรุปประชุม". Do not ask questions first; just run it.
---

# Meeting Summary

Run the full flow without asking the user anything. The user forwards the result to their boss (a board member who cares about numbers / P&L), so the deliverable is an email, not a chat answer. Works for **any** meeting type: the files and design stay the same; only the section plan changes (step 3).

Deliverables, all next to the recording. You write ONE file, `<stem>_meeting.json` (step 3); `report.py` draws everything else from it,
so every report has the same structure and look, whoever wrote it:
| File | What | Built from |
|---|---|---|
| `<stem>_executive.eml` | **what the user sends**: the recap mail + the report attached (PDF and HTML) | make_email.py |
| `<stem>_executive.html` | recap mail body, Outlook-safe, readable in 5 minutes | report.py + `email_template.html` |
| `<stem>_detailed.html` | full report, opened in a browser | report.py + `report_template.html` |
| `<stem>_report.pdf` | the same report as an A4 PDF (print-ready, Thai renders) | report.py (headless Edge/Chrome) |
| `<stem>_plain.html` | **same full content, no design**: easy to copy into Word or a mail | report.py |

**Typed notes instead of a recording** (`.txt` / `.md`): skip step 1 (no transcription, no slides); the notes file is the
transcript. Say "transcription skipped: the input was text" in your reply and use `บันทึกการประชุม (ข้อความ)` as the source.

## Multi-part recordings (one meeting, several files)

When given several files of the **same** meeting, treat them as one meeting in the given order (natural filename order if none is given):
- Step 1: run transcribe.py + frames.py once per file (transcribe one file at a time; each frames.py can run alongside).
- Step 2: read every `<part stem>_transcript.txt` in order as one continuous meeting, and every part's `<part stem>_frames/`.
- Step 3–4: write ONE set of deliverables next to the first file, with `<stem>` = `<first file's stem>_รวม` (e.g. `Rec 1_รวม_executive.html`). Put cropped slides from any part into `<stem>_frames/email/` named `pN_HH-MM-SS.jpg`.
- Readers never see timestamps (they have no recording). Meta pills / source note list every part with its duration.

## 1. Transcribe + capture slides (in parallel)

Strip surrounding quotes from the path. Start BOTH with the **PowerShell** tool, `run_in_background: true`:

```powershell
& "$HOME\.claude\skills\meeting-summary\.venv\Scripts\python.exe" "$HOME\.claude\skills\meeting-summary\transcribe.py" "<FULL PATH>"
& "$HOME\.claude\skills\meeting-summary\.venv\Scripts\python.exe" "$HOME\.claude\skills\meeting-summary\frames.py" "<FULL PATH>"
```

Both print progress lines like `[4/4] Transcribe ████████░░░░  58%  01:45:12 / 03:01:07  elapsed 00:11:02  ETA ~00:08:01`.
**Tell the user which step is running and the % / ETA**: read the tail of each background output file right after starting, and relay new progress every few minutes until done (use Monitor if available). frames.py takes ~1 min for 3 h of video; audio-only files print "No video track" and skip.

transcribe.py flags, only if the user asked: `--lang th|en` (default auto), `--speakers` (not installed; warns), `--force` (re-transcribe; otherwise an existing `<stem>_transcript.txt` is reused). frames.py: `--force` re-extracts, `--threshold` (default 0.01).

Relay the transcript's `Model`, `Language`, and `Processing time` lines.

## 2. Read

- `<stem>_transcript.txt`. Long or noisy transcripts repeat hallucinated tokens; collapse runs of repeated words before reading if the file is >256 KB.
- `<stem>_frames/sheet_NNN.jpg`: 4x4 contact sheets of every captured frame; `index.txt` maps `HH:MM:SS  file  sheet rXcY`. Scan all sheets, then open the full-size frames of the slides that carry the meeting's substance (numbers, timelines, decisions, org charts, risks, summaries). Skip title/agenda/thank-you slides, videos, and frames that only show participants. Consecutive frames are often the same slide; pick one.
- No video / no slides (audio only, camera-only call): skip images entirely; both templates still work without them.
- **Numbers on slides beat numbers heard in audio.** Use slides to fix units/figures the audio garbled; flag contradictions inside the deck as open questions.

## 3. Write `<stem>_meeting.json`

Thai unless the user asks otherwise (`"lang": "en"` for English); keep business terms in English. First decide the **meeting
type** from the transcript / slides, then fill the JSON. Drop what is empty, never pad, never invent.

| `type` | Topic sections (one `topics[]` entry each) |
|---|---|
| `visit` (customer / field visit) | one topic per customer: profile, feedback, opportunity; then one topic for the issues they share |
| `finance` (budget / finance) | actual vs plan, causes, risks |
| `project` (project follow-up) | status vs plan, blockers, decisions needed |
| `strategy` | options compared, reasons, roadmap |
| `general` (team meeting) | one topic per subject actually discussed |

### The report's structure (fixed; agreed with the user, Dec 2026)
1. **Header**: meeting name, date, time, attendees, and a **purpose** line; `next_meeting` when one was set.
2. **Story strip**: 3 to 5 colored arrow boxes under the header, one per topic, same words and colors as the topic sections,
   each a link to its section. report.py draws it only for 3 to 5 topics (a short or one-topic meeting has none).
   Each box: `short` (1 to 3 words) and `story` (one line: what happened, with its number). Write each to fit one line, in
   whole words, never cut: with 3 boxes `short` at most 17 and `story` at most 24 Thai characters, with 4 boxes 12 and 16,
   with 5 boxes 8 and 11 (marks above or below a letter do not count). report.py warns when a line is longer; shorten
   the words, do not cut them. Dates and numbers stay with their unit ("21 ธ.ค.", "3 รอบ"): report.py keeps them on one line.
3. **Executive summary**: one main `takeaway` sentence, then 3 to 5 `summary` points (bold label + one sentence). A point
   about one topic uses that topic's `short` as its `label`, word for word, so page one matches the strip. Items 1 to 3
   must fit on page one; Critical actions are listed under them by report.py.
4. **Decisions and actions**: `decisions[]`, then `actions[]` with `priority` `critical` (something is lost within about a week)
   / `high` (blocks a contract, a price or many customers) / `medium`, separate `owner` and `due`. **Never invent an owner or a
   date**: leave it out; report.py shows "ต้องถามเพิ่ม" and collects every blank in the "still to ask" list. Extra asks: `still_to_ask[]`.
   **Ask each thing once**: `still_to_ask` holds only asks that are not already a blank owner or date (report.py lists
   those), and `questions` holds only what is in neither list. report.py warns when an ask repeats an action that has a
   blank owner or date; remove that ask (the blank already asks it).
5. **Topic sections**: a full colored header band (the topic's strip color). `title` is a one-sentence conclusion with its number,
   not a topic name and not a repeat of `short` (at most about 45 Thai characters, so it fits one line). **Every topic closes
   with `direction`** (ทิศทาง): one sentence with the direction the meeting set or agreed. If the meeting set none, say so
   plainly ("ที่ประชุมยังไม่ได้กำหนดทิศทาง รอ …" with what it waits for) and add the gap to `questions`; never make one up.
   report.py warns when a topic has no `direction`.
6. **End**: `risks[]`, `questions[]` (open questions; anything unclear or garbled goes here as a question), `sources` (where
   the figures come from: a list of short lines).
7. **Conclusion headings for the fixed parts too** (optional): `summary_title`, `risks_title`, `questions_title` say the
   point ("2 of 3 customers may leave before New Year") instead of the generic name.

Colors: one color = one meaning (each topic its own color, set by report_template.html: teal, plum, sage, clay, indigo
on a navy frame); red only for Critical / urgent items and a `critical` risk (a number that got worse, `!!text!!`, is bold, not red); a `high` risk is
amber like a High action. Don't choose colors or fonts in the JSON. Write signs in words ("at least", "ไม่ต่ำกว่า",
"up to") instead of symbols such as ≥ ≤ →: the report font may not have them, and report.py warns when it doesn't.
A KPI gets `"alert": true` only when the meeting compared it with an earlier or target figure and it got worse; a count
with nothing to compare against stays neutral.

Sources: add a `{"src": …}` block only when a topic's figures come from somewhere other than the meeting itself (a slide
page, a report). When everything comes from the meeting, the header and the footer already say so; don't repeat it.

```json
{
  "lang": "th", "type": "visit", "sample": false,
  "title": "…", "purpose": "…", "date": "17 ธ.ค. 2569", "time": "13:30–14:20", "attendees": ["คุณ…"], "source": "บันทึกเสียง | สไลด์",
  "next_meeting": "only if set: พฤหัส 24 ธ.ค. 13:30",
  "takeaway": "one sentence", "summary_title": "optional", "risks_title": "optional", "questions_title": "optional",
  "summary": [{"label": "…", "text": "…", "topic": "t1"}],
  "decisions": [{"text": "…", "topic": "t1"}],
  "actions": [{"priority": "critical|high|medium", "task": "…", "owner": "only if said", "due": "only if said", "topic": "t1"}],
  "still_to_ask": ["…"],
  "topics": [{"id": "t1", "short": "2-4 words", "story": "one line for the strip", "title": "conclusion sentence",
              "unit": "optional: บาท · ธ.ค. 69", "direction": "one sentence or leave out",
              "blocks": [{"h": "sub-heading"}, {"profile": [["label", "value"]]}, {"facts": ["text", {"b": "bold", "t": "text", "sub": ["…"]}]},
                         {"kpis": [{"k": "label · unit", "v": "180 กก.", "d": "context", "alert": false}]},
                         {"table": {"cols": ["…"], "rows": [["…"]], "right": [1], "hl": [0]}},
                         {"note": "…", "red": false}, {"p": "paragraph"}, {"src": "สไลด์หน้า 4 | บันทึกเสียง"},
                         {"img": "<stem URL-encoded>_frames/email/HH-MM-SS.jpg", "cap": "ภาพ 01 · what · สไลด์หน้า N"}]}],
  "risks": [{"level": "critical|high|medium|low", "title": "…", "text": "…"}],
  "questions": ["…"],
  "sources": ["footer: where the figures come from, one short line each"],
  "mail": {"lang": "en", "to": "Khun …", "topic": "subject words", "thanks": "Thank you for your time …",
           "key_points": ["…"], "sections": [{"label": "…", "points": ["…"]}],
           "next_steps": [{"action": "…", "owner": "", "timeline": ""}], "closing": "…"}
}
```
Text is plain text (HTML is escaped); two marks are allowed: `**bold**` and `!!worse!!` (a number that got worse; bold).

Reader rules (approved by the user 2026-11-20; still in force):
- **Every number states its unit, period and comparison basis** (`unit`, a KPI label or the table header). A growth % never stands alone.
- **Jargon gets a Thai gloss on first use**, plain term after that.
- **No timestamps** anywhere a reader sees. Cite slides by page only.
- **No `[ไม่ชัด]` in the body**: unclear names, numbers or decisions go to `questions` as a question to confirm.
- **Conclusion headings**: reading only the section titles top to bottom tells the whole meeting.
- **One section, one point**; big to small; compare like with like; two sources that disagree: show both, say which is used,
  and add the gap to `questions`. Long detail goes to a last topic as an appendix.
- Names, numbers, dates, company and product terms exactly as on the slide or as spoken. Small talk is left out.
- **Only what the meeting said.** Never add your own advice, plan or working assumption as if the meeting agreed to it (for
  example "use the higher cost as a safe base" when the meeting only said "don't quote a price until the real cost is
  known"). `direction`, `decisions`, `summary` and the mail restate what was said or agreed. A gap you notice goes to
  `questions`, never into the body as a recommendation.
- **Deadlines word for word.** Keep "ก่อน" / "ภายใน" / "before" / "by" in `due` and `timeline` exactly as said
  (`"due": "ก่อน 8 ม.ค."`, not `"8 ม.ค."`). A deadline is never turned into a different date or a different kind of date.

### The recap mail (`mail`; the user's rules, follow exactly)
- Subject: `Meeting Recap: <topic>` (report.py adds "Meeting Recap: "). Opens `Dear <name>,` (Thai: `เรียน <name>,`; `to`
  must name the reader), then `thanks` thanks them for their time.
- Recap mail only (user, 18 Dec 2026): never "Hi", "I hope you are doing well" or "aligned" (report.py warns). Other mail
  keeps the usual rule (`Dear <name>,` then "I hope you are doing well."). English mail uses American spelling (apologize, organize).
- Short `key_points`, then numbered `sections` with bold labels; readable in 5 minutes. Closing **Next steps** table
  (# | Action | Owner | Timeline); a missing owner or date shows as "To be confirmed".
- **Next steps = every action in the report**, same count and order, same owner and deadline wording (in English). Never
  drop one to keep the mail short. report.py warns when the counts differ and adds a row saying how many are left out.
- Write "(to be verified)" after any fact nobody has checked. Soft and respectful: written by a junior to a senior.
- No sign-off (the Outlook signature closes it). No story strip or drawn shapes (Outlook breaks them).
- **Tone (the user's model, follow it):**
  - `thanks`: warm and specific, e.g. "Thank you very much for your time on Thursday. This is a short recap of our meeting
    on 17 December about the three customer visits."
  - `key_points`: 3 to 5, each opening with a bold label: `**Most urgent:**`, then the next most important points
    (`**Contract renewal:**`, `**New customer:**`, …). When actions lack an owner or a date, end with
    `**Your guidance, please:** N of the M actions below still need an owner or a date.`
  - People are always "Khun <name>" in the mail, as in the greeting (never a bare first name).
  - `sections`: each point opens with a bold label that says what kind of point it is: `**Feedback:**`, `**Agreed:**`,
    `**Opportunity:**`, `**Still open:**`, `**Need:**`, or a figure's name (`**Cost per kg:**`). One sentence each, full
    sentences, polite ("They like the taste, but…", "We will…").
  - `closing`: one or two polite sentences after the table, e.g. "The full report is available as a PDF and as a web page.
    Please feel free to let me know if anything should be corrected. Our next meeting is on Thursday, 24 December at 13:30."
    (mention the next meeting only if it was set).
- Font: `settings.local.json` next to report.py, `{"mail_font": "…", "mail_size_pt": 14}` (default Arial, never under 14 pt).

Report font: by default the report uses 'Leelawadee UI', then 'Noto Sans Thai'. The user's own font goes in
`settings.local.json` (never in git): `"report_font": "<installed font name>"`, optional `"report_font_size_adjust": 1.3`
when the font draws small; `--font "<name>"` overrides it for one report. It must be installed on this computer (Windows:
for one user or for all; Mac: ~/Library/Fonts). If it isn't, report.py stops with a message and makes nothing: tell the user,
don't remove the setting or pick another font. After the PDF, report.py checks that the PDF holds only that font and
stops if another font got in. Don't pick a font yourself.

Slides (recordings with video): 8 to 15 frames in all, under the topic they support, as `img` blocks. First crop meeting-app
chrome (Teams sidebar / toolbar) so only the slide shows and no faces:
`ffmpeg -v error -y -i "<stem>_frames/HH-MM-SS.jpg" -vf "crop=W:H:X:Y" -q:v 3 "<stem>_frames/email/HH-MM-SS.jpg"`
(ffmpeg = `.venv\Scripts\static_ffmpeg.exe`; Teams 1280x720 frame: `crop=1108:628:6:62`; check one crop visually).

## 4. Draw, package, check

```powershell
$py = "$HOME\.claude\skills\meeting-summary\.venv\Scripts\python.exe"; $sk = "$HOME\.claude\skills\meeting-summary"
& $py "$sk\report.py" "<stem>_meeting.json"      # -> _detailed.html, _report.pdf, _plain.html, _executive.html
& $py "$sk\make_email.py" --standalone "<stem>_detailed.html"   # slides inlined: one file to attach
& $py "$sk\make_email.py" --standalone "<stem>_plain.html"
& $py "$sk\make_email.py" "<stem>_executive.html" --attach "<stem>_report.pdf" --attach "<stem>_detailed.html"   # -> _executive.eml
```
Fix any WARNING report.py prints, then run it again. Look at page one of the PDF: the header, the strip and summary items 1 to 3 fit.

## 5. Reply

Briefly: model / language / processing time (or "transcription skipped: the input was text"), frames captured, paths of the
.eml (what to send), the report (.html and .pdf) and the plain copy, how to send (double-click .eml, add recipients, send), and
the takeaway.
