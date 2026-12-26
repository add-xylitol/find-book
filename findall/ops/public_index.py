"""Export only searchable public-catalogue records. Recheck RDF before each new publication."""

import gzip, json, re, sqlite3
from findall.pg_catalog import INDEX, CACHE
from findall.public_files import converter
from findall.engine import norm


def historic(author):
    years = re.search(r"[-–](\d{3,4})\??(?:\s|$)", author)
    if years and int(years[1]) < 1950:
        return True
    return bool(
        re.search(r"B\.C\.|active (?:[1-9]|1[0-8])(?:st|th|rd|nd) century", author)
    )


def build():
    cc = converter()
    rows = []
    with sqlite3.connect(INDEX.as_uri() + "?mode=ro", uri=True) as db:
        for n, title, author, lang in db.execute(
            "SELECT id,title,authors,lang FROM titles WHERE lang IN ('en','zh') ORDER BY id"
        ):
            if (
                "[" in author
                or not author
                or len(author) > 95
                or len(title) > 130
                or len(norm(title)) < 2
            ):
                continue
            if not all(historic(name) for name in author.split(";")):
                continue
            if re.search(
                r"volume |第[一二三四五六七八九十]+冊|卷之|\d+[-—]\d+|\[Illustrator\]|\[Translator\]",
                title,
                re.I,
            ):
                continue
            label = cc.convert(title) if lang == "zh" else title
            rows.append([n, title, author, lang, label])
    if len(rows) < 5000:
        raise ValueError("index")
    path = CACHE / "public-index.gz"
    tmp = path.with_suffix(".new")
    with gzip.open(tmp, "wt", encoding="utf8") as f:
        json.dump(rows, f, ensure_ascii=False)
    tmp.replace(path)
    print("index", len(rows), "zh", sum(r[3] == "zh" for r in rows))


if __name__ == "__main__":
    build()
