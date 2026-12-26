"""Private bibliographic fallback. Catalogue links and verified files are separate."""

from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path
from queue import Queue, Empty, Full
from threading import Event, Lock, RLock
from time import monotonic
from uuid import uuid4
import os
import re
import requests

from . import archive_files
from .engine import EDITION, FMT, NUM, isbn13, norm
from .online import UA
from .ops import book_client

ANNA = "安娜档案"
ZLIB = "Z-Library"
LIBGEN = "LibGen"
ORIGIN = {ANNA: "https://annas-archive.gd", LIBGEN: archive_files.BASE}


class Relay:
    """Only the paired MacBook can claim a pending title and submit filtered metadata."""

    def __init__(self):
        self.queue = Queue(8)
        self.lock = Lock()
        self.pending = {}
        self.seen = -100.0

    def poll(self, seconds=16):
        self.seen = monotonic()
        end = self.seen + seconds
        while monotonic() < end:
            try:
                token = self.queue.get(timeout=max(0, end - monotonic()))
            except Empty:
                break
            with self.lock:
                if token in self.pending:
                    self.pending[token]["claimed"] = True
                    return {
                        "id": token,
                        "q": self.pending[token]["title"],
                        **self.pending[token]["args"],
                    }
        return {}

    def complete(self, body):
        token = body.get("id")
        if not isinstance(token, str):
            return False
        with self.lock:
            task = self.pending.get(token)
            if not task or not task.get("claimed") or task["event"].is_set():
                return False
            state = body.get("status")
            if state == "live" and task["args"]:
                return False
            if state not in (
                "live",
                "busy",
                "login",
                "limited",
                "offline",
                "timeout",
                "stalled",
                "too_large",
                "error",
            ):
                return False
            task["response"] = dict(
                status=state,
                rows=book_client.clean(body.get("rows", [])) if state == "live" else [],
            )
            task["event"].set()
            return True

    def receive(self, token, data=None):
        with self.lock:
            task = self.pending.get(token)
            if (
                not task
                or not task.get("claimed")
                or not task["args"]
                or task["event"].is_set()
            ):
                return False
            if data is not None:
                task["response"] = {"status": "live", "data": data}
                task["event"].set()
            return True

    def request(self, title, timeout=30, **args):
        if monotonic() - self.seen > 38 or self.queue.full():
            return dict(status="offline", rows=[])
        token = uuid4().hex
        task = dict(title=title, event=Event(), args=args)
        with self.lock:
            self.pending[token] = task
        try:
            try:
                self.queue.put_nowait(token)
            except Full:
                return dict(status="offline", rows=[])
            task["event"].wait(timeout)
            return task.get("response", dict(status="timeout", rows=[]))
        finally:
            with self.lock:
                self.pending.pop(token, None)


def parse_public(name, raw):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(raw, "html.parser")
    if soup.title and re.search(
        r"captcha|verifying your browser|checking your browser|just a moment|access denied",
        soup.title.get_text(),
        re.I,
    ):
        raise ValueError("challenge")
    rows = []
    if name == ANNA:
        for link in soup.find_all("a", href=re.compile(r"^/md5/[a-f0-9]{32}$"))[:80]:
            title = link.get_text(" ", strip=True)
            if not title:
                continue
            box = link.find_parent("div") or link
            for parent in list(box.parents)[:3]:
                if re.search(r"\b(?:pdf|epub)\b", box.get_text(" ", strip=True), re.I):
                    break
                if (
                    parent.name in ("body", "html")
                    or len({a["href"] for a in parent.select('a[href^="/md5/"]')}) != 1
                ):
                    break
                box = parent
            info = box.get_text(" ", strip=True)
            fmt = re.search(r"\b(?:pdf|epub)\b", info, re.I)
            if fmt:
                rows.append(
                    dict(
                        name=title,
                        url=ORIGIN[name] + link["href"],
                        extension=fmt[0].upper(),
                        authors=[],
                        isbn=next(
                            (isbn13(m[0]) for m in NUM.finditer(info) if isbn13(m[0])),
                            "",
                        ),
                        info=info[:300],
                    )
                )
    else:
        for tr in soup.select("tr")[:100]:
            cells = tr.find_all("td", recursive=False)
            if len(cells) < 9:
                continue
            row = archive_files.parse_row(cells)
            if row:
                rows.append(row)
        # A table of unsupported formats is a successful empty search.
        if not rows and soup.select_one('tr td a[href*="edition.php?id="]'):
            return []
    if not rows and not re.search(
        r"no results|nothing found|0 records|no files found|no books found|\bFiles\s+0\s+Editions\b",
        soup.get_text(" ", strip=True),
        re.I,
    ):
        raise ValueError("unrecognized")
    return rows


def select(name, raw, plan, q, answer):
    from .acquire import matches
    from .tasks import requested_creator

    isbn = NUM.search(q)
    number = isbn13(isbn[0]) if isbn else ""
    explicit = FMT.search(q)
    requested = explicit[0].upper() if explicit else ""
    author = norm(plan.get("author", ""))
    title = plan["title"]
    explicit_by = requested_creator(q, title, author)
    accepted = {}
    constrained = EDITION.search(q) or re.search(r"出版社|译本|回本|[12]\d{3}\s*年", q)
    known = {r["isbn"] for r in answer["items"] if r.get("isbn")}
    for row in raw:
        ext = row["extension"]
        if ext not in ("EPUB", "PDF") or (
            requested in ("EPUB", "PDF") and ext != requested
        ):
            continue
        name_on_page = row["name"].strip()
        if not name_on_page or len(name_on_page) > 240:
            continue
        by = ", ".join(row.get("authors", []))[:180]
        ref = row["url"]
        code = isbn13(row.get("isbn", ""))
        if number:
            if code != number:
                continue
        elif not matches(title, row):
            continue
        if constrained and (not code or code not in known):
            continue
        if known and code and code not in known:
            continue
        if (
            explicit_by
            and explicit_by not in norm(by + " " + row.get("info", ""))
            and not (code and code in known)
        ):
            continue
        if any(t in q for t in ("简体", "繁体", "回本", "出版社", "译本")):
            continue
        lang = row.get("language", "")
        if ("英文" in q and not lang.lower().startswith("en")) or (
            "中文" in q and not lang.lower().startswith(("zh", "chinese"))
        ):
            continue
        if not number and re.search("[一-鿿]", title) and lang.lower().startswith("en"):
            continue
        rank = (
            bool(code and code in known),
            bool(author and author in norm(by)),
            norm(name_on_page) == norm(title),
            bool(by),
        )
        key = ext
        if key in accepted and accepted[key][0] >= rank:
            continue
        accepted[key] = (
            rank,
            dict(
                source=name,
                title=name_on_page,
                ref=ref,
                id=ref,
                kind="external",
                note=" · ".join(
                    filter(None, [by, row.get("year"), ext, "来源标注，未验证文件"])
                ),
                isbn=code,
            ),
        )
    return [item for _, item in accepted.values()]


class Cascade:
    def __init__(self, engine):
        self.engine = engine
        self.pool = ThreadPoolExecutor(6, thread_name_prefix="personal-catalog")
        self.relay = Relay()
        self.cool = {}
        self.catalogue_pause = {}
        self.locks = {s: Lock() for s in ORIGIN}
        self.native_after = 0
        self.native_issue = "offline"
        self.transfer_lock = RLock()
        self.archive_lock = Lock()
        self.anna_paused = 0
        self.quota_after = 0
        self.rejected = {}

    def client(self, q):
        if monotonic() >= self.native_after:
            candidates = [
                book_client.CLI,
                Path.home() / ".cache/find-book/bin/zlib",
            ]
            cli = next((p for p in candidates if p.is_file()), candidates[0])
            result = book_client.search(q, cli, os.getenv("BOOKS_PROXY"))
            if result["status"] not in ("login", "offline", "timeout", "error"):
                return result
            self.native_issue = result["status"]
            self.native_after = monotonic() + (
                15 if self.native_issue == "timeout" else 45
            )
            if self.native_issue == "timeout":
                return result
        result = self.relay.request(q)
        if result["status"] == "live":
            result["status"] = "paired"
        elif result["status"] == "offline":
            result["status"] = self.native_issue
        return result

    def transfer(self, title, source, ext, *, progress=None, deadline=float("inf")):
        with self.transfer_lock:
            if monotonic() < self.quota_after:
                return {"status": "limited"}
            if monotonic() >= self.native_after:
                cli = next(
                    (
                        p
                        for p in (
                            book_client.CLI,
                            Path.home() / ".cache/find-book/bin/zlib",
                        )
                        if p.is_file()
                    ),
                    book_client.CLI,
                )
                response = book_client.fetch(
                    title,
                    source,
                    ext,
                    cli,
                    os.getenv("BOOKS_PROXY"),
                    progress=progress,
                    deadline=deadline,
                )
                if response["status"] in ("offline", "login"):
                    self.native_issue = response["status"]
                    self.native_after = monotonic() + 45
            if monotonic() < self.native_after:
                response = self.relay.request(
                    title,
                    timeout=max(1, min(600, deadline - monotonic())),
                    source=source,
                    format=ext,
                )
                if response["status"] == "offline" and self.native_issue == "login":
                    response = {"status": "login"}
            if response["status"] == "limited":
                self.quota_after = monotonic() + 900
            return response

    def transfer_archive(self, target, job):
        if monotonic() < self.cool.get(LIBGEN, 0):
            return dict(status="cooldown")
        if not self.archive_lock.acquire(timeout=6):
            return dict(status="busy")
        try:
            now = monotonic()
            if now < self.cool.get(LIBGEN, 0):
                return dict(status="cooldown")
            response = archive_files.fetch(
                target, min(now + 540, job.start + 560), progress=job.received
            )
            if response["status"] == "limited":
                self.cool[LIBGEN] = monotonic() + 180
            return response
        finally:
            self.archive_lock.release()

    def public(self, name, title):
        base = ORIGIN[name]
        path, params = (
            # Do not disclose search terms to a site that has ceased operation.
            ("/", {})
            if name == ANNA
            else (
                "/index.php",
                archive_files.search_params(title),
            )
        )
        proxy = os.getenv("BOOKS_PROXY")
        with requests.get(
            base + path,
            params=params,
            headers=UA,
            stream=True,
            timeout=(4, 7),
            proxies={"https": proxy} if proxy else {},
            allow_redirects=False,
        ) as r:
            if r.status_code == 429:
                retry = r.headers.get("Retry-After", "")
                self.cool[name] = monotonic() + max(
                    180, int(retry) if retry.isdigit() else 0
                )
                return dict(status="limited", rows=[])
            if r.status_code != 200 or "text/html" not in r.headers.get(
                "Content-Type", ""
            ):
                return dict(status="error", rows=[])
            raw = bytearray()
            for b in r.iter_content(65536):
                raw.extend(b)
                if len(raw) > 2500000:
                    raise ValueError()
            html = raw.decode("utf-8", "replace")
            if name == ANNA:
                if (
                    "The end of Anna's Archive" in html
                    or "locked out of our servers" in html
                ):
                    self.anna_paused = monotonic() + 6 * 3600
                    return dict(status="suspended", rows=[])
                # A new homepage alone cannot establish that the catalogue is back.
                self.cool[name] = monotonic() + 900
                return dict(status="offline", rows=[])
            return dict(status="live", rows=parse_public(name, html))

    def source(self, name, q):
        class NotReady(Exception):
            pass

        def fetch():
            if monotonic() < self.catalogue_pause.get(name, 0):
                raise NotReady("timeout")
            if monotonic() < self.cool.get(name, 0):
                raise NotReady("cooldown")
            if name == ZLIB:
                r = self.client(q)
            else:
                with self.locks[name]:
                    if name == ANNA and monotonic() < self.anna_paused:
                        raise NotReady("suspended")
                    if monotonic() < self.cool.get(name, 0):
                        raise NotReady("cooldown")
                    r = self.public(name, q)
            if r["status"] not in ("live", "paired"):
                if r["status"] == "limited":
                    self.cool[name] = max(self.cool.get(name, 0), monotonic() + 180)
                raise NotReady(r["status"])
            return r if r["rows"] else {}

        try:
            answer, via = self.engine.cache.get(
                ("extra-v2:" if name == LIBGEN else "extra-v1:") + name + ":" + q,
                fetch,
                ttl=3600,
            )
            return answer.get("rows", []), answer.get(
                "status", "live"
            ) if via == "live" else via
        except NotReady as exc:
            return [], str(exc)
        except (requests.Timeout, TimeoutError):
            self.catalogue_pause[name] = monotonic() + 45
            return [], "timeout"
        except Exception:
            self.catalogue_pause[name] = monotonic() + 45
            return [], "error"

    @staticmethod
    def search_title(title):
        # Query the main title for recall. Keep the full target for validation.
        main = re.split("[:：]", title, maxsplit=1)[0].strip()
        return main if re.fullmatch("[一-鿿]{3,32}", main) else title

    def warm(self, job, key):
        """Read-only work may overlap recognition. The quota path never runs here."""
        if not book_client.valid(key) or getattr(job, "_catalogue", None):
            return
        names = [LIBGEN, ZLIB, ANNA]
        lookup = self.search_title(key)
        job.search_key = lookup
        job.emit("wave", "核对可用版本", names=names)
        job._catalogue = (
            key,
            monotonic(),
            {self.pool.submit(self.source, name, lookup): name for name in names},
        )

    @staticmethod
    def stop(job):
        pending = getattr(job, "_catalogue", None)
        if pending:
            for future in pending[2]:
                future.cancel()
            job._catalogue = None

    def author_works(self, job, q, writer, has_results):
        """Enrich sparse author searches, keeping only the correct primary credit."""
        from . import identity, acquire
        from .choices import delivery_format

        if not book_client.valid(writer) or len(norm(writer)) < 2:
            return []
        job.emit("wave", "继续按作者补充作品", names=[ZLIB])
        pending = self.pool.submit(self.source, ZLIB, writer)
        try:
            rows, via = pending.result(timeout=4.8 if has_results else 19)
        except TimeoutError:
            pending.cancel()
            rows, via = [], "timeout"
        except Exception:
            rows, via = [], "error"
        works = {}
        for row in rows:
            if norm(identity.byline(row, row["name"])) != norm(writer):
                continue
            title = identity.root_title(row["name"])
            if not 2 <= len(title) <= 58 or re.search(
                r"套装|全[0-9一二三四五六七八九十]+册|导读|读书笔记|解读|\.(?:pdf|epub)$",
                title,
                re.I,
            ):
                continue
            if "英文" in q and re.search("[一-鿿]", title):
                continue
            if re.search("中文|简体|繁体", q) and not re.search("[一-鿿]", title):
                continue
            target = dict(title=title, author=writer)
            query = " ".join([title, writer, delivery_format(q)]).strip()
            if not acquire.pick(target, query, [row], dict(state="catalog", items=[])):
                continue
            works.setdefault(
                norm(title),
                dict(
                    **target,
                    kind="identity",
                    source="电子书目录",
                    ref="",
                    id=norm(writer) + "-" + norm(title),
                ),
            )
        job.emit("source", ZLIB, via=via, count=len(works))
        return list(works.values())

    def reject(self, key, url, reason="invalid_file"):
        """Do not charge again for the same file that failed inspection."""
        with self.transfer_lock:
            now = monotonic()
            self.rejected = {k: v for k, v in self.rejected.items() if v[0] > now}
            if len(self.rejected) >= 256:
                self.rejected.pop(next(iter(self.rejected)))
            self.rejected[(norm(key), url)] = now + 3600, reason

    def rejection(self, key, url):
        until, reason = self.rejected.get((norm(key), url), (0, None))
        return reason if until > monotonic() else None

    def blocked(self, key, url):
        return bool(self.rejection(key, url))

    def resolve(self, job, q, plan, rows, answer):
        """Exactly one decision path for the initial search and all refinements."""
        from . import acquire

        if not rows or not hasattr(job, "acquire"):
            return
        title = plan["title"]
        good = [r for r in rows if not self.blocked(title, r["url"])]
        if len(good) < len(rows):
            job.metrics["excluded_bad_file"] = True
            job.emit("fallback", "跳过上次未通过检查的文件")
        prompt = acquire.disambiguate(job, plan, q, good, answer)
        if prompt:
            return prompt
        if not acquire.pick(plan, q, good, answer):
            from . import file_store

            prompt = acquire.by_number(job, q, good)
            if prompt:
                return prompt
            if file_store.wanted(q) == "EPUB" and not getattr(
                job, "_pdf_fallback", None
            ):
                pdf_query = FMT.sub("PDF", q, count=1)
                pdf = acquire.pick(plan, pdf_query, good, answer)
                if (
                    pdf
                    and pdf["extension"] == "PDF"
                    and not acquire.disambiguate(job, plan, pdf_query, good, answer)
                ):
                    job._pdf_fallback = (job.search_key, pdf_query, pdf)
            if len(good) < len(rows) and acquire.pick(plan, q, rows, answer):
                job.metrics["acquire_issue"] = "invalid_file"
                match = acquire.pick(plan, q, rows, answer)
                job.metrics["validation"] = self.rejection(title, match["url"])
            return
        job.metrics.pop("acquire_issue", None)
        job.metrics.pop("validation", None)
        job.metrics["edition_match"] = True
        return acquire.private_file(self, job, plan, q, good, answer)

    def alternatives(self, job, q, plan, answer, results):
        """Turn corroborating records into search keys, never into downloads."""
        from .choices import author_query
        from .tasks import requested_creator

        key = plan["title"]
        author = plan.get("author", "")
        num = NUM.search(q)
        options = []
        if num:
            options.append((isbn13(num[0]), "按书号核对版本"))
        elif not plan.get("guessed"):
            codes = {isbn13(x.get("isbn", "")) for x in answer["items"]} - {""}
            if len(codes) == 1:
                options.append((next(iter(codes)), "按书目中的书号复查"))
            if author and (
                requested_creator(q, key, author) or norm(FMT.sub("", q)) == norm(key)
            ):
                options.append(
                    (author_query(self.search_title(key), author), "加上作者继续检索")
                )
            if job.selected and job.selected.get("source") == "电子书目录" and author:
                options.append((author, "回到作者的作品中核对"))
            if job.selected or norm(key) == norm(FMT.sub("", q)):
                options.append((key, "按完整书名复查"))
        # A catalogue clue may only narrow the query. The candidate must
        # independently pass the original title, author, language and ISBN checks.
        for provider in (ANNA, LIBGEN):
            for item in results.get(provider, ()):
                if item.get("isbn") and (not num or item["isbn"] == isbn13(num[0])):
                    options.append((item["isbn"], "根据其他书目的书号复查"))
        seen = {norm(job.search_key)}
        for value, message in options:
            if not book_client.valid(value) or norm(value) in seen:
                continue
            seen.add(norm(value))
            yield value, message
            if len(seen) >= 3:
                break

    def try_archive(self, job, q, plan, rows, answer):
        """No quota is spent here. A rejected copy cannot suppress a healthy source."""
        eligible = [r for r in rows if r.get("libgen_md5")]
        ready = self.resolve(job, q, plan, eligible, answer)
        if not ready and job.metrics.pop("edition_match", False):
            job.emit("fallback", "这份文件未能取回，继续检查其他可用版本")
        return ready

    def expand_spelling(self, job, title, archives):
        """The title index can be punctuation-sensitive. Merge by content ID."""
        compact = re.sub(r"(?<=[一-鿿])[·•・．](?=[一-鿿])", "", title)
        from . import volumes

        if not archives and volumes.numbered_titles(title):
            # A volume number between the series and subtitle breaks a quoted
            # search. Only the original title, author and ordinal may match.
            group, lang, _ = volumes.PARTS[norm(title)]
            compact = group[lang]["series"]
        if (
            compact == title
            or not book_client.valid(compact)
            or monotonic() - job.start > 40
        ):
            return archives
        job.emit("wave", "再核对另一种书名写法", names=[LIBGEN])
        try:
            extra, via = self.source(LIBGEN, compact)
        except Exception:
            extra, via = [], "error"
        by_id = {r["libgen_md5"]: r for r in archives}
        before = len(by_id)
        for row in extra:
            if row.get("libgen_md5"):
                by_id.setdefault(row["libgen_md5"], row)
        job.metrics["spelling_copies"] = len(by_id) - before
        job.emit("source", LIBGEN, via=via, count=len(by_id) - before)
        return list(by_id.values())

    def direct(self, job, query):
        """Explicit private provider lookup or exact historical file reference."""
        from . import acquire, choices, file_store, identity, recovery
        from .engine import result

        mirror = archive_files.MIRROR_BOOK.fullmatch(query)
        if mirror:
            if getattr(job, "stored_only", False):
                return result("retry", "点击「开始找书」核对这条书目。")
            job.emit("wave", "核对书页的书名、作者和书号", names=["第三方书目"])
            row, via = archive_files.mirror_record(mirror[1])
            job.emit("source", "第三方书目", via=via, count=int(bool(row)))
            if not row:
                if via in ("missing", "catalog"):
                    return result("invalid", "没有核实这条书目。请直接输入书名和作者。")
                return recovery.retry(via)
            offer = choices.offer(job, row["edition"], [row])
            if not offer:
                return result("invalid", "请直接输入书名和作者。")
            return dict(
                offer, message="这是第三方书目。确认后会按书名、作者和格式继续找文件。"
            )

        link = archive_files.ANNA_LINK.fullmatch(query)
        prefix = re.fullmatch(r"(?i)libgen\s*[:：]\s*(.+)", query)
        if not link and not prefix:
            if re.match(r"(?i)https?://(?:[a-z]+\.)?annas-archive\.", query):
                return result("invalid", "请粘贴完整的安娜书籍链接，或输入书名。")
            return
        q = "anna-md5-" + link[1].lower() if link else prefix[1].strip()
        if job.selected and not link:
            q = choices.bound_query(q, job.selected)
        cached = file_store.lookup(q)
        if (
            cached
            and cached.get("source") == LIBGEN
            and (
                not link
                or cached.get("ref")
                == archive_files.BASE + "/file.php?md5=" + link[1].lower()
            )
        ):
            job.metrics["file_provider"] = LIBGEN
            if link:
                job.metrics["matched_anna_id"] = True
            return file_store.ready(job, cached, True)
        if getattr(job, "stored_only", False):
            return result("retry", "个人书库里还没有这个版本，点「开始找书」继续。")
        if link:
            job.emit("wave", "按原文件编号核对版本", names=[LIBGEN])
            row, via = archive_files.describe(link[1].lower())
            job.emit("source", LIBGEN, via=via, count=int(bool(row)))
            if via == "missing":
                return result(
                    "missing", "没有找到这份原文件。也可以按书名查找其他版本。"
                )
            if not row:
                return recovery.retry(via)
            row["anna_id"] = True
            title = row["name"]
            author = identity.byline(row, title)
            if not author:
                return recovery.retry("catalog")
            job.search_key = title
            plan = dict(title=title, author=author, guessed=False)
            job.emit("plan", "已核对《" + title + "》", **plan)
            if not job.acquire:
                return acquire.reserve(job, plan, q, row, result("empty", ""))
            return acquire.deliver(self, job, plan, q, row) or recovery.retry(
                job.metrics.get("acquire_issue", "error")
            )
        title = FMT.sub("", q).strip(" 《》")
        if not book_client.valid(title) or re.search("纸书|有声|MOBI", q, re.I):
            return result("invalid", "请填写书名，可加 PDF 或 EPUB。")
        if job.selected:
            title = job.selected["title"]
        plan = dict(
            title=title, author=(job.selected or {}).get("author", ""), guessed=False
        )
        job.emit("plan", "检索《" + title + "》", **plan)
        job.search_key = title
        rows, via = self.source(LIBGEN, title)
        job.emit("source", LIBGEN, via=via, count=len(rows))
        if via not in ("live", "shared", "cache"):
            return recovery.retry(via)
        answer = result("empty", "")
        return self.try_archive(
            job, q, plan, [dict(r, provider_only=True) for r in rows], answer
        ) or choices.terminal(job, q, answer)

    def extend(self, job, q, answer):
        if answer["state"] in ("download", "invalid", "conflict") or re.search(
            "纸书|纸质|有声|MOBI", q, re.I
        ):
            return answer
        plan = next((e for e in job.events if e["stage"] == "plan"), {})
        key = plan.get("title", "")
        if not book_client.valid(key):
            return answer
        if getattr(job, "_catalogue", None) and self.search_title(
            job._catalogue[0]
        ) != self.search_title(key):
            self.stop(job)
        self.warm(job, key)
        _, started, work = job._catalogue
        pending = set(work)
        names = list(work.values())
        results = {}
        deadline = started + 32
        status = "timeout"
        libgen_status = "timeout"
        inspect = hasattr(job, "acquire")
        healthy = ("live", "paired", "cache", "shared")
        client_rows = []
        archives = []
        archive_rows = []
        while pending:
            done, _ = wait(
                pending,
                timeout=max(0, deadline - monotonic()),
                return_when=FIRST_COMPLETED,
            )
            if not done:
                break
            for future in done:
                pending.remove(future)
                name = work[future]
                try:
                    raw, via = future.result()
                    results[name] = select(name, raw, plan, q, answer)
                except Exception:
                    raw, via, results[name] = [], "error", []
                if name == ANNA and via == "suspended":
                    job.metrics["anna_status"] = via
                    via = "skip"
                job.emit("source", name, via=via, count=len(results[name]))
                if name == LIBGEN:
                    libgen_status = via
                    archives = [r for r in raw if r.get("libgen_md5")]
                    if (
                        inspect
                        and via in healthy
                        and not NUM.search(q)
                        and not EDITION.search(q)
                    ):
                        archives = self.expand_spelling(job, key, archives)
                    archive_rows = archives
                elif name == ZLIB:
                    status, client_rows = via, raw
                    job.metrics["catalog_rows"] = len(raw)
                    # Allow a working no-quota source time to finish its search.
                    if raw:
                        deadline = min(deadline, monotonic() + 7)
            if ZLIB in results and LIBGEN in results:
                deadline = min(deadline, monotonic() + 0.35)
            if inspect and ZLIB in results and LIBGEN in results and not job.selected:
                from .volumes import from_catalogue

                prompt = from_catalogue(job, q, plan, archive_rows + client_rows)
                if prompt:
                    self.stop(job)
                    return prompt
            if inspect and archives:
                from . import acquire

                # Use both sets for disambiguation before picking a source.
                if ZLIB in results:
                    prompt = acquire.disambiguate(
                        job, plan, q, archives + client_rows, answer
                    )
                    if prompt:
                        self.stop(job)
                        return prompt
                elif not (
                    job.selected
                    or NUM.search(q)
                    or (plan.get("author") and norm(plan["author"]) in norm(q))
                ):
                    continue
                ready = self.try_archive(job, q, plan, archives, answer)
                archives = []
                if ready:
                    for other in pending:
                        job.emit("source", work[other], via="skip", count=0)
                    self.stop(job)
                    return ready
                if job.metrics.get("acquire_issue") in ("storage", "budget"):
                    self.stop(job)
                    return answer
        for future in pending:
            future.cancel()
            job.emit(
                "source",
                work[future],
                via="skip" if ZLIB in results else "timeout",
                count=0,
            )
        self.stop(job)
        if inspect and archives:
            ready = self.try_archive(job, q, plan, archives, answer)
            if ready:
                return ready
        if (
            inspect
            and libgen_status in healthy
            and not job.metrics.get("archive_issue")
            and not plan.get("guessed")
            and monotonic() - job.start < 55
        ):
            from .choices import author_query
            from . import acquire

            # A short or common title may have several pages of unrelated hits.
            # Narrow by an explicit ISBN or the author, then apply the original checks.
            number = NUM.search(q)
            author = plan.get("author", "")
            specific = (
                isbn13(number[0])
                if number
                else (
                    author_query('"' + self.search_title(key) + '"', author)
                    if author
                    else ""
                )
            )
            if (
                book_client.valid(specific)
                and norm(specific) != norm(job.search_key)
                and (
                    not client_rows
                    or not acquire.pick(plan, q, client_rows, answer)
                    or results.get(LIBGEN) == []
                )
            ):
                job.emit("wave", "进一步核对书号或作者", names=[LIBGEN])
                focused, via = self.source(LIBGEN, specific)
                focused = [r for r in focused if r.get("libgen_md5")]
                job.emit("source", LIBGEN, via=via, count=len(focused))
                job.metrics["archive_refinements"] = 1
                if focused:
                    ready = acquire.disambiguate(
                        job, plan, q, focused + client_rows, answer
                    )
                    if not ready:
                        ready = self.try_archive(job, q, plan, focused, answer)
                    if ready:
                        return ready
        if inspect and client_rows:
            ready = self.resolve(job, q, plan, client_rows, answer)
            if ready:
                return ready
            if job.metrics.get("edition_match"):
                # A client transfer may have spent quota even on timeout.
                return answer
        if inspect and status not in healthy:
            job.metrics.setdefault("acquire_issue", status)
        elif inspect:
            for specific, label in self.alternatives(job, q, plan, answer, results):
                if monotonic() - job.start >= 60:
                    job.metrics["acquire_issue"] = "budget"
                    break
                job.emit("wave", label, names=[ZLIB])
                job.search_key = specific
                job.metrics["refinements"] = job.metrics.get("refinements", 0) + 1
                focused, via = self.source(ZLIB, specific)
                links = select(ZLIB, focused, plan, q, answer)
                job.emit("source", ZLIB, via=via, count=len(links))
                if via not in healthy:
                    job.metrics["acquire_issue"] = via
                    break
                job.metrics["catalog_rows"] += len(focused)
                ready = self.resolve(job, q, plan, focused, answer)
                if ready:
                    return ready
                if job.metrics.get("edition_match"):
                    return answer
        if getattr(job, "_pdf_fallback", None) and not job.metrics.get("acquire_issue"):
            from .acquire import reserve

            job.search_key, pdf_query, pdf = job._pdf_fallback
            offer = reserve(job, plan, pdf_query, pdf, answer)
            return dict(
                offer,
                alternateFormat="PDF",
                message="这次只匹配到 PDF。改取 PDF 不消耗个人账号下载额度。"
                if pdf.get("libgen_md5")
                else "这次只匹配到 PDF。改取 PDF 可能使用 1 次下载额度。",
            )
        external = [s for name in names for s in results.get(name, [])]
        if external:
            message = "有外站版本线索，需前往来源核对。"
            if not answer["items"]:
                return dict(answer, items=external, state="candidate", message=message)
            return dict(answer, external=external, deliveryNote=message)
        return answer
