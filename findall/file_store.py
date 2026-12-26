"""Owner-only content-addressed storage for validated downloads, separate from the catalogue."""

from . import live
import hashlib, json, os, re, sys, subprocess, tempfile, threading
from pathlib import Path
from . import delivery, edition, store_budget
from .engine import FMT, norm

ROOT = edition.ROOT.parent / "downloads"
LIMIT = 4 * 1024**3
RENDER_LOCKS = [threading.Lock() for _ in range(23)]
LOCKS = [threading.Lock() for _ in range(47)]


def key(q):
    return hashlib.sha256(norm(FMT.sub("", q)).encode()).hexdigest()


def wanted(q):
    fmt = FMT.search(q)
    return fmt[0].upper() if fmt and fmt[0].upper() in ("PDF", "EPUB") else ""


def lookup(q, root=ROOT):
    if live.ROLE and root == ROOT:
        return None
    if re.search(r"纸质|纸书|有声|MOBI", q, re.I):
        return
    try:
        direct = root / (key(q) + ".json")
        if direct.is_file():
            item = json.loads(direct.read_text())
        else:
            # Only reuse an unambiguous, verified copy under its plain title or named author.
            term = norm(FMT.sub("", q))
            if not term or re.search("单行|影印|初版|繁体|简体|出版社", q):
                return
            candidates = {}
            for path in root.glob("*.json"):
                row = json.loads(path.read_text())
                if row.get("kind") != "private_file":
                    continue
                name = norm(row.get("work") or row["title"])
                by = norm(row.get("note", "").split(" · ")[0])
                if not name or not (term.startswith(name) or term.endswith(name)):
                    continue
                suffix = (
                    term[len(name) :] if term.startswith(name) else term[: -len(name)]
                )
                if not suffix and row.get("require_author"):
                    continue
                if suffix and not (len(suffix) > 1 and suffix in by):
                    continue
                candidates[row["ref"]] = row
            if len(candidates) != 1:
                return
            item = next(iter(candidates.values()))
        files = [f for f in item["files"] if resolve(Path(f["path"]).name, root)]
        if files and not any(f["format"] == "PDF" for f in files):
            epub = next((f for f in files if f["format"] == "EPUB"), None)
            if epub:
                try:
                    meta = json.loads(rendition(epub, root).read_text())
                    pdf_name = Path(meta["path"]).name
                    if (
                        meta["format"] == "PDF"
                        and meta.get("derived_from", Path(epub["path"]).name)
                        == Path(epub["path"]).name
                        and pdf_name.endswith(".pdf")
                        and resolve(pdf_name, root)
                    ):
                        files.append(meta)
                        item = describe(item)
                except (OSError, KeyError, ValueError, TypeError):
                    pass
        fmt = wanted(q)
        if not files or (fmt and not any(f["format"] == fmt for f in files)):
            return
        return dict(item, files=sorted(files, key=lambda f: f["format"] != fmt))
    except (OSError, KeyError, ValueError, TypeError):
        return


def bound_titles(q):
    if live.ROLE:
        return []
    """Show exact, previously confirmed titles without relaxing author matching."""
    from . import choices

    term = norm(FMT.sub("", q))
    if not term or choices.LANG.search(q):
        return
    seen = set()
    for path in ROOT.glob("*.json"):
        try:
            row = json.loads(path.read_text())
            if (
                row.get("kind") != "private_file"
                or not row.get("require_author")
                or row.get("collection")
                or norm(row["title"]) != term
            ):
                continue
            author = choices.clean_author(row["note"].split(" · ")[0])
            if not author or norm(author) in seen:
                continue
            entry = dict(title=row["title"], author=author)
            # Verify the same bound lookup that the next click will perform.
            hit = lookup(choices.bound_query(q, entry))
            if hit and row.get("ref") and hit.get("ref") == row["ref"]:
                seen.add(norm(author))
                yield entry
                if len(seen) == 9:
                    return
        except (AttributeError, OSError, KeyError, TypeError, ValueError):
            continue


def resolve(filename, root=ROOT):
    if live.ROLE and root == ROOT:
        return None
    if not re.fullmatch(r"[a-f0-9]{64}\.(?:epub|pdf)", filename):
        return
    path = root / "out" / filename
    try:
        if not delivery.verified(path, path.stem):
            return
        meta = json.loads(path.with_suffix(path.suffix + ".json").read_text())
        if (
            meta["path"] == "/files/" + filename
            and meta["bytes"] == path.stat().st_size
        ):
            return path, meta["name"]
    except (KeyError, TypeError, ValueError, OSError):
        return


def original(ref, fmt, root=ROOT):
    if live.ROLE and root == ROOT:
        return None
    """Find a previously acquired original by exact upstream identity, before spending."""
    if not ref or fmt not in ("PDF", "EPUB"):
        return
    for path in root.glob("*.json"):
        try:
            row = json.loads(path.read_text())
            if row.get("kind") != "private_file" or row["ref"] != ref:
                continue
            for f in row["files"]:
                if f.get("format") != fmt or f.get("derived_from"):
                    continue
                if fmt == "PDF" and "PDF 由 EPUB 重排" in row.get("note", ""):
                    continue
                name = Path(f["path"]).name
                match = resolve(name, root)
                if match and name.endswith("." + fmt.lower()):
                    return match[0].read_bytes()
        except (KeyError, ValueError, TypeError, OSError, AttributeError):
            continue


def write_meta(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as stream:
        json.dump(data, stream, ensure_ascii=False)
        tmp = Path(stream.name)
    tmp.replace(path)


class InvalidFile(ValueError):
    def __init__(self, reason):
        from .recovery import CHECKS

        self.reason = (
            reason if isinstance(reason, str) and reason in CHECKS else "invalid_file"
        )
        super().__init__(self.reason)


def describe(item):
    label = "PDF 由 EPUB 重排"
    return (
        item
        if label in item.get("note", "")
        else dict(item, note=item.get("note", "") + " · " + label)
    )


def cleanup(root=ROOT, *, dry=False):
    with store_budget.guard(root):
        return store_budget.audit(root, LIMIT, dry=dry)


def sweep():
    def watch():
        while True:
            try:
                cleanup()
            except OSError:
                pass
            threading.Event().wait(1800)

    threading.Thread(target=watch, daemon=True, name="findall-renditions").start()


def preflight(size, root=ROOT):
    if live.ROLE:
        root = live.current()
    with store_budget.guard(root):
        store_budget.admit(root, LIMIT, size, staging=size)


def inspect(source, spec):
    p = subprocess.run(
        [sys.executable, "-I", Path(__file__).with_name("inspect_file.py"), source],
        input=json.dumps(spec).encode(),
        capture_output=True,
        timeout=45,
        env={
            k: v
            for k, v in os.environ.items()
            if k in ("HOME", "TMPDIR", "PATH", "LANG")
        },
    )
    if p.returncode:
        try:
            reason = json.loads(p.stdout[:512])["error"]
        except (ValueError, KeyError, TypeError):
            reason = "invalid_file"
        raise InvalidFile(reason)
    return json.loads(p.stdout)


def rendition(epub, root):
    return root / "out" / (Path(epub["path"]).stem + ".rendition.json")


def current(epub, root):
    try:
        meta = json.loads(rendition(epub, root).read_text())
        name = Path(meta["path"]).name
        if (
            meta["format"] == "PDF"
            and name.endswith(".pdf")
            and meta.get("derived_from", Path(epub["path"]).name)
            == Path(epub["path"]).name
            and resolve(name, root)
        ):
            return meta
    except (OSError, KeyError, ValueError, TypeError):
        return


def save_pdf(src, title, pages, epub, root):
    """Caller holds the store lock. An original PDF always wins over an evictable copy."""
    if existing := current(epub, root):
        return existing
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    prior = resolve(sha + ".pdf", root)
    if not prior:
        store_budget.admit(root, LIMIT, src.stat().st_size, generated=True)
    pdf = edition.publish(src, title, root / "out", pages)
    if not prior:
        pdf["derived_from"] = Path(epub["path"]).name
        write_meta(root / "out" / (sha + ".pdf.json"), pdf)
    write_meta(rendition(epub, root), pdf)
    return pdf


def register(q, raw, ext, item, spec, root=ROOT):
    if live.ROLE:
        root = live.current()
    if ext not in ("PDF", "EPUB") or not 512 < len(raw) <= 181_000_000:
        raise ValueError("format")
    key_name = hashlib.sha256(raw).hexdigest() + "." + ext.lower()
    if not resolve(key_name, root):
        preflight(len(raw), root)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        source = Path(folder) / ("input." + ext.lower())
        source.write_bytes(raw)
        # Reuse the same rendition across aliases, but validate each request's identity.
        if ext == "EPUB" and current({"path": key_name}, root):
            spec = dict(spec, reflow=False)
        meta = inspect(source, spec)
        if meta.get("collection"):
            item = dict(
                item,
                work=item["title"],
                title=meta["collection"],
                collection=True,
                note="合订本，目录含《" + item["title"] + "》 · " + item["note"],
            )
        title = safe_title(item)
        with store_budget.guard(root):
            if not resolve(key_name, root):
                store_budget.admit(root, LIMIT, len(raw))
            original = edition.publish(source, title, root / "out", meta["pages"])
            write_meta(root / "out" / (key_name + ".json"), original)
            files = [original]
            previous = lookup(FMT.sub("", q), root)
            if (
                previous
                and previous["ref"] == item["ref"]
                and previous["title"] == item["title"]
            ):
                files.extend(
                    f
                    for f in previous["files"]
                    if f["format"] != ext and not f.get("derived_from")
                )
            write_meta(root / (key(q) + ".json"), dict(item, files=files))
            if ext == "EPUB" and meta.get("reflow"):
                try:
                    save_pdf(
                        source.with_suffix(".pdf"),
                        title,
                        meta["reflow"],
                        original,
                        root,
                    )
                except OSError:
                    # A full rendition cache must not lose a valid incoming EPUB.
                    if wanted(q) == "PDF":
                        raise
        return lookup(q, root)


def safe_title(item):
    return re.sub(r'[/\\:*?"<>|]', " ", item["title"]).strip()[:72] or "书籍"


def restore(cached, job, root=ROOT, *, explicit=False):
    """Regenerate only previously offered reflows, or an expressly requested PDF."""
    if not cached or any(f["format"] == "PDF" for f in cached["files"]):
        return cached
    epub = next((f for f in cached["files"] if f["format"] == "EPUB"), None)
    if not epub or (not explicit and not rendition(epub, root).is_file()):
        return cached
    key_name = Path(epub["path"]).name
    if not store_budget.FILE.fullmatch(key_name):
        return cached
    with RENDER_LOCKS[int(key_name[:6], 16) % len(RENDER_LOCKS)]:
        pdf = current(epub, root)
        if not pdf:
            obj = resolve(key_name, root)
            if not obj:
                return cached
            try:
                job.emit("compose", "用现有 EPUB 重新排版 PDF")
                with tempfile.TemporaryDirectory(dir=root) as tmp:
                    src = Path(tmp) / "input.epub"
                    os.link(obj[0], src)
                    meta = inspect(
                        src,
                        dict(title=cached.get("work") or cached["title"], reflow=True),
                    )
                    if not meta.get("reflow"):
                        return cached
                    with store_budget.guard(root):
                        pdf = save_pdf(
                            src.with_suffix(".pdf"),
                            safe_title(cached),
                            meta["reflow"],
                            epub,
                            root,
                        )
            except (OSError, ValueError, subprocess.SubprocessError):
                if explicit:
                    raise
                return cached
        return dict(describe(cached), files=[*cached["files"], pdf])


def ready(job, item, cached=False):
    if (
        cached
        and wanted(getattr(job, "query", "")) != "EPUB"
        and item.get("kind") == "private_file"
        and not item.get("collection")
    ):
        item = restore(item, job)
    if not live.ROLE and item.get("kind") == "private_file":
        for f in item["files"]:
            if f["format"] == "EPUB" and f.get("path"):
                try:
                    os.utime(rendition(f, ROOT), None, follow_symlinks=False)
                except OSError:
                    pass
    job.emit("source", item["source"], via="cache" if cached else "live", count=1)
    job.emit("validated", "已核验文件格式、内容和完整性")
    job.metrics["file_origin"] = "cache" if cached else "network"
    formats = " / ".join(f["format"] for f in item["files"])
    label = "合订本，含所查作品。" if item.get("collection") else ""
    return dict(
        state="download", message=label + f"{formats} 已就绪，点击下载。", items=[item]
    )


def supplement(q, job, root=ROOT):
    if wanted(q) != "PDF" or re.search(r"扫描|影印|原版|纸书|纸质", q):
        return
    cached = lookup(FMT.sub("", q), root)
    if not cached or cached.get("collection") or cached["kind"] != "private_file":
        return
    item = restore(cached, job, root, explicit=True)
    if any(f["format"] == "PDF" for f in item["files"]):
        return dict(
            item, files=sorted(item["files"], key=lambda f: f["format"] != "PDF")
        )
