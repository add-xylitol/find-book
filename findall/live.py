"""Request-scoped rendering on the Mini, short-lived download handles on the web host."""
import contextlib
import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time

ROLE = ""
TRANSIT = Path(os.getenv("FIND_BOOK_DATA", str(Path.home() / ".cache" / "find-book"))) / "transit"
TTL = 900
MAX_BYTES = 512 * 1024**2
MAX_FILES = 128
_local = threading.local()
_slots = {}
_lock = threading.Lock()


def workspace(uid):
    if not re.fullmatch("[0-9a-f]{32}", uid):
        raise ValueError("job id")
    return TRANSIT / uid


def discard(uid):
    shutil.rmtree(workspace(uid), ignore_errors=True)


def current():
    # Fail closed if a render was ever launched outside the job's thread.
    return _local.root


@contextlib.contextmanager
def task(job):
    if ROLE != "mini":
        yield
        return
    root = workspace(job.id)
    root.mkdir(parents=True, mode=0o700, exist_ok=False)
    try:
        _local.root = root
        (root / "typeset").symlink_to(TRANSIT.parent / "library/typeset")
        yield
    finally:
        del _local.root
        if (job.answer or {}).get("state") != "download":
            discard(job.id)
        elif root.exists():
            # The outbound bridge owns cleanup now. It may already have finished.
            with contextlib.suppress(FileNotFoundError):
                os.utime(root, None)


def _expire():
    now = time.monotonic()
    for key, (_, handle, deadline) in list(_slots.items()):
        if deadline <= now:
            del _slots[key]
            handle.close()


def sweep():
    with _lock:
        _expire()
    if ROLE == "mini":
        for path in TRANSIT.glob("*"):
            with contextlib.suppress(FileNotFoundError):
                if (re.fullmatch("[0-9a-f]{32}", path.name)
                        and time.time() - path.stat().st_mtime > TTL):
                    discard(path.name)


def start(role):
    global ROLE
    ROLE = role
    if role == "worker":
        return
    if role == "mini":
        TRANSIT.mkdir(parents=True, exist_ok=True, mode=0o700)
    sweep()

    def janitor():
        while True:
            time.sleep(15)
            with contextlib.suppress(OSError):
                sweep()

    threading.Thread(target=janitor, daemon=True, name="expire-transfers").start()


def offer(files, buffers):
    """Publish both formats atomically. Only upload handles, never search hits."""
    pending = {Path(f["path"]).name: f for f in files}
    if not pending or pending.keys() != buffers.keys():
        raise ValueError("missing upload")
    for key, meta in pending.items():
        if os.fstat(buffers[key].fileno()).st_size != meta["bytes"]:
            raise ValueError("incomplete upload")
    with _lock:
        _expire()
        retained = [f for key, (f, _, _) in _slots.items() if key not in pending]
        if (len(retained) + len(pending) > MAX_FILES or
                sum(f["bytes"] for f in retained + files) > MAX_BYTES):
            raise OSError("download capacity")
        deadline = time.monotonic() + TTL
        for key, meta in pending.items():
            old = _slots.pop(key, None)
            if old:
                old[1].close()
            _slots[key] = (meta, buffers.pop(key), deadline)


def release(buffers):
    for handle in buffers.values():
        handle.close()


def generated(streams, title, pages):
    files, buffers = [], {}
    try:
        for ext, raw in streams:
            key = hashlib.sha256(raw).hexdigest() + "." + ext
            buf = buffers[key] = tempfile.TemporaryFile()
            buf.write(raw)
            buf.flush()
            size = len(raw)
            name = re.sub(r'[/\\:*?"<>|]', " ", title).strip()[:100] + "." + ext
            meta = dict(format=ext.upper(), path="/files/"+key, bytes=size,
                        name=name, size=f"{size / 1048576:.1f} MB"
                        if size >= 1048576 else f"{size / 1024:.0f} KB")
            if ext == "pdf":
                meta["pages"] = pages
            files.append(meta)
        offer(files, buffers)
        return files
    finally:
        release(buffers)


def lease(key):
    # A concurrent range can outlive removal or replacement of the original.
    with _lock:
        _expire()
        if key in _slots:
            meta, handle, _ = _slots[key]
            _slots[key] = meta, handle, time.monotonic() + TTL
            return meta, os.fdopen(os.dup(handle.fileno()), "rb")
