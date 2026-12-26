"""Private LibGen adapter. Only opaque file identities cross the catalogue boundary."""

import hashlib
import os
import re
from time import monotonic
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .engine import NUM, isbn13
from .online import UA

BASE = "https://libgen.li"
MAX_SIZE = 181_000_000
DIGEST = re.compile(r"[0-9a-f]{32}")
# Explicit book pages only. No reader query, credentials or redirects to the mirror.
MIRROR_BOOK = re.compile(
    r"https://annas-archive\.(?:is|mx)/books/([0-9]{1,12}(?:-[a-zA-Z0-9-]{1,126})?)/?(?:[?#]\S*)?",
    re.I,
)
ANNA_LINK = re.compile(
    r"https?://(?:[a-z]{2,3}\.)?annas-archive\.(?:org|gs|li|gd|pk|gl|se|is|pm|in|vg)/md5/([a-f0-9]{32})/?(?:[?#]\S*)?",
    re.I,
)


def search_params(title):
    """Use the provider's book and fiction file search, without comics or articles."""
    if not isbn13(title) and '"' not in title:
        title = '"' + title + '"'
    return {
        "req": title,
        "columns[]": ["t", "a", "i"],
        "objects[]": "f",
        "topics[]": ["l", "f"],
        "filesuns": "all",
        "curtab": "f",
        "gmode": "1",
    }


def credit(name):
    name = re.sub(r"\s*\(author\)$", "", name, flags=re.I).strip()
    name = re.sub(r"\s*\[\d{4}[-–][\d. ]*\]$", "", name).rstrip(" &")
    reverse = re.fullmatch(r"([A-Za-z'’-]+),\s*([A-Za-z'’.\- ]+)", name)
    return f"{reverse[2]} {reverse[1]}" if reverse else name


def parse_row(cells):
    """Keep the edition for display. Only a first-party file link can identify bytes."""
    links = cells[0].select("a[href]")
    heading = next(
        (
            a
            for a in links
            if re.fullmatch(r"/?edition\.php\?id=\d+", a["href"])
            and a.get_text(strip=True)
            and not a.get_text(strip=True).startswith("#")
        ),
        None,
    )
    digest = ""
    for a in [*cells[8].select("a[href]"), *links]:
        try:
            url = urlsplit(urljoin(BASE, a["href"]))
        except ValueError:
            continue
        if (url.scheme, url.netloc, url.path) != ("https", "libgen.li", "/ads.php"):
            continue
        values = parse_qs(url.query).get("md5", [])
        if len(values) == 1 and DIGEST.fullmatch(values[0].lower()):
            digest = values[0].lower()
            if heading is None:
                heading = next((x for x in links if x is a), None)
            break
    if not heading:
        return
    name = heading.get_text(" ", strip=True)
    ext = cells[7].get_text(strip=True).upper()
    if not 1 <= len(name) <= 240 or ext not in ("EPUB", "PDF"):
        return
    codes = " ".join(a.get_text(" ", strip=True) for a in links if a is not heading)
    by = cells[1].get_text(" ", strip=True)
    return dict(
        name=name,
        url=BASE + "/file.php?md5=" + digest
        if digest
        else urljoin(BASE, heading["href"]),
        authors=[credit(x)[:90] for x in re.split("[;；]", by)[:3] if x.strip()],
        isbn=next((isbn13(m[0]) for m in NUM.finditer(codes) if isbn13(m[0])), ""),
        year=cells[3].get_text(strip=True)[:4],
        language=cells[4].get_text(strip=True)[:40],
        extension=ext,
        libgen_md5=digest,
    )


class Failure(Exception):
    """The caller only receives a fixed reason. Never expose signed URLs."""


class Transient(Failure):
    """Eligible for a single bounded recheck of an unmetered transfer."""


def session():
    s = requests.Session()
    s.trust_env = False
    s.headers.update(UA)
    if os.getenv("BOOKS_PROXY"):
        s.proxies = {"https": os.environ["BOOKS_PROXY"]}
    return s


def read(response, deadline, limit, progress=None):
    if response.status_code == 429:
        raise Failure("limited")
    if response.status_code in (404, 410):
        raise Failure("missing")
    if response.status_code in (500, 502, 503, 504) and not response.headers.get(
        "Retry-After"
    ):
        raise Transient("error")
    if response.status_code != 200:
        raise Failure("error")
    size = response.headers.get("Content-Length", "")
    if size.isdigit() and int(size) > limit:
        raise Failure("too_large" if limit == MAX_SIZE else "invalid_file")
    data = bytearray()
    for chunk in response.iter_content(65536):
        if monotonic() > deadline:
            raise Failure("timeout")
        if len(data) + len(chunk) > limit:
            raise Failure("too_large" if limit == MAX_SIZE else "invalid_file")
        data.extend(chunk)
        if progress:
            progress(len(data))
    return data


def mirror_metadata(doc, slug):
    """Treat all third-party fields as untrusted suggestions, including ISBN."""
    fields = {}
    for tr in doc.select("tr"):
        cells = tr.find_all("td", recursive=False)
        if len(cells) == 2:
            name, value = (c.get_text(" ", strip=True) for c in cells)
            if name in ("Record ID", "Route key", "Title", "Author", "ISBN", "Format"):
                if name in fields and fields[name] != value:
                    raise Failure("catalog")
                fields[name] = value
    if (
        fields.get("Route key") != slug
        or fields.get("Record ID") != slug.split("-", 1)[0]
    ):
        raise Failure("catalog")
    title = fields.get("Title", "")
    author = credit(fields.get("Author", ""))
    fmt = fields.get("Format", "").upper()
    if (
        not title
        or not author
        or len(title) > 160
        or len(author) > 100
        or fmt not in ("PDF", "EPUB")
        or not (title + author).isprintable()
        or re.search(r"://|[<>]|^\s*-", title + " " + author)
        or NUM.search(title + " " + author)
    ):
        raise Failure("catalog")
    codes = {isbn13(m[0]) for m in NUM.finditer(fields.get("ISBN", ""))} - {""}
    if len(codes) > 1 or (fields.get("ISBN") and not codes):
        raise Failure("catalog")
    return dict(
        title=title,
        author=author,
        kind="mirror_record",
        source="第三方书目",
        edition=fmt,
        isbn=next(iter(codes), ""),
        ref="",
    )


def mirror_record(slug):
    if not re.fullmatch(r"[0-9]{1,12}(?:-[a-zA-Z0-9-]{1,126})?", slug):
        return None, "catalog"
    try:
        deadline = monotonic() + 14
        with (
            session() as s,
            s.get(
                "https://annas-archive.is/books/" + slug,
                timeout=(4, 9),
                stream=True,
                allow_redirects=False,
            ) as response,
        ):
            body = read(response, deadline, 1_000_000)
        doc = BeautifulSoup(body.decode("utf-8", "replace"), "html.parser")
        return mirror_metadata(doc, slug), "live"
    except Failure as e:
        return None, str(e)
    except requests.Timeout:
        return None, "timeout"
    except (requests.RequestException, ValueError):
        return None, "error"


def page(s, path, digest, deadline):
    if not DIGEST.fullmatch(digest):
        raise Failure("invalid_file")
    with s.get(
        BASE + path,
        params={"md5": digest},
        stream=True,
        timeout=(4, 9),
        allow_redirects=False,
    ) as response:
        body = read(response, deadline, 1_000_000)
    return BeautifulSoup(body.decode("utf-8", "replace"), "html.parser")


def file_record(doc, digest):
    """Resolve an old Anna identifier against LibGen without visiting the input URL."""
    info = doc.get_text(" ", strip=True)
    code = re.search(r"\bMD5:\s*([a-f0-9]{32})\b", info, re.I)
    sha = re.search(r"\bSHA256:\s*([a-f0-9]{64})\b", info, re.I)
    fmt = re.search(r"\bExtension:\s*([a-z0-9]+)\b", info, re.I)
    if not code or code[1].lower() != digest or not fmt:
        raise Failure("invalid_file")
    if fmt[1].upper() not in ("PDF", "EPUB"):
        raise Failure("missing")
    for a in doc.find_all("a", href=re.compile(r"^/?edition\.php\?id=\d+$")):
        label = a.get_text(" ", strip=True)
        match = re.match(
            r"^(?:\[[^]]*\]\s*)?([^{}]{1,180})\{([^{}]{1,120})\}\((\d{4})?", label
        )
        if match:
            return dict(
                name=match[1].strip(),
                authors=[credit(match[2])],
                extension=fmt[1].upper(),
                year=match[3] or "",
                url=BASE + "/file.php?md5=" + digest,
                libgen_md5=digest,
                libgen_sha256=sha[1].lower() if sha else "",
            )
    raise Failure("catalog")


def describe(digest):
    try:
        with session() as s:
            doc = page(s, "/file.php", digest, monotonic() + 14)
            return file_record(doc, digest), "live"
    except Failure as e:
        return None, str(e)
    except requests.Timeout:
        return None, "timeout"
    except (requests.RequestException, ValueError):
        return None, "error"


def checked_url(base, href, digest):
    """Only fetch the exact same file through the provider's HTTPS delivery hosts."""
    url = urlsplit(urljoin(base, href))
    params = parse_qs(url.query, keep_blank_values=True, max_num_fields=3)
    if (
        url.scheme != "https"
        or not re.fullmatch(r"(?:libgen\.li|cdn[0-9]{1,2}\.booksdl\.lc)", url.netloc)
        or url.path != "/get.php"
        or url.fragment
        or set(params) != {"key", "md5"}
        or params["md5"] != [digest]
        or len(params["key"]) != 1
        or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", params["key"][0])
    ):
        raise Failure("invalid_file")
    return url.geturl()


def retrieve(s, row, deadline, progress=None):
    digest = row["libgen_md5"]
    doc = page(s, "/ads.php", digest, deadline)
    link = doc.find("a", href=re.compile(r"^(?:https://libgen\.li)?/?get\.php\?"))
    if not link:
        raise Failure("error")
    url = checked_url(BASE, link["href"], digest)
    for _ in range(4):
        if monotonic() >= deadline:
            raise Failure("timeout")
        with s.get(
            url, stream=True, timeout=(5, 15), allow_redirects=False
        ) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                url = checked_url(url, response.headers.get("Location", ""), digest)
                continue
            if (
                response.status_code == 200
                and "html" in response.headers.get("Content-Type", "").lower()
            ):
                raise Failure("error")
            data = read(response, deadline, MAX_SIZE, progress)
        magic = {"PDF": b"%PDF-", "EPUB": b"PK\x03\x04"}.get(row["extension"])
        if not magic or len(data) <= 512 or not data.startswith(magic):
            raise Failure("invalid_file")
        if hashlib.md5(data, usedforsecurity=False).hexdigest() != digest:
            raise Failure("invalid_file")
        if (
            row.get("libgen_sha256")
            and hashlib.sha256(data).hexdigest() != row["libgen_sha256"]
        ):
            raise Failure("invalid_file")
        return data
    raise Failure("error")


def fetch(row, deadline, *, progress=None):
    try:
        with session() as s:
            return dict(status="live", data=retrieve(s, row, deadline, progress))
    except Transient as e:
        return dict(status=str(e), transient=True)
    except Failure as e:
        return dict(status=str(e))
    except requests.Timeout:
        return dict(status="timeout", transient=True)
    except requests.exceptions.SSLError:
        return dict(status="error")
    except (requests.ConnectionError, requests.exceptions.ChunkedEncodingError):
        return dict(status="error", transient=True)
    except (requests.RequestException, ValueError):
        return dict(status="error")
