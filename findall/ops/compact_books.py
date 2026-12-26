"""One-time, local migration of verified legacy reflows. Preview unless --apply."""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from findall import file_store as store, store_budget as budget, delivery


def index(root):
    """Do not reclaim any PDF referenced as an original, even under another alias."""
    groups = defaultdict(list)
    pins = set()
    for path in root.glob("*.json"):
        if path.is_symlink():
            raise ValueError("unsafe index")
        row = json.loads(path.read_text())
        epubs = [f for f in row["files"] if f["format"] == "EPUB"]
        for pdf in [f for f in row["files"] if f["format"] == "PDF"]:
            key = Path(pdf["path"]).name
            if len(epubs) != 1 or "PDF 由 EPUB 重排" not in row.get("note", ""):
                pins.add(key)
            else:
                epub = Path(epubs[0]["path"]).name
                groups[epub].append((key, path, row))
    for marker in (root / "out").glob("*.rendition.json"):
        pdf = json.loads(marker.read_text())
        if "derived_from" in pdf:
            continue
        epub = marker.name.removesuffix(".rendition.json") + ".epub"
        groups[epub].append((Path(pdf["path"]).name, None, None))
    for epub, rows in list(groups.items()):
        if not budget.FILE.fullmatch(epub) or not epub.endswith(".epub"):
            raise ValueError("bad source record")
        for key, _, _ in rows:
            if not budget.FILE.fullmatch(key) or not key.endswith(".pdf"):
                raise ValueError("bad target record")
    return {
        epub: rows
        for epub, rows in groups.items()
        if not any(k in pins for k, _, _ in rows)
    }


def equivalent(old, candidate):
    import pymupdf as fitz

    with fitz.open(old) as a, fitz.open(candidate) as b:
        if (
            a.metadata.get("subject") != "个人阅读 · EPUB 重排"
            or len(a) != len(b)
            or a.get_toc() != b.get_toc()
            or a.needs_pass
            or a.is_repaired
        ):
            return False
        for i in range(len(a)):
            if a[i].get_text() != b[i].get_text():
                return False
        for i in (0, len(a) // 2, len(a) - 1):
            scale = fitz.Matrix(0.4, 0.4)
            if (
                a[i].get_pixmap(matrix=scale).samples
                != b[i].get_pixmap(matrix=scale).samples
            ):
                return False
    return True


def verify(root, epub, rows):
    import pymupdf as fitz

    keys = set(k for k, _, _ in rows)
    if not all(store.resolve(k, root) for k in [epub, *keys]):
        return False
    out = root / "out"
    with fitz.open(out / next(iter(keys))) as doc:
        title = doc.metadata["title"]
    if not title:
        return False
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        src = Path(tmp) / "input.epub"
        os.link(out / epub, src)
        result = store.inspect(src, dict(title=title, reflow=True))
        return bool(result.get("reflow")) and all(
            equivalent(out / k, src.with_suffix(".pdf")) for k in keys
        )


def migrate(root, *, apply=False, progress=False):
    stats = dict(eligible=0, skipped=0, removed_files=0, removed_bytes=0)
    groups = index(root)
    for n, (epub, rows) in enumerate(groups.items(), 1):
        keys = set(k for k, _, _ in rows)
        out = root / "out"
        stamp = max(
            (out / k).stat().st_mtime if (out / k).is_file() else 0 for k in keys
        )
        if time.time() - stamp < budget.LEASE:
            stats["skipped"] += 1
            continue
        try:
            ok = verify(root, epub, rows)
        except Exception:
            ok = False
        if not ok:
            stats["skipped"] += 1
            continue
        stats["eligible"] += len(keys)
        if progress:
            print("verified", n, "of", len(groups), flush=True)
        if not apply:
            continue
        with budget.guard(root):
            if index(root).get(epub) != rows or not all(
                store.resolve(k, root) for k in [epub, *keys]
            ):
                stats["skipped"] += 1
                continue
            # Each alias keeps its own original. A single marker handles future PDF requests.
            marker = out / (epub[:-5] + ".rendition.json")
            for key in sorted(keys):
                side = out / (key + ".json")
                info = dict(json.loads(side.read_text()), derived_from=epub)
                store.write_meta(marker, info)
                os.utime(marker, (stamp, stamp))
                store.write_meta(side, info)
            for key, idx, row in rows:
                if idx is None:
                    continue
                row["files"] = [
                    f for f in row["files"] if Path(f["path"]).name not in keys
                ]
                row["note"] = row["note"].replace(" · PDF 由 EPUB 重排", "")
                store.write_meta(idx, row)
            # Multiple old hashes of one reflow were independently verified above.
            for key in sorted(keys)[:-1]:
                path = out / key
                stats["removed_bytes"] += path.stat().st_size
                path.unlink()
                path.with_suffix(".pdf.json").unlink(missing_ok=True)
                stats["removed_files"] += 1
    if apply:
        with budget.guard(root):
            before = len(list((root / "out").glob("*.pdf")))
            state = budget.audit(root, store.LIMIT)
            stats["removed_bytes"] += state["removed"]
            stats["removed_files"] += before - len(list((root / "out").glob("*.pdf")))
    return stats


def join_public_copies(home, *, apply=False):
    """Both readers use immutable files and publish replacements atomically."""
    saved = 0
    source = home / "open-publisher-originals"
    dest = home / "library" / "out"
    if source.is_symlink() or dest.is_symlink():
        return 0
    for path in source.glob("*.pdf"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as f:
            key = hashlib.file_digest(f, "sha256").hexdigest()
        target = dest / (key + ".pdf")
        if not delivery.verified(target, key) or path.samefile(target):
            continue
        if path.stat().st_dev != target.stat().st_dev:
            continue
        if apply:
            with tempfile.TemporaryDirectory(dir=dest) as tmp:
                link = Path(tmp) / "duplicate"
                os.link(path, link)
                if not delivery.verified(link, key) or not delivery.verified(
                    target, key
                ):
                    continue
                link.replace(target)
        saved += target.stat().st_size
    return saved


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    print(migrate(store.ROOT, apply=args.apply, progress=True))
    print(
        "identical publication bytes",
        join_public_copies(store.ROOT.parent, apply=args.apply),
    )
