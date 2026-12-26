"""Mini's public source cache. Range requests refer only to pinned archival objects."""

from . import live
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from time import monotonic
import requests

from . import publishers
from .engine import read
from .pg_catalog import CACHE
from .waterfall import check, Limited

ROOT = CACHE / "open-publisher-originals"
FILES = read("publisher-files")


def entry(b):
    row = publishers.CATALOG[b["number"]]
    info = FILES[row["code"]]
    if row["zenodo"] != info["record"] or row["work"] != info["work"]:
        raise ValueError("unreviewed publication")
    return info


def consistent(raw, info):
    # Zenodo supplies a transport checksum. The book itself must separately
    # pass the PDF, title, DOI, ISBN and licence tests in publishers.inspect.
    alg, digest = info["checksum"].split(":")
    return (
        len(raw) == info["size"]
        and alg in {"md5", "sha256"}
        and hashlib.new(alg, raw, usedforsecurity=False).hexdigest() == digest
    )


def path_for(info):
    return ROOT / (info["record"] + "-" + info["checksum"].split(":")[1] + ".pdf")


def cached(b, limit):
    info = entry(b)
    path = path_for(info)
    if info["size"] > limit or not path.is_file() or path.is_symlink():
        return
    try:
        if path.stat().st_size == info["size"]:
            raw = path.read_bytes()
            if consistent(raw, info):
                return publishers.inspect(raw, b)
    except (OSError, ValueError):
        return


def save(raw, b):
    info = entry(b)
    if not consistent(raw, info):
        return False
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if shutil.disk_usage(ROOT).free - len(raw) < 2_000_000_000:
        raise OSError("low space")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        p = Path(tmp) / "original.pdf"
        p.write_bytes(raw)
        p.replace(path_for(info))
    return True


@contextmanager
def exclusive(path):
    with path.with_suffix(".lock").open("ab") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def from_archive(b, limit, stop, budget=54):
    if live.ROLE:
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            return _archive(b, limit, stop, budget, Path(folder))
    return _archive(b, limit, stop, budget, ROOT)


def _archive(b, limit, stop, budget, root):
    info = entry(b)
    size = info["size"]
    if size > limit:
        raise ValueError("size")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    partial = root / path_for(info).with_suffix(".part").name
    url = next(publishers.links(publishers.CATALOG[b["number"]]))[1]
    end = monotonic() + budget
    proxy = os.environ.get("BOOKS_PROXY")
    with exclusive(partial):
        offset = partial.stat().st_size if partial.exists() else 0
        if (
            offset > size
            or partial.is_symlink()
            or shutil.disk_usage(root).free - size < 2_000_000_000
        ):
            raise ValueError("partial")
        if offset < size:
            check(stop)
            headers = {
                "User-Agent": "FindAllBooks/0.4 (+https://github.com/add-xylitol/find-book)",
                "Accept-Encoding": "identity",
            }
            if offset:
                headers["Range"] = f"bytes={offset}-{size - 1}"
            with requests.get(
                url,
                headers=headers,
                stream=True,
                allow_redirects=False,
                timeout=(6, 13),
                proxies={"https": proxy} if proxy else {},
            ) as r:
                if r.status_code == 429:
                    raise Limited()
                if r.status_code == 200:
                    offset = 0
                elif (
                    r.status_code != 206
                    or r.headers.get("Content-Range")
                    != f"bytes {offset}-{size - 1}/{size}"
                ):
                    raise ValueError("range")
                if int(
                    r.headers.get("Content-Length", -1)
                ) != size - offset or "html" in r.headers.get("Content-Type", ""):
                    raise ValueError("metadata")
                with partial.open("ab" if offset else "wb") as f:
                    for chunk in r.iter_content(16384):
                        check(stop)
                        if offset + len(chunk) > size:
                            raise ValueError("overrun")
                        f.write(chunk)
                        offset += len(chunk)
                        if monotonic() > end and offset < size:
                            raise TimeoutError("archive")
        if offset != size:
            raise TimeoutError("partial")
        raw = partial.read_bytes()
        partial.unlink()
        if not consistent(raw, info):
            raise ValueError("mismatched archive")
        return raw


def stage(directory):
    """Import a verified copy from a faster network without trusting the file name."""
    for n, row in publishers.CATALOG.items():
        p = directory / ("obp-" + row["code"] + ".pdf")
        if not p.is_file() or p.is_symlink():
            continue
        b = publishers.book(n)
        if p.stat().st_size != entry(b)["size"] or p.stat().st_size > 80_000_000:
            raise ValueError("size")
        raw, pages = publishers.inspect(p.read_bytes(), b)
        if not save(raw, b):
            raise ValueError("digest")
        print(row["code"], pages, len(raw), hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    import sys

    stage(Path(sys.argv[1]))
