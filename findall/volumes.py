"""Volume identities, independent of file availability. Never treat a series as one book."""

import re
from . import choices
from .engine import FMT, norm, read, result

GROUPS = read("volumes")
AUTHORS = {
    norm(name): group["author"]
    for group in GROUPS
    for name in [group["author"], *group["credits"]]
}


def translations(group, lang, number):
    """Titles of one volume remain distinct when a specific translation is requested."""
    series = group[lang]
    return [
        series["names"][number - 1],
        *series.get("other_titles", {}).get(str(number), ()),
    ]


PARTS = {
    norm(title): (group, lang, number)
    for group in GROUPS
    for lang in ("zh", "en")
    for number in range(1, len(group[lang]["names"]) + 1)
    for title in translations(group, lang, number)
}


def full_title(key):
    return next(t for t in translations(*PARTS[key]) if norm(t) == key)


MARKER = re.compile(
    r"(.{2,150}?)\s*[(（]\s*([^()（）#＃]{2,55}?)\s*[#＃]\s*0*([1-9]\d?)\s*[)）]$"
)
ORDINAL = re.compile(
    r"(?:第|vol(?:ume)?|book)?(\d{1,2}|[一二三四五六七八九十])(?:部|卷|册|本|集)?$"
)


def names(group, lang):
    entry = group[lang]
    return [entry["series"], *entry.get("aliases", ())]


def credit(title, value):
    """Only merge translations of a primary credit on the corresponding work."""
    known = PARTS.get(norm(title))
    author = AUTHORS.get(norm(value))
    return author if known and known[0]["author"] == author else value


def numbered_titles(title):
    """Accept the registered ordinal before or after the exact subtitle."""
    known = PARTS.get(norm(title))
    if not known:
        return ()
    group, lang, ordinal = known
    name = full_title(norm(title))
    prefix = group[lang]["series"]
    if lang != "zh" or not name.startswith(prefix + "：") or ordinal > 9:
        return ()
    subtitle = name[len(prefix) + 1 :]
    return tuple(
        variant
        for n in (
            str(ordinal),
            "第" + str(ordinal) + "部",
            "第" + "零一二三四五六七八九"[ordinal] + "部",
        )
        for variant in (
            [prefix + n + subtitle, prefix + subtitle + n]
            if n.startswith("第")
            else [prefix + n + subtitle]
        )
    )


def numbered_match(title, name):
    variants = numbered_titles(title)
    if not variants:
        return False
    bare = re.sub(
        r"\s+(?:[12]\d{3}(?:\.\d\d?)?\s*)?(?:第[一二三四五六七八九\d]+版)?$", "", name
    )
    return norm(bare) in {norm(x) for x in variants}


def marker(value):
    match = MARKER.fullmatch(value.strip())
    if not match:
        return
    title, label, number = match.groups()
    known = PARTS.get(norm(title))
    if known:
        group, _, ordinal = known
        if ordinal != int(number) or norm(label) not in {
            norm(s) for lang in ("zh", "en") for s in names(group, lang)
        }:
            return
    elif (
        len(norm(label)) < 2
        or not norm(title).startswith(norm(label))
        or norm(label) == norm(title)
    ):
        return
    return title.strip(), label.strip(), int(number)


def row(title, author):
    return dict(title=title, author=author, kind="volume", source="分册书目", ref="")


def exact(q):
    """Use the same cache identity for an unqualified full title and a picked volume."""
    if choices.PAPER.search(q) or choices.LANG.search(q):
        return
    key = norm(FMT.sub("", q))
    found = PARTS.get(key)
    if found:
        return row(full_title(key), found[0]["author"])


def by_author(writer, english):
    for group in GROUPS:
        if norm(group["author"]) == norm(writer):
            for name in group["en" if english else "zh"]["names"]:
                yield row(name, group["author"])


def offer(job, q, label, rows, private, *, inferred=False):
    from .discovery import available, unique

    items = unique(rows, 9)
    if not items:
        return
    if private:
        for item in items:
            if available(item, True, q):
                item["ready"] = True
    prompt = choices.offer(job, q, items)
    if not prompt:
        return
    job.metrics["intent"] = "series"
    question = "你找的是这一册吗？" if len(items) == 1 else "想读哪一册？"
    if inferred:
        question = "你可能在找《" + label + "》。" + question
    return dict(prompt, intent="series", series=label, message=question)


def recognize(job, q, private, plan=None):
    """Resolve a bare series, ordinal or clue. Never strip unspecified qualifiers."""
    from .discovery import PREFIX, constraints

    if constraints(q) or re.search(
        r"繁体|繁體|双语|英汉|原版|译者|全集|套装|合集|合订|全套|全[一二三四五六七八九\d]+册",
        q,
    ):
        return
    hint = plan or {}
    clue = hint.get("title", "") if plan else PREFIX.sub("", FMT.sub("", q).strip())
    term = norm(re.sub(r"英文版?|英语版?|中文版?|简体版?", "", clue))
    if not term or term in PARTS:
        return
    english = bool(re.search("英文|英语", q))
    chinese = bool(re.search("中文|简体", q))
    if english and chinese:
        return
    for group in GROUPS:
        author = group["author"]
        if hint.get("author") and AUTHORS.get(norm(hint["author"])) != author:
            continue
        key = term
        for alias in sorted(
            (k for k, v in AUTHORS.items() if v == author), key=len, reverse=True
        ):
            if key.startswith(alias):
                key = key[len(alias) :].removeprefix("的")
                break
            if key.endswith(alias):
                key = key[: -len(alias)]
                break
        key = re.sub(r"(?:系列(?:小说|丛书)?|三部曲|系列书籍|series)$", "", key)
        ordinal = ORDINAL.search(key)
        stem = key[: ordinal.start()] if ordinal else key
        for lang in ("zh", "en"):
            labels = [norm(n) for n in names(group, lang)]
            inferred = stem not in labels
            if inferred and (
                len(stem) < 4
                or not any(
                    len(s) == len(stem) and choices.near(stem, s) for s in labels
                )
            ):
                continue
            target = group["en" if english else "zh" if chinese else lang]
            titles = target["names"]
            if ordinal:
                value = ordinal[1]
                number = (
                    int(value)
                    if value.isdigit()
                    else "零一二三四五六七八九十".index(value)
                )
                if not 1 <= number <= len(titles):
                    return result(
                        "clarify",
                        f"已收录这套书的前 {len(titles)} 册。请核对册数，或直接输入分册书名。",
                    )
                titles = [titles[number - 1]]
            return offer(
                job,
                q,
                target["series"],
                [row(title, author) for title in titles],
                private,
                inferred=inferred or bool(plan),
            )


def from_catalogue(job, q, plan, rows):
    """Two independently numbered titles by the same writer justify a volume picker."""
    from . import identity
    from .discovery import constraints

    if job.selected or constraints(q) or choices.LANG.search(q):
        return
    key = norm(FMT.sub("", q))
    if key != norm(plan["title"]):
        return
    groups = {}
    for record in rows:
        part = marker(record["name"])
        if not part or norm(part[1]) != key:
            continue
        title, series, number = part
        author = identity.byline(record, title)
        if not author or (plan.get("author") and norm(plan["author"]) != norm(author)):
            continue
        if choices.delivery_format(q) == "EPUB" and record["extension"] != "EPUB":
            continue
        groups.setdefault(norm(author), {}).setdefault(
            (number, norm(title)), row(title, author)
        )
    valid = [items for items in groups.values() if len({k[0] for k in items}) >= 2]
    if len(valid) == 1:
        titles = valid[0]
        return offer(job, q, plan["title"], [titles[k] for k in sorted(titles)], True)
