"""Build a read-only title index from Project Gutenberg's official metadata feed."""

import csv
import gzip
import os
import re
import sqlite3
from pathlib import Path
from xml.etree import ElementTree as ET

import requests

from .sources import norm

CACHE = Path(os.getenv("FIND_BOOK_DATA", str(Path.home() / ".cache" / "find-book")))
INDEX = CACHE / "gutenberg.sqlite3"
FEED = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz"


def build(src, dest=INDEX, minimum=50000):
    temp = dest.with_suffix(".staging")
    db = sqlite3.connect(temp)
    try:
        db.execute("DROP TABLE IF EXISTS titles")
        db.execute(
            "CREATE TABLE titles(id INTEGER PRIMARY KEY, term TEXT, title TEXT, authors TEXT, lang TEXT)"
        )
        with gzip.open(src, "rt", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                title = " ".join(r["Title"].split())
                if (
                    not title
                    or len(title) > 240
                    or r["Type"] != "Text"
                    or not r["Text#"].isdigit()
                ):
                    continue
                term = norm(re.split(r"[:：]|; [Oo]r,| — ", title)[0])
                if not term:
                    continue
                db.execute(
                    "INSERT INTO titles VALUES(?,?,?,?,?)",
                    (
                        int(r["Text#"]),
                        term,
                        title,
                        r["Authors"][:160],
                        r["Language"][:25],
                    ),
                )
        size = db.execute("SELECT COUNT(*) FROM titles").fetchone()[0]
        if size < minimum:
            raise ValueError("Incomplete book index")
        db.execute("CREATE INDEX lookup ON titles(term)")
        db.commit()
    finally:
        db.close()
    temp.replace(dest)
    return size


def lookup(plan, path=INDEX):
    if plan.get("isbn") or not path.is_file():
        return []
    words = [norm(q) for q in (plan["title"], plan.get("original", "")) if q]
    if not words:
        return []
    # An initial "The" sometimes belongs to the search phrase only.
    short = re.sub(r"^The\s+", "", plan["title"], flags=re.I)
    if plan.get("author") and len(norm(short)) >= 8 and short != plan["title"]:
        words.append(norm(short))
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT id,title,authors,lang FROM titles WHERE term IN (?, ?, ?) "
            "ORDER BY term != ?,id LIMIT 14",
            (words + [words[0]] * (3 - len(words)) + [words[0]]),
        ).fetchall()
    finally:
        db.close()
    records = []
    for number, title, authors, lang in rows:
        # A subtitle or a different language must be shown as such.
        if norm(title) not in words and not any(
            norm(title).startswith(word) and len(word) >= 6 for word in words
        ):
            continue
        ref = "https://www.gutenberg.org/ebooks/" + str(number)
        records.append(
            dict(
                id=ref,
                ref=ref,
                title=title,
                kind="text",
                source="Project Gutenberg",
                catalog_id=number,
                author=authors,
                languages=lang.split(", "),
                note=" · ".join(
                    filter(None, [authors, lang, "官方书目索引，阅读与格式以原站为准"])
                ),
            )
        )
    return records[:3]


def validate_record(data, book):
    """Gate private trial typesetting on a matching PG record, including US status."""
    ns = {
        "pg": "http://www.gutenberg.org/2009/pgterms/",
        "dc": "http://purl.org/dc/terms/",
        "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    }
    try:
        node = ET.fromstring(data).find("pg:ebook", ns)
    except ET.ParseError as exc:
        raise ValueError("Invalid catalog record") from exc
    if node is None or node.get("{%s}about" % ns["rdf"]) != f"ebooks/{book['number']}":
        raise ValueError("Wrong book identifier")
    creator = node.findtext("dc:creator//pg:name", "", ns)
    if (
        node.findtext("dc:rights", "", ns).strip() != "Public domain in the USA."
        or norm(node.findtext("dc:title", "", ns)) != norm(book["title"])
        or [v.text for v in node.findall("dc:language//rdf:value", ns)]
        != [book["lang"]]
        or not norm(creator)
        or not norm(book["author"]).startswith(norm(creator))
    ):
        raise ValueError("Unconfirmed catalog edition")


def fetch(number, ext, limit):
    if not re.fullmatch(r"[1-9][0-9]{0,6}", str(number)) or ext not in ("rdf", "txt"):
        raise ValueError("Invalid book record")
    url = f"https://www.gutenberg.org/cache/epub/{number}/pg{number}.{ext}"
    proxy = os.environ.get("BOOKS_PROXY")
    with requests.get(
        url,
        headers={"User-Agent": "FindAllBooks/0.2 (private reading trial)"},
        timeout=(4, 10),
        stream=True,
        allow_redirects=False,
        proxies={"https": proxy} if proxy else {},
    ) as response:
        if response.status_code != 200:
            raise ValueError("Book source unavailable")
        data = bytearray()
        for part in response.iter_content(65536):
            data.extend(part)
            if len(data) > limit:
                raise ValueError("Too large")
        return bytes(data)


def public_text(book):
    number = book["number"]
    validate_record(fetch(number, "rdf", 512_000), book)
    raw = fetch(number, "txt", 8_000_000)
    header = raw[:4096].split(b"*** START OF")[0].decode("utf-8-sig", "replace")
    if not re.search(rf"\[ebook\s+#0*{number}\]", header, re.I):
        raise ValueError("Unconfirmed text identifier")
    return raw


if __name__ == "__main__":
    print(build(CACHE / "pg_catalog.csv.gz"), "indexed text records")
