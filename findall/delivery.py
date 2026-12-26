"""Private file delivery. No generated download links until verified bytes exist."""

from . import live
import os
import hashlib
from functools import lru_cache
import json
import re
import threading
from pathlib import Path
from urllib.parse import quote
import requests
from . import edition, pg_catalog
from .engine import HERE, EDITION, NUM, FMT, norm

BOOKS = json.loads((HERE / "reports/editions.json").read_text())
CACHE = edition.ROOT
LOCKS = [threading.Lock() for _ in range(16)]
D2L_HASH = "9cd02effc91c699135a8eec22950bf969d64690f90373f1b6932149068c4a8da"


@lru_cache(maxsize=300)
def digest(path, mtime, size):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verified(path, expected):
    try:
        st = path.stat()
        return (
            not path.is_symlink()
            and digest(path, st.st_mtime_ns, st.st_size) == expected
        )
    except OSError:
        return False


def textbook(root=CACHE):
    if live.ROLE:
        return False
    return verified(root / "d2l.pdf", D2L_HASH)


OFFICIAL = "d2l-pytorch.pdf"


def requested_name(q, author=""):
    # Keep unexplained qualifiers (publisher, translator, abridgement, etc.)
    # in the comparison even when the model silently drops them.
    text = FMT.sub("", q).strip()
    from .sources import request_text

    text = request_text(text)
    text = re.sub(r"英文版?|英语版?|中文版?|中文原文|繁体版?", "", text)
    key = norm(text)
    by = norm(author)
    if by and key.startswith(by):
        key = key[len(by) :].removeprefix("的")
    elif by and key.endswith(by):
        key = key[: -len(by)]
    return key


def match(q, plan, items=()):
    if (
        NUM.search(q)
        or EDITION.search(q)
        or re.search("纸书|纸质|有声|MOBI|简体|译本", q, re.I)
    ):
        return
    raw = norm(FMT.sub("", q))
    explicit = re.search(r"《([^》]+)》", q)
    options = list(BOOKS)
    # The local PG index is discovery only. Check RDF and text before typesetting.
    for row in items:
        identifier = re.fullmatch(
            r"https://www.gutenberg.org/ebooks/([1-9][0-9]{0,6})", row.get("ref", "")
        )
        if (
            not identifier
            or row.get("source") != "Project Gutenberg"
            or not (row.get("formats") or row.get("catalog_id") == int(identifier[1]))
            or row.get("languages") not in (["zh"], ["en"])
        ):
            continue
        by = row.get("author") or row["note"].split(" · ")[0]
        names = [row["title"]]
        if (
            row.get("catalog_id")
            and row["languages"] == ["en"]
            and not row["title"].lower().startswith("the ")
            and len(norm(row["title"])) >= 8
        ):
            names.append("The " + row["title"])
        if plan.get("guessed"):
            continue
        options.append(
            dict(
                number=int(identifier[1]),
                title=row["title"],
                names=names,
                author=by,
                ref=row["ref"],
                lang=row["languages"][0],
            )
        )
    for book in options:
        keys = {norm(k) for k in book["names"]}
        if explicit and norm(explicit[1]) not in keys:
            continue
        by = book["author"]
        stated = plan.get("author", "").strip()
        if stated and stated.isascii() and norm(stated) in norm(q):
            # The catalog uses "surname, given names, dates".
            parts = re.findall(r"[A-Za-z]+", stated.lower())
            if parts and all(part in norm(by) for part in parts):
                by = stated
        if raw not in keys and (
            plan.get("guessed") or requested_name(q, by) not in keys
        ):
            continue
        if book["lang"] != "zh" and re.search("中文版|中文|中译|繁体", q):
            continue
        if book["lang"] == "zh" and re.search("英文|英语", q):
            continue
        return book


def mirror(book, root):
    if "sha256" not in book:
        return pg_catalog.public_text(book)
    n = str(book["number"])
    path = root / "raw" / (n + ".txt")
    if path.is_file():
        raw = path.read_bytes()
    else:
        # Only digit-only IDs taken from a trusted catalog are accepted.
        if not re.fullmatch("[1-9][0-9]{0,6}", n):
            raise ValueError()
        url = (
            "https://mirror.csclub.uwaterloo.ca/gutenberg/"
            + "/".join(n[:-1] or "0")
            + "/"
            + n
            + "/"
            + n
            + "-0.txt"
        )
        with requests.get(
            url, timeout=(5, 14), stream=True, allow_redirects=False
        ) as r:
            if r.status_code != 200:
                raise ValueError()
            buf = bytearray()
            for part in r.iter_content(65536):
                buf.extend(part)
                if len(buf) > 8_000_000:
                    raise ValueError("too large")
            raw = bytes(buf)
    if "sha256" in book and hashlib.sha256(raw).hexdigest() != book["sha256"]:
        raise ValueError("Source changed")
    return raw


def manifest_path(book, root):
    return root / (
        "v1-"
        + book.get("sha256", "rdf-" + str(book["number"]))
        + ("-hans" if book.get("simplify") else "")
        + ".json"
    )


def cached_edition(book, root):
    if live.ROLE:
        return None
    path = manifest_path(book, root)
    if path.is_file():
        try:
            entries = json.loads(path.read_text())
            expected = {"PDF"} if book.get("publisher") else {"PDF", "EPUB"}
            if (
                len(entries) == len(expected)
                and {f["format"] for f in entries} == expected
                and all(
                    f["name"]
                    == book.get("display", book["title"]) + "." + f["format"].lower()
                    and re.fullmatch(
                        "/files/[a-f0-9]{64}\\." + f["format"].lower(), f["path"]
                    )
                    and verified(
                        root / "out" / Path(f["path"]).name, Path(f["path"]).stem
                    )
                    and (root / "out" / Path(f["path"]).name).stat().st_size
                    == f["bytes"]
                    for f in entries
                )
            ):
                return entries
        except (ValueError, KeyError, OSError, TypeError):
            pass


def prepared(book, job, root):
    if live.ROLE == "web":
        raise ValueError("render on worker only")
    if live.ROLE == "mini":
        root = live.current()
    # Different stages can identify the same source. Do not repeat a failed fetch.
    seen = job.__dict__.setdefault("_attempted_editions", set())
    request = (book["number"], book.get("sha256"), bool(book.get("simplify")))
    if request in seen:
        raise ValueError("edition already tried")
    seen.add(request)
    with LOCKS[book["number"] % len(LOCKS)]:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = manifest_path(book, root)
        entries = cached_edition(book, root)
        if entries:
            job.metrics["pg_cached"] = True
            job.emit("compose", "读取已核验的文件")
            return entries
        if book.get("publisher"):
            from . import publishers

            entries = publishers.prepare(book, job, root)
        elif book.get("cn_source"):
            from . import chinese_books
            entries = chinese_books.prepare(book,job,root)
        elif book.get("classic"):
            from . import classics

            entries = classics.prepare(book, job, root)
        elif "sha256" in book:
            raw = mirror(book, root)
        else:
            from . import public_files

            raw = public_files.texts(book, job)
        if not any(book.get(k) for k in ("classic","publisher","cn_source")):
            job.emit("compose", "排版正文，生成分页和电子书目录")
            printable = dict(book, title=book.get("display", book["title"]))
            entries = edition.produce(raw, printable, root)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries))
        tmp.replace(path)
        return entries


def attach(job, q, ans, root=CACHE):
    if ans["state"] in {"invalid", "conflict"}:
        return ans
    plan = next((e for e in job.events if e["stage"] == "plan"), {})
    job.emit("edition", "匹配可下载版本与语言")
    book = match(q, plan, ans["items"])
    if book:
        job.emit("acquire", "核对古登堡文本与版本记录")
        try:
            files = prepared(book, job, root)
        except (
            OSError,
            ValueError,
            requests.RequestException,
            RuntimeError,
            edition.subprocess.SubprocessError,
            edition.zipfile.BadZipFile,
        ) as e:
            job.metrics["file_issue"] = type(e).__name__
            job.emit("file_error", "文件准备失败，保留原站入口")
            return dict(ans, deliveryNote="没有通过文件核验，暂时只能查看来源。")
        job.emit("validated", "已检查 PDF 页数、EPUB 目录和文件大小")
        lang = "中文原文 · 含繁体字" if book["lang"] == "zh" else "英文版"
        if book["number"] == 23863:
            lang += " · 70 回本"
        if book["number"] == 24264:
            lang += " · 120 回本"
        job.metrics["file_origin"] = "cache" if job.metrics.get("pg_cached") else "text"
        files.sort(key=lambda f: f["format"] not in q.upper())
        item = dict(
            source="Project Gutenberg",
            title=book["title"],
            ref=book["ref"],
            id=book["ref"],
            note=book["author"] + " · " + lang + " · 文字重排版",
            files=files,
            kind="text",
        )
        return dict(
            ans,
            state="download",
            message="已备好两种格式，任选一种下载。",
            items=[item] + [x for x in ans["items"] if x["ref"] != book["ref"]][:3],
            requested=ans.get("requested", ""),
        )
    if (
        ans["state"] == "readable"
        and ans["items"]
        and ans["items"][0].get("pdf_header")
        and ans["items"][0].get("source") == "作者官网"
        and textbook(root)
    ):
        job.emit("compose", "读取作者官网的原版 PDF")
        job.emit("validated", "已核对完整文件，共 2,807 页")
        item = dict(
            ans["items"][0],
            files=[
                dict(
                    format="PDF",
                    name="动手学深度学习.pdf",
                    path="/files/" + OFFICIAL,
                    size="76.7 MB",
                    bytes=80467173,
                    pages=2807,
                )
            ],
        )
        return dict(
            ans, state="download", message="作者官网提供 PDF，文件较大。", items=[item]
        )
    job.emit("edition", "首轮未取得目标文件，继续核对其他来源")
    return dict(ans, deliveryNote="暂无可下载的 PDF 或 EPUB。")


def serve(handler, root=CACHE, *, private=False):
    key = handler.path.removeprefix("/files/")
    if live.ROLE:
        if not re.fullmatch(r"[0-9a-f]{64}\.(pdf|epub)", key):
            return handler.send_data({}, 404)
        if live.ROLE == "web":
            lease = live.lease(key)
            if lease:
                meta, handle = lease
                with handle:
                    return _stream(handler, handle, meta["name"], meta["bytes"], key.split(".")[1])
        elif private:
            for path in live.TRANSIT.glob("*/out/" + key):
                if verified(path, path.stem):
                    return stream(handler, path, "电子书" + path.suffix)
        return handler.send_data({"error": "文件已过期，请重新查找。"}, 410)
    name = "动手学深度学习.pdf"
    if key == OFFICIAL:
        path = root / "d2l.pdf"
        if not textbook(root):
            return handler.send_data({}, 404)
    elif re.fullmatch(r"[0-9a-f]{64}\.(pdf|epub)", key):
        if private:
            from .shelf import resolve
            from . import file_store

            personal = resolve(key) or file_store.resolve(key)
            if personal:
                path, name = personal
                return stream(handler, path, name)
        if getattr(handler, "open_releases", False):
            from .public_supply import resolve as released

            from . import shared_search, site_library

            entry = site_library.resolve(key) or released(key) or shared_search.resolve(key)
            if entry:
                return stream(handler, *entry)
        path = root / "out" / key
        if not verified(path, path.stem):
            return handler.send_data({}, 404)
        for meta in root.glob("v1-*.json"):
            try:
                matches = [
                    f for f in json.loads(meta.read_text()) if f["path"] == handler.path
                ]
            except (KeyError, ValueError, OSError):
                continue
            if matches:
                name = matches[0]["name"]
                break
        else:
            return handler.send_data({}, 404)
    else:
        return handler.send_data({}, 404)
    return stream(handler, path, name)


def stream(handler, path, name):
    with path.open("rb") as handle:
        return _stream(handler, handle, name, os.fstat(handle.fileno()).st_size, path.suffix[1:])


def _stream(handler, f, name, size, ext):
    first, last = 0, size - 1
    wanted = handler.headers.get("Range")
    if wanted:
        m = re.fullmatch("bytes=([0-9]{1,15})-([0-9]{0,15})", wanted)
        if not m:
            return handler.send_data({}, 416)
        first = int(m[1])
        if m[2]:
            last = min(last, int(m[2]))
        if first > last:
            return handler.send_data({}, 416)
    handler.send_response(206 if wanted else 200)
    handler.send_header("Accept-Ranges", "bytes")
    if wanted:
        handler.send_header("Content-Range", f"bytes {first}-{last}/{size}")
    handler.send_header("Content-Type", edition.TYPE[ext])
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header(
        "Content-Disposition",
        f"""attachment; filename="FindAll.{ext}"; filename*=UTF-8''{quote(name, safe="")}""",
    )
    length = last - first + 1
    handler.send_header("Content-Length", str(length))
    handler.send_header("Cache-Control", "private, no-store")
    handler.end_headers()
    if handler.command == "HEAD":
        return
    try:
        while length:
            chunk = os.pread(f.fileno(), min(65536, length), last + 1 - length)
            if not chunk:
                break
            handler.wfile.write(chunk)
            length -= len(chunk)
        uid = handler.headers.get("X-FindAll-Transfer")
        ledger = getattr(handler, "transfers", None)
        if uid and ledger and length == 0:
            ledger.mark(uid, handler.path, size, first, last)
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        pass
