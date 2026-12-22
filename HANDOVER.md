# Handover — 2026-12-22

Branch `feat/self-update` (PR to `main`). Repo: https://github.com/StraightDevelop/meeting-summary (public)
Releases: `v1.4.0` is published (latest until `v1.5.0` ships from this PR). Models stay on `models-v1`,
`whisper-ov-v1`, `typhoon-ov-v1`.

## Open follow-up: edits on the Windows PC
`main` (v1.4.0) was published as is while the user's Windows PC was off. The PC may hold later edits.
When it is on: compare its copy (`%USERPROFILE%\.claude\skills\meeting-summary` and any working clone) with
`main`, and push anything extra as a follow-up PR. Do not commit real meeting files, client names or PDFs.

## Done in 1.5.0: in-app update notice
- `skill/update.py` (stdlib only): on start, `app.py` checks `GET /repos/.../releases` in a background thread
  (8 s timeout). Any error (offline, rate limit, bad JSON) returns `None` and the app shows nothing.
  It picks the highest `vX.Y.Z` that is not a draft or prerelease, so the `models-v1`-style releases never count.
- If newer: a blue banner "มีเวอร์ชันใหม่ vX.Y.Z" with one button "อัปเดตเลย". Clicking it downloads the
  tag's source zipball (progress bar: % when GitHub sends a size, otherwise MB plus a sliding bar), then
  "กำลังติดตั้ง…", then "เสร็จแล้ว เปิดโปรแกรมใหม่" with a restart button. Blocked while a summary runs.
- Install = the release's own `install.ps1 -Dest <install dir> -NoLogin`, hidden window. Before it runs,
  every program file it would overwrite is backed up; on a non-zero exit those are restored and newly
  added files removed, so the old version keeps working. The zip's `APP_VERSION` must equal the tag.
- What survives: `settings.local.json`, `speed.json` (gitignored, never in the zip), `models\` (Fetch skips
  existing files, so no 3–4 GB re-download unless a release adds a model), `.venv`, reports (they sit next to
  the meeting file). Program files in the install dir are replaced, same as Install.bat. Log: `update.log`.
- Users on v1.3/v1.4 have no check yet: one last manual Download ZIP + Install.bat, then it self-updates.

## Release flow (the app only sees GitHub Releases, not bare tags)
Bump `APP_VERSION` in `skill/app.py`, README "เวอร์ชันล่าสุด" and the table, merge, then
`gh release create vX.Y.Z --target main --latest`.

## Tested
- Mac, Python 3.12: `update.py --selftest` (version compare, release picking, local fake release server:
  newer / current / 404 / offline, download progress, install success keeps user files, install failure
  restores, version mismatch, zip-slip) and `app.py --selftest`. UI driven with a fake release and
  screenshots of banner, downloading, installing, done and failed states.
- Windows CI (`install-test.yml`): real `install.ps1`, then `update.py --install` with a fake v9.9.0 zip
  over the installed app; asserts version changed, `speed.json`/`settings.local.json` unchanged, model untouched.

## Needs a run on the user's PC (Windows-only)
1. Real v1.4 → v1.5 manual install, then the next release from the banner (click, progress, restart).
2. Hidden PowerShell window from `pythonw` (no console flash), relaunch via `pythonw`.
3. A release that changes `requirements.txt` while the app runs (venv files in use).
4. Banner layout at the PC's DPI scaling; slow or proxied network.

## Known gaps
- Dropping files onto the open window is not supported (Tk has no native drag-and-drop).
- A Windows user name with Thai characters (non-ASCII %USERPROFILE%) is untested.

## First action to resume
`gh pr list -R StraightDevelop/meeting-summary` and check the latest `install-test` run.
