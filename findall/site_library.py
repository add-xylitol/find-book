"""Site editions installed with a release. No user account or device state."""

from . import live
from functools import lru_cache
import json
import re

from . import choices, delivery
from .engine import HERE, norm, FMT, NUM, EDITION, result

ROOT = HERE / "site-library"
local_files = {}  # Optional explicit library. Keys are content digests.
KEY = re.compile(r"([a-f0-9]{64})\.(epub|pdf)")


def parse(data):
    title, author, lang = data["title"], data["author"], data["lang"]
    if (
        not all(
            isinstance(x, str) and 0 < len(x.strip()) <= 120 and x.isprintable()
            for x in (title, author)
        )
        or re.search(r'[/\\:*?"<>|]', title)
        or lang not in ("zh", "en")
    ):
        raise ValueError("invalid book")
    formats = {}
    for f in data["files"]:
        key, size = f["key"], f["bytes"]
        if (
            not KEY.fullmatch(key)
            or type(size) is not int
            or not 512 < size <= 181_000_000
        ):
            raise ValueError("invalid file")
        ext = key.split(".")[1]
        if ext in formats:
            raise ValueError("duplicate format")
        formats[ext] = dict(
            path="/files/" + key,
            name=title + "." + ext,
            format=ext.upper(),
            bytes=size,
            size=f"{size / 1048576:.1f} MB"
            if size >= 1048576
            else f"{size / 1024:.0f} KB",
        )
    if not formats:
        raise ValueError("missing file")
    return dict(title=title, author=author, lang=lang, files=list(formats.values()))


@lru_cache(maxsize=1)
def catalog():
    """Read the immutable release once. Only listed names can be served."""
    titles, authors, files = {}, {}, {}
    if live.ROLE or ROOT.is_symlink():
        return titles, authors, files
    for path in sorted(ROOT.glob("*.json")):
        try:
            if path.is_symlink() or path.stat().st_size > 16384:
                continue
            book = parse(json.loads(path.read_text()))
            titles.setdefault(norm(book["title"]), []).append(book)
            authors.setdefault(norm(book["author"]), []).append(book)
            for f in book["files"]:
                files[f["path"].split("/")[-1]] = f
        except (ValueError, TypeError, KeyError, OSError):
            continue
    return titles, authors, files


def resolve(key):
    f = catalog()[2].get(key)
    if not f:
        return
    path = local_files.get(key, ROOT / key)
    try:
        if (
            path.is_file()
            and not path.is_symlink()
            and path.stat().st_size == f["bytes"]
            and delivery.verified(path, key.split(".")[0])
        ):
            return path, f["name"]
    except OSError:
        return


def matches(q):
    if (
        NUM.search(q)
        or EDITION.search(q)
        or choices.STRICT.search(q)
        or choices.PAPER.search(q)
        or re.search("简体|繁体", q)
    ):
        return []
    titles, authors, _ = catalog()
    term = delivery.requested_name(q)
    options = list(titles.get(term, ()))
    # A bare title has priority. Otherwise require both halves to match exactly.
    if not options and term:
        for i in range(1, len(term)):
            if term[:i] in authors:
                options.extend(
                    b
                    for b in authors[term[:i]]
                    if norm(b["title"]) in (term[i:], term[i:].removeprefix("的"))
                )
            if term[i:] in authors:
                options.extend(
                    b for b in authors[term[i:]] if norm(b["title"]) == term[:i]
                )
    language = "en" if re.search("英文|英语", q) else "zh" if "中文" in q else ""
    wanted = required_format(q)
    return [
        b
        for b in options
        if (not language or b["lang"] == language)
        and (not wanted or any(f["format"] == wanted for f in b["files"]))
    ]


def required_format(q):
    return next(
        (m[0].upper() for m in FMT.finditer(q) if m[0].upper() in ("PDF", "EPUB")), ""
    )


def available(b, q):
    wanted = required_format(q)
    files = [f for f in b["files"] if resolve(f["path"].split("/")[-1])]
    if wanted and not any(f["format"] == wanted for f in files):
        return []
    return sorted(files, key=lambda f: f["format"] != wanted)


def lookup(job, q):
    rows = matches(q)
    if len(rows) != 1:
        return
    b = rows[0]
    files = available(b, q)
    if not files:
        return
    title, author = b["title"], b["author"]
    job.emit("plan", "匹配《" + title + "》", title=title, author=author, guessed=False)
    job.emit("source", "站内书库", count=1, via="index")
    job.emit("validated", "文件大小和校验值一致")
    job.metrics["file_origin"] = "site"
    item = dict(
        title=title,
        author=author,
        note=author,
        kind="text",
        ref="",
        id=files[0]["path"],
        source="站内书库",
        files=files,
    )
    return result("download", "文件已就绪。", [item])
