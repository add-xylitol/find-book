"""Bounded child process for checking and optionally paginating a downloaded file."""

from pathlib import Path, PurePosixPath
import sys
import re
import subprocess
import zipfile
import json
import unicodedata


def norm(value):
    return "".join(
        c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum()
    )


def structure(path):
    from defusedxml import ElementTree as ET

    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if (
            len(names) > 15000
            or len(set(names)) != len(names)
            or any(
                PurePosixPath(n).is_absolute()
                or ".." in PurePosixPath(n).parts
                or "\\" in n
                for n in names
            )
            or "META-INF/encryption.xml" in names
            or sum(i.file_size for i in z.infolist()) > 380_000_000
            or z.read("mimetype").strip() != b"application/epub+zip"
            or z.testzip()
        ):
            raise ValueError("package")
        opf = (
            ET.fromstring(z.read("META-INF/container.xml"))
            .find(".//{*}rootfile")
            .get("full-path")
        )
        root = ET.fromstring(z.read(opf))
        if not root.findtext(".//{*}title") or not root.findall(".//{*}itemref"):
            raise ValueError("metadata")
        items = {i.get("id"): i.get("href") for i in root.findall(".//{*}item")}
        from urllib.parse import unquote
        import posixpath

        for section in root.findall(".//{*}itemref"):
            href = items.get(section.get("idref"))
            if not href:
                raise ValueError("spine")
            key = posixpath.normpath(
                posixpath.join(posixpath.dirname(opf), unquote(href.split("#")[0]))
            )
            if key not in names or not z.getinfo(key).file_size:
                raise ValueError("missing chapter")
        for n in names:
            if n.lower().endswith((".js", ".exe", ".sh", ".dylib")):
                raise ValueError("active content")
            if n.lower().endswith((".xhtml", ".html", ".htm", ".svg")):
                if re.search(
                    rb"<\s*(?:script|iframe|object|embed)\b|\son(?:load|error|click)\s*=|javascript\s*:",
                    z.read(n),
                    re.I,
                ):
                    raise ValueError("active content")


def ocr_page(page):
    """Read one downscaled bitmap with macOS Vision, never the original document."""
    import pymupdf as fitz

    program = Path.home() / ".cache/find-book/bin/findall-ocr"
    if not program.is_file() or program.is_symlink():
        return ""
    try:
        scale = min(3.0, 1650 / max(1, page.rect.width, page.rect.height))
        image = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        if image.width * image.height > 3_000_000:
            return ""
        run = subprocess.run(
            [program], input=image.tobytes("png"), capture_output=True, timeout=4
        )
        return (
            run.stdout[:24000].decode("utf-8", "ignore") if not run.returncode else ""
        )
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired):
        return ""


def han(text):
    return len(re.findall("[一-鿿]", text))


def scan_evidence(doc):
    # Include a body page, even when the front matter alone contains enough text.
    pages = dict.fromkeys([0, len(doc) // 2, 1, 2, min(8, len(doc) - 1)])
    text = []
    for page in pages:
        if doc[page].get_images():
            text.append(ocr_page(doc[page]))
    return "\n".join(text)


def validate(path, spec):
    import pymupdf as fitz

    fitz.TOOLS.mupdf_display_errors(False)
    is_pdf = path.suffix == ".pdf"
    if is_pdf:
        with path.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise ValueError("magic")
            stream.seek(-min(path.stat().st_size, 2048), 2)
            if b"%%EOF" not in stream.read():
                raise ValueError("unfinished")
    else:
        structure(path)
    with fitz.open(path) as doc:
        if doc.needs_pass or not 3 <= doc.page_count <= 8000 or doc.is_pdf != is_pdf:
            raise ValueError("unreadable")
        if is_pdf and doc.is_repaired:
            raise ValueError("unfinished")
        if is_pdf and (
            doc.embfile_count()
            or any(
                x in path.read_bytes()
                for x in (b"/JavaScript", b"/Launch ", b"/EmbeddedFiles")
            )
        ):
            raise ValueError("unsafe pdf")
        for n in (0, len(doc) // 2, len(doc) - 1):
            page = doc[n]
            if (
                page.rect.is_empty
                or not page.get_pixmap(
                    matrix=fitz.Matrix(0.18, 0.18), clip=fitz.Rect(0, 0, 2400, 3000)
                ).samples
            ):
                raise ValueError("page")
        info = doc.metadata or {}
        head = " ".join(doc[i].get_text()[:8000] for i in range(min(10, len(doc))))
        if not spec.get("pinned"):
            scanned = (
                is_pdf
                and spec.get("zh")
                and han(head) < 25
                and any(doc[i].get_images() for i in range(min(10, len(doc))))
            )
            if scanned:
                # A catalogue language field alone is never sufficient.
                evidence = scan_evidence(doc)
                if han(evidence) < 25:
                    raise ValueError("scan")
                head += "\n" + evidence
            expected = norm(spec["title"])
            title = norm(info.get("title") or "")
            content = norm(head)
            if not expected or not any(
                title.startswith(key) or key in content
                for key in [
                    expected,
                    *(norm(v) for v in spec.get("numbered_titles", ())),
                ]
                if key
            ):
                raise ValueError("title")
            if scanned and not any(
                key in norm(evidence)
                for key in [
                    expected,
                    *(norm(v) for v in spec.get("numbered_titles", ())),
                ]
                if key
            ):
                # A matching filename/metadata plus an unrelated Chinese scan is insufficient.
                raise ValueError("scan")
            wanted = spec.get("author_key", "")
            credited = norm((info.get("author") or "") + head)
            if wanted and not any(
                norm(name) in credited
                for name in [wanted, *spec.get("author_aliases", ())]
                if norm(name)
            ):
                raise ValueError("author")
            if spec.get("zh") and han(head) < 25:
                raise ValueError("language")
        if spec.get("doi"):
            # Verify identity and the book's own distribution notice. A licence
            # attached only to the catalogue's metadata does not qualify.
            text = re.sub(r"\s+", "", head).casefold()
            # Permit line wraps inside identifiers. Do not concatenate the DOI
            # to the first digit of a new ISBN on the following line.
            doi = r"\s*".join(map(re.escape, spec["doi"].casefold()))
            if not is_pdf or not re.search(
                r"(?<!\d)" + doi + r"(?![.][a-z0-9]|[a-z0-9])", head.casefold()
            ):
                raise ValueError("publisher DOI")
            isbn = r"[-‐‑–\s]*".join(map(re.escape, spec["isbn"]))
            if not re.search(r"(?<!\d)" + isbn + r"(?!\d)", head):
                raise ValueError("publisher ISBN")
            if not re.search(r"creativecommons\.org/licenses/by/4\.0", text):
                raise ValueError("missing open licence")
            if re.search(r"creativecommons\.org/licenses/by-nc", text):
                raise ValueError("licence conflict")
        out = {"pages": len(doc) if is_pdf else None, "toc": len(doc.get_toc())}
        top = [s[1].strip() for s in doc.get_toc() if s[0] == 1 and s[1].strip()]
        if (
            top
            and not spec.get("pinned")
            and re.search("部曲|合订本|全集|套装|合集|omnibus", top[0], re.I)
            and norm(top[0]) != norm(spec["title"])
        ):
            if not any(norm(n) == norm(spec["title"]) for n in top[1:]):
                raise ValueError("collection")
            out["collection"] = top[0][:70]
        if not is_pdf and spec.get("reflow"):
            try:
                doc.layout(width=430, height=655, fontsize=14)
                if len(doc) > 2000:
                    # A long novel may fit on A4 without reducing the type size.
                    doc.layout(width=595, height=842, fontsize=14)
                if len(doc) > 2000:
                    return out
                with fitz.open("pdf", doc.convert_to_pdf()) as pdf:
                    if doc.get_toc():
                        pdf.set_toc(doc.get_toc())
                    pdf.set_metadata(
                        dict(
                            title=spec["title"],
                            author=info.get("author") or "",
                            subject="个人阅读 · EPUB 重排",
                        )
                    )
                    # Stable outputs let identical reflows share one storage key.
                    pdf.save(
                        path.with_suffix(".pdf"),
                        garbage=3,
                        deflate=True,
                        no_new_id=True,
                    )
                with fitz.open(path.with_suffix(".pdf")) as result:
                    if (
                        len(result) == len(doc)
                        and not result.needs_pass
                        and 3 <= len(result)
                    ):
                        for n in (0, len(result) // 2, len(result) - 1):
                            result[n].get_pixmap(matrix=fitz.Matrix(0.15, 0.15))
                        out["reflow"] = len(result)
            except Exception:
                pass
        return out


def failure_code(exc):
    # Only a small allowlist crosses the process boundary, never file text.
    if isinstance(exc, (KeyError, zipfile.BadZipFile)):
        return "incomplete_file"
    if isinstance(exc, ValueError):
        reason = str(exc)
        if reason in {"title", "author", "collection"}:
            return "wrong_edition"
        if reason in {"unfinished", "spine", "missing chapter", "magic", "page"}:
            return "incomplete_file"
        if reason in {"unsafe pdf", "active content"}:
            return "unsafe_file"
        if reason == "language":
            return "wrong_language"
        if reason == "scan":
            return "scan_unclear"
    return "invalid_file"


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (35, 40))
    resource.setrlimit(resource.RLIMIT_FSIZE, (181000000, 181000000))
    try:
        print(json.dumps(validate(Path(sys.argv[1]), json.load(sys.stdin))))
    except Exception as exc:
        print(json.dumps({"error": failure_code(exc)}))
        sys.exit(1)
