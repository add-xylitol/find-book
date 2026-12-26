"""Source-specific retrieval for known author PDFs and exact Chinese PG editions."""

import json, hashlib, re, sqlite3, os, subprocess, time
from urllib.parse import urlsplit, urljoin
from functools import lru_cache
import requests
from . import delivery, edition, file_store, pg_catalog
from .writers import BY
from .engine import norm, HERE, NUM, EDITION, FMT


from .waterfall import Limited, first_verified, check


def read_url(url, hosts, limit=85_000_000, budget=23, *, stop=None):
    """No user-supplied URLs. Enforce limits even if the server drip-feeds bytes."""
    proxy = os.environ.get("BOOKS_PROXY")
    deadline = time.monotonic() + budget
    for _ in range(4):
        check(stop)
        u = urlsplit(url)
        if u.scheme != "https" or u.netloc not in hosts:
            raise ValueError("unapproved destination")
        with requests.get(
            url,
            headers={"User-Agent": "FindAllBooks/0.4 (https://github.com/add-xylitol/find-book)"},
            allow_redirects=False,
            stream=True,
            timeout=(4, 9),
            proxies={"https": proxy} if proxy else {},
        ) as r:
            if r.status_code == 429:
                error = Limited()
                hint = r.headers.get("Retry-After", "")
                error.retry_after = int(hint) if hint.isdigit() and len(hint)<9 else (60 if hint else 3)
                raise error
            if r.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, r.headers.get("Location", ""))
                continue
            if (
                r.status_code != 200
                or "text/html" in r.headers.get("Content-Type", "").lower()
            ):
                raise ValueError("no file")
            length = int(r.headers.get("Content-Length", "0"))
            if length > limit:
                raise ValueError("size")
            buf = bytearray()
            for data in r.iter_content(32768):
                check(stop)
                buf.extend(data)
                if time.monotonic() > deadline:
                    raise TimeoutError()
                if len(buf) > limit:
                    raise ValueError("size")
            if length and "Content-Encoding" not in r.headers and len(buf) != length:
                raise ValueError("truncated")
            return bytes(buf)
    raise ValueError("redirects")


def official(q, job):
    if getattr(job, "_tried_official", False):
        return
    job._tried_official = True
    if file_store.wanted(q) == "EPUB":
        return
    title = norm(FMT.sub("", q).replace("++", "pp"))
    for entry in json.loads((HERE / "reports" / "official-files.json").read_text()):
        if title not in {norm(t.replace("++", "pp")) for t in entry["names"]}:
            continue
        job.emit("acquire", "从作者发布页取回原版 PDF")
        host = urlsplit(entry["url"]).netloc
        hosts = {host}
        if host == "github.com":
            hosts.add("release-assets.githubusercontent.com")
        raw = read_url(entry["url"], hosts)
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError("file changed")
        item = dict(
            source="作者发布页",
            kind="official",
            id=entry["url"],
            ref=entry["url"],
            title=entry["title"],
            note=entry["note"],
        )
        book = file_store.register(
            q, raw, "PDF", item, dict(title=entry["title"], pinned=True)
        )
        return file_store.ready(job, book)


@lru_cache(maxsize=1)
def converter():
    from opencc import OpenCC

    return OpenCC("t2s")


@lru_cache(maxsize=2)
def chinese_index(path, version):
    result = {}
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        for idx, title, author in db.execute(
            "SELECT id,title,authors FROM titles WHERE lang='zh' ORDER BY id"
        ):
            if not author or re.search(
                r"volume|卷之|\d+[-—]\d+|第[一二三四五六七八九十]+冊", title, re.I
            ):
                continue
            key = norm(converter().convert(title))
            if len(key) < 2:
                continue
            result.setdefault(key, []).append((idx, title, author))
    finally:
        db.close()
    return result


def chinese(q, plan):
    path = pg_catalog.INDEX
    if (
        not path.is_file()
        or NUM.search(q)
        or EDITION.search(q)
        or re.search("英文|英语|白话|译本|出版社|注释|影印|回本|缩写|扫描", q)
    ):
        return
    if not re.search("[一-鿿]", q):
        return
    cc = converter()
    text = cc.convert(re.sub("简体版?", "", q))
    terms = chinese_index(path, path.stat().st_mtime_ns)
    key = delivery.requested_name(text)
    conditional = ""
    if key not in terms:
        for name, latin in BY.items():
            term = delivery.requested_name(text, name)
            if term != key and term in terms:
                key = term
                conditional = latin
                break
    if key not in terms:
        return
    rows = terms[key]
    if conditional:
        rows = [r for r in rows if r[2].startswith(conditional)]
    if len({r[2] for r in rows}) != 1:
        return
    idx, title, author = rows[0]
    return dict(
        title=title,
        author=author,
        number=idx,
        lang="zh",
        ref=f"https://www.gutenberg.org/ebooks/{idx}",
        display=cc.convert(title),
        simplify="简体" in q,
    )


def checked_record(book, job):
    # One rights and identity check per edition and job, even on format fallback.
    records = job.__dict__.setdefault("_pg_records", {})
    key = (book["number"], book.get("title"), book.get("author"), book["lang"])
    if key not in records:
        try:
            pg_catalog.validate_record(
                pg_catalog.fetch(book["number"], "rdf", 512000), book
            )
        except (OSError, ValueError, requests.RequestException):
            records[key] = False
            raise
        records[key] = True
    if not records[key]:
        raise ValueError("record unavailable")


def texts(book, job):
    n = str(book["number"])
    # Require the catalogue identity and rights statement regardless of text source.
    checked_record(book, job)
    primary = f"https://www.gutenberg.org/cache/epub/{n}/pg{n}.txt"
    mirror = (
        "https://mirror.csclub.uwaterloo.ca/gutenberg/"
        + "/".join(n[:-1] or "0")
        + "/"
        + n
        + "/"
        + n
        + "-0.txt"
    )

    def reader(url):
        return lambda stop: read_url(
            url, {urlsplit(url).netloc}, 8_000_000, 13, stop=stop
        )

    def validate(raw):
        header = raw[:4096].split(b"*** START OF")[0].decode("utf-8-sig", "replace")
        if not re.search(rf"\[ebook\s+#0*{n}\]", header, re.I):
            raise ValueError("id")
        edition.chapters(raw, book["number"], book["lang"])
        return raw

    return first_verified(
        job,
        [("古登堡正文", reader(primary)), ("滑铁卢大学镜像", reader(mirror))],
        validate,
        timeout=16,
    )


def extra(q, job):
    if re.search("纸质|纸书|有声|MOBI", q, re.I):
        return
    plan = next((e for e in job.events if e["stage"] == "plan"), {})
    try:
        direct = official(q, job)
        if direct:
            return direct
    except (
        ValueError,
        OSError,
        requests.RequestException,
        subprocess.SubprocessError,
        Limited,
    ) as e:
        job.emit(
            "source",
            "作者发布页",
            via="limited" if isinstance(e, Limited) else "error",
            count=0,
        )
        job.metrics["official_issue"] = type(e).__name__
    if delivery.match(q, plan):
        return
    book = chinese(q, plan)
    if not book:
        return
    job.emit("source", "中文原文索引", via="index", count=1)
    item = dict(
        title=book["display"],
        id=book["ref"],
        ref=book["ref"],
        kind="text",
        source="Project Gutenberg",
        note=book["author"]
        + (" · 中文 · 简体转换本" if book["simplify"] else " · 中文原文 · 含繁体字"),
    )
    try:
        entries = delivery.prepared(book, job, delivery.CACHE)
        entries.sort(key=lambda f: f["format"] != file_store.wanted(q))
        item["files"] = entries
        return file_store.ready(job, item, job.metrics.get("pg_cached", False))
    except (
        OSError,
        ValueError,
        requests.RequestException,
        subprocess.SubprocessError,
        Limited,
    ):
        job.emit("file_error", "正文取回或排版失败，尝试原站电子书")
    if book["simplify"]:
        return
    # The EPUB comes only from the verified PG edition, not an arbitrary URL.
    checked_record(book, job)
    n = book["number"]
    raw = read_url(
        f"https://www.gutenberg.org/cache/epub/{n}/pg{n}-images-3.epub",
        {"www.gutenberg.org"},
    )
    obj = file_store.register(
        q, raw, "EPUB", item, dict(title=book["title"], zh=True, reflow=True)
    )
    if obj:
        return file_store.ready(job, obj)


def direct(query, job, local):
    """Try unambiguous sources first. Never let a failed early source end the search."""
    from . import choices, public_supply, recovery, series

    if local["state"] == "choose" or EDITION.search(query):
        return
    if NUM.search(query) and not public_supply.candidates(query, job.selected):
        return
    prebuilt = delivery.match(query, {})
    if prebuilt:
        ready = delivery.attach(job, query, dict(state="catalog", items=[], message=""))
        if ready["state"] == "download":
            return choices.terminal(job, query, ready)
    matches = public_supply.candidates(query, job.selected)
    if len(matches) > 1:
        return choices.offer(job, query, [public_supply.item(x) for x in matches])
    if matches:
        book = matches[0]
        job.emit("source", "公开原文书库", via="index", count=1)
        job.emit("acquire", "核对书号、作者与正文")
        for candidate in public_supply.preferred_editions(book, job, private=True):
            try:
                files = delivery.prepared(candidate, job, delivery.CACHE)
            except (
                OSError,
                ValueError,
                requests.RequestException,
                RuntimeError,
                subprocess.SubprocessError,
                Limited,
            ) as exc:
                job.metrics["public_issue"] = recovery.classify(exc)
                job.emit("source", "公开版本", via=job.metrics["public_issue"], count=0)
                continue
            job.metrics.pop("public_issue", None)
            files.sort(key=lambda f: f["format"] != file_store.wanted(query))
            return file_store.ready(
                job,
                dict(public_supply.item(candidate), files=files),
                job.metrics.get("pg_cached", False),
            )
        # An exact work was found but none of its file providers completed.
        # Keep trying other sources. If they also fail, offer a retry.
        job.metrics.setdefault("public_issue", "error")
    if not job.selected:
        corrections = series.corrections(query) if not series.find(query) else []
        if corrections:
            return choices.offer(job, query, corrections, True)
    return official(query, job)
