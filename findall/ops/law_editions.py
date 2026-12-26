"""Index dated statutory texts, excluding editorial material, repealed or partial items.
Input is the complete lawtext/laws source tarball at REV. No live-network fetching.
"""

import argparse
from datetime import date
import hashlib, json, re, tarfile
from pathlib import Path

REV = "99aa8dd820d2429e775e45db3c8c3f52ac4fe708"
AS_OF = "2026-12-22"
SOURCE = "https://github.com/lawtext/laws/tree/" + REV
ARTICLE = re.compile(r"^- \*\*第([一二三四五六七八九十百千零]+)条\*\*\s*\S", re.M)


def number(text):
    result = digit = 0
    for c in text:
        if c in "十百千":
            result += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[c]
            digit = 0
        else:
            digit = "零一二三四五六七八九".index(c)
    return result + digit


def parse(key, s):
    header, sep, body = s.partition("\n---\n")
    if not sep:
        return

    def get(k):
        m = re.search(r"^" + k + r": (.+)$", header, re.M)
        return m[1].strip("'") if m else ""

    if get("id") != key or get("group") != "法律" or get("status") != "有效":
        return
    title, author, issued, effective = map(
        get, ["title", "author", "publication_date", "effective_date"]
    )
    ref = "https://flk.npc.gov.cn/detail?id=" + key
    if (
        not re.fullmatch(r"中华人民共和国[一-鿿]{1,26}法典?", title)
        or ref not in header
    ):
        return
    if author not in {"全国人民代表大会", "全国人民代表大会常务委员会"}:
        return
    if (
        not issued
        or not effective
        or max(date.fromisoformat(x) for x in (issued, effective))
        > date.fromisoformat(AS_OF)
    ):
        return
    body = re.sub(r"^> +", "", body.strip(), flags=re.M)
    if (
        not body.startswith("**" + title + "**")
        or len(body) < 1000
        or re.search(r"[|<>{}\[\]]|http:|https:", body)
    ):
        return
    nums = [number(v) for v in ARTICLE.findall(body)]
    if (
        len(nums) < 10
        or nums != list(range(1, len(nums) + 1))
        or "施行" not in body[-700:]
    ):
        return
    # Keep the promulgation note. The renderer builds its own chapter list.
    body = re.sub(r"(?ms)^#+\s*目\s*录\s*?$.*?^---\s*$", "", body, count=1)
    if [number(v) for v in ARTICLE.findall(body)] != nums:
        return
    lines = []
    for line in body.splitlines()[1:]:
        clean = re.sub(r"^[#>\-\s]+", "", line.strip()).replace("**", "").strip()
        if clean:
            lines.append(clean)
    text = "\n".join(lines)
    if "*" in text or not lines[0].startswith("（"):
        return
    return dict(
        title=title,
        author=author,
        number=-(10_000_000 + int(key[-11:], 16)),
        issued=issued,
        articles=len(nums),
        ref=ref,
        sha256=hashlib.sha256(text.encode()).hexdigest(),
    ), text


def build(archive, out):
    records = {}
    texts = {}
    with tarfile.open(archive, "r:gz") as tf:
        if tf.pax_headers.get("comment") != REV:
            raise ValueError("revision")
        for m in tf:
            name = re.fullmatch(
                "laws-" + REV + "/content/法律/([a-f0-9]{32})[.]md", m.name
            )
            if not name or not m.isfile() or m.size > 900000:
                continue
            got = parse(name[1], tf.extractfile(m).read().decode())
            if not got:
                continue
            b, text = got
            key = str(b["number"])
            if b["title"] in records or key in texts:
                raise ValueError("duplicate")
            records[b["title"]] = b
            texts[key] = text
    if len(records) < 50:
        raise ValueError("unexpected coverage")
    metadata = dict(
        source=SOURCE, date=AS_OF, entries=[records[k] for k in sorted(records)]
    )

    def dump(obj):
        return (
            json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            + "\n"
        )

    (out / "laws.json").write_text(dump(metadata))
    print(
        len(records),
        "dated editions",
        sum(b["articles"] for b in records.values()),
        "articles",
        len(dump(texts).encode()),
        "bytes",
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("out", type=Path)
    a = cli.parse_args()
    build(a.archive, a.out)
