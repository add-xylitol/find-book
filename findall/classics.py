"""Only immutable, individually reviewed Chinese editions may enter the public worker."""

from . import live
import hashlib
import io
import json
import re
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path

from . import edition, pg_catalog
from .engine import HERE, read

# Negative catalogue IDs are reserved for pinned editions. Neither the browser
# nor the relay is allowed to specify a URL, a revision, a digest or a filename.
CATALOG = {row["id"]: row for row in read("classics")}
REPOS = {
    "epub": (
        "JINGBODAI/ChineseClassicaPublicBooks",
        "d7f74662e9fd2ca4f604efa71b9edc89f666e0bc",
        "传硕公版书",
    ),
    "poetry": (
        "chinese-poetry/chinese-poetry",
        "b8594f81a89752241442f2ce267d6f66f96704ee",
        "Chinese Poetry",
    ),
}
CACHE = pg_catalog.CACHE / "open-originals"


def book(n):
    row = CATALOG[n]
    return dict(
        number=n,
        title=row["title"],
        display=row["title"],
        author=row["author"],
        lang="zh",
        classic=True,
        ref=reference(row, "epub" if "epub" in row else "poetry"),
    )


def reference(row, kind):
    return (
        f"https://www.7sbook.com/ebook/{-row['id']}.html"
        if kind == "epub"
        else "https://github.com/chinese-poetry/chinese-poetry"
    )


class Body(HTMLParser):
    """Collect only visible chapter text. Never render the original markup in a browser."""

    def __init__(self, data):
        super().__init__()
        self.active = False
        self.raw = []
        self.feed(data.decode("utf-8"))
        self.close()
        self.lines = [x.strip() for x in "".join(self.raw).splitlines() if x.strip()]

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.active = True
        if self.active and tag in ("h1", "h2", "h3", "p", "br", "div", "hr"):
            self.raw.append("\n")

    def handle_endtag(self, tag):
        if self.active and tag in ("h1", "h2", "h3", "p", "div"):
            self.raw.append("\n")
        if tag == "body":
            self.active = False

    def handle_data(self, text):
        if self.active:
            self.raw.append(text)


def chapter(name, lines):
    if not name or not lines or not all(isinstance(p, str) for p in lines):
        raise ValueError("empty chapter")
    body = [p.strip() for p in lines if p.strip()]
    if not body:
        raise ValueError("no text")
    return {"name": name, "body": body, "long": sum(map(len, body)) > 1700}


def read_epub(row, raw):
    from defusedxml import ElementTree as ET
    from .inspect_file import structure

    structure(io.BytesIO(raw))
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        root = ET.fromstring(archive.read("OEBPS/book.opf"))
        if any(
            root.findtext(".//{*}" + key) != value
            for key, value in (
                ("title", row["title"]),
                ("creator", row["author"]),
                ("language", "zh"),
                ("identifier", reference(row, "epub")),
            )
        ):
            raise ValueError("edition mismatch")
        items = {i.get("id"): i.get("href") for i in root.findall(".//{*}item")}
        order = [items[i.get("idref")] for i in root.findall(".//{*}itemref")]
        paths = [p for p in order if re.fullmatch(r"Chapter[0-9]+\.html", p)]
        if len(set(paths)) != len(paths) or len(order) != len(paths) + 3:
            raise ValueError("chapter order")
        chapters = []
        for path in paths:
            lines = Body(archive.read("OEBPS/" + path)).lines
            if len(lines) < 2:
                raise ValueError("empty chapter: " + path)
            chapters.append(chapter(lines[0], lines[1:]))
        notices = Body(archive.read("OEBPS/Notices.html")).lines
        if "传硕公版书" not in "".join(notices):
            raise ValueError("missing notices")
        return chapters, notices


def read_poetry(raw):
    data = json.loads(raw)
    if isinstance(data, dict):
        data = data.get("content") or [data]
    chapters = []
    for i, entry in enumerate(data):
        title = " · ".join(
            dict.fromkeys(
                x
                for x in (
                    entry.get("chapter"),
                    entry.get("section"),
                    entry.get("title"),
                )
                if x
            )
        )
        lines = entry.get("paragraphs") or entry.get("para") or entry.get("content")
        if isinstance(lines, str):
            lines = [lines] + (entry.get("comment") or [])
        if entry.get("author") and entry.get("section"):
            title += " · " + entry["author"]
        chapters.append(chapter(title or f"第 {i + 1} 则", lines))
    notices = [
        "Chinese Poetry · " + REPOS["poetry"][1],
        (HERE / "reports/chinese-poetry-LICENSE.txt").read_text(),
    ]
    return chapters, notices


def decode(row, raw):
    digest = hashlib.sha256(raw).hexdigest()
    kind = next((k for k in REPOS if row.get(k, {}).get("sha256") == digest), None)
    if not kind:
        raise ValueError("source changed")
    try:
        chapters, notices = read_epub(row, raw) if kind == "epub" else read_poetry(raw)
    except (KeyError, IndexError, TypeError, zipfile.BadZipFile) as error:
        raise ValueError("invalid original") from error
    if len(chapters) != row[kind]["parts"]:
        raise ValueError("chapter count")
    ref = reference(row, kind)
    chapters.append(chapter("来源与原文声明", [ref] + notices))
    doc = dict(
        title=row["title"], author=row["author"], lang="zh", ref=ref, chapters=chapters
    )
    return kind, doc, raw


def routes(row):
    from .public_files import read_url
    from .waterfall import check

    for mirror in (False, True):
        for kind, (repo, rev, name) in REPOS.items():
            if kind not in row:
                continue
            host = "cdn.jsdelivr.net" if mirror else "raw.githubusercontent.com"
            path = (f"/gh/{repo}@{rev}/" if mirror else f"/{repo}/{rev}/") + row[kind][
                "path"
            ]

            def load(stop, host=host, path=path):
                check(stop)
                return read_url(
                    "https://" + host + path, {host}, 2_000_000, 14, stop=stop
                )

            yield name + (" 镜像" if mirror else ""), load


def original(row, job):
    from .waterfall import first_verified

    if live.ROLE:
        return first_verified(job, routes(row), lambda raw: decode(row, raw))
    for kind in REPOS:
        if kind not in row:
            continue
        path = CACHE / row[kind]["sha256"]
        if path.is_file() and not path.is_symlink():
            try:
                loaded = decode(row, path.read_bytes())
                job.emit("source", REPOS[kind][2], via="cache", count=1)
                return loaded
            except (ValueError, OSError):
                pass
    result = first_verified(job, routes(row), lambda raw: decode(row, raw))
    kind, _, raw = result
    # Origin caching is optional. A read-only or full cache must not lose the winner.
    try:
        CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=CACHE) as folder:
            path = Path(folder) / "validated"
            path.write_bytes(raw)
            path.replace(CACHE / row[kind]["sha256"])
    except OSError:
        pass
    return result


def prepare(b, job, root):
    row = CATALOG[b["number"]]
    kind, doc, raw = original(row, job)
    job.emit("compose", "核对章节，准备 PDF 和 EPUB")
    job.metrics["open_provider"] = kind
    return edition.render(doc, root, raw if kind == "epub" else None)
