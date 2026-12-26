"""Public book discovery, delivery and fallbacks without a connection to private accounts."""

import re
from . import delivery, choices, sources, public_supply, series
from .engine import result, FMT, NUM, norm


def search(books, job, query, local):
    plain = FMT.sub("", query).strip()
    title = sources.title_only(plain)
    book = delivery.match(query, {})
    known = series.find(query)
    matches = (
        []
        if book or known or local["state"] == "choose"
        else public_supply.candidates(query)
    )
    if not book and not known and not matches and local["state"] != "choose":
        from . import discovery

        alternate = pdf_option(query)
        if alternate:
            return alternate
        record = discovery.exact_work(query)
        if record:
            title, writer = record
            job.emit(
                "plan",
                "核对《" + title + "》",
                title=title,
                author=writer,
                guessed=False,
            )
            job.emit("source", "公开书目", via="index", count=1)
            return result("catalog", "", [discovery.work(title, writer, "公开书目")])
        if not discovery.constraints(query):
            prompt = discovery.interpret(books, job, query)
            if prompt:
                return prompt
    if known:
        group, part = known
        title = part["name"] if part else group["title"]
    elif len(matches) == 1:
        title = matches[0]["display"]
    job.emit("plan", "检索《" + title + "》", title=title, author="", guessed=False)
    job.emit("source", "已排版书库", via="index", count=int(bool(book)))
    if book:
        return result("catalog", "")
    if local["state"] == "choose" or (NUM.search(query) and not matches):
        return local
    job.emit("source", "公开书目", via="index", count=len(matches))
    if matches:
        rows = [public_supply.item(b) for b in matches]
        if len(rows) > 1:
            return choices.offer(job, query, rows) or result("empty", "")
        return result("catalog", "", rows)
    if known:
        job.emit("source", "系列与分册", via="index", count=1)
        return result(
            "catalog",
            "",
            [series.reader(group, part)],
            parts=[] if part else [series.reader(group, x) for x in group["parts"]],
        )
    if not re.search("[一-鿿]", title):
        return local
    job.emit("wave", "核对书名和作者", names=["微信读书"])
    try:
        who = norm(plain).replace(norm(title), "", 1)
        rows, via = books.sources.get(
            "微信读书", {"title": title, "author": "", "original": "", "isbn": ""}
        )
        if who:
            rows = [x for x in rows if who in norm(x["author"])]
            # Author first is common in pasted reading lists. Verify BOTH fields.
            if not rows and 2 <= len(who) <= 24 and 2 <= len(norm(title)) <= 12:
                rows, via = books.sources.get(
                    "微信读书", {"title": who, "author": "", "original": "", "isbn": ""}
                )
                rows = [x for x in rows if norm(title) in norm(x["author"])]
    except Exception:
        rows, via = [], "error"
    job.emit("source", "微信读书", via=via, count=len(rows))
    if rows:
        return result("candidate", "", rows[:5])
    return local


def pdf_option(query):
    """Offer another format only for an unambiguous public publisher record."""
    if choices.delivery_format(query) != "EPUB":
        return
    pdf_query = FMT.sub("PDF", query, count=1)
    options = public_supply.publishers.candidates(pdf_query)
    if len(options) == 1:
        return result(
            "missing",
            "这个版本只提供 PDF。要改找 PDF 吗？",
            requested="EPUB",
            tryFormat="PDF",
            reason="format",
        )


def finish(job, query, answer):
    if answer["state"] == "confirm":
        return answer
    book = delivery.match(query, {})
    if book and (delivery.CACHE / ("v1-" + book["sha256"] + ".json")).is_file():
        ready = delivery.attach(job, query, result("catalog", ""))
        if ready["state"] == "download":
            return choices.terminal(job, query, ready)
    matches = public_supply.candidates(query, job.selected)
    if len(matches) == 1:
        for edition in public_supply.preferred_editions(matches[0], job):
            ready = public_supply.fetch(job, query, edition)
            if ready:
                job.metrics.pop("public_issue", None)
                return ready
            if job.metrics.get("public_issue") in ("offline", "timeout"):
                break
    job.emit("edition", "核对目标版本与可下载格式")
    terminal = choices.terminal(job, query, answer)
    if terminal["state"] != "missing":
        return terminal
    job.emit("file_missing", "未取得可交付的文件")
    refs = [
        x
        for x in answer["items"]
        if x.get("kind") == "store"
        and x.get("ref", "").startswith("https://weread.qq.com/web/")
    ]
    fmt = choices.delivery_format(query)
    fmt = fmt if fmt in ("PDF", "EPUB") else "PDF 或 EPUB"
    if refs:
        item = refs[0]
        title = "《" + item["title"] + "》"
        terminal.update(
            message="已确认" + title + "，暂时没有可下载的 " + fmt + "。",
            requested=fmt if fmt in ("PDF", "EPUB") else "",
            reading=item,
            parts=answer.get("parts", []),
        )
    if (
        not job.selected
        and len(answer["items"]) == 1
        and answer["items"][0].get("source") == "公开书目"
    ):
        item = answer["items"][0]
        terminal.update(
            catalogOnly=True,
            message=f"已确认《{item['title']}》 · {item['author']}。公开书库暂时没有可下载的 {fmt}。",
        )
    if job.selected or (job.metrics.get("exact_volume") and answer.get("items")):
        selected = job.selected or answer["items"][0]
        terminal["message"] = (
            "公开书库暂时没有《" + selected["title"] + "》的 " + fmt + " 文件。"
        )
        terminal["catalogOnly"] = True
    return terminal
