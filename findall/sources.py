"""Public metadata adapters. No account, cookies or file download required."""

import csv
import re
import threading
import time
import unicodedata
from urllib.parse import urlsplit
import requests

UA = {
    "User-Agent": "FindAllBookPrototype/0.1 (single-user local book metadata evaluation)"
}
WIKI = "https://www.wikidata.org/w/api.php"
DOAB = "https://memo.doabooks.org/file/oapen/DOAB_KBART_books.tsv"
D2L = "https://zh.d2l.ai/"
BOOK = re.compile(
    r"\b(?:novel|book|novella|anthology|textbook|memoir|monograph|short story|nonfiction)\b|著作|著書|书籍|書籍|小說|小说|专著|作品集",
    re.I,
)
NONBOOK = re.compile(
    r"\b(?:fictional character|protagonist|film adaptation|based on (?:the |a )?novel|television series|video game)\b|虚构人物|虛構人物|小說角色|小说角色|改编电影",
    re.I,
)
SPACE = threading.Lock()
_next = 0.0


class Unavailable(Exception):
    pass


def norm(text):
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum()
    )


def request_text(raw):
    """Remove leading request words, keeping title, author and all constraints."""
    value = raw.strip()
    # A literal title in brackets can itself start with 找/下载/想看.
    return re.sub(
        r"^(?:(?:麻烦|请)?(?:帮忙|帮我|给我)?(?:找|搜|查找|搜索|下载)(?:一下)?(?:一本|本|书)?|(?:我)?想(?:看|读)(?:一本|本)?)\s*[:：]?\s*(?=《|.{2,})",
        "",
        value,
        count=1,
    )


def title_only(raw):
    """Keep the full query for ranking. Strip only a likely author for recall."""
    explicit = re.findall("《([^《》]+)》", raw)
    if len(explicit) == 1:
        return explicit[0].strip()
    s = request_text(raw).strip("《》 ")
    if re.search("[\u3400-\u9fff]", s):
        s = re.sub(r"\s+[\u3400-\u9fff·]{2,12}$", "", s)
    return s.strip()


def wiki(title, http=requests.get):
    global _next
    lang = "zh" if re.search("[\u3400-\u9fff]", title) else "en"
    with SPACE:
        if _next - time.monotonic() > 4:
            raise Unavailable("upstream_backoff")
        time.sleep(max(0, _next - time.monotonic()))
        try:
            r = http(
                WIKI,
                params={
                    "action": "wbsearchentities",
                    "search": title,
                    "language": lang,
                    "uselang": lang,
                    "format": "json",
                    "type": "item",
                    "limit": 10,
                    "maxlag": 30,
                },
                headers=UA,
                timeout=(3, 5),
            )
            if r.status_code in (429, 503):
                _next = time.monotonic() + max(
                    30, int(r.headers.get("Retry-After", "60"))
                )
                raise Unavailable("rate_limited")
            r.raise_for_status()
            payload = r.json()
            if not isinstance(payload, dict) or not isinstance(
                payload.get("search"), list
            ):
                code = (
                    payload.get("error", {}).get("code")
                    if isinstance(payload, dict)
                    else ""
                )
                if code == "maxlag":
                    _next = time.monotonic() + 30
                raise Unavailable(code or "invalid_response")
        finally:
            _next = max(_next, time.monotonic() + 1.1)
    out = []
    for hit in payload["search"]:
        qid = hit.get("id", "")
        desc = hit.get("description", "")
        label = hit.get("label", "")
        if (
            not re.fullmatch("Q[0-9]+", qid)
            or not label
            or not BOOK.search(desc)
            or NONBOOK.search(desc)
        ):
            continue
        out.append(
            {
                "title": label,
                "note": desc,
                "ref": "https://www.wikidata.org/wiki/" + qid,
                "source": "Wikidata",
                "id": qid,
                "aliases": [hit.get("match", {}).get("text", "")],
            }
        )
    return out


def doab_sample(limit=150):
    """Read a bounded prefix of the official CC0 catalog. Only complete records."""
    with requests.get(DOAB, stream=True, headers=UA, timeout=(10, 25)) as r:
        r.raise_for_status()
        reader = csv.DictReader(
            (s.decode("utf-8-sig") for s in r.iter_lines(8192)),
            delimiter="\t",
            quoting=csv.QUOTE_NONE,
        )
        return parse_doab(reader, limit)


def parse_doab(reader, limit):
    out = []
    for row in reader:
        title = row.get("publication_title", "").strip()
        handle = row.get("title_id", "")
        if not (
            title
            and re.fullmatch(r"20\.500\.12854/\d+", handle)
            and row.get("access_type") == "F"
        ):
            continue
        out.append(
            {
                "title": title,
                "source": "DOAB",
                "id": handle,
                "ref": "https://doi.org/" + row["doi_identifier"]
                if re.fullmatch(r"10\.\d+/[\w./-]+", row.get("doi_identifier") or "")
                else "https://directory.doabooks.org/handle/" + handle,
                "note": " · ".join(
                    filter(
                        None,
                        [
                            row.get("first_author") or row.get("first_editor"),
                            row.get("publisher_name"),
                            row.get("date_monograph_published_print"),
                        ],
                    )
                ),
                "isbn": row.get("print_identifier", ""),
                "license": row.get("notes", "")[:160],
            }
        )
        if len(out) >= limit:
            break
    return out


def check_reading():
    with requests.get(D2L, headers=UA, timeout=(5, 9)) as r:
        r.raise_for_status()
        page = r.content.decode("utf-8", "replace")
        if (
            urlsplit(r.url).hostname != "zh.d2l.ai"
            or "动手学深度学习" not in page
            or not re.search(r'href=["\'](?:\./)?pdf/[^"\']+\.pdf["\']', page)
        ):
            raise Unavailable("page_changed")
    result = {
        "source": "作者官网",
        "title": "动手学深度学习",
        "ref": D2L,
        "checked": int(time.time()),
    }
    # Check a short header from the publisher, not the complete file.
    path = "pdf/Dive-into-Deep-Learning-pytorch.pdf"
    if path in page:
        try:
            with requests.get(
                D2L + path,
                headers={**UA, "Range": "bytes=0-7"},
                stream=True,
                allow_redirects=False,
                timeout=(3, 5),
            ) as pdf:
                if (
                    pdf.status_code in (200, 206)
                    and pdf.headers.get("Content-Type", "").startswith(
                        "application/pdf"
                    )
                    and next(pdf.iter_content(8), b"").startswith(b"%PDF-")
                ):
                    result["note"] = "官网 PDF 链接与文件头已核验，未下载全文。"
                    result["pdf_header"] = True
                    result["range"] = pdf.headers.get("Content-Range", "")
        except requests.RequestException:
            pass
    return result
