"""Build a reflowable EPUB and a paginated, searchable PDF from the same text."""

import hashlib
import json
import re
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

from .pg_catalog import CACHE

ROOT = CACHE / "library"
TYPE = {"pdf": "application/pdf", "epub": "application/epub+zip"}
START = re.compile(
    r"^\*{3}\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK [^*]{1,380}?\*{3}\s*$",
    re.I | re.M,
)
END = re.compile(
    r"^\*{3}\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK [^*]{1,380}?\*{3}\s*$",
    re.I | re.M,
)
HEADING = re.compile(
    r"^(?:第[〇零○一二三四五六七八九十百千壹貳叁0-9]{1,7}[回章卷](?=\s|：|$)|(?:chapter|book|part)\s+(?:[ivxlcdm]+|[0-9]+)\b)",
    re.I,
)


def chapters(raw, number, lang):
    s = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    start = START.search(s)
    end = END.search(s)
    if (
        not start
        or not end
        or end.start() - start.end() < 650
        or (
            number != 74
            and not re.search(r"(?<!\d)" + str(number) + r"(?!\d)", s[: start.end()])
        )
    ):
        raise ValueError("Unverified edition")
    if re.search(
        r"copyrighted ebook|used by permission|permission of the copyright",
        s[: start.end()],
        re.I,
    ):
        raise ValueError("Restricted edition")
    zh = lang.startswith("zh")
    output = []
    body = []
    current = "卷首" if zh else "Opening pages"

    def append():
        if body:
            output.append(
                {
                    "name": current,
                    "body": body.copy(),
                    "long": sum(map(len, body)) > 1700,
                }
            )
            body.clear()

    text = s[start.end() : end.start()]
    if zh:
        text = re.sub(
            r"(?m)^(?=第[〇零○一二三四五六七八九十百千壹貳叁0-9]{1,7}[回章卷](?:\s|$))",
            "\n\n",
            text,
        )
        text = re.sub(r"(?m)^-{8,}\s*$", "", text)
    for chunk in re.split(r"\n[ \t　]*\n", text):
        lines = [x.strip() for x in chunk.splitlines() if x.strip()]
        if not lines:
            continue
        head = lines[0]
        if len(head) < 96 and (
            HEADING.match(head) or (number == 64317 and re.fullmatch("[IVX]+", head))
        ):
            append()
            current = head
            lines.pop(0)
        buf = ""
        for line in lines:
            if (
                zh
                and buf
                and (len(buf) > 800 or buf.endswith(("。", "！", "？", "」", "”")))
            ):
                body.append(buf)
                buf = ""
            buf += (" " if buf and not zh else "") + line
        if buf:
            body.append(buf)
    append()
    if not output:
        raise ValueError("Empty text")
    if len(output) == 1:
        output[0]["name"] = "正文" if zh else "Text"
    # Retain the source's notices verbatim, outside the reading flow.
    notices = (s[: start.end()] + "\n\n" + s[end.start() :]).strip()
    output.append(
        {
            "name": "来源与原文声明" if zh else "Source and notices",
            "body": [x.strip() for x in re.split("\n{2,}", notices) if x.strip()],
            "long": True,
        }
    )
    return output


def epub(doc, path):
    title, author, lang, ref = (
        escape(doc[x]) for x in ("title", "author", "lang", "ref")
    )
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def xhtml(name, body):
        return f'''<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}"><head><title>{name}</title><link rel="stylesheet" href="style.css" type="text/css"/></head><body>{body}</body></html>'''

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", TYPE["epub"], compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""",
        )
        z.writestr(
            "OEBPS/style.css",
            "body{line-height:1.76;margin:5%;font-family:serif} h1{font-size:1.5em;line-height:1.5;margin:2em 0 1em} p{margin:.45em 0;text-align:justify;white-space:pre-line} .cover{border-top:.25em solid #3659ca;padding:4em 0} a{overflow-wrap:anywhere}",
        )
        z.writestr(
            "OEBPS/title.xhtml",
            xhtml(
                title,
                f'<div class="cover"><h1>{title}</h1><p>{author}</p><br/><a href="{ref}">{ref}</a></div>',
            ),
        )
        manifest = [
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
            '<item id="title" href="title.xhtml" media-type="application/xhtml+xml"/>',
            '<item id="css" href="style.css" media-type="text/css"/>',
        ]
        spine = ['<itemref idref="title"/>', '<itemref idref="nav"/>']
        links = []
        for i, ch in enumerate(doc["chapters"]):
            key = f"c{i}"
            name = escape(ch["name"])
            manifest.append(
                f'<item id="{key}" href="{key}.xhtml" media-type="application/xhtml+xml"/>'
            )
            spine.append(f'<itemref idref="{key}"/>')
            links.append(f'<li><a href="{key}.xhtml">{name}</a></li>')
            text = "".join(f"<p>{escape(p)}</p>" for p in ch["body"])
            z.writestr(f"OEBPS/{key}.xhtml", xhtml(name, f"<h1>{name}</h1>" + text))
        toc = "目录" if lang.startswith("zh") else "Contents"
        z.writestr(
            "OEBPS/nav.xhtml",
            xhtml(
                toc,
                f'<nav epub:type="toc"><h1>{toc}</h1><ol>{"".join(links)}</ol></nav>',
            ),
        )
        z.writestr(
            "OEBPS/book.opf",
            f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">{ref}/findall-v1</dc:identifier><dc:title>{title}</dc:title><dc:creator>{author}</dc:creator><dc:language>{lang}</dc:language><dc:source>{ref}</dc:source><meta property="dcterms:modified">{stamp}</meta></metadata><manifest>{"".join(manifest)}</manifest><spine>{"".join(spine)}</spine></package>""",
        )
    with zipfile.ZipFile(path) as z:
        if z.testzip() or z.read("mimetype") != TYPE["epub"].encode():
            raise ValueError("Invalid package")
        for f in z.namelist():
            if f.endswith((".xhtml", ".opf", ".xml")):
                ET.fromstring(z.read(f))


def publish(src, title, dest, pages=None):
    ext = src.suffix[1:]
    with src.open("rb") as f:
        key = hashlib.file_digest(f, "sha256").hexdigest() + "." + ext
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / key
    # A second alias for a verified artifact must not replace the original inode.
    if target.is_file() and not target.is_symlink():
        with target.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == target.stem:
                src.unlink()
    if src.exists():
        src.replace(target)
    size = (dest / key).stat().st_size
    return {
        "format": ext.upper(),
        "path": "/files/" + key,
        "name": title + "." + ext,
        "bytes": size,
        "size": f"{size / 1048576:.1f} MB"
        if size > 1048576
        else f"{max(1, round(size / 1024))} KB",
        "pages": pages,
    }


def produce(raw, book, root=ROOT):
    doc = dict(book, chapters=chapters(raw, book["number"], book["lang"]))
    if book.get("simplify"):
        from .public_files import converter

        cc = converter()
        for ch in doc["chapters"][:-1]:
            ch["name"] = cc.convert(ch["name"])
            ch["body"] = [cc.convert(t) for t in ch["body"]]
        doc["chapters"][-1]["body"].insert(
            0, "本文件在原文基础上经简体转换，可能存在异体字差异。"
        )
    return render(doc, root)


def render(doc, root, original_epub=None):
    """Render verified chapters. Keep the upstream EPUB intact when available."""
    with tempfile.TemporaryDirectory(dir=root) as folder:
        temp = Path(folder)
        inp = temp / "source.json"
        inp.write_text(json.dumps(doc, ensure_ascii=False))
        if original_epub is None:
            epub(doc, temp / "book.epub")
        else:
            (temp / "book.epub").write_bytes(original_epub)
        pdf = temp / "book.pdf"
        if (root / "typeset").is_file():
            proc = subprocess.run(
                [root / "typeset", inp, pdf], capture_output=True, check=True, timeout=80
            )
            count = int(proc.stdout)
        else:
            from .portable_pdf import write
            count = write(doc, pdf)
        with pdf.open("rb") as f:
            if count < 2 or f.read(5) != b"%PDF-":
                raise ValueError("Bad PDF")
            f.seek(-200, 2)
            if b"%%EOF" not in f.read():
                raise ValueError("Unfinished PDF")
        return [
            publish(pdf, doc["title"], root / "out", count),
            publish(temp / "book.epub", doc["title"], root / "out"),
        ]
