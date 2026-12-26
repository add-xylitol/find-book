"""Make a website release from a single explicitly selected and verified edition.

Run on the Mini. No account data, source identifiers or local paths are published.
Only install the resulting directory into a staged server release.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

from findall import delivery, file_store, site_library
from findall.engine import norm


def package(source, dest):
    # Some older readers accept an extra newline in mimetype. Strict readers do not.
    with zipfile.ZipFile(source) as z:
        if (
            z.read("mimetype").strip() != b"application/epub+zip"
            or "META-INF/encryption.xml" in z.namelist()
            or len(set(z.namelist())) != len(z.namelist())
            or sum(f.file_size for f in z.infolist()) > 400_000_000
            or z.testzip()
        ):
            raise ValueError("invalid EPUB")
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as out:
            out.writestr(
                "mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED
            )
            for name in z.namelist():
                if name == "mimetype" or name.endswith("/"):
                    continue
                if name.startswith("/") or "\\" in name or ".." in Path(name).parts:
                    raise ValueError("unsafe path")
                data = z.read(name)
                if name.endswith(".css"):
                    # The referenced Sony reader fonts do not ship in the book.
                    data = re.sub(
                        rb"@font-face\s*\{[^{}]*res:///opt/sony/[^{}]*\}", b"", data
                    )
                out.writestr(name, data)


def build(title, author, lang, dest):
    import pymupdf as fitz

    item = file_store.lookup(title + " " + author) or file_store.lookup(title)
    if not item or item.get("collection") or norm(item["title"]) != norm(title):
        raise ValueError("ambiguous edition")
    if norm(item["note"].split(" · ")[0]) != norm(author):
        raise ValueError("author mismatch")
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    book = dict(title=title, author=author, lang=lang, files=[])
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        for f in item["files"]:
            source, _ = file_store.resolve(Path(f["path"]).name)
            ext = source.suffix
            out = Path(tmp) / ("checked" + ext)
            if ext == ".epub":
                package(source, out)
            elif ext == ".pdf":
                with fitz.open(source) as pdf:
                    if pdf.needs_pass:
                        raise ValueError("encrypted")
                    if pdf.metadata.get("subject", "").startswith("个人阅读"):
                        pdf.set_metadata(dict(pdf.metadata, subject="EPUB 重排"))
                    pdf.save(out, garbage=3, deflate=True)
            else:
                raise ValueError("invalid format")
            with fitz.open(out) as doc:
                if (
                    doc.needs_pass
                    or doc.page_count < 3
                    or norm(doc.metadata.get("title") or "") != norm(title)
                    or norm(doc.metadata.get("author") or "") != norm(author)
                ):
                    raise ValueError("check book metadata")
                for page in (0, len(doc) // 2, len(doc) - 1):
                    doc[page].get_pixmap(matrix=fitz.Matrix(0.25, 0.25))
                size = out.stat().st_size
                with out.open("rb") as stream:
                    key = hashlib.file_digest(stream, "sha256").hexdigest() + ext
                book["files"].append(dict(key=key, bytes=size))
            out.replace(Path(tmp) / key)
        site_library.parse(book)
        for f in book["files"]:
            p = Path(tmp) / f["key"]
            if not delivery.verified(p, p.stem):
                raise ValueError("digest")
            p.replace(dest / p.name)
        manifest = Path(tmp) / "manifest.json"
        manifest.write_text(json.dumps(book, ensure_ascii=False))
        manifest.replace(
            dest
            / (
                hashlib.sha256((norm(title) + "\n" + norm(author)).encode()).hexdigest()
                + ".json"
            )
        )
    print(title, author, [(Path(f["key"]).suffix, f["bytes"]) for f in book["files"]])


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("title")
    args.add_argument("author")
    args.add_argument("lang", choices=["zh", "en"])
    args.add_argument("dest", type=Path)
    os.umask(0o077)
    build(**vars(args.parse_args()))
