"""Bibliographic comparisons only. A short name is never a download key alone."""

from functools import lru_cache
import re

from .engine import norm, isbn13


@lru_cache(maxsize=1000)
def primary(value):
    """Remove credit labels, transliterations and repeated names from display."""
    txt = re.sub(r"^\s*(?:作者|著者)\s*[:：]\s*", "", value).strip()
    txt = re.sub(r"^[\[〔【(（]\s*[^]〕】)）]{1,10}[]〕】)）]\s*", "", txt)
    txt = re.split(r"[;；]|译者[:：]|[&＆]|、|，|[\[〔【]", txt)[0].strip()
    txt = txt.rstrip(", ").strip()
    if re.search(r"[一-鿿]", txt):
        txt = re.split(r"[（(]", txt)[0]
    txt = re.sub(r"\s*(?:著作|编著|主编|著|等)\s*$", "", txt).strip()
    if (
        len(norm(txt)) < 2
        or len(txt) > 65
        or re.search(r"(?i)\.(?:pdf|epub|mobi)$|https?://|^\d+$", txt)
        or txt in {"匿名", "未知", "作者", "分析师", "佚名", "网络", "unknown"}
    ):
        return ""
    return txt


def root_title(name):
    """Only conventional edition notes may follow a complete main title."""
    name = re.split(r"\s*[=＝]\s*", name, maxsplit=1)[0].strip()
    return re.sub(
        r"\s*[（(](?:修订|增订|全译|精装|平装|插图|珍藏|经典|译文经典|简体|繁体|新版|再版|收藏|增补|新版增订)(?:版|本)?[）)]$",
        "",
        name,
    ).strip()


def byline(row, title):
    from .volumes import credit

    names = row.get("authors") or []
    name = primary(names[0]) if names else ""
    if norm(name) == norm(title):
        return ""
    return credit(title, name)


def equivalent_short_credit(writer, row):
    """A translated surname can be the complete credit in the catalogue.

    Only accept it when the whole first credit equals that name, with an ISBN.
    A different given name or a mention in translator credits never qualifies.
    """
    parts = re.split(r"[·・•．]", writer)
    if len(parts) < 2 or not re.fullmatch("[一-鿿]{3,}", parts[-1]):
        return ""
    if not isbn13(row.get("isbn", "")):
        return ""
    lead = byline(row, row["name"])
    return parts[-1] if norm(lead) == norm(parts[-1]) else ""


def distinct(eligible, preferred):
    """Merge labels only with supporting evidence from the actual result set."""
    grouped = {}
    for row, item in eligible:
        key = norm(item["author"])
        grouped.setdefault(key, []).append((row, item))

    # With an ISBN in common, retain the best readable name for the edition.
    # Two different books with the same title must remain different options.
    def rank(pair):
        key, entries = pair
        return (
            key != norm(preferred),
            not any(isbn13(r.get("isbn", "")) for r, _ in entries),
        )

    seen = set()
    for _, entries in sorted(grouped.items(), key=rank):
        codes = {isbn13(r.get("isbn", "")) for r, _ in entries} - {""}
        if codes and codes.issubset(seen):
            continue
        seen.update(codes)
        yield entries[0][1]
