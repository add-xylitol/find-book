"""Index reviewed Wikisource revision IDs and their digests without archiving texts.
Run offline on a directory of {oldid}.json action=parse formatversion=2 'parse' records.
No web results or unreviewed chapters are included by the live worker.
"""

import argparse, hashlib, json, re, unicodedata
from pathlib import Path
from bs4 import BeautifulSoup
from opencc import OpenCC

CC = OpenCC("t2s")


def simple(text):
    return CC.convert(unicodedata.normalize("NFKC", text)).strip()


def parse(raw):
    page = BeautifulSoup(raw, "html.parser").select_one(".mw-parser-output")
    root = page.select_one(".prp-pages-output") or page
    for tag in root.select(
        "table, script, style, figure, .ws-summary, .licenseContainer, .mw-editsection, .toc, .reference, .mw-references-wrap, .noprint, .ws-header, .ws-noexport, .navbox, .pagenum, .mw-indicators, .catlinks, .mw-empty-elt, .printfooter"
    ):
        tag.decompose()
    for tag in root.select("br"):
        tag.replace_with("\n")
    for tag in root.select("p,div,h1,h2,h3,h4,h5,blockquote,dd,dt,li"):
        tag.insert_after("\n")
    text = root.get_text().replace("\u200b", "").replace("\ufeff", "")
    text = "\n".join(
        re.sub(r"[ \t\u3000]+", " ", s.strip()) for s in text.splitlines() if s.strip()
    )
    if len(text) < 250 or re.search(
        "维基文库|維基文庫|尚未校對|待补充|未完成校对|[\x00-\x08]", text
    ):
        raise ValueError("missing or unclean transcription")
    return CC.convert(text)


def build(directory, out):
    pages = {}
    books = []
    staged = json.loads(Path(__file__).with_name("wiki_revisions.json").read_text())
    for entry in staged:
        parts = []
        for label, rev in entry["parts"]:
            key = str(rev)
            if key not in pages:
                row = json.loads((directory / (key + ".json")).read_text())
                if row["revid"] != rev:
                    raise ValueError("wrong revision")
                pages[key] = parse(row["text"])
            parts.append(
                [simple(label), rev, hashlib.sha256(pages[key].encode()).hexdigest()]
            )
        books.append(
            dict(
                number=-5_000_000 - entry["pageid"],
                title=simple(entry["title"]),
                author=simple(entry["author"]),
                traditional=entry["title"],
                by=entry["author"],
                ref=f"https://zh.wikisource.org/w/index.php?oldid={entry['revision']}",
                parts=parts,
            )
        )
    if len({b["number"] for b in books}) != len(books):
        raise ValueError("duplicate work")
    data = dict(
        credit="中文维基文库及各页贡献者，文字转为简体并重新排版。各章来源 https://zh.wikisource.org/w/index.php?oldid={revision} 。署名-相同方式共享 4.0 https://creativecommons.org/licenses/by-sa/4.0/",
        entries=books,
    )
    dump = lambda x: (
        json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    )
    (out / "wikisource.json").write_text(dump(data))
    print(
        len(books),
        "works",
        len(pages),
        "revisions",
        sum(map(len, pages.values())),
        "characters",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    build(args.directory, args.out)
