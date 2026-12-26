"""Website lookup and verified file delivery. No owner secrets or Mini filesystem access."""

from . import live
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time

from . import choices, delivery, pg_catalog, public_supply, recovery, site_library
from .broker import Broker
from .engine import result

ROOT = pg_catalog.CACHE / "shared-output"
channel = Broker()
MAX_FILE = 181_000_000
LIMIT = 3 * 1024**3
PRUNE = threading.RLock()
KEY = site_library.KEY
CHOICE = re.compile(r"[a-f0-9]{32}\.[0-9]")


def write_record(path, record):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(record, f, ensure_ascii=False)
    Path(f.name).replace(path)


def file_key(f):
    path = f["path"]
    key = path.removeprefix("/files/")
    if (
        not KEY.fullmatch(key)
        or path != "/files/" + key
        or f["format"] != key.split(".")[1].upper()
        or type(f["bytes"]) is not int
        or not 512 < f["bytes"] <= MAX_FILE
    ):
        raise ValueError("file")
    return key


def valid(key, size):
    p = ROOT / key
    try:
        return p.stat().st_size == size and delivery.verified(p, p.stem)
    except OSError:
        return False


def resolve(key):
    if not KEY.fullmatch(key):
        return
    try:
        f = json.loads((ROOT / (key + ".json")).read_text())
        if file_key(f) == key and valid(key, f["bytes"]):
            return ROOT / key, f["name"]
    except (KeyError, ValueError, TypeError, OSError, AttributeError):
        return


def reusable(answer):
    """Validate the same public paths again before reusing a completed search."""
    if answer.get("state") != "download" or len(answer.get("items", ())) != 1:
        return False
    try:
        files = answer["items"][0]["files"]
        if not files:
            return False
        for f in files:
            key = file_key(f)
            entry = (
                site_library.resolve(key) or public_supply.resolve(key) or resolve(key)
            )
            if (
                not entry
                or entry[1] != f["name"]
                or entry[0].stat().st_size != f["bytes"]
            ):
                return False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False
    return True


def cache_path(query):
    # Exact request including language, qualifier and format. No negative cache.
    return ROOT / (
        "request-" + hashlib.sha256(query.strip().encode()).hexdigest() + ".json"
    )


def cached(query):
    try:
        path = cache_path(query)
        if time.time() - path.stat().st_mtime > 86400:
            return
        item = json.loads(path.read_text())
        files = item["files"]
        if files and all(
            resolve(file_key(f)) and valid(file_key(f), f["bytes"]) for f in files
        ):
            return item
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return


def make_space(size, *, staged=False):
    ROOT.mkdir(exist_ok=True, parents=True, mode=0o700)
    with PRUNE:
        now = time.time()
        files = []
        for f in ROOT.iterdir():
            if f.is_symlink() or not f.is_file():
                continue
            try:
                st = f.stat()
            except FileNotFoundError:
                continue
            if KEY.fullmatch(f.name):
                files.append((st.st_mtime, st.st_size, f))
            elif now - st.st_mtime > 86400 and (
                f.name.startswith("request-") or f.name.startswith("upload-")
            ):
                f.unlink(missing_ok=True)
        total = sum(n for _, n, _ in files)
        need = max(
            total + size - LIMIT,
            (0 if staged else size) + 512 * 1024**2 - shutil.disk_usage(ROOT).free,
        )
        for mtime, n, f in sorted(files):
            if need <= 0 or now - mtime < 3600:
                break
            (ROOT / (f.name + ".json")).unlink(missing_ok=True)
            f.unlink(missing_ok=True)
            need -= n
        if need > 0:
            raise OSError("cache full")


def receive(stream, key, size, *, progress=None):
    """Bound memory independently of a book's size. Publish only after the final hash."""
    if not KEY.fullmatch(key) or not 512 < size <= MAX_FILE:
        raise ValueError("file")
    if live.ROLE:
        handle = tempfile.TemporaryFile()
        try:
            _copy_checked(stream, key, size, progress, handle)
            return handle
        except BaseException:
            handle.close()
            raise
    ROOT.mkdir(exist_ok=True, parents=True, mode=0o700)
    if shutil.disk_usage(ROOT).free < size + 512 * 1024**2:
        make_space(size)
    with tempfile.NamedTemporaryFile(prefix="upload-", dir=ROOT, delete=False) as f:
        tmp = Path(f.name)
        try:
            _copy_checked(stream, key, size, progress, f)
            with PRUNE:
                if not valid(key, size):
                    make_space(size, staged=True)
                    tmp.replace(ROOT / key)
        finally:
            tmp.unlink(missing_ok=True)


def _copy_checked(stream, key, size, progress, f):
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        buf = stream.read(min(remaining, 256 * 1024))
        if not buf:
            raise ValueError("truncated")
        if remaining == size and not buf.startswith(
            b"%PDF" if key.endswith(".pdf") else b"PK\x03\x04"
        ):
            raise ValueError("format")
        f.write(buf)
        digest.update(buf)
        remaining -= len(buf)
        if progress:
            progress(size - remaining)
    if digest.hexdigest() != key.split(".")[0]:
        raise ValueError("digest")
    f.flush()


def handle(h):
    """Called only after public_supply checks the outbound worker's authentication."""
    if h.path == "/catalog/search-next":
        task = channel.take(5)
        return h.send_data(
            dict(ticket=task[:32].decode(), **json.loads(task[32:])) if task else {}
        )
    uid = h.headers.get("X-Book-Ticket", "")
    active = channel.active(uid)
    if not active:
        return h.send_data({}, 409)
    length = int(h.headers.get("Content-Length", 0))
    job = active["job"]
    if h.path == "/catalog/search-file":
        key = h.headers.get("X-Book-Key", "")
        if not KEY.fullmatch(key) or active["wanted"].get(key) != length:
            return h.send_data({}, 409)
        h.connection.settimeout(60)
        reported = 0

        def progress(n):
            nonlocal reported
            if n - reported >= 6 * 1024**2 or n == length:
                if channel.active(uid) is None:
                    raise OSError("expired")
                job.emit("upload", PHASES["upload"], received=n, total=length)
                reported = n

        buf = receive(h.rfile, key, length, progress=progress)
        if live.ROLE:
            previous = active["buffers"].get(key)
            active["buffers"][key] = buf
            if previous:
                previous.close()
        return h.send_data({"ok": True})
    if not 0 < length <= 65536:
        return h.send_data({}, 413)
    payload = json.loads(h.rfile.read(length))
    if not isinstance(payload, dict):
        return h.send_data({}, 400)
    if h.path == "/catalog/search-progress":
        phase = payload.get("phase")
        if payload.get("switched") is True and not active.get("switched"):
            active["switched"] = True
            job.emit("fallback", PHASES["fallback"])
        if phase == "receiving":
            size = payload.get("received")
            if type(size) is not int or not 0 < size <= MAX_FILE:
                return h.send_data({}, 400)
            job.received(size)
            active["phase"] = phase
        elif phase in PHASES and phase != active.get("phase"):
            job.emit(phase, PHASES[phase])
            active["phase"] = phase
        files = payload.get("files", [])
        if files:
            if len(files) > 2:
                raise ValueError("formats")
            needed = {file_key(f): f["bytes"] for f in files}
            if active["wanted"] and active["wanted"] != needed:
                raise ValueError("manifest changed")
            active["wanted"] = needed
            return h.send_data(
                {"needed": [k for k, n in needed.items() if (k not in active["buffers"] if live.ROLE else not valid(k, n))]}
            )
        return h.send_data({"ok": True})
    return h.send_data({"ok": channel.finish(uid, payload)})


PHASES = {
    "plan": "正在理解书名和作者",
    "wave": "正在检索书源",
    "edition": "正在核对版本",
    "acquire": "正在取回文件",
    "fallback": "继续核对其他书源",
    "compose": "正在检查书籍内容",
    "upload": "正在把文件传到网站",
}


def publish(job, response, wanted, cache_key, buffers=None):
    item = response["items"][0]
    title = item["title"].strip()
    if not title or len(title) > 240 or not title.isprintable():
        raise ValueError("title")
    base = re.sub(r'[/\\:*?"<>|]', " ", title).strip()[:100] or "电子书"
    if not wanted or {file_key(f): f["bytes"] for f in item["files"]} != wanted:
        raise ValueError("manifest")
    files = []
    for f in item["files"]:
        key = file_key(f)
        if not live.ROLE and not valid(key, f["bytes"]):
            raise ValueError("integrity")
        name = base + "." + key.split(".")[1]
        size = f["bytes"]
        meta = dict(
            format=f["format"],
            bytes=size,
            path="/files/" + key,
            name=name,
            size=f"{size / 1048576:.1f} MB"
            if size >= 1048576
            else f"{size / 1024:.0f} KB",
        )
        if type(f.get("pages")) is int and 0 < f["pages"] < 100000:
            meta["pages"] = f["pages"]
        files.append(meta)
    if live.ROLE:
        live.offer(files, buffers)
    else:
        for f in files:
            write_record(ROOT / (file_key(f) + ".json"), f)
    entry = dict(
        title=title,
        author=item.get("author", ""),
        note=item.get("note", ""),
        id=files[0]["path"],
        ref="",
        kind="text",
        source="在线书源" if live.ROLE else "站内书库",
        files=files,
    )
    if cache_key and not live.ROLE:
        write_record(cache_path(cache_key), entry)
    job.metrics["file_origin"] = "shared"
    job.emit("validated", "已核对书籍、格式和完整文件")
    return result("download", "文件已就绪。", [entry])


def search(job, query, *, cache_key=None):
    continuation = getattr(job, "continuation", None)
    q, choice = continuation or (query, None)
    task = json.dumps(
        dict(query=q, choice=choice, request=job.id), ensure_ascii=False
    ).encode()
    job.emit("plan", "正在核对书名和版本")
    state = dict(job=job, wanted={}, buffers={})
    budget = max(1, min(795, 815 - (time.monotonic() - job.start)))
    try:
        response = channel.ask(
            task, timeout=budget, context=state, ack_timeout=5, idle_timeout=65
        )
        if not response:
            if state.get("phase") == "upload":
                return recovery.retry("upload_failed")
            return recovery.retry("timeout" if state.get("phase") else "offline")
        status = response["state"]
        if status == "download":
            return publish(job, response, state["wanted"], cache_key, state["buffers"])
    finally:
        live.release(state["buffers"])
    if status == "confirm":
        job.continuations = {}
        options = []
        for i, row in enumerate(response["items"][:9]):
            remote = row.pop("choice")
            if not CHOICE.fullmatch(remote):
                raise ValueError("choice")
            key = job.id + "." + str(i)
            job.continuations[key] = (q, remote)
            options.append(dict(row, choice=key))
        if not options:
            raise ValueError("choices")
        job.metrics["intent"] = response.get("intent", "edition")
        job.emit("confirm", "请确认要找的版本")
        return dict(response, items=options)
    if status == "retry":
        return recovery.retry(response.get("reason", "error"))
    if status in ("clarify", "invalid", "conflict", "missing"):
        return response
    return recovery.retry("interrupted")


def public_attempt(books, job, query):
    """Keep the fallback provisional until all eligible sources have completed."""
    from .tasks import Job

    trial = Job()
    trial.id = job.id
    trial.selected = job.selected
    trial.query = query
    trial.acquire = False
    trial.stored_only = False

    def forward(stage, label, **data):
        if stage != "done":
            job.emit(stage, label, **data)
        Job.emit(trial, stage, label, **data)

    trial.emit = forward
    books.run(trial, query)
    return trial.answer or recovery.retry("interrupted")


def run(books, job, query):
    """One server policy for every browser, including choice continuations."""
    selected = job.selected
    remote = getattr(job, "continuation", None)
    bound = choices.bound_query(query, selected) if selected else query
    if len(bound) > 180 and not remote:
        bound = query
    local = None
    # Preserve fully verified site and open editions. A metadata record alone
    # cannot finish a web search; the Mini also checks the library and live sources.
    site_match = site_library.matches(bound)
    plain_choice = selected and not any(
        selected.get(k) for k in ("year", "edition", "isbn")
    )
    if (site_match and (not remote or plain_choice)) or (
        not remote
        and (delivery.match(bound, {}) or public_supply.candidates(bound, selected))
    ):
        local = public_attempt(books, job, query)
        if local["state"] in ("download", "confirm", "invalid", "conflict"):
            job.finish(local)
            return
    cache_key = query if not selected and not live.ROLE else None
    if cache_key:
        found = cached(cache_key)
        if found:
            job.emit("source", "站内书库", via="cache", count=1)
            job.metrics["file_origin"] = "cache"
            job.emit("validated", "已检查文件完整性")
            job.finish(result("download", "文件已就绪。", [found]))
            return
    try:
        answer = search(job, bound, cache_key=cache_key)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        answer = recovery.retry("invalid_file")
    except OSError:
        answer = recovery.retry("storage")
    if answer["state"] in ("missing", "retry", "clarify"):
        if not local and not remote and time.monotonic() - job.start < 145:
            local = public_attempt(books, job, query)
        if local and (
            local["state"] == "download"
            or (
                local["state"] == "confirm"
                and not selected
                and answer.get("reason") in (None, "offline", "model", "catalog")
            )
            or (local.get("tryFormat") and answer["state"] == "missing")
        ):
            answer = local
        elif answer["state"] == "missing" and local and local["state"] == "retry":
            answer = local
    job.finish(answer)
