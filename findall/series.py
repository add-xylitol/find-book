"""Explicit work / volume relationships. A collection never masquerades as a single volume."""

import re
from functools import lru_cache
from . import delivery
from .engine import EDITION, NUM, norm, read

SERIES = read("series")


def find(q):
    if (
        NUM.search(q)
        or EDITION.search(q)
        or re.search(r"英文|繁体|译本|简体|有声|实体|纸书|纸质|单行|MOBI", q, re.I)
    ):
        return
    for group in SERIES:
        key = delivery.requested_name(q, group["author"])
        if key in {norm(t) for t in [group["title"], *group["aliases"]]}:
            return group, None
        for part in group["parts"]:
            if key in {norm(t) for t in [part["name"], *part["aliases"]]}:
                return group, part


def reader(group, part=None):
    code = (part or group)["reader"]
    title = part["name"] if part else group["collection"]
    ref = "https://weread.qq.com/web/reader/" + code
    return dict(
        title=title,
        author=group["author"],
        kind="store",
        ref=ref,
        id=ref,
        source="微信读书",
        note=group["author"] + " · " + ("分册" if part else "全三册"),
    )


def match(q, job=None):
    known = find(q)
    if not known:
        return
    group, part = known
    from . import file_store

    record = file_store.lookup(group["title"])
    if not record or norm(group["author"]) not in norm(record["note"].split(" · ")[0]):
        return
    wanted = file_store.wanted(q)
    if job and wanted != "EPUB":
        record = file_store.restore(record, job)
    verified = []
    for f in record["files"]:
        if f["format"] not in ("PDF", "EPUB"):
            continue
        actual = toc(f["path"])
        if not actual:
            continue
        if not all(
            any(re.search(pat, chapter) for chapter in actual)
            for pat in patterns(group)
        ):
            continue
        verified.append(dict(f, name=group["collection"] + "." + f["format"].lower()))
    if not verified or (wanted and not any(f["format"] == wanted for f in verified)):
        return
    verified.sort(key=lambda f: f["format"] != wanted)
    label = (
        "含《" + part["name"] + "》"
        if part
        else "、".join(p["name"].split("·")[-1] for p in group["parts"])
    )
    return dict(
        record,
        files=verified,
        title=group["collection"],
        collection=True,
        # The catalogue ISBN may identify one volume, not the verified bundle.
        isbn="",
        work=group["title"],
        note=group["author"] + " · " + label + " · PDF 由 EPUB 重排",
    )


@lru_cache(maxsize=32)
def toc(path):
    from .file_store import ROOT
    from pathlib import Path

    try:
        import pymupdf

        with pymupdf.open(ROOT / "out" / Path(path).name) as doc:
            return [norm(label) for level, label, _ in doc.get_toc() if level == 1]
    except (ImportError, ValueError, OSError, RuntimeError):
        return []


def patterns(group):
    title = re.escape(norm(group["title"]))
    for i, p in enumerate(group["parts"], start=1):
        suffix = re.escape(norm(p["name"].partition("·")[2]))
        yield (
            "^"
            + title
            + "(?:"
            + str(i)
            + "|"
            + "i" * i
            + ")"
            + ("?" if i == 1 else "")
            + suffix
            + "$"
        )


def corrections(q):
    from .choices import near, STRICT, PAPER

    if STRICT.search(q) or EDITION.search(q) or NUM.search(q) or PAPER.search(q):
        return []
    options = []
    for group in SERIES:
        term = delivery.requested_name(q, group["author"])
        if len(term) < 3:
            if term in group.get("misspellings", []):
                options.append(reader(group))
            continue
        for part in group["parts"]:
            names = [part["name"], *part["aliases"]]
            if any(len(norm(t)) >= 4 and near(term, norm(t)) for t in names):
                options.append(reader(group, part))
    return options
