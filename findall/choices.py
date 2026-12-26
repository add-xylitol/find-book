"""Server-owned choices. Never accept a replacement author, ISBN or URL from the browser."""

import re
from . import delivery
from .engine import EDITION, NUM, FMT, norm, result

STRICT = re.compile(
    r"出版社|译者|译本|影印|扫描|缩写|节选|注释|精装|回本|原版|[12]\d{3}\s*年"
)
LANG = re.compile("英文版?|英语版?|中文版?|简体版?|繁体版?")
PAPER = re.compile("纸书|纸质|有声|MOBI", re.I)


def clean_author(s):
    # A named translation credit is not a second author of the same book.
    s = re.sub(r"\s*(?:/|／|；|;)\s*[一-鿿·]{2,16}\s*(?:译|翻译)$", "", s).strip()
    s = re.sub(r"(?<=[一-鿿][一-鿿])\s*著$", "", s)
    return re.sub(
        r"^\s*(?:\[[^\]]{1,6}\]|【[^】]{1,6}】|（[^）]{1,6}）)\s*", "", s
    ).strip()


def author_query(title, author):
    # A surname is a better discovery key for translated names. Verify the full author later.
    part = re.split(r"[·．•・\s]", author)[-1]
    return title + " " + (part if len(part) >= 2 else author)


def near(a, b):
    if len(a) > len(b):
        a, b = b, a
    if len(a) < 2 or len(b) < 3 or len(b) - len(a) > 1 or a == b:
        return False
    i = next((i for i, c in enumerate(a) if c != b[i]), len(a))
    if len(a) < len(b):
        return a[i:] == b[i + 1 :]
    return (
        a[i + 1 :] == b[i + 1 :]
        or a[i : i + 2] == b[i : i + 2][::-1]
        and a[i + 2 :] == b[i + 2 :]
    )


def suggestions(engine, query, private=False):
    if (
        NUM.search(query)
        or STRICT.search(query)
        or EDITION.search(query)
        or PAPER.search(query)
    ):
        return []
    term = delivery.requested_name(query)
    if not 2 <= len(term) <= 60:
        return []
    rows = list(engine.versions)
    rows.extend(
        dict(
            title=b["title"],
            author=b["author"],
            source="Project Gutenberg",
            ref=b["ref"],
        )
        for b in delivery.BOOKS
    )
    if private:
        rows = with_shelf(rows)
    if any(norm(x["title"]) == term for x in rows):
        return []
    return [x for x in rows if near(term, norm(x["title"]))][:5]


def with_shelf(rows):
    from . import shelf

    pool = list(rows)
    for b in shelf.manifest():
        if b.get("isbn") and any(x.get("isbn") == b["isbn"] for x in pool):
            continue
        pool.insert(
            0,
            dict(
                title=b["title"],
                author=b["author"],
                source="我的书库",
                ref="",
                year=b.get("year", ""),
                isbn=b.get("isbn", ""),
                kind="personal",
            ),
        )
    return pool


def offer(job, query, rows, correction=False):
    options = {}
    for row in rows:
        title = row.get("title", "").strip()
        author = clean_author(row.get("author", ""))
        isbn = row.get("isbn", "")
        if not title or len(title) > 160 or len(author) > 100 or not (author or isbn):
            continue
        key = norm(title), norm(author), isbn, row.get("year", "")
        if key in options:
            continue
        item = {
            k: row[k]
            for k in (
                "title",
                "source",
                "ref",
                "id",
                "isbn",
                "year",
                "edition",
                "author",
                "publisher",
                "kind",
                "catalog_id",
                "formats",
                "languages",
                "ready",
                "prebuilt",
                "section",
            )
            if k in row
        }
        item.update(
            author=author,
            note=" · ".join(
                x
                for x in [
                    author,
                    (str(row["year"]) + " 年") if row.get("year") else "",
                    "个人藏书，书号未核实"
                    if row.get("kind") == "personal" and not isbn
                    else "",
                    row.get("edition"),
                    row.get("publisher"),
                ]
                if x
            ),
        )
        if len(bound_query(query, item)) > 180:
            continue
        item["choice"] = job.id + "." + str(len(options))
        options[key] = item
        if len(options) == 10:  # Choice IDs have a single decimal digit.
            break
    if not options:
        return
    job.emit("confirm", "请确认书名和作者")
    label = (
        "你要找的是下面这本书吗？"
        if len(options) == 1
        else "请选择一本，确认后继续找文件。"
    )
    if correction:
        label = "书名可能有误，请确认后继续。"
    return result(
        "confirm", label, list(options.values()), requested=delivery_format(query)
    )


def delivery_format(q):
    fmt = FMT.search(q)
    return fmt[0].upper() if fmt else ""


def bound_query(q, item):
    if item.get("prebuilt"):
        return " ".join(
            filter(None, [item["title"], *LANG.findall(q), delivery_format(q)])
        )
    parts = [
        item["title"],
        item.get("author", ""),
        item.get("isbn", ""),
        item.get("year", "") + "年"
        if item.get("kind") == "personal" and item.get("year")
        else "",
        *LANG.findall(q),
        delivery_format(q),
    ]
    return " ".join(filter(None, parts))


def preferred(q, title, rows, private):
    """Put the verified work before store bundles with a similar title."""
    from . import public_supply

    ranked = []
    term = delivery.requested_name(q)
    key = norm(title)
    if near(term, key) and not LANG.search(q):
        exact = delivery.match(title, {})
        if exact:
            ranked.append(
                dict(
                    title=exact["title"],
                    author=exact["author"],
                    source="Project Gutenberg",
                    ref=exact["ref"],
                )
            )
        else:
            ranked.extend(
                public_supply.item(b) for b in public_supply.candidates(title)
            )
    available = []
    remainder = []
    for row in rows:
        if norm(row["title"]) != key:
            remainder.append(row)
            continue
        query = bound_query(q, row)
        match = delivery.match(query, {}) or public_supply.candidates(query, row)
        if not match and private:
            from . import file_store

            match = file_store.lookup(query)
        (available if match else remainder).append(row)
    exact = ranked + available
    if not exact:
        return rows
    # Omit a storefront wrapper for an already represented title/author when
    # the user did not request a particular bundle, ISBN or edition.
    from .online import collection_of

    writers = {norm(clean_author(x["author"])) for x in exact}
    return exact + [
        r
        for r in remainder
        if not (
            norm(clean_author(r["author"])) in writers
            and collection_of(r["title"], title)
        )
    ]


def consider(job, q, ans, engine, private):
    if (
        PAPER.search(q)
        or NUM.search(q)
        or ans["state"] in ("invalid", "conflict", "download")
    ):
        return
    plan = next((e for e in job.events if e["stage"] == "plan"), {})
    title = plan.get("title", "")
    versions = [x for x in ans["items"] if x.get("isbn") and x.get("author")]
    if STRICT.search(q) or EDITION.search(q):
        if ans["state"] == "choose" and versions and not STRICT.search(q):
            return offer(job, q, versions)
        return
    if ans["state"] == "choose" and versions:
        if private:
            versions = [
                v
                for v in with_shelf(versions)
                if any(
                    norm(v["title"]) == norm(x["title"])
                    and norm(v["author"]) == norm(x["author"])
                    for x in versions
                )
            ]
        return offer(job, q, versions, norm(title) not in norm(q))
    if delivery.match(q, plan):
        return
    rows = [
        x for x in ans["items"] if x.get("author") and norm(x["title"]) == norm(title)
    ]
    stores = [x for x in ans["items"] if x.get("author") and x.get("kind") == "store"]
    # Registered series already resolve to a collection and expose its individual parts.
    if "parts" in ans or (len(ans["items"]) == 1 and ans["items"][0].get("catalog_id")):
        return
    from .online import collection_of

    editions = [x for x in stores if collection_of(x["title"], title)]
    if not rows:
        rows = stores
    elif editions:
        rows = editions + [x for x in rows if x not in editions]
    author = plan.get("author", "")
    explicit = bool(author and norm(author) in norm(q) and norm(title) in norm(q))
    if not explicit and (
        len({norm(clean_author(x["author"])) for x in rows}) > 1
        or (editions and len(rows) > 1)
        or plan.get("guessed")
        or norm(title) not in norm(q)
    ):
        if rows:
            return offer(
                job, q, preferred(q, title, rows, private), norm(title) not in norm(q)
            )
        if (
            title
            and author
            and plan.get("guessed")
            and any(norm(h.get("title", "")) == norm(title) for h in ans["items"])
        ):
            return offer(
                job,
                q,
                [dict(title=title, author=author, source="按线索推测", ref="")],
                True,
            )
    if not rows and not versions and not explicit:
        similar = suggestions(engine, q, private)
        if similar:
            return offer(job, q, similar, True)
        if not ans.get("items"):
            from . import series, public_supply

            similar = series.corrections(q) or public_supply.similar(q)
            if similar:
                return offer(job, q, similar, True)


def terminal(job, q, ans):
    if PAPER.search(q) or ans["state"] in ("invalid", "conflict"):
        return ans
    if ans["state"] == "download":
        return dict(
            ans,
            items=[x for x in ans["items"] if x.get("files")],
            external=[],
            related=[],
        )
    from . import recovery

    pending = recovery.unresolved(job, ans, delivery_format(q), NUM.search(q))
    if pending:
        return pending
    detail = "部分书源暂时不可用。" if recovery.source_failed(job) else ""
    fmt = delivery_format(q)
    label = fmt if fmt in ("EPUB", "PDF") else "PDF 或 EPUB"
    msg = "这次没找到可下载的 " + label + "。" + detail
    return result("missing", msg, requested=fmt, alternative=ans.get("alternative"))
