"""Self-update for the app: find a newer GitHub release, download it, install it over this install.

Stdlib only, no UI: app.py calls these from a worker thread. The install itself is the release's own
install.ps1 (same as Install.bat), which keeps settings.local.json, speed.json, models and .venv:
it only copies skill/* over the install and skips model files that are already there.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = "StraightDevelop/meeting-summary"
RELEASES = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
APP_VERSION_LINE = re.compile(r'^APP_VERSION = "([^"]+)"', re.M)


def parse(v: str):
    """'v1.5.0' or '1.5.0' -> (1, 5, 0); anything else (model tags like 'models-v1') -> None."""
    m = SEMVER.match(v.strip())
    return tuple(map(int, m.groups())) if m else None


def is_newer(tag: str, current: str) -> bool:
    new, cur = parse(tag), parse(current)
    return bool(new and cur and new > cur)


def pick_latest(releases: list):
    """Highest vX.Y.Z among published releases -> (tag, zip_url), or None.

    Not GitHub's "latest" flag: model releases (models-v1, ...) share this repo and could carry it.
    """
    best = None
    for r in releases:
        v = parse(r.get("tag_name", ""))
        if v and not r.get("draft") and not r.get("prerelease") and r.get("zipball_url"):
            if best is None or v > best[0]:
                best = (v, r["tag_name"], r["zipball_url"])
    return best and best[1:]


def check(current: str, url: str = RELEASES, timeout: float = 8):
    """(tag, zip_url) when a newer release exists, else None. Never raises: offline or rate-limited = no update."""
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "meeting-summary"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            found = pick_latest(json.load(r))
        return found if found and is_newer(found[0], current) else None
    except Exception:
        return None


def download(url: str, dest: Path, progress=lambda done, total: None, timeout: float = 30) -> Path:
    """Stream url to dest, calling progress(bytes_done, total_or_None) per chunk."""
    req = urllib.request.Request(url, headers={"User-Agent": "meeting-summary"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0) or None  # GitHub zipballs often send no length
        done = 0
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            done += len(chunk)
            progress(done, total)
    return dest


def unpack(zip_path: Path, into: Path, tag: str) -> Path:
    """Extract the release ZIP and return its root (the folder with install.ps1). Raises ValueError when the
    archive is not the release it claims to be."""
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():  # no "../" or absolute paths escaping the temp folder
            if not (into / name).resolve().is_relative_to(into.resolve()):
                raise ValueError(f"unsafe path in zip: {name}")
        z.extractall(into)
    roots = [p.parent for p in into.rglob("install.ps1") if (p.parent / "skill" / "app.py").is_file()]
    if len(roots) != 1:
        raise ValueError("install.ps1 + skill/app.py not found in the zip")
    found = APP_VERSION_LINE.search((roots[0] / "skill" / "app.py").read_text(encoding="utf-8"))
    if not found or parse(tag) is None or parse(found.group(1)) != parse(tag):
        raise ValueError(f"zip has APP_VERSION {found and found.group(1)}, expected {tag}")
    return roots[0]


def installer_cmd(root: Path, dest: Path) -> list:
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(root / "install.ps1"),
            "-Dest", str(dest), "-NoLogin"]


def install(zip_path: Path, dest: Path, tag: str, log=print, cmd=installer_cmd) -> bool:
    """Run the release's installer over dest. On any failure, put back every program file it replaced
    (user files are never touched either way) and return False, so the old version keeps working."""
    def say(text):  # logging must never turn a good install into a rollback, or stop a rollback
        try:
            log(text)
        except Exception:
            pass

    work = Path(tempfile.mkdtemp(prefix="ms-update-"))
    backup, added = work / "backup", []
    try:
        root = unpack(zip_path, work / "new", tag)
        for src in (root / "skill").rglob("*"):
            if src.is_file():
                rel = src.relative_to(root / "skill")
                if (dest / rel).is_file():
                    (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dest / rel, backup / rel)
                else:
                    added.append(dest / rel)
        p = subprocess.run(cmd(root, dest), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        say(p.stdout)
        if p.returncode:
            raise RuntimeError(f"installer exit {p.returncode}")
        return True
    except Exception as e:
        if backup.exists():
            shutil.copytree(backup, dest, dirs_exist_ok=True)
        for f in added:
            f.unlink(missing_ok=True)
        say(f"update failed: {e!r}")
        return False
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _selftest():
    import http.server
    import threading

    # version compare
    assert parse("v1.5.0") == (1, 5, 0) and parse("1.4.0") == (1, 4, 0)
    assert parse("models-v1") is None and parse("typhoon-ov-v1") is None and parse("v1.5") is None
    assert is_newer("v1.5.0", "1.4.0") and is_newer("v1.10.0", "1.9.9") and is_newer("v2.0.0", "1.99.99")
    assert not is_newer("v1.4.0", "1.4.0") and not is_newer("v1.3.0", "1.4.0") and not is_newer("models-v1", "1.4.0")
    rels = [{"tag_name": "models-v1", "zipball_url": "m"}, {"tag_name": "v1.4.0", "zipball_url": "a"},
            {"tag_name": "v1.6.0", "zipball_url": "d", "draft": True}, {"tag_name": "v1.10.0", "zipball_url": "c"},
            {"tag_name": "v1.9.0", "zipball_url": "b"}, {"tag_name": "v2.0.0", "zipball_url": "p", "prerelease": True}]
    assert pick_latest(rels) == ("v1.10.0", "c") and pick_latest(rels[:1]) is None

    # fake release: dummy program files only, served from a local web server
    tmp = Path(tempfile.mkdtemp(prefix="ms-selftest-"))
    zpath = tmp / "srv" / "release.zip"
    zpath.parent.mkdir()
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("org-repo-abc123/install.ps1", "# fake")
        z.writestr("org-repo-abc123/skill/app.py", 'APP_VERSION = "9.9.0"\n')
        z.writestr("org-repo-abc123/skill/new_module.py", "x = 1\n")
    (zpath.parent / "releases.json").write_text(json.dumps(
        [{"tag_name": "models-v1", "zipball_url": "x"}, {"tag_name": "v9.9.0", "zipball_url": "release.zip"}]))

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(zpath.parent), **k)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    try:
        assert check("1.4.0", base + "releases.json") == ("v9.9.0", "release.zip")
        assert check("9.9.0", base + "releases.json") is None
        assert check("1.4.0", base + "missing.json") is None  # HTTP error = skip
        assert check("1.4.0", "http://127.0.0.1:9/releases") is None  # offline = skip, no exception
        seen = []
        got = download(base + "release.zip", tmp / "dl.zip", lambda d, t: seen.append((d, t)))
        assert got.read_bytes() == zpath.read_bytes() and seen[-1] == (zpath.stat().st_size, zpath.stat().st_size)
    finally:
        srv.shutdown()

    def fake_installer(code):  # stands in for install.ps1 on this machine: copy skill/*, then exit with code
        return lambda root, dest: [sys.executable, "-c", f"import shutil,sys; shutil.copytree(sys.argv[1], sys.argv[2], "
                                   f"dirs_exist_ok=True); sys.exit({code})", str(root / "skill"), str(dest)]

    def install_dir():
        d = Path(tempfile.mkdtemp(prefix="ms-install-"))
        (d / "models" / "m").mkdir(parents=True)
        files = {"app.py": 'APP_VERSION = "1.4.0"\n', "speed.json": '{"x": 8.7}', "settings.local.json": '{"report_font": "A"}',
                 "models/m/model.bin": "weights"}
        for rel, text in files.items():
            (d / rel).write_text(text)
        return d, files

    logs = []
    d, files = install_dir()
    assert install(got, d, "v9.9.0", logs.append, fake_installer(0))
    assert (d / "app.py").read_text() == 'APP_VERSION = "9.9.0"\n' and (d / "new_module.py").is_file()
    assert all((d / rel).read_text() == text for rel, text in files.items() if rel != "app.py")  # user files kept

    d, files = install_dir()  # installer fails after copying: old program comes back, new file removed
    assert not install(got, d, "v9.9.0", logs.append, fake_installer(1))
    assert all((d / rel).read_text() == text for rel, text in files.items()) and not (d / "new_module.py").exists()

    d, files = install_dir()  # zip claims a different version than the release tag: nothing runs
    assert not install(got, d, "v9.9.1", logs.append, fake_installer(0))
    assert (d / "app.py").read_text() == files["app.py"]

    def broken_log(text):  # e.g. a cp1252 console that can't print the installer's Thai output
        raise UnicodeEncodeError("charmap", text, 0, 1, "can't encode")

    d, files = install_dir()  # a log that fails must not undo a good install...
    assert install(got, d, "v9.9.0", broken_log, fake_installer(0)) and "9.9.0" in (d / "app.py").read_text()
    d, files = install_dir()  # ...nor stop a rollback
    assert not install(got, d, "v9.9.0", broken_log, fake_installer(1)) and (d / "app.py").read_text() == files["app.py"]

    evil = tmp / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../escape.py", "x")
    assert not install(evil, d, "v9.9.0", logs.append, fake_installer(0)) and not (tmp / "escape.py").exists()
    shutil.rmtree(tmp, ignore_errors=True)
    print("selftest ok")


if __name__ == "__main__" and sys.argv[1:] == ["--selftest"]:
    _selftest()
elif __name__ == "__main__" and sys.argv[1:2] == ["--install"]:  # CI: update.py --install <zip> <dest> <tag>
    sys.stdout.reconfigure(errors="replace")  # Windows consoles (cp1252) can't print the installer's Thai text
    sys.exit(0 if install(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]) else 1)
