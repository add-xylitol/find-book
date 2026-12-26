"""Read-only catalogue on both hosts. A job can request a book ID, never a URL or local path."""

from . import live
import errno, gzip, hashlib, hmac, json, re, shutil, tempfile, threading, time, uuid
from functools import lru_cache
from pathlib import Path
from queue import Queue, Empty
from . import chinese_books, classics, delivery, pg_catalog, publishers, recovery
from .engine import norm, FMT, NUM, EDITION, result

ROOT = pg_catalog.CACHE / "public-output"
MAX = 24000000
CACHE_LIMIT = 2_000_000_000
KEEP_FREE = 2_000_000_000
PROTECT_SECONDS = 86400
INDEX = pg_catalog.CACHE / "public-index.gz"
DIGEST = pg_catalog.CACHE / "public-worker.sha256"


@lru_cache(maxsize=1)
def index():
    books, keys = {}, {}
    for n in publishers.CATALOG:
        b = publishers.book(n)
        books[n] = (b["title"], b["author"], "en", b["display"])
    for n, classic in classics.CATALOG.items():
        title = classic["title"]
        books[n] = (title, classic["author"], "zh", title)
        for key in {norm(title), norm(classic.get("trad", title))}:
            keys.setdefault(key, []).append(n)
    for n, b in chinese_books.CATALOG.items():
        books[n] = (b["title"], b["author"], "zh", b["display"])
        for key in {
            norm(b["title"]),
            norm(b["display"]),
            norm(b["traditional"]),
            norm(b.get("short", b["title"])),
        }:
            keys.setdefault(key, []).append(n)
    try:
        with gzip.open(INDEX, "rt", encoding="utf-8") as f:
            rows = json.load(f)
    except (OSError, ValueError, EOFError):
        # The independent shelf is still usable without the PG metadata file.
        return books, keys
    for n, title, author, lang, label in rows:
        if type(n) is not int or n <= 0:
            continue
        books[n] = (title, author, lang, label)
        for key in {norm(label), norm(title)}:
            keys.setdefault(key, []).append(n)
    return books, keys


def book(n):
    if n in chinese_books.CATALOG:
        return dict(chinese_books.CATALOG[n])
    if n in publishers.CATALOG:
        return publishers.book(n)
    if n in classics.CATALOG:
        return classics.book(n)
    title, author, lang, label = index()[0][n]
    # Path-safe display name for the generated files.
    display = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", label).strip()[:100]
    return dict(
        number=n,
        title=title,
        author=author,
        lang=lang,
        display=display,
        ref=f"https://www.gutenberg.org/ebooks/{n}",
    )


def candidates(q, selected=None):
    specific = publishers.candidates(q, selected)
    if specific or (selected and selected.get("catalog_id") in publishers.CATALOG):
        return specific
    if (
        NUM.search(q)
        or EDITION.search(q)
        or re.search(
            "简体|繁体|影印|有声|出版社|译本|回本|注释|纸质|纸书|MOBI", q, re.I
        )
    ):
        return []
    if selected and selected.get("catalog_id") is not None:
        n = selected["catalog_id"]
        if n not in index()[0]:
            return []
        b = book(n)
        if (b["lang"] == "en" and re.search("中文|中译", q)) or (
            b["lang"] == "zh" and re.search("英文|英语", q)
        ):
            return []
        return [b]
    from .writers import BY

    term = delivery.requested_name(q)
    keys = index()[1]
    numbers = list(keys.get(term, ()))
    # A historical catalogue can credit a commentator where the existing
    # edition lists the original writer. Preserve the default for bare titles.
    # Explicit author queries and a selected catalogue ID remain accessible.
    if not selected and any(n in classics.CATALOG for n in numbers):
        numbers = [n for n in numbers if n not in chinese_books.CATALOG]
    if not numbers and re.search("[一-鿿]", q):
        numbers.extend(chinese_books.by_author().get(term, ()))
    if not numbers and re.search("[一-鿿]", q):
        for row in classics.CATALOG.values():
            author = row["author"]
            key = delivery.requested_name(q, author)
            if key != term and row["id"] in keys.get(key, ()):
                numbers.append(row["id"])
        for author, latin in BY.items():
            key = delivery.requested_name(q, author)
            if key != term and key in keys:
                numbers.extend(
                    n for n in keys[key] if book(n)["author"].startswith(latin)
                )
    # A named PG counterpart was checked against this specific edition, not
    # inferred by a fuzzy match on the title or by the language model.
    alternates = {
        classics.CATALOG[n].get("also_pg") for n in numbers if n in classics.CATALOG
    }
    # Several PG IDs often describe the very same translation/transcription.
    # Suppress those duplicates without losing genuine same-title authors.
    aliases = {index()[0][alt][1:] for alt in alternates if alt in index()[0]}
    numbers = [n for n in numbers if n < 0 or index()[0][n][1:] not in aliases]
    distinct = {}
    for n in numbers:
        b = book(n)
        if (b["lang"] == "en" and re.search("中文|中译", q)) or (
            b["lang"] == "zh" and re.search("英文|英语", q)
        ):
            continue
        if selected and (
            norm(selected["title"]) not in (norm(b["display"]), norm(b["title"]))
            or norm(selected.get("author", ""))
            not in (norm(display_author(b)), norm(b["author"]))
        ):
            continue
        distinct.setdefault(norm(display_author(b)), b)
    return list(distinct.values())[:5]


def editions(b):
    # A second catalogue number is safe only for the same work, author and language.
    yield b
    if b.get("publisher"):
        return
    if b.get("classic"):
        alt = classics.CATALOG[b["number"]].get("also_pg")
        if alt in index()[0]:
            other = book(alt)
            if other["lang"] == "zh" and norm(other["display"]) == norm(b["display"]):
                yield other
    for number in index()[1].get(norm(b["display"]), []):
        if number == b["number"] or (
            b.get("classic") and number not in chinese_books.CATALOG
        ):
            continue
        other = book(number)
        if (
            other["lang"] == b["lang"]
            and norm(display_author(other)) == norm(display_author(b))
            and norm(other["display"]) == norm(b["display"])
        ):
            yield other
            return


def preferred_editions(b, job, *, private=False):
    """Check all equivalent cached files before starting any network requests."""
    if (job.selected or {}).get("section"):
        # A page reference is meaningful only for its audited edition.
        return [b]
    candidates = list(editions(b))
    if len(candidates) < 2:
        return candidates

    def on_disk(edition):
        if private:
            return bool(delivery.cached_edition(edition, delivery.CACHE))
        return bool(cached(edition["number"]))

    return sorted(candidates, key=lambda edition: not on_disk(edition))


def similar(query):
    from .choices import near, STRICT, PAPER

    if (
        NUM.search(query)
        or STRICT.search(query)
        or EDITION.search(query)
        or PAPER.search(query)
    ):
        return []
    term = delivery.requested_name(query)
    if not 3 <= len(term) <= 44 or (term.isascii() and len(term) < 6):
        return []
    matches = {}
    for key, numbers in index()[1].items():
        if abs(len(key) - len(term)) > 1 or not near(term, key):
            continue
        b = book(numbers[0])
        if len(b["display"]) + len(b["author"]) > 162:
            continue
        if b["lang"] == "en" and re.search("中文|中译", query):
            continue
        if b["lang"] == "zh" and re.search("英文|英语", query):
            continue
        matches[norm(b["display"])] = item(b)
        if len(matches) == 3:
            break
    return list(matches.values())


def display_author(b):
    if b["lang"] == "zh":
        from .writers import BY

        for name, latin in BY.items():
            if b["author"] == latin or b["author"].startswith(latin + ", "):
                return name
    return b["author"]


def item(b):
    if b.get("publisher"):
        return publishers.item(b)
    author = display_author(b)
    return dict(
        title=b["display"],
        author=author,
        catalog_id=b["number"],
        kind="text",
        source=b.get("cn_source")
        or ("中文公开原文" if b.get("classic") else "Project Gutenberg"),
        ref=b["ref"],
        id=b["ref"],
        note=author
        + " · "
        + (
            "繁体原文"
            if b.get("repo")
            else "简体文字"
            if b.get("cn_source")
            else "中文原文"
            if b["lang"] == "zh"
            else "英文原文"
        )
        + " · 文字重排版",
    )


def resolve(key):
    if not re.fullmatch(r"[0-9a-f]{64}\.(?:pdf|epub)", key):
        return
    p = ROOT / key
    try:
        meta = json.loads((ROOT / (key + ".json")).read_text())
        if (
            meta["path"] == "/files/" + key
            and meta["bytes"] == p.stat().st_size
            and delivery.verified(p, p.stem)
        ):
            # File names are content-addressed. Only touch the sidecar,
            # preserving digest memoization and avoiding a write per Range.
            info = ROOT / (key + ".json")
            if time.time() - info.stat().st_mtime > 3600:
                try:
                    info.touch(exist_ok=True)
                except OSError:
                    pass
            return p, meta["name"]
    except (OSError, KeyError, ValueError, TypeError):
        pass


def cached(n):
    if live.ROLE:
        return None
    try:
        data = json.loads((ROOT / f"{n}.json").read_text())
        expected = {"PDF"} if n in publishers.CATALOG else {"PDF", "EPUB"}
        if len(data) != len(expected) or {f["format"] for f in data} != expected:
            return
        for f in data:
            name = book(n)["display"] + "." + f["format"].lower()
            if f["name"] != name or not f["path"].endswith(Path(name).suffix):
                return
            key = Path(f["path"]).name
            record = resolve(key)
            if (
                not record
                or record[1] != name
                or record[0].stat().st_size != f["bytes"]
                or f["path"] != "/files/" + key
            ):
                return
        return data
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        pass


def verify_package(n, epub):
    """Reject damaged or cross-wired worker responses before publishing either file."""
    from io import BytesIO
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile, BadZipFile

    b = book(n)
    try:
        with ZipFile(BytesIO(epub)) as z:
            if (
                len(z.namelist()) > 15000
                or sum(i.file_size for i in z.infolist()) > 45_000_000
                or z.read("mimetype").strip() != b"application/epub+zip"
                or z.testzip()
            ):
                raise ValueError("package")
            opf = (
                ET.fromstring(z.read("META-INF/container.xml"))
                .find(".//{*}rootfile")
                .get("full-path")
            )
            meta = ET.fromstring(z.read(opf))
            if (
                meta.findtext(".//{*}title") != b["display"]
                or meta.findtext(".//{*}creator") != b["author"]
                or meta.findtext(".//{*}language") != b["lang"]
                or not meta.findall(".//{*}itemref")
            ):
                raise ValueError("edition mismatch")
            if b.get("classic"):
                row = classics.CATALOG[n]
                signed = (
                    row.get("epub", {}).get("sha256")
                    == hashlib.sha256(epub).hexdigest()
                )
                if not signed and not (
                    "poetry" in row
                    and meta.findtext(".//{*}source")
                    == classics.reference(row, "poetry")
                ):
                    raise ValueError("unlisted original")
            elif meta.findtext(".//{*}source") != b["ref"]:
                raise ValueError("catalogue identifier")
    except (ET.ParseError, BadZipFile, KeyError, AttributeError, RuntimeError) as exc:
        raise ValueError("package") from exc


def reserve(incoming, size):
    """Rotate cold, newly generated public editions only, under Supply.lock.
    Files outside this folder and existing purchased or approved originals
    are never candidates. A malformed manifest fails closed.
    """
    items = list(ROOT.iterdir())
    needed = max(
        sum(p.lstat().st_size for p in items) + size - CACHE_LIMIT,
        KEEP_FREE + size - shutil.disk_usage(ROOT).free,
    )
    if needed <= 0:
        return
    from collections import Counter

    references = Counter()
    cold = []
    cutoff = time.time() - PROTECT_SECONDS
    for manifest in items:
        if not re.fullmatch(r"-?[0-9]+\.json", manifest.name):
            continue
        if manifest.is_symlink():
            raise ValueError("cache manifest")
        n = int(manifest.stem)
        files = json.loads(manifest.read_text())
        keys = []
        for f in files:
            path = f["path"]
            if not re.fullmatch(r"/files/[a-f0-9]{64}\.(?:epub|pdf)", path):
                raise ValueError("cache file")
            keys.append(path[7:])
        references.update(keys)
        if n == incoming or n not in chinese_books.CATALOG or len(keys) != 2:
            continue
        paths = [manifest] + [
            ROOT / (key + suffix) for key in keys for suffix in ("", ".json")
        ]
        if any(p.is_symlink() or not p.is_file() for p in paths):
            continue
        modified = max(p.stat().st_mtime for p in paths)
        if modified < cutoff:
            cold.append((modified, manifest, keys, paths))
    # Do not evict even a single book if doing so cannot make enough space.
    plan = []
    for _, manifest, keys, paths in sorted(cold):
        if any(references[k] != 1 for k in keys):
            continue
        needed -= sum(p.stat().st_size for p in paths)
        plan.extend(paths)
        if needed <= 0:
            break
    if needed > 0:
        raise OSError(errno.ENOSPC, "insufficient publishing capacity")
    for p in plan:
        p.unlink(missing_ok=True)


def store(n, body):
    # Short JSON header followed by a PDF and, for text editions, an EPUB.
    if not 0 < len(body) <= MAX:
        raise ValueError("size")
    header, sep, data = body.partition(b"\n")
    if not sep or len(header) > 1024:
        raise ValueError("header")
    h = json.loads(header)
    if (
        h["id"] != n
        or type(h["cut"]) is not int
        or type(h["pages"]) is not int
        or not 1 < h["pages"] <= 12000
    ):
        raise ValueError("id")
    if not 512 <= h["cut"] <= len(data):
        raise ValueError("cut")
    pdf, epub = data[: h["cut"]], data[h["cut"] :]
    if not pdf.startswith(b"%PDF-") or b"%%EOF" not in pdf[-200:]:
        raise ValueError("format")
    if hashlib.sha256(data).hexdigest() != h["digest"]:
        raise ValueError("digest")
    streams = [("pdf", pdf)]
    if n in publishers.CATALOG:
        # Only this independently catalogued, inspected edition can be PDF-only.
        b = book(n)
        if (
            epub
            or not 15 <= h["pages"] <= 8000
            or h.get("ref") != b["ref"]
            or h.get("isbn") != b["isbn"]
        ):
            raise ValueError("publisher identity")
    else:
        if not epub.startswith(b"PK\x03\x04") or len(epub) < 512:
            raise ValueError("format")
        verify_package(n, epub)
        streams.append(("epub", epub))
    if live.ROLE:
        return live.generated(streams, book(n)["display"], h["pages"])
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    reserve(n, len(body) + 8192)
    from .edition import publish

    files = []
    with tempfile.TemporaryDirectory(dir=ROOT) as d:
        for ext, raw in streams:
            p = Path(d) / ("book." + ext)
            p.write_bytes(raw)
            f = publish(
                p, book(n)["display"], ROOT, h["pages"] if ext == "pdf" else None
            )
            (ROOT / (Path(f["path"]).name + ".json")).write_text(json.dumps(f))
            files.append(f)
        p = Path(d) / "manifest"
        p.write_text(json.dumps(files))
        p.replace(ROOT / f"{n}.json")
    return files


class Supply:
    def __init__(self):
        self.lock = threading.Lock()
        self.queue = Queue(5)
        self.pending = {}
        self.seen = -100.0
        self.backoff = {}

    def poll(self, seconds=5):
        self.seen = time.monotonic()
        # A single outbound worker requests jobs sequentially. A new poll without
        # completion means it lost the prior response, crashed or dropped the upload.
        with self.lock:
            for n, t in self.pending.items():
                if not t["claimed"] or t["event"].is_set() or self.seen - t["sent"] < 6:
                    continue
                if t["tries"] >= 3:
                    t["reason"] = "timeout"
                    t["event"].set()
                    continue
                t.update(ticket=uuid.uuid4().hex, sent=self.seen, tries=t["tries"] + 1)
                return {"ticket": t["ticket"], "id": n}
        try:
            n = self.queue.get(timeout=seconds)
        except Empty:
            return {}
        with self.lock:
            task = self.pending.get(n)
            if task and not task["claimed"]:
                task.update(claimed=True, sent=time.monotonic(), tries=1)
                return {"ticket": task["ticket"], "id": n}
        return {}

    def complete(self, ticket, body):
        with self.lock:
            pair = next(
                (
                    (n, t)
                    for n, t in self.pending.items()
                    if t["ticket"] == ticket
                    and t["claimed"]
                    and not t["event"].is_set()
                ),
                None,
            )
            if not pair:
                return False
            n, t = pair
            try:
                if body.startswith(b"failed:"):
                    reason = (
                        body[7:].decode("ascii", "replace") if len(body) <= 24 else ""
                    )
                    t["reason"] = (
                        reason if reason in recovery.WORKER_ISSUES else "error"
                    )
                elif body != b"failed":
                    t["files"] = store(n, body)
            except (TypeError, KeyError, ValueError, OSError) as exc:
                # This upload has already failed validation. Acknowledge once
                # so the worker will not re-upload the same broken payload.
                t["reason"] = recovery.classify(
                    exc, "error" if isinstance(exc, OSError) else "invalid_file"
                )
            finally:
                if not t.get("files"):
                    reason = t.get("reason", "busy")
                    self.backoff[n] = (time.monotonic() + 60, reason)
                t["event"].set()
            return True

    def get(self, n, timeout=95):
        with self.lock:
            t = self.pending.get(n)
            if not t:
                existing = cached(n)
                if existing:
                    return existing, "cache"
                if time.monotonic() - self.seen > 48:
                    return None, "offline"
                until, reason = self.backoff.get(n, (0, "busy"))
                if until > time.monotonic():
                    return None, reason
                self.backoff.pop(n, None)
                if self.queue.full():
                    return None, "busy"
                t = {
                    "ticket": uuid.uuid4().hex,
                    "event": threading.Event(),
                    "claimed": False,
                }
                self.pending[n] = t
                self.queue.put_nowait(n)
            t["waiting"] = t.get("waiting", 0) + 1
        ok = t["event"].wait(timeout)
        with self.lock:
            t["waiting"] -= 1
            if not t["waiting"] and self.pending.get(n) is t:
                self.pending.pop(n, None)
        return t.get("files"), (
            "live" if t.get("files") else t.get("reason", "error") if ok else "timeout"
        )


supply = Supply()


def handle(handler):
    try:
        secret = handler.headers.get("X-Catalog-Worker", "")
        if (
            not re.fullmatch("[a-f0-9]{64}", secret)
            or handler.headers.get("Origin")
            or not DIGEST.is_file()
            or not hmac.compare_digest(
                hashlib.sha256(secret.encode()).hexdigest(), DIGEST.read_text().strip()
            )
        ):
            return handler.send_data({}, 404)
        if handler.path.startswith("/catalog/search-"):
            from . import shared_search

            return shared_search.handle(handler)
        if handler.path == "/catalog/next":
            return handler.send_data(supply.poll())
        if handler.path in ("/catalog/intent-next", "/catalog/intent-done"):
            from . import intent_relay

            return intent_relay.handle(handler)
        length = int(handler.headers.get("Content-Length", 0))
        if not 0 < length <= MAX:
            return handler.send_data({}, 413)
        handler.connection.settimeout(60)
        data = handler.rfile.read(length)
        if len(data) != length:
            raise ValueError("size")
        return handler.send_data(
            {"accepted": supply.complete(handler.headers.get("X-Book-Ticket"), data)}
        )
    except (ValueError, KeyError, TypeError, OSError):
        return handler.send_data({}, 400)


def fetch(job, q, b):
    n = b["number"]
    files = cached(n)
    via = "cache"
    if not files:
        job.emit(
            "acquire",
            "获取出版社原版 PDF"
            if b.get("publisher")
            else "核对公开版本，获取正文并生成 PDF 和 EPUB",
        )
        # All equivalent editions share one wait budget. A second lookup
        # must never add another 95 seconds to the first one's deadline.
        if not hasattr(job, "_supply_until"):
            job._supply_until = time.monotonic() + 95
            files, via = supply.get(n)
        else:
            remaining = job._supply_until - time.monotonic()
            files, via = (
                supply.get(n, remaining) if remaining > 0 else (None, "timeout")
            )
    job.emit(
        "source",
        b.get("cn_source")
        or b.get("publisher")
        or ("中文公开原文" if b.get("classic") else "公开原文"),
        via=via,
        count=int(bool(files)),
    )
    if not files:
        job.metrics["public_issue"] = via
        return
    job.emit("validated", "已校验文件的内容摘要")
    fmt = FMT.search(q)
    if fmt:
        files = sorted(files, key=lambda f: f["format"] != fmt[0].upper())
    job.metrics["file_origin"] = via
    return result(
        "download",
        "原版 PDF 已备好，点击下载。"
        if len(files) == 1
        else "已备好两种格式，任选一种下载。",
        [dict(item(b), files=files)],
    )
