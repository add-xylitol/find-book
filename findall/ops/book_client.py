"""Optional private catalogue helper. Uses the owner's normal installed CLI.
File requests must match a book returned by the signed-in client's own search.
"""

import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
import sys
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler, Request

HOST = os.environ.get("FIND_BOOK_ENGINE_URL", "http://127.0.0.1:8766").rstrip("/")
CLI = Path.home() / ".local/bin/zlib"
HOSTS = {"z-library.ec", "z-library.sk"}


def valid(q):
    return (
        isinstance(q, str)
        and 1 <= len(q.strip()) <= 180
        and q.isprintable()
        and not q.strip().startswith("-")
    )


def clean(rows):
    output = []
    if not isinstance(rows, list):
        return output
    for row in rows[:24]:
        if not isinstance(row, dict):
            continue
        ext = str(row.get("extension", "")).upper()
        name = str(row.get("name") or "")[:240].strip()
        authors = row.get("authors", [])
        if isinstance(authors, str):
            authors = [authors]
        if not isinstance(authors, list) or not name or ext not in ("PDF", "EPUB"):
            continue
        try:
            link = urlsplit(str(row.get("url", "")))
        except ValueError:
            continue
        if (
            link.scheme != "https"
            or link.netloc not in HOSTS
            or not re.fullmatch(
                r"/book/[A-Za-z0-9_-]{3,36}/[A-Za-z0-9_%.~/-]{1,1500}", link.path
            )
            or ".." in link.path
        ):
            continue
        output.append(
            dict(
                name=name,
                authors=[str(a)[:90] for a in authors[:3]],
                url="https://" + link.netloc + link.path,
                extension=ext,
                isbn=str(row.get("isbn") or "")[:48],
                year=str(row.get("year") or "")[:4],
                language=str(row.get("language") or "")[:40],
            )
        )
    return output


def search(q, cli=CLI, proxy=None):
    if not valid(q) or not cli.is_file():
        return dict(status="offline", rows=[])
    env = dict(os.environ)
    if proxy:
        env["HTTPS_PROXY"] = proxy
    try:
        p = subprocess.run(
            [
                str(cli),
                "search",
                "--json",
                "-n",
                "20",
                "--ext",
                "epub",
                "--ext",
                "pdf",
                "--",
                q.strip(),
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=23,
        )
        if p.returncode:
            text = p.stderr.lower()
            status = (
                "login"
                if b"login" in text or b"logged" in text
                else "limited"
                if b"429" in text
                else "error"
            )
            return dict(status=status, rows=[])
        data = json.loads(p.stdout)
        if not isinstance(data, dict) or not isinstance(data.get("books"), list):
            raise ValueError()
        return dict(status="live", rows=clean(data["books"]))
    except subprocess.TimeoutExpired:
        return dict(status="timeout", rows=[])
    except (OSError, ValueError):
        return dict(status="error", rows=[])


MAX_BYTES = 181_000_000
IDLE_SECONDS = 35
MAX_SECONDS = 540
FETCH_LOCK = Lock()


def history_match(cli, env, uid, source):
    """Only accept a record for the exact independently verified catalogue URL."""
    try:
        proc = subprocess.run(
            [str(cli), "history", "--json"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
        if proc.returncode or len(proc.stdout) > 2_000_000:
            return False
        entries = json.loads(proc.stdout).get("items", [])
        return any(
            isinstance(row, dict)
            and str(row.get("id")) == uid
            and row.get("url") == source
            for row in entries
        )
    except (AttributeError, OSError, TypeError, ValueError, subprocess.TimeoutExpired):
        return False


def monitor(command, folder, env, progress, deadline):
    """End a stalled process early. Allow a growing file a bounded longer window."""
    started = last = time.monotonic()
    high = 0
    proc = subprocess.Popen(
        command,
        cwd=folder,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
    )
    finished = False
    try:
        while True:
            try:
                stdout, stderr = proc.communicate(timeout=1)
                finished = True
                break
            except subprocess.TimeoutExpired:
                now = time.monotonic()
                size = sum(
                    f.stat().st_size
                    for f in Path(folder).iterdir()
                    if not f.is_symlink() and f.is_file()
                )
                if size > MAX_BYTES:
                    return "too_large"
                if size > high:
                    last, high = now, size
                    if progress:
                        progress(high)
                if now - last >= IDLE_SECONDS:
                    return "stalled"
                if now - started >= MAX_SECONDS or now >= deadline:
                    return "timeout"
    finally:
        if not finished and proc.poll() is None:
            proc.kill()
            proc.communicate()
    if proc.returncode:
        message = (stdout + stderr).lower()
        if any(x in message for x in (b"429", b"limit", b"quota")):
            return "limited"
        if b"login" in message or b"logged" in message:
            return "login"
        return "error"
    return "live"


def fetch(
    title,
    source,
    ext,
    cli=CLI,
    proxy=None,
    recent=None,
    *,
    progress=None,
    deadline=float("inf"),
):
    """Never accept paths, commands or arbitrary download URLs from a remote caller."""
    if not valid(title) or ext not in ("PDF", "EPUB") or not isinstance(source, str):
        return {"status": "error"}
    with FETCH_LOCK:
        rows = recent
        if rows is None:
            out = search(title, cli, proxy)
            if out["status"] != "live":
                return {"status": out["status"]}
            rows = out["rows"]
        if not any(r["url"] == source and r["extension"] == ext for r in clean(rows)):
            return {"status": "error"}
        uid = urlsplit(source).path.split("/")[2]
        if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_-]{2,35}", uid):
            return {"status": "error"}
        env = dict(os.environ)
        if proxy:
            env["HTTPS_PROXY"] = proxy
        try:
            # Keep no titles, source URLs or book bytes after an ambiguous interruption.
            # The next attempt may reuse authenticated history but must not spend again.
            guard = Path.home() / ".cache/find-book/unconfirmed"
            guard.mkdir(parents=True, exist_ok=True, mode=0o700)
            for old in guard.glob("*.pending"):
                if time.time() - old.stat().st_mtime > 86400:
                    old.unlink(missing_ok=True)
            pending = guard / (hashlib.sha256(uid.encode()).hexdigest() + ".pending")
            if history_match(cli, env, uid, source):
                args = ["history", "--download", uid]
            elif pending.exists():
                return {"status": "stalled"}
            else:
                args = ["download", uid]
                pending.touch(mode=0o600, exist_ok=False)
            if time.monotonic() >= deadline:
                if args[0] == "download":
                    pending.unlink(missing_ok=True)
                return {"status": "timeout"}
            with tempfile.TemporaryDirectory(prefix="findall-receive-") as folder:
                status = monitor(
                    [str(cli), *args, "--dir", folder], folder, env, progress, deadline
                )
                if status in ("limited", "login") and args[0] == "download":
                    pending.unlink(missing_ok=True)
                if status != "live":
                    return {"status": status}
                paths = [
                    p
                    for p in Path(folder).iterdir()
                    if not p.is_symlink()
                    and p.is_file()
                    and p.suffix.lower() == "." + ext.lower()
                ]
                if len(paths) != 1 or paths[0].stat().st_size <= 512:
                    return {"status": "error"}
                if paths[0].stat().st_size > MAX_BYTES:
                    return {"status": "too_large"}
                with paths[0].open("rb") as f:
                    if not f.read(5).startswith(
                        b"%PDF-" if ext == "PDF" else b"PK" + bytes([3, 4])
                    ):
                        return {"status": "error"}
                    f.seek(0)
                    raw = f.read()
                pending.unlink(missing_ok=True)
                return {"status": "live", "data": raw}
        except OSError:
            return {"status": "error"}


def run():
    client = build_opener(ProxyHandler({}))
    proxy = os.getenv("BOOKS_PROXY")
    recent = {}
    downloads = ThreadPoolExecutor(1)

    def post(path, obj):
        binary = isinstance(obj, bytes)
        r = Request(
            HOST + path,
            data=obj if binary else json.dumps(obj).encode(),
            headers={
                "Content-Type": "application/octet-stream"
                if binary
                else "application/json"
            },
        )
        with client.open(r, timeout=40) as f:
            return json.loads(f.read(4096))

    def send_file(ask, rows):
        try:
            result = fetch(
                ask["q"], ask["source"], ask["format"], proxy=proxy, recent=rows
            )
            if "data" in result:
                post("/private/file/" + ask["id"], result["data"])
            else:
                post("/private/done", dict(id=ask["id"], **result))
        except Exception:
            try:
                post("/private/done", dict(id=ask["id"], status="error"))
            except Exception:
                pass

    active = None
    while True:
        try:
            ask = post("/private/next", {})
            if not ask:
                continue
            if not re.fullmatch("[a-f0-9]{32}", ask["id"]) or not valid(ask["q"]):
                continue
            q = ask["q"]
            if ask.get("source"):
                if active is not None and not active.done():
                    post("/private/done", dict(id=ask["id"], status="busy"))
                    continue
                stamp, rows = recent.get(q, (0, None))
                active = downloads.submit(
                    send_file, ask, rows if time.monotonic() - stamp < 3600 else None
                )
                continue
            result = search(q, proxy=proxy)
            if result["status"] == "live":
                if len(recent) >= 80:
                    recent.pop(next(iter(recent)))
                recent[q] = (time.monotonic(), result["rows"])
            post("/private/done", dict(id=ask["id"], **result))
            if result["status"] == "limited":
                time.sleep(120)
        except Exception:
            time.sleep(5)


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run()
