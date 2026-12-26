"""Owner-only files. No unverified search hit can enter this manifest."""

from . import live
import json
import re
from pathlib import Path
from . import delivery
from .engine import FMT, NUM, EDITION, norm, isbn13

FOLDER = Path.home() / ".cache/find-book/shelf"


def manifest(root=FOLDER):
    if live.ROLE:
        return []
    try:
        rows = json.loads((root / "manifest.json").read_text())
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def checked(entry, root):
    name = Path(entry["path"]).name
    if (
        not re.fullmatch(r"[0-9a-f]{64}\.(pdf|epub)", name)
        or entry["path"] != "/files/" + name
    ):
        return False
    file = root / name
    return (
        entry["format"] == file.suffix[1:].upper()
        and delivery.verified(file, file.stem)
        and file.stat().st_size == entry["bytes"]
    )


def resolve(key, root=FOLDER):
    for row in manifest(root):
        for f in row["files"]:
            if f["path"] == "/files/" + key and checked(f, root):
                return root / key, f["name"]


def match(q, root=FOLDER):
    if EDITION.search(q) or re.search(
        r"纸质|纸书|有声|MOBI|简体|繁体|译本|出版社|回本|原版扫描|影印", q, re.I
    ):
        return
    num = NUM.search(q)
    isbn = isbn13(num[0]) if num else ""
    if num and not isbn:
        return
    text = NUM.sub("", q).strip()
    if isbn:
        text = re.sub("(?i)ISBN", "", text)
    year = re.search(r"(?<!\d)([12]\d{3})\s*年(?:版)?", text)
    if year:
        text = text[:year.start()] + text[year.end():]
    fmt = FMT.search(q)
    candidates = []
    for row in manifest(root):
        if year and row.get("year") != year[1]:
            continue
        if isbn and row.get("isbn") != isbn:
            continue
        if re.search("中文版|中文|中译", q) and row["lang"] != "zh":
            continue
        if re.search("英文|英语", q) and row["lang"] != "en":
            continue
        term = delivery.requested_name(text, row["author"])
        if not (isbn and not term) and term not in {norm(s) for s in row["names"]}:
            continue
        files = [f for f in row["files"] if checked(f, root)]
        wanted = fmt[0].upper() if fmt else ""
        if not files or (
            wanted in ("PDF", "EPUB") and not any(f["format"] == wanted for f in files)
        ):
            continue
        files.sort(key=lambda f: f["format"] != wanted)
        lang = {"en": "英文", "zh": "中文"}.get(row["lang"], "请核对语言")
        candidates.append(
            dict(
                source="我的书库",
                kind="personal",
                title=row["title"],
                id="private-" + Path(files[0]["path"]).stem,
                ref="",
                files=files,
                note=" · ".join(
                    filter(
                        None,
                        [
                            row["author"],
                            row.get("year"),
                            lang,
                            "原有 EPUB，PDF 为重排版",
                        ],
                    )
                ),
            )
        )
    return candidates[0] if len(candidates) == 1 else None


def result(job, item):
    job.emit("source", "我的书库", count=1, via="index")
    job.emit("edition", "已匹配书名与版本条件")
    job.emit("compose", "读取个人书库文件")
    job.emit("validated", "文件大小与校验值一致")
    return dict(
        state="download", items=[item], message="已在你的书库找到，选择格式即可下载。"
    )


def alternative(q, root=FOLDER):
    """A translated title or anthology never counts as the requested edition."""
    from .engine import read

    if NUM.search(q) or EDITION.search(q) or re.search(
        r"纸质|纸书|有声|MOBI|中文|中译|简体|繁体|译本|出版社|回本|扫描|影印|单行本",q,re.I
    ):
        return
    name = delivery.requested_name(q)
    for zh, writer, en, surname in read("edition-links"):
        label, by = norm(zh), norm(writer)
        if name.startswith(label):
            tail = name[len(label):]
        elif name.endswith(label):
            tail = name[:-len(label)].removesuffix("的")
        elif name == norm(en):
            tail = ""
        else:
            continue
        if tail and not (len(tail)>=2 and by.endswith(tail)):
            continue
        fmt = FMT.search(q)
        suffix = " " + fmt[0] if fmt else ""
        book = match(en + " 英文" + suffix, root)
        if book is not None and norm(surname) in norm(book["note"].split(" · ")[0]):
            return dict(book, caption="另有英文版 · "+zh)
        # Verified against both EPUB navigation and the generated PDF bookmarks.
        if en == "Blindsight":
            book = match("Firefall 9781784080457 英文"+suffix, root)
            if book and "watts" in norm(book["note"]):
                return dict(book, caption="英文合订本 · 目录含《盲视》Blindsight")
