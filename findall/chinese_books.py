"""Shared public catalogue. Only the rendering worker needs the actual text."""

import hashlib, json
import threading
import time
from functools import lru_cache
from . import kanseki
from .engine import norm, read

WIKI = "中文维基文库"
LAW = "法律文本"
STATUTES = read("laws")
CATALOG = dict(kanseki.CATALOG)
for row in read("wikisource")["entries"]:
    if row["number"] in CATALOG:
        raise ValueError("duplicate ID")
    CATALOG[row["number"]] = dict(row, cn_source=WIKI, display=row["title"], lang="zh")


for row in STATUTES["entries"]:
    if row["number"] in CATALOG:
        raise ValueError("duplicate ID")
    title = row["title"]
    CATALOG[row["number"]] = dict(
        row,
        cn_source=LAW,
        display=title + "（" + row["issued"] + "公布）",
        lang="zh",
        traditional=title,
        by=row["author"],
        short=title.removeprefix("中华人民共和国"),
    )


def _law_text(b):
    from .ops import law_editions
    from .public_files import read_url

    key = b["ref"].split("=")[-1]
    url = ("https://raw.githubusercontent.com/lawtext/laws/" + law_editions.REV
           + "/content/法律/" + key + ".md")
    raw = read_url(url, {"raw.githubusercontent.com"}, 900_000)
    return law_editions.parse(key, raw.decode())[1]


def law_document(b):
    text = _law_text(b)
    if hashlib.sha256(text.encode()).hexdigest() != b["sha256"]:
        raise ValueError("invalid text")
    notes = [
        b["author"] + " · " + b["issued"] + " 公布文本",
        "国家法律法规数据库 " + b["ref"],
        "文字底本 lawtext/laws · " + STATUTES["source"],
        "本文件为便于阅读的文字重排版，已调整条文和目录排版。核对适用版本及正式文本请查国家法律法规数据库。",
    ]
    chapters = [dict(name="版本与来源", body=notes, long=False)]
    parts = []
    # Split only on standalone chapter or volume headings, never within an article.
    import re

    for line in text.splitlines():
        if re.fullmatch(
            r"第[一二三四五六七八九十百千零]+[编章]\s+[^，。；：]{1,48}", line
        ):
            chapters.append(dict(name=line, body=[], long=False))
        else:
            chapters[-1]["body"].append(line)
    for chapter in chapters:
        if not chapter["body"]:
            parts.append(chapter["name"])
        else:
            chapter["name"] = " · ".join(parts + [chapter["name"]])
            parts.clear()
            chapter["long"] = sum(map(len, chapter["body"])) > 1700
    if parts:
        raise ValueError("empty final chapter")
    return dict(
        title=b["display"],
        author=b["author"],
        lang="zh",
        ref=b["ref"],
        chapters=[c for c in chapters if c["body"]],
    )


@lru_cache(maxsize=1)
def by_author():
    lookup = {}
    for n, b in CATALOG.items():
        for title in {
            norm(b["title"]),
            norm(b["traditional"]),
            norm(b.get("short", b["title"])),
        }:
            for author in {norm(b["author"]), norm(b["by"])}:
                for key in (author + title, author + "的" + title, title + author):
                    lookup.setdefault(key, []).append(n)
    return lookup


_wiki_lock = threading.Lock()
_next_request = 0


def _chapter(rev):
    from .ops import wiki_editions
    from .public_files import read_url

    url = ("https://zh.wikisource.org/w/api.php?action=parse&oldid="
           + str(int(rev)) + "&prop=text%7Crevid&format=json&formatversion=2")
    data = json.loads(read_url(url, {"zh.wikisource.org"}, 1_500_000))
    if data.get("error", {}).get("code") == "ratelimited":
        from .waterfall import Limited
        raise Limited()
    page = data["parse"]
    if page["revid"] != rev:
        raise ValueError("wrong revision")
    return wiki_editions.parse(page["text"])


def pages(b):
    revisions = list(dict.fromkeys(rev for _, rev, _ in b["parts"]))
    from .waterfall import Limited

    # Respect MediaWiki throttling. Keep finished chapters only inside this job
    # so retrying one revision never downloads its predecessors again.
    global _next_request
    deadline = time.monotonic() + 68
    content = {}
    for rev in revisions:
        for attempt in range(3):
            with _wiki_lock:
                if max(_next_request, time.monotonic()) >= deadline:
                    raise Limited()
                time.sleep(max(0, _next_request - time.monotonic()))
                _next_request = time.monotonic() + 1.1
                try:
                    content[str(rev)] = _chapter(rev)
                    break
                except Limited as error:
                    delay = max(getattr(error, "retry_after", 0), 3 * (2 ** attempt))
                    _next_request = time.monotonic() + delay
                    if attempt == 2 or _next_request >= deadline:
                        raise
    return content


def document(b, content):
    chapters = []
    notices = [
        "作品原著 " + b["by"] + "。文字来自中文维基文库及所列各页贡献者。",
        "找一切文字重排版。转为简体，去除导航、图片、页面标记和部分注释。原页面和各次编辑署名可由下列链接查阅。",
        "本版文字按知识共享 署名-相同方式共享 4.0 国际协议共享。https://creativecommons.org/licenses/by-sa/4.0/",
        b["ref"],
    ]
    for name, rev, digest in b["parts"]:
        text = content.get(str(rev))
        if not text or hashlib.sha256(text.encode()).hexdigest() != digest:
            raise ValueError("missing or invalid chapter")
        chapters.append(dict(name=name, body=text.splitlines(), long=len(text) > 1700))
        notices.append(f"{name}  https://zh.wikisource.org/w/index.php?oldid={rev}")
    if not chapters:
        raise ValueError("empty text")
    chapters.append(dict(name="来源与原文声明", body=notices, long=False))
    return dict(
        title=b["title"], author=b["author"], lang="zh", ref=b["ref"], chapters=chapters
    )


def prepare(b, job, root):
    if CATALOG[b["number"]] != b:
        raise ValueError("identity")
    if b["cn_source"] == kanseki.PROVIDER:
        return kanseki.prepare(b, job, root)
    from . import edition

    doc = law_document(b) if b["cn_source"] == LAW else document(b, pages(b))
    job.emit("compose", "已核对完整章节，正在排版 PDF 和 EPUB")
    job.metrics["open_provider"] = "statutes" if b["cn_source"] == LAW else "wikisource"
    return edition.render(doc, root)
