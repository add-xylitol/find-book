"""One catalog lookup per row, never a download or a payment."""

from . import live
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from . import sources

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE / "reports" / f"{name}.json").read_text(encoding="utf-8"))


def isbn13(raw):
    value = re.sub(r"[\s-]", "", raw.upper())
    if re.fullmatch(r"\d{9}[\dX]", value):
        if (
            sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(value))
            % 11
        ):
            return ""
        value = "978" + value[:9] + "0"
        convert = True
    elif re.fullmatch(r"97[89]\d{10}", value):
        convert = False
    else:
        return ""
    check = str(
        -sum(int(v) * (3 if i % 2 else 1) for i, v in enumerate(value[:12])) % 10
    )
    return value[:12] + check if convert or check == value[-1] else ""


def result(state, message, items=(), **meta):
    return dict(state=state, message=message, items=list(items), **meta)


class Cache:
    def __init__(self, file):
        self.db = sqlite3.connect(str(file), check_same_thread=False)
        self.lock = threading.Lock()
        self.in_flight = {}
        with self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS cache(k TEXT PRIMARY KEY,deadline REAL,data TEXT)"
            )

    def get(self, key, call, ttl=86400):
        from concurrent.futures import Future

        with self.lock:
            row = None if live.ROLE else self.db.execute(
                "SELECT data FROM cache WHERE k=? AND deadline>?", (key, time.time())
            ).fetchone()
            if row:
                try:
                    return json.loads(row[0]), "cache"
                except (ValueError, TypeError):
                    # A torn cache entry must not suppress the next live lookup.
                    # Replace it only after a successful fetch.
                    pass
            pending = self.in_flight.get(key)
            if not pending:
                future = self.in_flight[key] = Future()
        if pending:
            return pending.result(timeout=18), "shared"
        try:
            answer = call()
            if not live.ROLE:
                with self.lock, self.db:
                    self.db.execute("DELETE FROM cache WHERE deadline<=?", (time.time(),))
                    self.db.execute(
                        "INSERT OR REPLACE INTO cache VALUES (?,?,?)",
                        (key, time.time() + (ttl if answer else 600), json.dumps(answer)),
                    )
            future.set_result(answer)
            return answer, "live"
        except Exception as e:
            future.set_exception(e)
            raise
        finally:
            with self.lock:
                self.in_flight.pop(key, None)


# Do not extract EPUB from "Republic" or MOBI from "Mobilities". Keep the
# common Chinese pattern without a space, such as "诗经EPUB".
FMT = re.compile(
    r"(?i)(?<![a-z])(?:PDF|EPUB|MOBI)(?![a-z])|电子版|电子书|有声书|纸质版|纸书"
)
NUM = re.compile(r"(?<!\d)(?:97[89][\s-]?)?(?:\d[\s-]?){9}[\dXx](?!\d)")
EDITION = re.compile(r"第?\s*[一二三四五六七八九\d]+\s*版|初版|纪念版")
norm = sources.norm


class Engine:
    def __init__(self, db=":memory:", wiki=None, reading=None):
        self.cache = Cache(db)
        self.wiki = wiki or sources.wiki
        self.reading = reading or sources.check_reading
        self.alias = {norm(k): v for k, v in read("aliases").items()}
        self.versions = read("versions")
        self.public = {}
        self.author_data = read("authors")
        self.by_isbn = {}
        for hit in read("doab"):
            self.public.setdefault(norm(hit["title"]), []).append(hit)
            if isbn13(hit["isbn"]):
                self.by_isbn[isbn13(hit["isbn"])] = hit
        for query in read("wiki"):
            for hit in query.get("hits", []):
                hit = self.enrich(hit)
                for label in [hit["title"], *hit["aliases"]]:
                    if norm(label):
                        self.public.setdefault(norm(label), []).append(hit)

    def enrich(self, hit):
        data = self.author_data.get(hit["id"], {})
        authors = data.get("authors", [])
        return dict(
            hit,
            aliases=hit.get("aliases", []) + data.get("titles", []),
            note=" · ".join([*authors, hit["note"]]),
        )

    @staticmethod
    def matches(term, hit):
        if not term:
            return False
        labels = [hit["title"], *hit.get("aliases", [])]
        # Match a full title, or the part before a subtitle separator.
        return any(
            term in (norm(label), norm(re.split("[：:]", label)[0])) for label in labels
        )

    def search(self, raw, online=False):
        if not isinstance(raw, str) or not 1 <= len(raw.strip()) <= 180:
            raise ValueError("请输入 1 到 180 个字符")
        q = raw.strip()
        fmt = FMT.search(q)
        kind = fmt[0].upper() if fmt else ""
        digital = kind and kind not in ("纸书", "纸质版")
        text = FMT.sub("", q).strip()
        if not norm(text):
            return result("invalid", "请补充书名或 ISBN。")
        nums = NUM.findall(text)
        if len(nums) > 1:
            return result("invalid", "请每行只填一个书号。")
        isbn = isbn13(nums[0]) if nums else ""
        if (nums and not isbn) or (
            not nums and re.fullmatch(r"(?i)(?:isbn[：:]?)?[\d\s-]{6,}", text)
        ):
            return result("invalid", "书号校验不通过，请核对数字。")
        name = NUM.sub("", text).strip()
        year = re.search(r"(?<!\d)(?:19\d{2}|20[012]\d)(?!\d)", name)
        wanted = year[0] if year else ""
        title = sources.title_only(name)
        hints = {
            e["title"]
            for e in self.versions
            if e["title"] in name or e["author"] in name
        }
        if "动手学深度学习" in name or norm(name) == "d2l":
            hints.add("动手学深度学习")
        if len(hints) > 1:
            return result("conflict", "书名或作者冲突，请核对，或每行一本。")
        if isbn:
            vers = [e for e in self.versions if e["isbn"] == isbn]
            if not vers:
                if hints:
                    return result("conflict", "未核实书名与书号对应关系。")
                if isbn in self.by_isbn:
                    return self.suggest([self.by_isbn[isbn]], kind)
                return result("unknown", "该书号通过校验，本地书目中没有对应版本。")
            if hints and vers[0]["title"] not in hints:
                return result("conflict", "书名和书号不一致。")
        else:
            vers = [e for e in self.versions if e["title"] in hints]
        if vers:
            if any(x in name for x in ("英文", "繁体", "原版", "译本")):
                return result("unknown", "没有符合语言要求的已核实版本。")
            if wanted:
                vers = [e for e in vers if e["year"] == wanted]
            for term in EDITION.findall(name):
                key = (
                    norm(term)
                    .replace("第", "")
                    .replace("初", "1")
                    .replace("一", "1")
                    .replace("二", "2")
                )
                vers = [v for v in vers if key in norm(v["edition"]).replace("初", "1")]
            if not vers:
                return result("conflict", "未收录同时满足这些条件的版本。")
            items = [
                dict(
                    e,
                    note=" · ".join(
                        filter(
                            None, [e["author"], e["publisher"], e["year"], e["edition"]]
                        )
                    ),
                )
                for e in vers
            ]
            leftover = (
                EDITION.sub("", name)
                .replace(items[0]["title"], "")
                .replace(items[0]["author"], "")
            )
            leftover = re.sub(
                r"(?i)isbn|[12]\d{3}\s*年?|帮我找|找书|请找|思维改变生活|找一下|找一本|帮我查|查一下",
                "",
                leftover,
            )
            guess = (not isbn and items[0]["title"] not in name) or bool(norm(leftover))
            state = (
                "choose"
                if len(vers) > 1 or guess
                else ("format_missing" if digital else "catalog")
            )
            msg = (
                "请核对候选版本。"
                if state == "choose"
                else "纸书记录已确认，库存与馆藏需另查。"
            )
            if digital:
                msg = f"仅查到纸书记录，未核实 {kind} 获取途径。"
            return result(state, msg, items, requested=kind, guess=guess)
        if "动手学深度学习" in hints:
            row = read("reading")
            if (
                wanted
                or EDITION.search(name)
                or re.search(
                    r"英文|繁体|出版社|精装|修订|TensorFlow|MXNet|Paddle|JAX",
                    name,
                    re.I,
                )
                or kind not in ("", "PDF", "电子书", "电子版")
            ):
                return result(
                    "format_missing",
                    "官网有中文在线版及 PDF，未核实指定版本或格式。",
                    [row],
                )
            if online:
                try:
                    row, via = self.cache.get("d2l:v2", self.reading, 1800)
                except Exception:
                    return result("retry", "官网核验暂不可用，请稍后重试。", [row])
            else:
                via = "snapshot"
            if time.time() - row["checked"] > 86400:
                return result("retry", "官网记录已过期，请联网复核。", [row])
            return result(
                "readable",
                "官网列有在线阅读和 PDF，文件可用性请以官网为准。",
                [row],
                via=via,
            )
        term = norm(title)
        alias = self.alias.get(term)
        alt = norm(alias[0]) if alias else ""
        items = self.public.get(term, [])
        if not items and alt:
            items = self.public.get(alt, [])
        if not items and len(term) >= 3:
            items = [
                e
                for k, rows in self.public.items()
                if k.startswith(term)
                for e in rows
                if self.matches(term, e)
            ][:10]
        # Explicit user author beats the first, sometimes unrelated, result.
        author = norm(name[len(title) :]) if name.startswith(title) else ""
        if author:
            alternatives = {"曼昆": "mankiw", "曼丘": "mankiw"}
            marker = alternatives.get(author, author)
            items = sorted(items, key=lambda h: marker not in norm(h["note"]))
        if items:
            return self.suggest(items, kind, alias=alias)
        if not online:
            return result("unknown", "本地目录未匹配，可试联网补查。")
        try:
            query = alias[0] if alias else title
            hits, via = self.cache.get(
                "wd:" + query.casefold(), lambda: self.wiki(query)
            )
        except Exception:
            return result("retry", "书源繁忙或暂不可用，已保留其他结果。")
        matches = [
            self.enrich(h)
            for h in hits
            if self.matches(norm(query), h)
            and not sources.NONBOOK.search(h.get("note", ""))
        ]
        if matches:
            return self.suggest(matches, kind, alias=alias, via=via)
        return result("empty", "本次未找到可靠候选，请补充书名或 ISBN。", via=via)

    @staticmethod
    def suggest(items, kind, alias=None, via="snapshot"):
        distinct = list({e["id"]: e for e in items}.values())
        if alias:
            last = norm(alias[1].split()[-1])
            distinct.sort(key=lambda e: last not in norm(e["note"]))
        note = "仅为书目候选，请核对作者与版本。"
        if alias:
            note += " 英文别名只用于检索。"
        if kind:
            note += " 未核实 " + kind + "。"
        return result("candidate", note, distinct[:3], via=via)
