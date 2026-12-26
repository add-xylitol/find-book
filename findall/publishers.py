"""Publisher-authorised open monographs. The public catalogue has no arbitrary URL field."""

from . import live
from functools import lru_cache
from pathlib import Path
import re

from .engine import FMT, NUM, EDITION, isbn13, norm, read

PUBLISHER = "Open Book Publishers"
CATALOG = {-2_000_000 - int(r["code"]): r for r in read("publishers")}


def book(n):
    row = CATALOG[n]
    slug = "10.11647/obp." + row["code"]
    by = ", ".join(row["authors"][:2]) + (" et al." if len(row["authors"]) > 2 else "")
    display = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", row["full"]).strip()[:100]
    return dict(
        number=n,
        title=row["full"],
        display=display,
        author=by,
        lang="en",
        publisher=PUBLISHER,
        ref="https://doi.org/" + slug,
        isbn=row["isbn"],
    )


@lru_cache(maxsize=1)
def keys():
    result = {}
    for n, row in CATALOG.items():
        titles = [row["full"]]
        # A short main title such as "Middlemarch" must never hide a novel:
        # use the complete monograph title, or a unique, specific main title.
        if len(row["title"].split()) >= 3:
            titles.append(row["title"])
        terms = [row["isbn"], "10.11647/obp." + row["code"], book(n)["ref"], *titles]
        for title in titles:
            for author in row["authors"]:
                terms.extend((author + " " + title, title + " " + author))
        for term in terms:
            result.setdefault(norm(term), set()).add(n)
    return result


def candidates(query, selected=None):
    from .delivery import requested_name

    if (
        not re.search("[a-zA-Z0-9]", query)
        or EDITION.search(query)
        or re.search("中文|中译|简体|繁体|影印|译本|有声|纸质|纸书", query, re.I)
        or any(m[0].upper() in {"MOBI", "EPUB"} for m in FMT.finditer(query))
    ):
        return []
    if selected and selected.get("catalog_id") is not None:
        n = selected["catalog_id"]
        return [book(n)] if n in CATALOG else []
    clean = re.sub(r"^\s*ISBN(?:-13)?\s*[:：]?\s*", "", FMT.sub("", query), flags=re.I)
    numeric = NUM.fullmatch(clean.strip())
    key = isbn13(numeric[0]) if numeric else requested_name(clean)
    hits = keys().get(key, set())
    matches = [book(n) for n in sorted(hits, reverse=True)]
    if selected:
        matches = [
            b
            for b in matches
            if norm(selected["title"]) == norm(b["title"])
            and norm(selected.get("author", "")) == norm(b["author"])
        ]
    return matches


def item(b):
    return dict(
        title=b["title"],
        author=b["author"],
        id=b["ref"],
        ref=b["ref"],
        isbn=b["isbn"],
        catalog_id=b["number"],
        kind="text",
        source=PUBLISHER,
        note=b["author"] + " · 英文原版 · Open Book Publishers · CC BY 4.0",
    )


def links(row):
    yield (
        "Zenodo",
        "https://zenodo.org/records/"
        + row["zenodo"]
        + "/files/"
        + row["work"]
        + "_book.pdf",
    )
    if row["cambridge"]:
        yield (
            "Cambridge",
            "https://thoth-arch.lib.cam.ac.uk/bitstreams/"
            + row["cambridge"]
            + "/download",
        )
    yield (
        PUBLISHER,
        "https://books.openbookpublishers.com/10.11647/obp." + row["code"] + ".pdf",
    )


def inspect(raw, b):
    import json, subprocess, sys, tempfile
    from .engine import HERE

    if not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-200:]:
        raise ValueError("not a complete PDF")
    row = CATALOG[b["number"]]
    spec = dict(title=row["title"], doi="10.11647/obp." + row["code"], isbn=row["isbn"])
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "candidate.pdf"
        path.write_bytes(raw)
        try:
            p = subprocess.run(
                [sys.executable, "-I", HERE / "inspect_file.py", path],
                input=json.dumps(spec).encode(),
                capture_output=True,
                timeout=25,
                env={},
            )
            if p.returncode:
                raise ValueError("publisher identity or licence")
            pages = json.loads(p.stdout)["pages"]
        except subprocess.TimeoutExpired as e:
            raise TimeoutError("PDF inspection") from e
        if not 15 <= pages <= 8000:
            raise ValueError("incomplete edition")
        return raw, pages


def original(b, job, limit):
    from . import publisher_cache
    from urllib.parse import urlsplit
    from .public_files import read_url
    from .waterfall import first_verified

    copy = None if live.ROLE else publisher_cache.cached(b, limit)
    if copy:
        job.emit("source", PUBLISHER, via="cache", count=1)
        return copy

    def reader(label, url):
        def get(stop):
            if label == "Zenodo":
                return publisher_cache.from_archive(b, limit, stop)
            return read_url(url, {urlsplit(url).netloc}, limit, 28, stop=stop)

        return get

    row = CATALOG[b["number"]]
    routes = [(label, reader(label, url)) for label, url in links(row)]
    raw, pages = first_verified(
        job, routes, lambda data: inspect(data, b), delay=3.0, timeout=66
    )
    if live.ROLE:
        return raw, pages
    try:
        publisher_cache.save(raw, b)
    except OSError:
        pass
    return raw, pages


def prepare(b, job, root):
    from . import publisher_cache
    from .delivery import verified
    from .edition import publish
    import hashlib
    import os
    import tempfile

    raw, pages = original(b, job, 80_000_000)
    with tempfile.TemporaryDirectory(dir=root) as d:
        src = Path(d) / "book.pdf"
        if live.ROLE:
            src.write_bytes(raw)
            return [publish(src, b["display"], root / "out", pages)]
        # The archive and output are both immutable. Check the actual link before
        # sharing bytes: the source may have changed since original() read it.
        source = publisher_cache.path_for(publisher_cache.entry(b))
        try:
            os.link(source, src, follow_symlinks=False)
            if not verified(src, hashlib.sha256(raw).hexdigest()):
                src.unlink()
        except OSError:
            src.unlink(missing_ok=True)
        if not src.exists():
            src.write_bytes(raw)
        return [publish(src, b["display"], root / "out", pages)]
