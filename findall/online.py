"""Bounded read-only online book sources. Only provider-owned links leave this module."""

import os
import re
import threading
import time
from urllib.parse import quote, urlsplit

import requests

from . import sources
from .engine import isbn13, norm

UA = {
    "User-Agent": "FindAllBooks/0.2 (personal bibliographic lookup; 1 research server)"
}


def read_json(url, params):
    proxy = os.environ.get("BOOKS_PROXY")
    kwargs = {"proxies": {"https": proxy}} if proxy else {}
    with requests.get(
        url, params=params, timeout=(5, 7), headers=UA, stream=True, **kwargs
    ) as resp:
        resp.raise_for_status()
        mime = resp.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        # Apple serves JSON with a JavaScript MIME type. Still parse strict JSON.
        apple = urlsplit(resp.url).hostname == "itunes.apple.com"
        if mime not in (
            "application/json",
            "application/ld+json",
            "text/json",
        ) and not (apple and mime == "text/javascript"):
            raise sources.Unavailable("not_json")
        chunks = bytearray()
        for buf in resp.iter_content(32768):
            chunks.extend(buf)
            if len(chunks) > 2_000_000:
                raise sources.Unavailable("too_large")
        import json

        return json.loads(chunks)


def same_title(a, b):
    """Exact, subtitle, or disambiguated title. Avoid false prefix matches."""

    def keys(x):
        simple = re.sub(
            r"\s*[（(](?:小说|小說|书籍|novel|book|小説|[^(]{1,25} novel)[)）]$",
            "",
            x,
            flags=re.IGNORECASE,
        )
        return {norm(simple), norm(re.split(r"[:：]| [—–] ", simple)[0])} - {""}

    return bool(keys(a) & keys(b))


def record(label, title, note, ref, kind="catalog", **extra):
    if not title or len(title) > 240 or urlsplit(ref).scheme != "https":
        return None
    return dict(
        source=label,
        title=title,
        note=str(note)[:260],
        ref=ref,
        id=ref,
        kind=kind,
        **extra,
    )


def open_library(p):
    query = p.get("original") or p["title"]
    args = {
        "limit": 5,
        "fields": "key,title,author_name,first_publish_year,language,edition_count",
    }
    if p.get("isbn"):
        args["q"] = "isbn:" + p["isbn"]
    else:
        args["title"] = query
    data = read_json("https://openlibrary.org/search.json", args)
    out = []
    for d in data["docs"]:
        key = d.get("key", "")
        if not re.fullmatch(r"/works/OL\d+W", key):
            continue
        note = " · ".join(
            filter(
                None,
                [
                    ", ".join(d.get("author_name", [])[:2]),
                    str(d.get("first_publish_year", "")),
                ],
            )
        )
        out.append(
            record(
                "Open Library",
                d.get("title", ""),
                note,
                "https://openlibrary.org" + key,
                matched_isbn=p.get("isbn", ""),
            )
        )
    return out


def wd(p):
    title = (
        p["title"]
        if not p.get("original") or p.get("language") == "zh"
        else p["original"]
    )

    def http(url, params, headers, timeout):
        class Envelope:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return read_json(url, params)

        return Envelope()

    return [dict(x, kind="catalog") for x in sources.wiki(title, http=http)]


def commons(p):
    # Wikisource search results are source texts, not necessarily entire books.
    title = p["title"]
    lang = "zh" if re.search("[\u3400-\u9fff]", title) else "en"
    url = "https://" + lang + ".wikisource.org"
    data = read_json(
        url + "/w/api.php",
        dict(
            action="query",
            format="json",
            formatversion=2,
            redirects=1,
            converttitles=1,
            titles=title,
            prop="info",
            maxlag=30,
        ),
    )
    out = []
    for page in data["query"]["pages"]:
        if (
            page.get("missing")
            or page.get("invalid")
            or page.get("ns") != 0
            or not page.get("pageid")
        ):
            continue
        out.append(
            record(
                "维基文库",
                page["title"],
                "文库原文页，可能是目录或不同译本。",
                url + "/?curid=" + str(int(page["pageid"])),
                "text",
                source_query=title,
            )
        )
    return out


def gutenberg(p):
    title = p.get("original") or p["title"]
    data = read_json("https://gutendex.com/books/", dict(search=title))
    out = []
    for d in data["results"][:6]:
        if d.get("copyright") is not False:
            continue
        names = ", ".join(x["name"] for x in d.get("authors", [])[:2])
        formats = d.get("formats", {})
        fmt = [
            name
            for mime, name in [
                ("text/html", "在线"),
                ("application/epub+zip", "EPUB"),
                ("application/pdf", "PDF"),
            ]
            if mime in formats
        ]
        if not fmt:
            continue
        note = " · ".join(
            filter(None, [names, ", ".join(d.get("languages", [])), " / ".join(fmt)])
        )
        out.append(
            record(
                "Project Gutenberg",
                d["title"],
                note,
                "https://www.gutenberg.org/ebooks/" + str(int(d["id"])),
                "text",
                formats=fmt,
                languages=d.get("languages", []),
                author=names,
            )
        )
    return out


def crossref(p):
    title = p.get("original") or p["title"]
    data = read_json(
        "https://api.crossref.org/works",
        {
            "query.title": title,
            "filter": "type:book",
            "rows": 4,
            "select": "title,author,ISBN,publisher,DOI",
        },
    )
    out = []
    for d in data["message"]["items"]:
        if not d.get("title") or not re.fullmatch(r"10\.\d+/[^\s]+", d.get("DOI", "")):
            continue
        by = ", ".join(
            " ".join([a.get("given", ""), a.get("family", "")]).strip()
            for a in d.get("author", [])[:2]
        )
        note = " · ".join(filter(None, [by, d.get("publisher", "")]))
        isbns = [isbn13(n) for n in d.get("ISBN", []) if isbn13(n)]
        out.append(
            record(
                "Crossref",
                d["title"][0],
                note,
                "https://doi.org/" + quote(d["DOI"], safe="/"),
                isbns=isbns,
            )
        )
    return out


def itunes(p):
    title = p["title"]
    # Apple's catalog is a retail reference; never treat a listing as a readable file.
    data = read_json(
        "https://itunes.apple.com/search",
        {
            "term": title,
            "media": "ebook",
            "entity": "ebook",
            "country": "tw" if re.search("[\u3400-\u9fff]", title) else "us",
            "limit": 5,
        },
    )
    out = []
    for d in data["results"]:
        if not d.get("trackId") or not d.get("trackName"):
            continue
        out.append(
            record(
                "Apple Books",
                d["trackName"],
                d.get("artistName", "") + " · 商店书目，地区可用性另查",
                "https://books.apple.com/book/id" + str(int(d["trackId"])),
            )
        )
    return out


def parse_weread(page):
    from html import unescape

    items = []
    for block in re.findall(
        r'<li class="wr_bookList_item"[^>]*>(.*?)</li>', page, re.S
    )[:12]:

        def field(name):
            group = re.search(
                r'<p class="wr_bookList_item_' + name + r'"[^>]*>(.*?)</p>', block, re.S
            )
            return unescape(re.sub("<[^>]+>", "", group[1])).strip() if group else ""

        path = re.search(r'href="(/web/(?:reader|bookDetail)/[a-zA-Z0-9]+)"', block)
        author = field("author")
        if not path or not author:
            continue
        items.append(
            record(
                "微信读书",
                field("title"),
                author + " · 试读及购买条件以平台为准",
                "https://weread.qq.com" + path[1],
                "store",
                author=author,
            )
        )
    return items


def weread(p):
    # Read the public search page, retaining only book titles, authors and linked destinations.
    with requests.get(
        "https://weread.qq.com/web/search/books",
        params={"keyword": p["title"]},
        timeout=(3, 5),
        headers=UA,
        stream=True,
        allow_redirects=False,
    ) as r:
        r.raise_for_status()
        if r.status_code != 200 or "text/html" not in r.headers.get("Content-Type", ""):
            raise sources.Unavailable("page")
        data = bytearray()
        for buf in r.iter_content(16384):
            data.extend(buf)
            if (
                data.count(b'class="wr_bookList_item_title"') >= 9
                or b"</body>" in buf
                or len(data) > 700000
            ):
                break
        page = data.decode("utf-8", "replace")
        if "微信读书" not in page:
            raise sources.Unavailable("page_changed")
    return parse_weread(page)


SOURCES = {
    "微信读书": weread,
    "开放书库": open_library,
    "维基数据": wd,
    "维基文库": commons,
    "古登堡计划": gutenberg,
    "出版登记": crossref,
    "电子书目录": itunes,
}


def collection_of(title, query):
    """Recognize set labels without accepting sequels or fan-fiction subtitles."""
    if not norm(query):
        return False
    bare = re.sub(
        r"[（(](?:(?:增补版|修订版)[· ]?)?(?:套装)?[共全][一二三四五六七八九十百零0-9]+[册卷部][）)]$",
        "",
        title,
    )
    target = norm(query)
    return (bare != title and norm(bare) == target) or norm(bare) in {
        target + x for x in ("全集", "三部曲", "合订本")
    }


def eligible(plan, hit):
    if not hit:
        return False
    num = plan.get("isbn")
    if num:
        return hit.get("matched_isbn") == num or num in hit.get("isbns", [])
    if hit.get("source") == "微信读书":
        if plan.get("by_author"):
            from .choices import clean_author

            return bool(plan.get("title")) and norm(
                clean_author(hit.get("author", ""))
            ) == norm(plan["title"])
        name = hit["title"]
        # "三体" and "三体：史上最称职的面壁者" are different authors.
        key = re.sub(
            r"（(?:全[^）]{1,8}册|第.{1,3}版|精装版|修订版|纪念版|珍藏版|未删节版|(?:同名)?(?:影视|电视剧|电影|网剧)原著(?:小说)?)）$",
            "",
            name,
        )
        # A short, exact title still collides across authors.
        if re.fullmatch("[一-鿿]{2,4}", plan["author"]) and norm(
            plan["author"]
        ) not in norm(hit["author"]):
            return False
        if collection_of(name, plan["title"]):
            return not plan.get("author") or norm(plan["author"]) in norm(hit["author"])
        if key != name or norm(key) != norm(plan["title"]):
            if not plan.get("author") or norm(plan["author"]) not in norm(
                hit["author"]
            ):
                return False
            if key != name:
                key = re.sub("全集$", "", key)
            return same_title(plan["title"], key)
    match = [hit["title"]] + hit.get("aliases", [])
    if hit.get("source_query"):
        match.append(hit["source_query"])
    return any(
        same_title(t, x)
        for t in [plan["title"], plan.get("original", "")]
        if t
        for x in match
    )


class Online:
    def __init__(self, engine):
        from concurrent.futures import ThreadPoolExecutor

        self.engine = engine
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="catalog")
        self.domestic = ThreadPoolExecutor(1, thread_name_prefix="weread")
        self.locks = {k: threading.Lock() for k in SOURCES}
        self.after = {}

    def get(self, name, plan):
        import json

        fields = dict(plan)
        if name != "微信读书":
            fields.pop("author", None)
        else:
            fields.pop("original", None)
        key = (
            ("books-v7:" if name == "微信读书" else "books-v6:")
            + name
            + ":"
            + json.dumps(fields, sort_keys=True)
        )

        def fetch():
            with self.locks[name]:
                if self.after.get(name, 0) > time.monotonic():
                    if self.after[name] - time.monotonic() > 1:
                        raise sources.Unavailable("backoff")
                    time.sleep(max(0, self.after[name] - time.monotonic()))
                try:
                    rows = [r for r in SOURCES[name](plan) if eligible(plan, r)]
                    if name == "微信读书":
                        self.after[name] = time.monotonic() + 0.6
                    return rows
                except requests.HTTPError as e:
                    if e.response.status_code in (429, 503):
                        self.after[name] = time.monotonic() + max(
                            60,
                            int(e.response.headers.get("Retry-After", "60"))
                            if e.response.headers.get("Retry-After", "").isdigit()
                            else 60,
                        )
                    raise

        return self.engine.cache.get(key, fetch, ttl=6 * 3600)
