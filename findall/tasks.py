"""Private book jobs. Only public milestones and provider records reach clients."""

from . import live
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from time import monotonic, time
from uuid import uuid4

from . import agent, online, pg_catalog, delivery, choices, recovery
from .engine import EDITION, FMT, NUM, isbn13, norm, result


def creator_keys(aliases, title, author, query):
    """Use known bilingual names to disambiguate, keeping explicit authors first."""
    keys = set()
    if author:
        keys.add(norm(author))
        if author.isascii():
            keys.add(norm(author.split()[-1]))
    for label, (original, writer) in aliases.items():
        if norm(title) not in (label, norm(original)):
            continue
        if author and norm(author) in norm(query) and author.isascii():
            continue
        keys.add(norm(writer.split()[-1]))
    return keys - {""}


def requested_creator(query, title, author):
    """Preserve an explicit surname even when the model expands it to a full name."""
    text = norm(FMT.sub("", query))
    name = norm(title)
    full = norm(author)
    if not name or name not in text or not full:
        return ""
    by = text.replace(name, "", 1)
    if len(by) >= 2 and by in full:
        return by
    return full if len(full) >= 2 and full in by else ""


class Job:
    def __init__(self):
        self.id = uuid4().hex
        self.lock = Lock()
        self.start = monotonic()
        self.events = []
        self.metrics = {}
        self.answer = None
        self.selected = None
        self.reservation = None
        self.approved = None
        self.emit("queued", "已收到找书请求")

    def emit(self, stage, label, **data):
        with self.lock:
            self.events.append(
                dict(
                    stage=stage,
                    label=label,
                    ms=round((monotonic() - self.start) * 1000),
                    **data,
                )
            )

    def received(self, size):
        # Avoid sending hundreds of chunk notifications with every poll.
        prev = getattr(self, "_received", 0)
        if size > 0 and (not prev or size < prev or size - prev >= 3 * 1024**2):
            self._received = size
            self.emit("receiving", "正在接收文件", received=size)

    def snapshot(self):
        with self.lock:
            return dict(
                id=self.id,
                events=self.events[:],
                status="done" if self.answer is not None else "running",
                result=self.answer,
            )

    def finish(self, answer):
        if answer["state"] == "download" and not any(
            f.get("format") in ("PDF", "EPUB")
            for item in answer.get("items", [])
            for f in item.get("files", [])
        ):
            answer = recovery.retry("invalid_file")
        self.emit(
            "done",
            "文件已就绪"
            if answer["state"] == "download"
            else ("等待你确认" if answer["state"] == "confirm" else "检索结束"),
        )
        with self.lock:
            self.answer = dict(answer, metrics=dict(self.metrics))


class Books:
    def __init__(self, engine, model, *, private=False, public=False, interpret=None):
        if private and public:
            raise ValueError("conflicting modes")
        self.public = public
        self.cascade = None
        if private:
            from .cascade import Cascade

            self.cascade = Cascade(engine)
        self.engine = engine
        self.model = model
        self.interpret = interpret
        if private and model is not None:
            from .intent_relay import clean

            self.interpret = lambda q, metrics: agent.invoke(model, q, clean, metrics)
        self.sources = online.Online(engine)

    def run(self, job, query):
        try:
            if self.cascade and job.approved:
                from . import acquire

                job.finish(acquire.resume(self.cascade, job, job.approved))
                return
            if (
                self.cascade
                and job.selected
                and job.selected.get("kind") == "mirror_record"
            ):
                # Continue with the fields the reader just confirmed. Never send
                # the original URL to a model or retrieve mutable metadata twice.
                query = job.selected["edition"]
                job.metrics["mirror_record"] = True
            if self.cascade and re.match(
                r"(?i)(?:libgen\s*[:：]|https?://(?:[a-z]+\.)?annas-archive\.)", query
            ):
                direct = self.cascade.direct(job, query)
                if direct:
                    job.finish(direct)
                    return
            selected = job.selected
            if not selected and (self.cascade or self.public):
                from . import volumes

                selected = volumes.exact(query)
                if selected:
                    job.metrics["exact_volume"] = True
            if selected:
                query = choices.bound_query(query, selected)
                job.emit(
                    "plan",
                    "已确认《" + selected["title"] + "》 · " + selected["author"],
                    title=selected["title"],
                    author=selected["author"],
                    guessed=False,
                    original="",
                )
            local = self.engine.search(query)
            if local["state"] in ("invalid", "conflict"):
                job.finish(local)
                return
            if selected and selected.get("section"):
                from . import discovery

                job.finish(discovery.confirmed_section(job, query, bool(self.cascade)))
                return
            discover = False
            if (self.public or self.cascade) and not selected:
                from . import discovery

                discover = not discovery.constraints(query)
                if discover:
                    prompt = discovery.homonyms(job, query, bool(self.cascade))
                    if prompt:
                        job.finish(prompt)
                        return
                    writer = discovery.local_author(query)
                    if (
                        writer
                        and not delivery.match(query, {})
                        and not discovery.ps.candidates(query)
                    ):
                        job.finish(
                            discovery.interpret(self, job, query, writer)
                            or discovery.clarify()
                        )
                        return
            if self.public:
                from . import site_library

                ready = site_library.lookup(job, query)
                if ready:
                    job.finish(ready)
                    return
            if self.cascade and not live.ROLE:
                from . import shelf, file_store

                try:
                    item = shelf.match(query)
                except (OSError, KeyError, TypeError, ValueError):
                    item = None
                    job.emit("source", "我的书库", count=0, via="error")
                if item:
                    job.emit(
                        "plan", "匹配《" + item["title"] + "》", title=item["title"]
                    )
                    job.finish(shelf.result(job, item))
                    return
                from . import series

                cached = (
                    series.match(query, job)
                    if series.find(query)
                    else file_store.lookup(query)
                )
                if not cached and not series.find(query):
                    try:
                        cached = file_store.supplement(query, job)
                    except Exception as exc:
                        job.metrics["render_issue"] = type(exc).__name__
                        job.emit("file_error", "本地排版未完成，继续查找 PDF")
                if cached:
                    job.emit(
                        "plan", "匹配《" + cached["title"] + "》", title=cached["title"]
                    )
                    job.finish(file_store.ready(job, cached, True))
                    return
                job.emit("source", "我的书库", count=0, via="index")
            if self.cascade:
                if getattr(job, "stored_only", False) and not live.ROLE:
                    job.finish(
                        result(
                            "retry",
                            "个人书库里还没有这个版本。点「开始找书」继续在线查找。",
                        )
                    )
                    return
                # Exact, verified files take precedence over speculative model calls.
                try:
                    from . import public_files

                    ready = public_files.direct(query, job, local)
                except Exception as exc:
                    job.metrics["early_issue"] = type(exc).__name__
                    job.emit("source", "公开文件", count=0, via="error")
                    ready = None
                if ready:
                    job.finish(ready)
                    return
            if discover:
                section = discovery.named_section(job, query, bool(self.cascade))
                if section:
                    job.finish(section)
                    return
            if self.cascade and hasattr(job, "acquire") and (discover or selected):
                # Start only the read-only catalogue requests in parallel with
                # interpretation. No private transfer before the choice gate.
                hint = (
                    selected["title"] if selected else FMT.sub("", query).strip(" 《》")
                )
                if selected or (
                    getattr(job, "acquire", False)
                    and re.fullmatch(r"[一-鿿]{2,18}", hint)
                    and not re.search(
                        "我想|只记|记不|有个|寻找|推荐|帮我|那本|主角|讲的|作者是|情节",
                        hint,
                    )
                    and local["state"] != "choose"
                ):
                    self.cascade.warm(job, hint)
            if selected:
                answer = result("catalog", "", [selected])
            elif self.public:
                from . import open_catalog

                answer = open_catalog.search(self, job, query, local)
            else:
                answer = self.identify(job, query, local)
            if (
                answer["state"] in ("confirm", "clarify")
                or answer.get("tryFormat")
                or (answer["state"] == "retry" and answer.get("hintIssue"))
            ):
                job.finish(answer)
                return
            if (
                (self.cascade or self.public)
                and not selected
                and answer["state"] != "confirm"
            ):
                prompt = choices.consider(
                    job, query, answer, self.engine, bool(self.cascade)
                )
                if prompt:
                    job.finish(prompt)
                    return
            if self.public:
                from . import open_catalog

                job.finish(open_catalog.finish(job, query, answer))
                return
            if self.cascade and answer["state"] not in (
                "invalid",
                "conflict",
                "choose",
            ):
                from . import public_files

                try:
                    candidate = public_files.extra(query, job)
                    if candidate:
                        job.finish(candidate)
                        return
                except Exception as exc:
                    job.metrics["public_issue"] = type(exc).__name__
                    job.emit("source", "公开文件", via="error", count=0)
            answer = delivery.attach(job, query, answer)
            if self.cascade:
                try:
                    answer = self.cascade.extend(job, query, answer)
                except Exception as exc:
                    job.metrics["supplement_error"] = type(exc).__name__
                    job.emit("source", "补充检索", count=0, via="error")
                if answer["state"] == "confirm":
                    job.finish(answer)
                    return
                if answer["state"] not in ("download", "invalid", "conflict"):
                    try:
                        alt = shelf.alternative(query)
                        if alt:
                            answer = dict(
                                answer,
                                alternative=alt,
                                deliveryNote="目标版本暂未核实，以下英文文件可单独下载。",
                            )
                            job.emit("validated", alt["caption"] + "，文件已核验")
                    except (KeyError, OSError, ValueError, TypeError):
                        job.metrics["alternate_error"] = True
                answer = choices.terminal(job, query, answer)
                if answer["state"] == "missing":
                    if job.metrics.get("literal_retry"):
                        from .discovery import clarify

                        job.finish(clarify())
                        return
                    if not selected:
                        from .open_catalog import pdf_option

                        answer = pdf_option(query) or answer
                    job.emit("file_missing", "本次没有可交付的目标版本")
            job.finish(answer)
        except Exception as exc:
            job.metrics["error"] = type(exc).__name__
            job.finish(recovery.retry(recovery.classify(exc, "interrupted")))
        finally:
            if self.cascade:
                self.cascade.stop(job)

    def identify(self, job, query, local):
        job.emit("model", "DeepSeek Flash 正在识别书名与作者")

        def lookup(plan):
            if self.cascade:
                from . import discovery

                prompt = discovery.resolved(self, job, query, plan)
                if prompt:
                    # The model can mark an unfamiliar title "unknown". Check
                    # the literal spelling once, without silently taking a file.
                    literal = FMT.sub("", query).strip(" 《》")
                    if (
                        prompt["state"] == "clarify"
                        and plan.get("intent") == "unknown"
                        and re.fullmatch(r"[一-鿿a-zA-Z0-9· ]{2,40}", literal)
                        and not re.search(
                            "忘了|封面|记不|不记|只记|那本|有个|情节|不知道|随便|想不起|不清楚",
                            literal,
                        )
                    ):
                        job.emit("fallback", "再按原始书名核对目录")
                        job.metrics["literal_retry"] = True
                        return self.lookup(
                            job,
                            query,
                            local,
                            dict(title=literal, original="", author="", uncertain=True),
                        )
                    return prompt
            return self.lookup(job, query, local, plan)

        try:
            answer = agent.invoke(self.model, query, lookup, job.metrics)
        except Exception as exc:
            if any(e["stage"] == "plan" for e in job.events):
                raise
            job.metrics["fallback"] = type(exc).__name__
            job.emit("fallback", "模型暂不可用，改用原始书名检索")
            if self.cascade:
                from . import discovery

                prompt = discovery.interpret(self, job, query, offline=True)
                if prompt:
                    return prompt
            answer = lookup(
                dict(
                    title=FMT.sub("", query).strip("《》 "),
                    author="",
                    original="",
                    uncertain=True,
                )
            )
        return answer

    def lookup(self, job, q, local, plan):
        num = NUM.search(q)
        isbn = isbn13(num[0]) if num else ""
        fmt = FMT.search(q)
        kind = fmt[0].upper() if fmt else ""
        explicit = re.search(r"《([^》]+)》", q)
        title = (
            (explicit[1] if explicit else plan["title"]).strip()
            or isbn
            or FMT.sub("", q).strip()
        )
        original = plan["original"].strip()
        author = plan["author"].strip()
        if explicit and not online.same_title(title, plan["title"]):
            original = author = ""
        if len(title) > 180 or len(original) > 180 or len(author) > 120:
            raise ValueError("length")
        if norm(original) == norm(title):
            original = ""
        p = dict(title=title, original=original, author=author, isbn=isbn)
        creators = creator_keys(self.engine.alias, title, author, q)
        requested = requested_creator(q, title, author)
        if requested:
            creators.add(requested)
            # Other names from a verified, linked author record can confirm a translation.
            for hit in local["items"]:
                data = self.engine.author_data.get(hit.get("id"), {})
                names = {norm(s) for s in data.get("authors", []) if s}
                if any(requested in name or name in creators for name in names):
                    creators.update(names)

        def author_match(h):
            names = norm(h.get("author") or h.get("note", ""))
            return any(key in names for key in creators)

        guess = plan["uncertain"] or (not isbn and norm(title) not in norm(q))
        job.emit(
            "plan",
            ("可能是 " if guess else "检索 ")
            + (isbn or "《" + title + "》")
            + (" · " + author if author else ""),
            title=title,
            original=original,
            author=author,
            guessed=guess,
        )
        if local["state"] == "unknown" and not isbn and not explicit and title != q:
            candidate = self.engine.search(title + " " + kind)
            if candidate["items"] and not (
                EDITION.search(q) or re.search("英文|繁体|译本|原版", q)
            ):
                local = candidate
                if guess and local["state"] == "catalog":
                    local = dict(
                        local,
                        state="choose",
                        message="根据线索推测，请确认书名与作者。",
                    )
        job.emit("local", "本地书目 · " + str(len(local["items"])) + " 条")
        if (
            local["items"]
            and local["items"][0].get("source") == "作者官网"
            and local["state"] != "format_missing"
        ):
            if delivery.textbook():
                job.emit("source", "作者官网", count=1, via="cache")
                return dict(
                    local,
                    state="readable",
                    via="cache",
                    items=[
                        dict(
                            local["items"][0],
                            pdf_header=True,
                            note="作者官网 · PyTorch 中文版 · 已核对文件校验值",
                        )
                    ],
                )
            job.emit("wave", "核验作者官网和 PDF 文件头", names=["作者官网"])
            f = self.sources.pool.submit(
                self.engine.search, "动手学深度学习 " + kind, True
            )
            try:
                answer = f.result(timeout=20)
            except TimeoutError:
                job.emit("source", "作者官网", count=0, via="timeout")
                return result(
                    "retry", "本次官网核验超时，以下为上次记录。", local["items"]
                )
            job.emit(
                "source",
                "作者官网",
                count=int(answer["state"] == "readable"),
                via=answer.get("via", "error"),
            )
            return answer
        try:
            hits = pg_catalog.lookup(p)
        except (OSError, sqlite3.Error):
            hits = []
            job.emit("source", "古登堡书目", via="error", count=0)
        else:
            if hits:
                job.emit("source", "古登堡书目", via="index", count=len(hits))
        in_library = delivery.match(q, {"title": title, "guessed": guess}) is not None
        if in_library:
            job.emit("source", "可下载书库", count=1, via="index")
        warming = bool(
            self.cascade
            and hasattr(job, "acquire")
            and not guess
            and not in_library
            and local["state"] != "choose"
            and not choices.PAPER.search(q)
        )
        if warming:
            self.cascade.warm(job, title)
        deadline = monotonic() + (2.5 if in_library else 6 if warming else 17)

        def wave(names, budget=8):
            if monotonic() >= deadline:
                return
            job.emit("wave", "查询 " + "、".join(names), names=names)
            futures = {
                (
                    self.sources.domestic if name == "微信读书" else self.sources.pool
                ).submit(
                    self.sources.get,
                    name,
                    dict(p, author="")
                    if name == "微信读书"
                    and not requested
                    and norm(title) == norm(FMT.sub("", q))
                    and len(norm(title)) <= 4
                    else p,
                ): name
                for name in names
            }
            pending = set(futures)
            stop = "timeout"
            try:
                for f in as_completed(
                    futures, timeout=max(0.01, min(budget, deadline - monotonic()))
                ):
                    pending.remove(f)
                    try:
                        rows, via = f.result()
                    except Exception:
                        rows, via = [], "error"
                    if requested:
                        rows = [
                            h
                            for h in rows
                            if h.get("kind") != "store" or author_match(h)
                        ]
                    hits.extend(rows)
                    job.emit("source", futures[f], via=via, count=len(rows))
                    # Don't keep a confirmed platform link waiting for a slow metadata mirror.
                    if any(h["kind"] == "store" for h in hits) and (
                        warming
                        or local["state"] in ("choose", "catalog", "format_missing")
                        or (not kind and all(futures[x] == "维基数据" for x in pending))
                    ):
                        stop = "skip"
                        break
            except TimeoutError:
                pass
            finally:
                for f in pending:
                    f.cancel()
                    job.emit("source", futures[f], via=stop, count=0)

        if isbn:
            wave(["开放书库"])
        else:
            zh = bool(re.search("[一-鿿]", title))
            if zh:
                first = ["微信读书", "维基文库", "维基数据"]
                wave(first, 8)
            if (
                not zh
                or (not hits and not local["items"] and not in_library)
                or (kind in ("EPUB", "PDF") and bool(original) and not in_library)
            ):
                names = ["开放书库"]
                if not zh:
                    names.extend(["维基文库", "维基数据"])
                if re.search("[a-zA-Z]", original or title) and not any(
                    h.get("catalog_id") and norm(h["title"]) == norm(title)
                    for h in hits
                ):
                    names.append("古登堡计划")
                wave(names, 3 if hits and not kind else 8)
            if not hits and not local["items"] and not in_library:
                wave(["出版登记", "电子书目录"], 5)
        job.emit("verify", "核对题名、版本与阅读条件")
        if local["state"] in ("choose", "catalog", "format_missing"):
            # Keep verified editions intact. A store result may represent a different edition.
            related = [
                h
                for h in hits
                if h["kind"] == "store" and not isbn and not EDITION.search(q)
            ]
            return dict(local, related=related[:1])

        unique = {}
        for h in local["items"] + hits:
            if h["source"] == "维基文库" and creators and not author_match(h):
                # A title-only wiki page may describe an unrelated, older work.
                h = dict(h, kind="catalog", note="同名页面，作者与版本尚未确认。")
            if h["source"] == "Project Gutenberg":
                if creators and not author_match(h):
                    continue
                if not creators or guess:
                    # A title alone can point to unrelated works by different people.
                    h = dict(h, kind="catalog", formats=[], catalog_id=None)
            if guess and original and not online.same_title(title, h["title"]):
                if online.same_title(original, h["title"]) and not author_match(h):
                    continue
            unique[h["ref"]] = dict(h)

        def order(h):
            return (
                not author_match(h),
                {"text": 0, "store": 1}.get(h.get("kind"), 2),
                norm(h["title"]) != norm(title),
                not online.same_title(title, h["title"]),
                len(h.get("author", "")) if h.get("kind") == "store" else 0,
                h["source"],
                len(h["title"]),
            )

        items = []
        seen = set()
        for h in sorted(unique.values(), key=order):
            token = (h["source"], norm(h["title"]), norm(h.get("note", "")))
            if token not in seen:
                items.append(h)
                seen.add(token)
        if not items:
            failed = any(e.get("via") in ("timeout", "error") for e in job.events)
            return result(
                "retry" if failed else "empty",
                "部分来源未返回，暂未找到匹配记录，可稍后重试。"
                if failed
                else "未找到可靠匹配，试试原文书名、作者或 ISBN。",
            )
        for h in items:
            if (
                original
                and not online.same_title(title, h["title"])
                and online.same_title(original, h["title"])
            ):
                h["note"] = "其他语言题名 · " + h.get("note", "")
        digital = kind and kind not in ("纸质版", "纸书")
        eligible = [
            h
            for h in items
            if h.get("kind") == "text"
            and (
                not kind or kind in ("电子书", "电子版") or kind in h.get("formats", [])
            )
        ]
        edition_constraint = re.search(
            r"出版社|[0-9一二三四五六七八九十百零〇]+\s*回(?:本)?|译者|注释版|校注", q
        )
        if (
            any(h.get("kind") == "store" for h in items)
            and not kind
            and not eligible
            and not re.search("繁体|简体|译本|原版|英文版|中文版", q)
            and not guess
            and not EDITION.search(q)
            and not edition_constraint
        ):
            return result(
                "platform",
                "找到平台入口，请核对版本和试读条件。",
                items[:4],
                requested=kind,
            )
        label = "根据线索推测，请核对书名。 " if guess else ""
        if digital and not eligible:
            return result(
                "format_missing",
                label + "未核实 " + kind + "，以下是其他来源。",
                items[:4],
                requested=kind,
            )
        if (
            eligible
            and not isbn
            and not guess
            and not EDITION.search(q)
            and not edition_constraint
            and not re.search("繁体|简体|译本|原版|英文版|中文版", q)
        ):
            return result(
                "readable",
                label + "找到原文或阅读目录，请核对语言和版本。",
                (eligible + [h for h in items if h not in eligible])[:4],
                requested=kind,
                checked=int(time()),
            )
        return result(
            "candidate",
            label + "仅为书目候选，请核对作者、语言与版本。",
            items[:4],
            requested=kind,
        )


class Jobs:
    def __init__(self, books, quality=None, *, finder=None, reusable=None):
        self.reusable = reusable
        self.finder = finder
        self.books = books
        self.quality = quality
        self.lock = Lock()
        self.pool = ThreadPoolExecutor(3, thread_name_prefix="book")
        self.jobs = {}

    def run(self, job):
        try:
            if self.finder:
                self.finder(self.books, job, job.query)
            else:
                with live.task(job):
                    self.books.run(job, job.query)
        except Exception as exc:
            job.metrics["error"] = type(exc).__name__
        finally:
            if job.answer is None:
                job.finish(recovery.retry("interrupted"))
        if self.quality:
            self.quality.job(job)

    def submit(
        self,
        q,
        *,
        acquire=False,
        choice=None,
        stored_only=False,
        request_id=None,
        resume_only=False,
    ):
        if not isinstance(q, str) or not 1 <= len(q.strip()) <= 180:
            raise ValueError()
        if request_id is not None and (
            not isinstance(request_id, str)
            or not re.fullmatch("[0-9a-f]{32}", request_id)
        ):
            raise ValueError("request")
        acquire = acquire is True and self.books.cascade is not None
        signature = (q.strip(), choice, acquire, stored_only is True)
        with self.lock:
            self.jobs = {
                k: v for k, v in self.jobs.items() if monotonic() - v.start < 1800
            }
            if request_id:
                for existing in self.jobs.values():
                    if request_id in existing.requests:
                        if existing.signature != signature:
                            raise ValueError("request reused for another search")
                        return existing.snapshot()
            if resume_only:
                # An ambiguous personal POST may already have spent a quota
                # unit. Never recreate it after a restart or expiry.
                raise LookupError("expired")
            if self.finder and not self.books.cascade:
                # Only share the same public request. A format, edition or
                # choice change always has its own signature. Never cache misses.
                for existing in reversed(self.jobs.values()):
                    if existing.signature != signature:
                        continue
                    if request_id and len(existing.requests) >= 512:
                        break
                    if existing.answer is not None and not (
                        choice is None
                        and self.reusable
                        and monotonic()-existing.start < 300
                        and self.reusable(existing.answer)
                    ):
                        break
                    if request_id:
                        existing.requests.add(request_id)
                    return existing.snapshot()
            # In the single-owner process a confirmed reservation is single-use.
            # Even a new request ID must not spend again after a failed transfer.
            if self.books.cascade:
                for existing in self.jobs.values():
                    if existing.signature == signature and (
                        (existing.answer is None and (not live.ROLE or choice is not None)) or existing.approved
                    ):
                        if request_id and len(existing.requests) < 32:
                            existing.requests.add(request_id)
                        return existing.snapshot()
            if (
                len(self.jobs) >= 300
                or sum(j.answer is None for j in self.jobs.values()) >= 15
            ):
                raise OverflowError()
            job = Job()
            job.query = q.strip()
            job.stored_only = stored_only is True
            if choice is not None:
                if not isinstance(choice, str) or not re.fullmatch(
                    r"[a-f0-9]{32}\.[0-9]", choice
                ):
                    raise ValueError("choice")
                parent = self.jobs.get(choice.split(".")[0])
                if (
                    not parent
                    or parent.query != job.query
                    or not parent.answer
                    or parent.answer["state"] != "confirm"
                ):
                    raise LookupError("expired")
                job.selected = next(
                    (x for x in parent.answer["items"] if x.get("choice") == choice),
                    None,
                )
                if not job.selected:
                    raise ValueError("choice")
                if self.finder:
                    job.continuation = getattr(parent, "continuations", {}).get(choice)
                if parent.reservation:
                    if not acquire:
                        raise ValueError("confirmation required")
                    job.approved = parent.reservation
            job.acquire = acquire
            job.signature = signature
            job.requests = {request_id} if request_id else set()
            self.jobs[job.id] = job
        self.pool.submit(self.run, job)
        return job.snapshot()

    def get(self, key):
        with self.lock:
            job = self.jobs.get(key)
        if job and monotonic() - job.start < 1800:
            return job.snapshot()
