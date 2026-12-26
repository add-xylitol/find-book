"""Pinned catalogue of Kanseki transcriptions. Titles and all volume IDs must agree."""

import gzip
import io
import re
import tarfile
import unicodedata
from .engine import norm, read

PROVIDER = "汉籍库"
CATALOG = {}
CREDITS = read("kanseki")
for code, (title, author, traditional, by) in CREDITS["entries"].items():
    if not re.fullmatch(r"KR[1-4][a-z]\d{4}", code):
        raise ValueError("repository ID")
    n = -(
        3_000_000 + int(code[2]) * 200000 + (ord(code[3]) - 97) * 10000 + int(code[4:])
    )
    if n in CATALOG:
        raise ValueError("duplicate ID")
    CATALOG[n] = dict(
        number=n,
        title=title,
        author=author,
        display=title,
        lang="zh",
        repo=code,
        traditional=traditional,
        by=by,
        cn_source=PROVIDER,
        ref=f"https://github.com/kanripo/{code}/tree/master",
    )


def standard_chars(text):
    return text.translate(str.maketrans("説顔", "說顏"))


def title_key(text):
    return norm(standard_chars(text))


def corroborate(b, stated, chapters):
    """Recover one transcribed header error only with independent evidence in every volume."""
    title, by = title_key(b["traditional"]), title_key(b["by"])
    if (
        len(title) < 4
        or len(by) < 2
        or len(stated) != len(title)
        or sum(a != z for a, z in zip(title, stated)) != 1
        or len(chapters) < 3
    ):
        return False
    front = title_key("".join(chapters[0]["body"])[:700])
    if title not in front or by not in front or stated in front:
        return False
    for i, chapter in enumerate(chapters[1:], 1):
        label = title_key(chapter["name"])
        opening = title_key("".join(chapter["body"])[:140])
        # The indexed works have at most ninety volumes. Require a
        # consecutive label as well as a consecutive repository file ID.
        digits = "〇一二三四五六七八九"
        tens, units = divmod(i, 10)
        if tens > 9:
            return False
        expected = (
            (digits[tens] if tens > 1 else "")
            + ("十" if tens else "")
            + (digits[units] if units else "")
        )
        if label != "卷" + expected:
            return False
        if (
            not re.fullmatch(
                r"(?:欽定四庫全書)?"
                + re.escape(title + label)
                + r"[^一二三四五六七八九十百零〇]{0,6}"
                + re.escape(by)
                + r"(?:撰|著|編|述).*",
                opening,
            )
            or stated in opening
        ):
            return False
    return True


def parse(b, raw):
    """Read regular text members only, bounded even for a highly compressed archive."""
    if len(raw) > 6_000_000:
        raise ValueError("oversize")
    key = b["repo"]
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
            body = gz.read(10_000_001)
        if len(body) > 10_000_000:
            raise ValueError("unpacked size")
        files = {}
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:") as tf:
            revision = tf.pax_headers.get("comment", "")
            for i, m in enumerate(tf):
                if i > 240:
                    raise ValueError("too many entries")
                if m.isdir():
                    continue
                if (
                    not m.isfile()
                    or m.size > 3_000_000
                    or not m.name.startswith((key + "-master/", key + "-WYG/"))
                ):
                    raise ValueError("invalid member")
                part = m.name.split("/", 1)[1]
                if part == ".gitignore":
                    continue
                if part in files or not re.fullmatch(
                    rf"(?:Readme\.org|{key}_\d{{3}}\.txt)", part
                ):
                    raise ValueError("invalid part")
                files[part] = tf.extractfile(m).read().decode("utf-8-sig")
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ValueError("broken archive") from exc
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("missing revision")
    toc = files.pop("Readme.org", "")
    header = re.search(r"^#\+TITLE:\s*(.*?) / (WYG|SBCK|master)\s*$", toc, re.M)
    if not header:
        raise ValueError("title mismatch")
    paths = list(dict.fromkeys(re.findall(r"\[\[file:([^:\]]+\.txt)(?:::|\])", toc)))
    if (
        not paths
        or set(paths) != files.keys()
        or paths != [f"{key}_{i:03d}.txt" for i in range(len(paths))]
    ):
        raise ValueError("missing or unordered volume")
    chapters = []
    length = 0
    version = None
    for path in paths:
        text = files[path]
        book = re.search(r"^#\+TITLE: *(.*)$", text, re.M)
        if (
            not book
            or title_key(book[1]) != title_key(header[1])
            or not re.search(rf"^#\+PROPERTY: ID {key}\s*$", text, re.M)
        ):
            raise ValueError("wrong volume")
        base = re.search(r"^#\+PROPERTY: BASEEDITION (WYG|SBCK)\s*$", text, re.M)
        if (
            not base
            or header[2] not in ("master", base[1])
            or version not in (None, base[1])
        ):
            raise ValueError("wrong edition")
        version = base[1]
        if not re.search(rf"<pb:{key}_{version}_", text):
            raise ValueError("missing folio")
        labels = re.findall(
            r"\[\[file:" + re.escape(path) + r"(?:::[^\]]+)?\]\[([^\]]+)\]\]", toc
        )
        name = "、".join(
            dict.fromkeys(
                standard_chars(x).removeprefix(standard_chars(b["traditional"])).strip()
                or b["traditional"]
                for x in labels
            )
        )
        if name.isdigit():
            name = (
                ("卷" + name)
                if int(name)
                else (b["traditional"] if len(paths) == 1 else "卷首")
            )
        lines = []
        for line in text.splitlines():
            if line.startswith("#"):
                continue
            line = re.sub(r"<(?:pb|md):[^>]+>", "", line).replace("¶", "").strip()
            if line:
                lines.append(line)
        chars = sum(map(len, lines))
        if (
            chars < 30
            or not name
            or len(name) > 300
            or any(
                unicodedata.category(c) == "Cc" and c != "\t" for s in lines for c in s
            )
        ):
            raise ValueError("empty or invalid chapter")
        length += chars
        chapters.append(dict(name=name, body=lines, long=chars > 1700))
    if (
        length < 900
        or length > 1_500_000
        or (len(paths) == 1 and "提要" in chapters[0]["name"] and length < 1500)
    ):
        raise ValueError("insufficient text or oversized edition")
    notices = [
        "汉籍库 Kanseki Repository · "
        + {"WYG": "文渊阁四库全书本（WYG）", "SBCK": "四部丛刊本（SBCK）"}[version],
        f"https://github.com/kanripo/{key}/tree/{revision}",
        "目录来源 " + CREDITS["source"],
        "原文与本次文字排版按 CC BY-SA 4.0 共享。" + CREDITS["license"],
        "找一切重排，保留原有繁体字形，移去换页标记，简体化书名和作者索引用于检索。书中可能有异体字及转录误差。",
    ]
    if title_key(header[1]) != title_key(b["traditional"]):
        if not corroborate(b, title_key(header[1]), chapters):
            raise ValueError("title mismatch")
        notices.append("底本文件头与目录有一字差异，本版按各卷卷首题名与作者署名著录。")
    chapters.append(dict(name="来源与原文声明", body=notices, long=False))
    return dict(
        title=b["display"],
        author=b["author"],
        lang="zh",
        chapters=chapters,
        ref=b["ref"],
    )


def prepare(b, job, root):
    from .public_files import read_url
    from .waterfall import first_verified
    from . import edition

    key = b["repo"]
    if b != CATALOG[b["number"]]:
        raise ValueError("identity")

    def route(domain, path):
        return lambda stop: read_url(
            f"https://{domain}/kanripo/{key}/" + path,
            {"codeload.github.com", "github.com"},
            6_000_000,
            19,
            stop=stop,
        )

    doc = first_verified(
        job,
        [
            (PROVIDER, route("codeload.github.com", "tar.gz/refs/heads/master")),
            (PROVIDER, route("codeload.github.com", "tar.gz/refs/heads/WYG")),
        ],
        lambda raw: parse(b, raw),
        delay=3,
        timeout=27,
    )
    job.emit("compose", "已核对分卷，正在排版 PDF 和 EPUB")
    job.metrics["open_provider"] = "kanseki"
    return edition.render(doc, root)
