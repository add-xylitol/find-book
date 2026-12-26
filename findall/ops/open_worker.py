"""Outbound workers for public jobs. Edition requests use IDs, isolated hints use short text."""

from findall import live
import hashlib, json, os, plistlib, re, subprocess, sys, tempfile, time
from pathlib import Path
import requests
from findall import delivery, pg_catalog, public_supply, recovery

HOST = os.getenv("FIND_BOOK_CATALOG_URL", "http://127.0.0.1:8786/catalog/").rstrip("/") + "/"
TOKEN = pg_catalog.CACHE / "public-worker.token"
ROOT = Path(__file__).resolve().parents[2]


def packet(n, pdf, epub, pages):
    body = pdf + epub
    header = dict(
        id=n, cut=len(pdf), pages=pages, digest=hashlib.sha256(body).hexdigest()
    )
    if not epub:
        header.update(
            ref=public_supply.book(n)["ref"], isbn=public_supply.book(n)["isbn"]
        )
    meta = json.dumps(header).encode()
    if len(meta) + 1 + len(body) > public_supply.MAX:
        raise ValueError("capacity")
    return meta + b"\n" + body


def generate(n):
    if type(n) != int or n not in public_supply.index()[0]:
        raise ValueError("catalogue")
    from findall import classics, edition, public_files
    from findall.tasks import Job

    b = public_supply.book(n)
    # All source locations are constructed from the worker's own public index.
    if b.get("publisher"):
        from findall import publishers

        pdf, pages = publishers.original(b, Job(), public_supply.MAX - 1024)
        return packet(n, pdf, b"", pages)
    with tempfile.TemporaryDirectory(dir=None if live.ROLE else pg_catalog.CACHE) as tmp:
        folder = Path(tmp)
        if (edition.ROOT / "typeset").is_file():
            (folder / "typeset").symlink_to(edition.ROOT / "typeset")
        if b.get("cn_source"):
            from findall import chinese_books
            files = chinese_books.prepare(b,Job(),folder)
        elif b.get("classic"):
            files = classics.prepare(b, Job(), folder)
        else:
            raw = public_files.texts(b, Job())
            if len(raw) > 3_000_000:
                raise ValueError("book size")
            files = edition.produce(raw, dict(b, title=b["display"]), folder)
        data = {}
        for f in files:
            path = folder / "out" / Path(f["path"]).name
            if not delivery.verified(path, path.stem) or f["bytes"] > public_supply.MAX:
                raise ValueError("digest")
            data[f["format"]] = path.read_bytes()
        return packet(n, data["PDF"], data["EPUB"], files[0]["pages"])


def prepare(n):
    """One bounded waterfall per ticket. Never replay a whole failed waterfall."""
    try:
        return generate(n)
    except requests.Timeout:
        return b"failed:timeout"
    except Exception as exc:
        reason = recovery.classify(
            exc, "invalid_file" if isinstance(exc, ValueError) else "error"
        )
        return b"failed:" + reason.encode("ascii")


def run():
    live.start("worker")
    if TOKEN.stat().st_mode & 0o077:
        raise PermissionError("token")
    token = TOKEN.read_text().strip()
    if not re.fullmatch("[a-f0-9]{64}", token):
        raise ValueError("token")
    from threading import Thread
    from .intent_worker import listen
    from .search_worker import start as start_search_workers

    os.environ["LANGSMITH_TRACING"] = "false"
    Thread(
        target=listen, args=(HOST, token), daemon=True, name="public-book-hints"
    ).start()
    start_search_workers(HOST, token)
    session = requests.Session()
    session.trust_env = False

    def post(path, data=b"", ticket=""):
        r = session.post(
            HOST + path,
            headers={
                "X-Catalog-Worker": token,
                "X-Book-Ticket": ticket,
                "Content-Type": "application/octet-stream",
            },
            data=data,
            timeout=(8, 65),
            allow_redirects=False,
        )
        if r.status_code != 200 or len(r.content) > 500:
            raise ValueError("response")
        return r.json()

    public_supply.index()
    while True:
        try:
            job = post("next")
            if not job:
                continue
            if not re.fullmatch("[a-f0-9]{32}", job.get("ticket", "")):
                raise ValueError("ticket")
            payload = prepare(job["id"])
            for attempt in range(3):
                try:
                    post("done", payload, job["ticket"])
                    break
                except (ValueError, requests.RequestException):
                    if attempt == 2:
                        raise
                    time.sleep(1 + attempt)
        except Exception:
            time.sleep(8)
        finally:
            payload = None


def install():
    if not TOKEN.is_file() or not public_supply.INDEX.is_file():
        raise RuntimeError("missing worker files")
    label = "com.user.findall-open"
    config = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    domain = "gui/" + str(os.getuid())
    config.write_bytes(
        plistlib.dumps(
            dict(
                Label=label,
                ProgramArguments=[
                    str(ROOT / ".venv-findall/bin/python"),
                    "-m",
                    "findall.ops.open_worker",
                    "run",
                ],
                EnvironmentVariables={"BOOKS_PROXY": "http://127.0.0.1:17890"},
                WorkingDirectory=str(ROOT),
                RunAtLoad=True,
                KeepAlive=True,
                ThrottleInterval=15,
                Umask=0o077,
                StandardOutPath="/dev/null",
                StandardErrorPath="/dev/null",
            )
        )
    )
    subprocess.run(["launchctl", "bootout", domain + "/" + label], capture_output=True)
    for _ in range(8):
        if not subprocess.run(
            ["launchctl", "bootstrap", domain, str(config)], capture_output=True
        ).returncode:
            return
        time.sleep(1)
    raise RuntimeError("worker")


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run()
    elif sys.argv[1:] == ["install"]:
        install()
