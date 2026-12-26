"""Resolve authors, fragments and descriptions before looking for a specific file.

The model proposes bibliographical hints only. Catalogue IDs and file locations
are always server-owned. A guess can never trigger automatic acquisition.
"""

from collections import defaultdict
from functools import lru_cache
import re

from . import choices, delivery, public_supply as ps, recovery, series, volumes
from .engine import FMT, NUM, EDITION, norm, read, result
from .writers import BY
from . import site_library

WORKS = read("works")
CONTENTS = read("contents")
SUFFIX = re.compile(
    r"(?:写过|写的|著的|的|有哪些|有什么|所著的)?(?:所有|全部|有名的|经典|主要|代表|长篇|短篇|科幻)?(?:小说|著作|作品|著作集|作品集|书籍|书|代表作|作品清单|书单|写过哪些书|写过什么书|有哪些书|有哪些作品)(?:有哪些|有哪几本|推荐|大全|吗)?$"
)
PREFIX = re.compile(
    r"^(?:(?:麻烦|请)?(?:帮我找一下|帮我搜一下|帮我找|帮我搜|给我找|想读|我想读|想看|我想看|找一下|搜一下|找书|找|推荐几本|作者是|作者|作家|搜搜)\s*[:：]?\s*)+"
)
AUTHORS = {
    "大刘": "刘慈欣",
    "劉慈欣": "刘慈欣",
    "liucixin": "刘慈欣",
    "cixinliu": "刘慈欣",
    "魯迅": "鲁迅",
    "周树人": "鲁迅",
    "餘華": "余华",
    "東野圭吾": "东野圭吾",
    "简奥斯汀": "Jane Austen",
    "马克吐温": "Mark Twain",
}
AUTHORS = {norm(k): v for k, v in AUTHORS.items()}
AUTHORS.update(volumes.AUTHORS)


def strip_author(q):
    text = FMT.sub("", q).strip(" ？?，。！")
    text = PREFIX.sub("", text).strip()
    return SUFFIX.sub("", text).strip(" 的　")


def name_of(author):
    name = choices.clean_author(author.split(";")[0]).strip()
    if "," in name:
        last, first, *_ = name.split(",")
        if not any(c.isdigit() for c in first):
            return (first.strip() + " " + last.strip()).strip()
    return name


@lru_cache(maxsize=1)
def author_index(version):
    writers, labels = defaultdict(list), {}

    def add(name, key):
        if 2 <= len(name) <= 72 and norm(name) not in {
            "佚名",
            "无名氏",
            "anonymous",
            "various",
            "未知",
        }:
            writers[norm(name)].append(key)
            labels[norm(name)] = name

    for writer in WORKS:
        add(writer, None)
    for b in delivery.BOOKS:
        add(name_of(b["author"]), None)
    for group in series.SERIES:
        add(group["author"], None)
    for n, (_, author, lang, _) in ps.index()[0].items():
        if n in ps.publishers.CATALOG:
            for writer in ps.publishers.CATALOG[n]["authors"]:
                add(writer, n)
            continue
        name = name_of(author)
        if lang == "zh":
            name = next(
                (
                    key
                    for key, value in BY.items()
                    if author == value or author.startswith(value + ", ")
                ),
                name,
            )
        add(name, n)
    return writers, labels


def index():
    return author_index(id(ps.index()[0]))


def canonical(writer):
    key = norm(writer)
    return AUTHORS.get(key) or index()[1].get(key, writer)


def local_author(q):
    text = strip_author(q)
    key = norm(text)
    if not key or "《" in q or "》" in q:
        return ""
    if key in AUTHORS:
        return AUTHORS[key]
    local = site_library.catalog()[1].get(key)
    if local:
        return local[0]["author"]
    return index()[1].get(key, "")


def constraints(q):
    return bool(
        NUM.search(q)
        or EDITION.search(q)
        or choices.STRICT.search(q)
        or choices.PAPER.search(q)
    )


def long_title(row):
    s = row["title"]
    label = re.sub(r"[(（【].{1,58}[）)】]$", "", s).strip()
    return label or s


def work(title, author, source="书目", ref=""):
    return dict(
        title=title,
        author=author,
        kind="catalog",
        source=source,
        ref=ref,
        id=ref or norm(author) + "-" + norm(title),
    )


def records(writer, q, private):
    """Server-trusted works by this author, preserving edition IDs for selection."""
    key = norm(writer)
    en = re.search("英文|英语", q)
    zh = re.search("中文版?|中译|简体|繁体", q)
    if not private:
        for r in site_library.catalog()[1].get(key, ()):
            if not ((en and r["lang"] != "en") or (zh and r["lang"] != "zh")):
                yield work(r["title"], writer, "站内书库")
    if private:
        from . import shelf

        for r in shelf.manifest():
            if norm(r["author"]) == key and not (
                (en and r["lang"] != "en") or (zh and r["lang"] != "zh")
            ):
                yield dict(
                    work(r["title"], writer, "我的书库"),
                    kind="personal",
                    year=r.get("year", ""),
                    isbn=r.get("isbn", ""),
                )
    for b in delivery.BOOKS:
        if (
            key != norm(name_of(b["author"]))
            or (en and b["lang"] != "en")
            or (zh and b["lang"] != "zh")
        ):
            continue
        yield dict(
            work(b["title"], writer, "Project Gutenberg", b["ref"]),
            kind="text",
            prebuilt=True,
        )
    groups = [g for g in series.SERIES if key == norm(g["author"]) and not en]
    for group in groups:
        yield series.reader(group)
    if not re.search("繁体|繁體", q):
        yield from volumes.by_author(writer, en)
    for n in index()[0].get(key, []):
        if n is None:
            continue
        b = ps.book(n)
        if (
            (en and b["lang"] != "en")
            or (zh and b["lang"] != "zh")
            or (b.get("publisher") and choices.delivery_format(q) == "EPUB")
        ):
            continue
        if len(b["display"]) + len(writer) > 159:
            continue
        row = ps.item(b)
        if not b.get("publisher"):
            row["author"] = writer
        yield row
    if not en:
        entries = WORKS.get(writer, {})
        for title in sorted(entries, key=lambda t: len(t) < 2):
            ref = "https://weread.qq.com/web/" + entries[title]
            yield dict(work(title, writer, "微信读书", ref), kind="store")
    for group in groups:
        for part in group["parts"]:
            yield series.reader(group, part)


def online_rows(books, job, text, by=False):
    job.emit("wave", "按作者查作品" if by else "核对书名和作者", names=["微信读书"])
    try:
        plan = dict(title=text, author="", isbn="", original="")
        if by:
            plan["by_author"] = True
        rows, via = books.sources.get("微信读书", plan)
    except Exception:
        rows, via = [], "error"
    job.emit("source", "微信读书", via=via, count=len(rows))
    return rows


def unique(rows, limit=9):
    out = {}
    for row in rows:
        key = norm(row["title"]), norm(row["author"])
        if key[0] and key[1]:
            out.setdefault(key, row)
        if len(out) >= limit:
            break
    return list(out.values())


def suggestions(plan):
    from .intent_relay import safe

    count = 9 if plan.get("intent") == "series" else 4
    for hint in plan.get("suggestions", [])[:count]:
        if not safe(hint, 145):
            continue
        parts = re.split(r"[|｜]", hint)
        if len(parts) == 2:
            title, author = [s.strip(" 《》") for s in parts]
            if title and author and not NUM.search(hint):
                yield work(title, author, "按线索推测")


def available(row, private, q):
    if not private:
        matches = site_library.matches(choices.bound_query(q, row))
        if len(matches) == 1 and site_library.available(matches[0], q):
            return True
    if private:
        from . import file_store, shelf

        target = choices.bound_query(q, row)
        if (row["kind"] == "personal" and shelf.match(target)) or (
            series.match(target) if series.find(target) else file_store.lookup(target)
        ):
            return True
    if row.get("catalog_id") and ps.cached(row["catalog_id"]):
        return True
    if row.get("prebuilt"):
        b = delivery.match(row["title"], {})
        return bool(b and delivery.cached_edition(b, delivery.CACHE))
    return False


def present(job, q, rows, kind, message, private):
    if private and kind in ("topic", "clue", "edition") and not constraints(q):
        from . import file_store

        saved = [work(**entry) for entry in file_store.bound_titles(q)]
        if saved:
            rows = [*saved, *rows]
            message = "有同名作品，请确认书名和作者。"
    items = unique(rows)
    for x in items:
        if available(x, private, q):
            x["ready"] = True
    items.sort(key=lambda r: not r.get("ready"))
    prompt = choices.offer(job, q, items)
    if prompt:
        job.metrics["intent"] = kind
        return dict(prompt, intent=kind, message=message)


def exact_work(q):
    """Return one verified bibliographical identity, never a file or a reading URL."""
    if constraints(q) or choices.LANG.search(q):
        return
    found = []
    for writer, entries in WORKS.items():
        key = delivery.requested_name(q, writer)
        for title in entries:
            if key == norm(title):
                found.append((title, writer))
    if len(found) == 1:
        return found[0]


def homonyms(job, q, private):
    """Require a choice before a known ambiguous title can hit a single copy."""
    prompt = volumes.recognize(job, q, private)
    if prompt:
        return prompt
    if choices.LANG.search(q):
        return
    name = delivery.requested_name(q)
    rows = [
        dict(
            work(title, author, "微信读书", "https://weread.qq.com/web/" + ref),
            kind="store",
        )
        for author, titles in WORKS.items()
        for title, ref in titles.items()
        if norm(title) == name
    ]
    if not private:
        rows.extend(work(b["title"], b["author"], "站内书库") for b in site_library.matches(q))
    if len({norm(row["author"]) for row in rows}) > 1:
        job.emit("edition", "找到同名作品，核对作者")
        return present(
            job, q, rows, "edition", "有几本同名作品，请按作者选择。", private
        )
    if (
        not rows
        and len(name) >= 3
        and not delivery.match(q, {})
        and not ps.candidates(q)
    ):
        editions = [
            dict(
                work(title, author, "微信读书", "https://weread.qq.com/web/" + ref),
                kind="store",
            )
            for author, titles in WORKS.items()
            for title, ref in titles.items()
            if "：" in title and norm(title.split("：", 1)[0]) == name
        ]
        if editions:
            job.emit("edition", "找到带副标题的书，核对完整书名")
            return present(
                job, q, editions, "edition", "请确认完整书名和作者。", private
            )
        # A distinctive fragment or one typo can point to *several* writers.
        # Never let this override an exact book, file or an edition constraint.
        if len(name) < 4 or constraints(q) or series.find(q) or local_author(q):
            return
        hints = []
        for author, entries in WORKS.items():
            for title, path in entries.items():
                label = norm(title)
                if (name in label and len(name) * 2 >= len(label)) or (
                    len(name) == len(label) and choices.near(name, label)
                ):
                    hints.append(
                        dict(
                            work(
                                title,
                                author,
                                "微信读书",
                                "https://weread.qq.com/web/" + path,
                            ),
                            kind="store",
                        )
                    )
        if hints:
            if private:
                from . import file_store, shelf

                if file_store.lookup(q) or shelf.match(q):
                    return
            return present(
                job, q, hints, "clue", "找到了相近的书名，请确认作品和作者。", private
            )


def by_author(books, job, q, writer, plan):
    writer = canonical(writer)
    private = bool(books.cascade)
    rows = list(records(writer, q, private))
    if (
        not rows
        and not getattr(job, "stored_only", False)
        and not choices.LANG.search(q)
    ):
        for item in online_rows(books, job, writer, True):
            if norm(choices.clean_author(item.get("author", ""))) == norm(writer):
                rows.append(dict(item, title=long_title(item), author=writer))
    if private and len(rows) < 5 and not getattr(job, "stored_only", False):
        # The private catalogue is read-only here, even with automatic quota enabled.
        rows.extend(books.cascade.author_works(job, q, writer, bool(rows)))
    if not rows and not choices.LANG.search(q):
        rows = [
            x for x in suggestions(plan) if norm(canonical(x["author"])) == norm(writer)
        ]
    if not rows:
        if recovery.source_failed(job):
            return recovery.retry("catalog")
        return clarify("还没核对到这位作者的作品。可以再加一个书名片段或人物名。")
    job.emit("plan", "按作者查找 · " + writer, title="", author=writer, guessed=True)
    exact = local_author(q) == writer
    msg = (
        "选一本，继续找 PDF 或 EPUB。"
        if exact
        else "你想找的是" + writer + "的作品吗？选一本继续。"
    )
    prompt = present(job, q, rows, "author", msg, private)
    if prompt:
        return dict(prompt, writer=writer)
    return clarify()


def clarify(message="还需要一点线索。试试作者、人物名、书名片段或一段情节。"):
    return result("clarify", message, intent="unknown")


def named_section(job, q, private):
    """An explicit writer and section can be confirmed even if the model is down."""
    raw = norm(PREFIX.sub("", FMT.sub("", q).strip()))
    for author in dict.fromkeys(volume["author"] for volume in CONTENTS):
        key = norm(author)
        if raw.startswith(key):
            title = re.sub(r"^(?:写的|所著的|的)", "", raw[len(key) :])
        elif raw.endswith(key):
            title = raw[: -len(key)]
        else:
            continue
        prompt = inside(job, q, title, author, private)
        if prompt:
            return prompt


def audited_files(volume, private):
    b = delivery.match(volume["title"], {})
    if b:
        files = delivery.cached_edition(b, delivery.CACHE)
    else:
        number = volume.get("catalog_id")
        if number not in ps.index()[0]:
            return
        b = ps.book(number)
        files = (
            delivery.cached_edition(b, delivery.CACHE) if private else ps.cached(number)
        )
    # Independently generated archives can share the same audited
    # pagination. Accept a whole verified pair, never mix editions.
    actual = {f["format"]: f["path"] for f in files or ()}
    if not any(
        actual
        == {fmt: f"/files/{edition[fmt]}.{fmt.lower()}" for fmt in ("PDF", "EPUB")}
        for edition in (volume, *volume.get("other_editions", ()))
    ):
        return
    return b, files


def confirmed_section(job, query, private):
    """Revalidate the exact pair before showing a page number or spending quota."""
    selected = job.selected
    for volume in CONTENTS:
        if volume["title"] != selected["title"] or volume.get(
            "catalog_id"
        ) != selected.get("catalog_id"):
            continue
        checked = audited_files(volume, private)
        if not checked:
            break
        book, files = checked
        if book["ref"] != selected["ref"]:
            break
        fmt = choices.delivery_format(query)
        item = {
            k: selected[k]
            for k in ("title", "author", "note", "ref", "source", "id", "catalog_id")
            if k in selected
        }
        item.update(kind="text", files=sorted(files, key=lambda f: f["format"] != fmt))
        job.metrics.update(file_origin="cache", pg_cached=True)
        job.emit("validated", "已核对收录篇目和文件版本")
        return result("download", "已核对篇目和页码，整本可下载。", [item])
    return recovery.retry("invalid_file")


def inside(job, q, title, author, private):
    """A page number is valid only for the exact file that was audited."""
    if re.search("单行|单独|独立|英文|英语|简体|选段|节选", q):
        return
    for volume in CONTENTS:
        if author and norm(author) != norm(volume["author"]):
            continue
        for name, trad, page in volume["sections"]:
            if norm(title) not in (norm(name), norm(trad)):
                continue
            if not author and (len(name) < 3 or name in {"好的故事"}):
                continue
            checked = audited_files(volume, private)
            if not checked:
                return
            b, _ = checked
            info = f"收录《{name}》 · PDF 第 {page} 页"
            row = dict(
                work(volume["title"], volume["author"], "Project Gutenberg", b["ref"]),
                kind="text",
                prebuilt="catalog_id" not in volume,
                edition=info,
                section=name,
            )
            if "catalog_id" in volume:
                row["catalog_id"] = volume["catalog_id"]
            return present(
                job,
                q,
                [row],
                "section",
                f"《{name}》收录在《{volume['title']}》中。要下载整本吗？",
                private,
            )


def fragments(q, private):
    """Match distinctive parts of titles, never a broad edit distance on the entire query."""
    term = norm(PREFIX.sub("", FMT.sub("", q)))
    term = re.sub(
        r"^(?:只记得|好像|书名|名字|叫做|大概|记得|包含|开头是|里面有|有个|叫|有)+",
        "",
        term,
    )
    term = re.sub(
        r"(?:那本书|那一本|那本|这本书|是哪本书|叫什么|的小说|的书)$", "", term
    )
    if len(term) < 2 or choices.LANG.search(q):
        return []
    hits = []

    def check(name, row):
        k = norm(name)
        if len(k) < 2 or k == term:
            return
        if (len(k) >= 3 and k in term) or (
            len(term) >= (6 if term.isascii() else 2) and term in k
        ):
            hits.append((abs(len(k) - len(term)), row))

    for group in series.SERIES:
        for part in group["parts"]:
            for name in [part["name"], *part["aliases"]]:
                check(name, series.reader(group, part))
    for author, titles in WORKS.items():
        for name, ref in titles.items():
            check(
                name,
                dict(
                    work(name, author, "微信读书", "https://weread.qq.com/web/" + ref),
                    kind="store",
                ),
            )
    for b in delivery.BOOKS:
        for name in b["names"]:
            check(
                name,
                dict(
                    work(
                        b["title"], name_of(b["author"]), "Project Gutenberg", b["ref"]
                    ),
                    kind="text",
                    prebuilt=True,
                ),
            )
    if private:
        from . import shelf

        for row in shelf.manifest():
            check(
                row["title"],
                dict(
                    work(row["title"], row["author"], "我的书库"),
                    kind="personal",
                    year=row.get("year", ""),
                    isbn=row.get("isbn", ""),
                ),
            )
    for key, ids in ps.index()[1].items():
        if len(key) >= 3 and (term in key or key in term) and not term == key:
            for n in ids[:3]:
                check(key, ps.item(ps.book(n)))
    return unique([row for _, row in sorted(hits, key=lambda x: x[0])], 4)


def resolved(books, job, q, plan, known=""):
    """Interpret only unresolved hints. Never silently turn them into a file."""
    if constraints(q) or job.selected:
        return
    kind = plan.get("intent", "title")
    writer = canonical(plan.get("author", "").strip())
    title = plan.get("title", "").strip(" 《》")
    raw = norm(FMT.sub("", q))
    if known or (kind == "author" and writer and "《" not in q):
        if not known:
            named = [
                r
                for r in records(writer, q, bool(books.cascade))
                if len(norm(r["title"])) >= 3 and norm(r["title"]) in raw
            ]
            if named:
                return present(
                    job, q, named, "clue", "这是你想找的作品吗？", bool(books.cascade)
                )
        return by_author(books, job, q, known or writer, plan)
    private = bool(books.cascade)
    named_title = title or FMT.sub("", q).strip(" 《》")
    if (
        kind in ("clue", "series") or (kind == "title" and plan.get("uncertain"))
    ) and "《" not in q:
        prompt = volumes.recognize(job, q, private, plan)
        if prompt:
            return prompt
        if kind == "series" and title and writer and not choices.LANG.search(q):
            options = [
                r
                for r in suggestions(plan)
                if norm(canonical(r["author"])) == norm(writer)
                and norm(r["title"]) != norm(title)
            ]
            if len(unique(options)) >= 2:
                return volumes.offer(job, q, title, options, private, inferred=True)
            return clarify("还没核对到具体分册。输入分册名或作者可以继续找。")
    if (
        named_title
        and not delivery.match(named_title, {})
        and not ps.candidates(named_title)
    ):
        part = inside(job, q, named_title, writer, private)
        if part:
            return part
    if "《" in q:
        return
    if kind == "topic":
        rows = []
        for proposed in suggestions(plan):
            author = canonical(proposed["author"])
            target = norm(proposed["title"])
            candidates = [
                r for r in records(author, q, private) if norm(r["title"]) == target
            ]
            rows.extend(candidates or [proposed])
        return (
            present(
                job, q, rows, "topic", "按你的描述推荐这几本，选一本继续查找。", private
            )
            or clarify()
        )
    if not title or norm(title) == raw:
        if kind in ("clue", "unknown") or not plan:
            rows = fragments(q, private)
            if rows:
                return present(
                    job, q, rows, "clue", "书名里有相近的字，是其中一本吗？", private
                )
            if kind == "clue":
                if writer:
                    return by_author(books, job, q, writer, plan)
                return clarify()
            if kind == "unknown" and plan:
                return clarify()
        return
    if kind != "clue" and delivery.requested_name(q, writer) == norm(title):
        return
    if kind != "clue" and not plan.get("uncertain") and norm(title) not in raw:
        return
    if len(norm(title)) < 2 or NUM.search(title) or norm(title) == norm(writer):
        return
    # Prefer trusted IDs over model spellings or store wrappers.
    rows = []
    if writer:
        rows = [
            r for r in records(writer, q, private) if norm(r["title"]) == norm(title)
        ]
        group = series.find(title)
        if group and norm(group[0]["author"]) == norm(writer):
            rows = [series.reader(*group)]
    if not rows:
        matches = ps.candidates(title)
        rows = [
            ps.item(b)
            for b in matches
            if not writer or norm(ps.display_author(b)) == norm(writer)
        ]
    if not rows:
        rows = [
            row
            for row in online_rows(books, job, title)
            if (not writer or norm(choices.clean_author(row["author"])) == norm(writer))
        ]
    if not rows and writer and (kind == "clue" or norm(title) in raw):
        rows = [work(title, writer, "按线索推测")]
    if rows:
        job.emit(
            "plan", "按线索推测 · " + title, title=title, author=writer, guessed=True
        )
        return present(
            job,
            q,
            rows,
            "clue",
            "根据线索，可能是下面的作品。选中后继续找文件。",
            private,
        )


def interpret(books, job, q, known="", *, offline=False):
    plan = {}
    if known and norm(strip_author(q)) in AUTHORS:
        return by_author(books, job, q, known, plan)
    if books.interpret and not offline and not getattr(job, "stored_only", False):
        job.emit("model", "正在理解书名、作者和情节")
        try:
            if known:
                # A catalogue hit must not get stuck behind another user's model call.
                # A late answer may populate the shared cache, never mutate a finished job.
                metrics = {}
                pending = books.sources.pool.submit(books.interpret, known, metrics)
                try:
                    plan = pending.result(timeout=2.5)
                    job.metrics.update(metrics)
                finally:
                    pending.cancel()
            else:
                plan = books.interpret(q, job.metrics)
        except Exception as exc:
            job.metrics["fallback"] = type(exc).__name__
            job.emit("fallback", "继续用书目核对线索")
    if (
        not known
        and not constraints(q)
        and "《" not in q
        and (not plan or not plan.get("author"))
    ):
        key = norm(strip_author(q))
        if 3 <= len(key) <= 8:
            names = [
                name
                for name in WORKS
                if len(norm(name)) == len(key) and choices.near(key, norm(name))
            ]
            if len(names) == 1:
                known = names[0]
    return resolved(books, job, q, plan, known)
