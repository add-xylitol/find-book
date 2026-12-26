"""Admission and eviction for the Mini's download store. Only derived PDFs expire."""

from contextlib import contextmanager
import errno
import fcntl
import json
import os
import re
import shutil
import threading
import time

from . import delivery

CACHE_LIMIT = 256 * 1024**2
RESERVE = 20 * 1024**3
TTL = 12 * 3600
LEASE = 3600
FILE = re.compile(r"[a-f0-9]{64}\.(?:epub|pdf)")
_LOCK = threading.Lock()


@contextmanager
def guard(root):
    # The CLI and background sweep take the same lock as the app's commits.
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or (root / "out").is_symlink():
        raise OSError("invalid store")
    with _LOCK:
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)


def _derivative(path, size):
    """Never infer ownership from the extension, display label, or age."""
    side = path.with_suffix(".pdf.json")
    try:
        record = json.loads(side.read_text())
        name = record["derived_from"]
        if (
            not FILE.fullmatch(name)
            or not name.endswith(".epub")
            or record["path"] != "/files/" + path.name
            or record["bytes"] != size
            or record["format"] != "PDF"
            or side.is_symlink()
        ):
            return
        source = path.parent / name
        marker = source.with_suffix(".rendition.json")
        if (
            marker.is_symlink()
            or json.loads(marker.read_text())["path"] != record["path"]
        ):
            return
        return source, marker, side
    except (KeyError, ValueError, TypeError, OSError):
        return


def audit(root, limit, *, incoming=0, generated=0, dry=False):
    """Serialized by guard. Bytes already staged on this disk count in disk_usage."""
    now = time.time()
    total = cached = removed = 0
    candidates = []
    for path in (root / "out").glob("*"):
        if not FILE.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            continue
        size = path.stat().st_size
        total += size
        if path.suffix == ".pdf" and (info := _derivative(path, size)):
            source, marker, side = info
            cached += size
            candidates.append((marker.stat().st_mtime, path, source, side, size))
    free = shutil.disk_usage(root).free
    for stamp, path, source, side, size in sorted(candidates):
        age = now - stamp
        if age < LEASE or (
            age < TTL
            and total + incoming <= limit
            and cached + generated <= CACHE_LIMIT
            and free >= RESERVE
        ):
            break
        if not delivery.verified(source, source.stem) or not delivery.verified(
            path, path.stem
        ):
            continue
        try:
            meta = json.loads(source.with_suffix(".epub.json").read_text())
            if (
                meta["path"] != "/files/" + source.name
                or meta["bytes"] != source.stat().st_size
            ):
                continue
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if not dry:
            # Keep the per-EPUB marker so that the next lookup knows to rebuild.
            path.unlink()
            side.unlink(missing_ok=True)
        total -= size
        cached -= size
        removed += size
        free += size
    return dict(total=total, cached=cached, removed=removed)


def admit(root, limit, incoming, *, generated=False, staging=0):
    state = audit(
        root, limit, incoming=incoming, generated=incoming if generated else 0
    )
    if (
        state["total"] + incoming > limit
        or (generated and state["cached"] + incoming > CACHE_LIMIT)
        or shutil.disk_usage(root).free - staging < RESERVE
    ):
        raise OSError(errno.ENOSPC, "library capacity")
