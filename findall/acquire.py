"""Choose a single matching edition for the private user's own client."""

import re
import subprocess
from contextlib import contextmanager
from threading import Lock
from time import monotonic, sleep
from . import file_store, delivery, identity, volumes
from .engine import norm, FMT, NUM, EDITION, isbn13, result
from .online import same_title


def matches(title, row):
    """Recognise a parallel title or a catalogued subtitle, never a loose prefix."""
    name = row["name"].strip()
    if norm(title) == norm(name):
        return True
    if volumes.numbered_match(title, name):
        return True
    if volumes.MARKER.fullmatch(name):
        marker = volumes.marker(name)
        return bool(marker and norm(marker[0]) == norm(title))
    # Never drop an explicit subtitle when the reader supplied one.
    if re.search(r"[:：]| [—–] |\s[=＝]\s", title):
        return False
    if re.search(
        r"套装|全集|精选集|选集|合集|精读|解读|听书|导读|读书笔记|节选|摘要|试读|合订|精华版|summary|workbook|续集|续篇|外传|续作|第[一二三四五六七八九十\d]+[卷部册]",
        name,
        re.I,
    ):
        return False
    if same_title(title, name) or norm(title) == norm(identity.root_title(name)):
        return True
    # A Chinese catalogue often appends the original Japanese title after '='.
    parts = re.split(r"\s*[=＝]\s*", name, maxsplit=1)
    if (
        len(parts) == 2
        and norm(title) == norm(parts[0])
        and re.search("[一-鿿]", title)
        and norm(parts[1])
    ):
        return True
    # A plain space only counts as a separator for a long enough Han title
    # corroborated by a valid book number. Volume numbers never qualify.
    parts = name.split(maxsplit=1)
    return bool(
        len(parts) == 2
        and re.fullmatch("[一-鿿]{3,}", title)
        and norm(title) == norm(parts[0])
        and isbn13(row.get("isbn", ""))
        and re.match(r"[一-鿿]{3}", parts[1])
        and not re.match(r"上册|下册|中册|卷[一二三]|[上下中]卷", parts[1])
    )


def pick(plan, q, rows, answer):
    from .tasks import requested_creator

    title = plan.get("title", "")
    author = plan.get("author", "")
    by = requested_creator(q, title, author)
    num = NUM.search(q)
    isbn = isbn13(num[0]) if num else ""
    known = {r["isbn"] for r in answer["items"] if r.get("isbn")}
    if (
        not title
        or plan.get("guessed")
        or answer["state"] in ("choose", "invalid", "conflict", "download")
    ):
        return
    if re.search(
        "出版社|繁体|译本|回本|影印|扫描|有声|纸书|纸质|MOBI|译者|注释|缩写|改编|节选|试读",
        q,
        re.I,
    ):
        return
    specific = EDITION.search(q) or re.search(r"[12]\d{3}\s*年", q)
    if specific and len(known) != 1:
        return
    zh = bool(re.search("[一-鿿]", title))
    if not num and not specific:
        cleaned = delivery.requested_name(re.sub("简体版?", "", q), by or author)
        if cleaned != norm(title) and norm(FMT.sub("", q)) != norm(title):
            return
    fmt = file_store.wanted(q)
    ranked = []
    for r in rows:
        ext = r["extension"]
        if fmt == "EPUB" and ext != "EPUB":
            continue
        code = isbn13(r.get("isbn", ""))
        if isbn and code != isbn:
            continue
        if specific and code not in known:
            continue
        if known and code and code not in known:
            continue
        if not matches(title, r):
            continue
        lang = r.get("language", "").lower()
        if (zh or "中文版" in q) and lang not in (
            "zh",
            "zh-cn",
            "chinese",
            "simplified chinese",
        ):
            continue
        if not zh and not lang.startswith("en"):
            continue
        if zh and re.search("英语|英文", q):
            continue
        names = norm(" ".join(r.get("authors", [])))
        lead = identity.byline(r, title)
        if not names or not lead:
            continue
        if norm(title) in volumes.PARTS and author:
            if norm(volumes.credit(title, author)) != norm(lead):
                continue
            names = norm(author)
        short = identity.equivalent_short_credit(author, r)
        if by and by not in names and not (short and by == norm(author)):
            continue
        match = bool(author and (norm(author) in names or short))
        if not match and author and author.isascii():
            match = norm(author.split()[-1]) in names
        if not (
            match
            or by
            or code
            and (code in known or isbn == code)
            or norm(title) == norm(r["name"])
            and len(norm(title)) >= 4
            and not author
        ):
            continue
        ranked.append(
            (
                (
                    ext == (fmt or "EPUB"),
                    bool(code and code in known),
                    bool(
                        author
                        and norm(identity.primary(r["authors"][0])) == norm(author)
                    ),
                    match and not short,
                    norm(title) == norm(r["name"]),
                    bool(code),
                ),
                r,
            )
        )
    if ranked:
        return max(ranked, key=lambda x: x[0])[1]


def disambiguate(job, plan, q, rows, answer):
    """A model's preferred author cannot silently resolve same-title editions."""
    from .choices import bound_query, offer

    title = plan.get("title", "")
    if (
        job.selected
        or not title
        or NUM.search(q)
        or EDITION.search(q)
        or delivery.requested_name(q) != norm(title)
    ):
        return
    eligible = []
    for row in rows:
        by = identity.byline(row, title)
        if not by or not matches(title, row):
            continue
        # Apply the same filters as acquisition, without choosing or fetching.
        explicit = dict(plan, author=by, guessed=False)
        if not pick(explicit, q, [row], answer):
            continue
        extra = {}
        if norm(row["name"]) != norm(title) and not volumes.marker(row["name"]):
            extra["edition"] = re.split("[=＝]", row["name"], maxsplit=1)[0].strip()[
                :90
            ]
            if norm(extra["edition"]) == norm(title):
                extra.pop("edition")
        eligible.append(
            (
                row,
                dict(
                    title=title,
                    author=by,
                    kind="identity",
                    source="电子书目录",
                    ref="",
                    **extra,
                ),
            )
        )
    options = list(identity.distinct(eligible, plan.get("author", "")))
    if len(options) > 1 or (
        options and (plan.get("guessed") or not pick(plan, q, rows, answer))
    ):
        prompt = offer(job, q, options[:5], bool(plan.get("guessed")))
        # Mark only the exact selection the server would serve on the next click.
        # Keep the other authors visible even when one edition is already cached.
        if prompt:
            for choice in prompt["items"]:
                cached = file_store.lookup(bound_query(q, choice))
                if cached and any(
                    row.get("url")
                    and row["url"] == cached.get("ref")
                    and norm(label["author"]) == norm(choice["author"])
                    for row, label in eligible
                ):
                    choice["ready"] = True
        return prompt


def by_number(job, q, rows):
    """When an ISBN is the only input, let a verified number supply the title."""
    from .choices import offer

    if job.selected:
        return
    plain = re.sub(r"(?i)^isbn(?:-1[03])?\s*[:：]?\s*", "", FMT.sub("", q).strip())
    if not NUM.fullmatch(plain):
        return
    wanted = isbn13(plain)
    if not wanted:
        return
    candidates = {}
    for row in rows:
        if isbn13(row.get("isbn", "")) != wanted:
            continue
        title = identity.root_title(row["name"])
        writer = identity.byline(row, title)
        if not writer or not title or NUM.fullmatch(title):
            continue
        if file_store.wanted(q) == "EPUB" and row["extension"] != "EPUB":
            continue
        candidates.setdefault(
            (norm(title), norm(writer)),
            dict(
                title=title,
                author=writer,
                isbn=wanted,
                kind="identity",
                source="电子书目录",
                ref="",
            ),
        )
    if candidates:
        return offer(job, q, list(candidates.values())[:4])


def reserve(job, plan, q, target, ans):
    """A read-only search binds only the displayed target and any disclosed copies.

    Keep the client result and the effective (possibly selected) query on the
    server. The browser gets only the opaque choice and display information.
    """
    title = plan["title"]
    by = identity.byline(target, title) or plan.get("author", "")
    label = target.get("year")
    message = "已匹配到版本。继续取书可能使用 1 次下载额度，取回后会检查文件。"
    if target.get("copies"):
        label = str(1 + len(target["copies"])) + " 个版本可核对"
        message = "首份文件不可用时，会继续核对同一作者的其他版本。格式不变，不消耗个人账号下载额度。"
    elif target.get("libgen_md5"):
        message = "已匹配到版本。继续取书不消耗个人账号下载额度，取回后会检查文件。"
    edition = dict(
        title=title,
        author=by,
        note=" · ".join(filter(None, (by, label, target["extension"]))),
        choice=job.id + ".0",
    )
    job.reservation = (plan, q, target, ans, job.selected, job.search_key)
    job.metrics["intent"] = "acquire"
    job.emit("confirm", "已匹配版本，等待确认取书")
    return result(
        "confirm",
        message,
        [edition],
        intent="acquire",
        requested=file_store.wanted(q),
    )


def resume(cascade, job, reservation):
    from . import recovery

    plan, q, target, ans, job.selected, job.search_key = reservation
    job.emit(
        "plan",
        "已确认《" + plan["title"] + "》",
        title=plan["title"],
        author=plan.get("author", ""),
        guessed=False,
    )
    ready = deliver(cascade, job, plan, q, target)
    if ready:
        return ready
    issue = job.metrics.get("acquire_issue", "catalog")
    failed = recovery.transfer_failure(job, issue, file_store.wanted(q))
    # A reader who agreed to a free file did not agree to spend quota.
    # A second, separately bound choice is required before trying the client.
    if (
        target.get("libgen_md5")
        and not target.get("anna_id")
        and not (NUM.search(q) or EDITION.search(q) or re.search(r"[12]\d{3}\s*年", q))
        and not target.get("provider_only")
        and not any(
            (job.selected or {}).get(k) for k in ("publisher", "year", "edition")
        )
        and issue
        in {
            "missing",
            "error",
            "invalid_file",
            "timeout",
            "too_large",
            "limited",
            "cooldown",
        }
        and monotonic() - job.start < 85
    ):
        from .cascade import ZLIB

        job.emit("fallback", "这份文件不可用，核对同书同格式的其他来源")
        rows, via = cascade.source(ZLIB, job.search_key)
        job.emit("source", ZLIB, via=via, count=len(rows))
        author = identity.byline(target, plan["title"])
        options = [
            row
            for row in rows
            if not row.get("libgen_md5")
            and row["extension"] == target["extension"]
            and norm(identity.byline(row, plan["title"])) == norm(author)
            and not cascade.blocked(plan["title"], row["url"])
            and comparable_name(row) == comparable_name(target)
        ]
        if author and via in {"live", "paired", "cache", "shared"}:
            alternative = pick(dict(plan, author=author), q, options, ans)
            if alternative:
                prompt = reserve(job, plan, q, alternative, ans)
                return dict(
                    prompt,
                    reason=failed["reason"],
                    retryFree=issue in {"error", "timeout", "missing"},
                    message="原文件未能取回。另有同书同格式的版本，继续可能使用 1 次下载额度。",
                )
    return failed


def comparable_name(row):
    marker = volumes.marker(row["name"])
    return norm(marker[0] if marker else row["name"])


def with_copies(target, records, plan, q, ans, selected):
    """Bind a small list of interchangeable files. Explicit editions stay pinned."""
    if (
        not target.get("libgen_md5")
        or target.get("anna_id")
        or NUM.search(q)
        or EDITION.search(q)
        or re.search(r"[12]\d{3}\s*年", q)
        or any(
            (selected or {}).get(k) for k in ("isbn", "edition", "year", "publisher")
        )
    ):
        return target
    title = plan["title"]
    by = norm(identity.byline(target, title))
    seen = {target["libgen_md5"]}
    copies = []
    for row in records:
        digest = row.get("libgen_md5")
        if (
            not digest
            or digest in seen
            or row["extension"] != target["extension"]
            or comparable_name(row) != comparable_name(target)
            or not by
            or norm(identity.byline(row, title)) != by
            or not pick(plan, q, [row], ans)
        ):
            continue
        seen.add(digest)
        copies.append(row)
        if len(copies) == 2:
            break
    return dict(target, copies=copies) if copies else target


def private_file(cascade, job, plan, q, records, ans):
    target = pick(plan, q, records, ans)
    if not target:
        return
    target = with_copies(target, records, plan, q, ans, job.selected)
    if not getattr(job, "acquire", False):
        return reserve(job, plan, q, target, ans)
    return deliver(cascade, job, plan, q, target)


def deliver(cascade, job, plan, q, target):
    """A personal client transfer is never retried, even on an ambiguous timeout."""
    if not target.get("libgen_md5"):
        return deliver_one(cascade, job, plan, q, target)
    copies = [target, *target.get("copies", ())]
    attempts = copies.copy()
    retry = None
    for index, row in enumerate(attempts):
        if index == len(copies):
            job.emit("fallback", "连接暂时中断，正在重试同一份文件")
            sleep(1.2)
        elif index:
            job.emit(
                "fallback",
                "上一份不可用，正在核对第 " + str(index + 1) + " 份文件",
                attempt=index + 1,
            )
        job.metrics["archive_attempts"] = index + 1
        job._archive_transient = False
        answer = deliver_one(cascade, job, plan, q, row)
        issue = job.metrics.get("acquire_issue", "error")
        detail = "upstream" if job._archive_transient and issue == "error" else issue
        job.metrics.setdefault("archive_outcomes", []).append(
            "ok" if answer else detail
        )
        if answer:
            job.metrics.pop("acquire_issue", None)
            return answer
        job.metrics["archive_issue"] = issue
        if issue not in ("invalid_file", "missing", "error", "timeout", "too_large"):
            break
        if not retry and job._archive_transient and issue in ("error", "timeout"):
            retry = row
        if retry and index + 1 == len(copies) and monotonic() - job.start < 65:
            # Wait until all distinct copies have been tried. A personal client
            # transfer never enters this path, even when a network error occurs.
            job.metrics["archive_rechecked"] = True
            attempts.append(retry)


_IN_FLIGHT = {}
_IN_FLIGHT_LOCK = Lock()


@contextmanager
def _client_group(cascade, target):
    """Share a private provider response only while the same transfer is active.

    The two queries can carry different edition or author constraints. Only the
    original response may be shared. Each caller still validates its own match.
    """
    if target.get("libgen_md5"):
        yield None
        return
    key = (id(cascade), target["url"], target["extension"])
    with _IN_FLIGHT_LOCK:
        group = _IN_FLIGHT.setdefault(key, {"users": 0})
        group["users"] += 1
    try:
        yield group
    finally:
        with _IN_FLIGHT_LOCK:
            group["users"] -= 1
            if not group["users"]:
                del _IN_FLIGHT[key]


def deliver_one(cascade, job, plan, q, target):
    archive = bool(target.get("libgen_md5"))
    provider = "LibGen" if archive else "个人客户端"
    lock = file_store.LOCKS[int(file_store.key(q)[:6], 16) % len(file_store.LOCKS)]
    with _client_group(cascade, target) as group, lock:
        existing = file_store.lookup(q)
        if existing and existing.get("ref") == target["url"]:
            if archive:
                job.metrics["file_provider"] = "LibGen"
                if target.get("anna_id"):
                    job.metrics["matched_anna_id"] = True
            return file_store.ready(job, existing, True)
        if cascade.blocked(plan["title"], target["url"]):
            job.metrics["acquire_issue"] = "invalid_file"
            job.metrics["validation"] = cascade.rejection(plan["title"], target["url"])
            return
        if monotonic() - job.start > (92 if archive else 238):
            job.metrics["acquire_issue"] = "budget"
            return
        stored = file_store.original(target["url"], target["extension"])
        if stored:
            reply = {"status": "live", "data": stored}
            job.emit("acquire", "复用已经取回的文件，重新核对所选版本")
        elif archive:
            job.emit("acquire", "取回 " + target["extension"] + "，核对原文件")
            reply = cascade.transfer_archive(target, job)
            job._archive_transient = reply.get("transient") is True
        else:
            with cascade.transfer_lock:
                if monotonic() - job.start > 240:
                    job.metrics["acquire_issue"] = "busy"
                    return
                job.emit("acquire", "用个人客户端取回 " + target["extension"])
                # transfer_lock serializes both the lookup and publication of
                # the reply. Never re-issue an ambiguous request to a waiting peer.
                if "reply" not in group:
                    from .ops.book_client import MAX_BYTES

                    try:
                        file_store.preflight(MAX_BYTES)
                    except OSError:
                        job.metrics["acquire_issue"] = "storage"
                        job.emit("file_error", "暂时无法保存新文件，已暂停取书")
                        return
                    job.metrics["client_attempted"] = True
                    group["reply"] = {"status": "error"}
                    group["reply"] = cascade.transfer(
                        getattr(job, "search_key", plan["title"]),
                        target["url"],
                        target["extension"],
                        progress=job.received,
                        deadline=job.start + 585,
                    )
                else:
                    job.metrics["client_joined"] = True
                reply = group["reply"]
        if reply["status"] != "live":
            job.metrics["acquire_issue"] = reply["status"]
            job.emit("source", provider + "下载", via=reply["status"], count=0)
            return
        job.emit("compose", "检查正文、书名、页数与文件格式")
        title = plan["title"]
        item = dict(
            title=title,
            kind="private_file",
            require_author=bool(job.selected),
            source=provider,
            id=target["url"],
            ref=target["url"],
            note=" · ".join(
                x
                for x in [
                    ", ".join(target["authors"]),
                    target.get("year", ""),
                    "个人阅读",
                ]
                if x
            ),
            isbn=isbn13(target.get("isbn", "")),
        )
        try:
            from .tasks import requested_creator

            spec = dict(
                title=title,
                author_key=identity.equivalent_short_credit(
                    plan.get("author", ""), target
                )
                or requested_creator(q, title, plan.get("author", "")),
                zh=bool(re.search("[一-鿿]", title)),
                reflow=True,
            )
            if archive and not spec["author_key"]:
                by = identity.byline(target, title)
                if not by:
                    raise ValueError("author")
                spec["author_key"] = by.split()[-1] if by.isascii() else by
            known = volumes.PARTS.get(norm(title))
            if known and identity.byline(target, title) == known[0]["author"]:
                spec["author_key"] = known[0]["author"]
                spec["author_aliases"] = [
                    label
                    for label in known[0]["credits"]
                    if len(norm(label)) >= 4
                    or norm(label) == norm(identity.primary(target["authors"][0]))
                ]
                if volumes.numbered_match(title, target["name"]):
                    spec["numbered_titles"] = volumes.numbered_titles(title)
            item = file_store.register(
                q, reply["data"], target["extension"], item, spec
            )
            if not item:
                raise ValueError("format")
            job.metrics["file_provider"] = "LibGen" if archive else "Z-Library"
            if target.get("anna_id"):
                job.metrics["matched_anna_id"] = True
            return file_store.ready(job, item, cached=bool(stored))
        except OSError as exc:
            from .recovery import classify

            job.metrics["acquire_issue"] = classify(exc)
            job.emit("file_error", "暂时不能保存文件")
        except subprocess.TimeoutExpired:
            job.metrics["acquire_issue"] = "timeout"
            job.emit("file_error", "文件检查超时")
        except (ValueError, subprocess.SubprocessError) as exc:
            if isinstance(exc, file_store.InvalidFile):
                job.metrics["validation"] = exc.reason
            cascade.reject(
                plan["title"],
                target["url"],
                job.metrics.get("validation", "invalid_file"),
            )
            job.metrics["acquire_issue"] = "invalid_file"
            job.emit("file_error", "文件未通过核验，未加入书库")
