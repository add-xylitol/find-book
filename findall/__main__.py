"""Run the public reading room on loopback, with an optional public-text worker."""

import argparse
import hashlib
import io
import json
import re
import tempfile
import threading
import zipfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from . import choices, edition, pg_catalog, site_library
from .engine import Engine, norm, result
from .ops.public.build_room import ROOM, assets
from .server import make_server
from .tasks import Books, Jobs

DEMO = [
    (
        "午后书廊",
        "zh",
        [
            (
                "和猫猫一起找书",
                [
                    "输入书名，或输入 add-xylitol 看看是谁写了这本小册子。需要选择版本时，猫猫会停下来等你。",
                    "点击 PDF 或 EPUB，浏览器会先核对文件，再把它交给你。",
                ],
            ),
            (
                "摆好自己的书架",
                [
                    "启动时用 --library 指定一个单独的文件夹。每位作者一个子目录，书名用作文件名。",
                    "本机模式只查你指定的文件和这两份手册。加上 --online 可以查询公开书目。",
                ],
            ),
        ],
    ),
    (
        "The Reading Room",
        "en",
        [
            (
                "Meet the cat",
                [
                    "Type a title or enter add-xylitol to pick a guide. If there are several matches, the cat waits by the shelf for your choice.",
                    "Choose PDF or EPUB. The browser checks the bytes before saving your file.",
                ],
            ),
            (
                "Make a shelf",
                [
                    "Pass --library with a dedicated folder. Give each author a directory and each PDF or EPUB the name of its book.",
                    "The default mode uses only the guides and the files you select. Use --online to query public sources.",
                ],
            ),
        ],
    ),
]


def index_library(folder, library):
    """Write manifests for this process only. Never move or rewrite the reader's files."""
    site_library.ROOT = folder
    site_library.local_files.clear()
    site_library.catalog.cache_clear()
    records = []
    for title, lang, chapters in DEMO:
        doc = dict(
            title=title,
            author="add-xylitol",
            lang=lang,
            ref="https://github.com/add-xylitol/find-book",
            chapters=[dict(name=h, body=body, long=True) for h, body in chapters],
        )
        files = edition.render(doc, folder)
        rows = []
        for f in files:
            key = Path(f["path"]).name
            (folder / "out" / key).replace(folder / key)
            rows.append(dict(key=key, bytes=f["bytes"]))
        records.append(dict(title=title, author=doc["author"], lang=lang, files=rows))
    if library:
        books = defaultdict(list)
        for author in sorted(library.iterdir()):
            if (
                author.name.startswith(".")
                or author.is_symlink()
                or not author.is_dir()
            ):
                continue
            for p in sorted(author.iterdir()):
                ext = p.suffix.lower()
                if (
                    p.name.startswith(".")
                    or ext not in (".epub", ".pdf")
                    or p.is_symlink()
                    or not p.is_file()
                ):
                    continue
                size = p.stat().st_size
                if not 512 < size <= 181_000_000:
                    continue
                with p.open("rb") as f:
                    if ext == ".pdf" and f.read(5) != b"%PDF-":
                        continue
                    if ext == ".epub" and not zipfile.is_zipfile(p):
                        continue
                    f.seek(0)
                    key = hashlib.file_digest(f, "sha256").hexdigest() + ext
                site_library.local_files[key] = p
                books[author.name, p.stem].append(dict(key=key, bytes=size))
        for (author, title), files in books.items():
            records.append(
                dict(
                    title=title,
                    author=author,
                    lang="en" if title.isascii() else "zh",
                    files=files,
                )
            )
    indexed = 0
    for i, rec in enumerate(records):
        try:
            site_library.parse(rec)
        except ValueError:
            if i < len(DEMO):
                raise
            continue
        indexed += 1
        (folder / f"{i}.json").write_text(json.dumps(rec), encoding="utf-8")
    return indexed


def finder(online):
    def search(books, job, q):
        bound = choices.bound_query(q, job.selected) if job.selected else q
        hit = site_library.lookup(job, bound)
        if hit:
            return job.finish(hit)
        if not job.selected:
            rows = site_library.matches(q) or site_library.catalog()[1].get(norm(q), [])
            if rows:
                prompt = choices.offer(
                    job, q, [dict(b, ready=True, kind="text") for b in rows]
                )
                if prompt:
                    return job.finish(prompt)
        if online:
            return books.run(job, q)
        job.finish(
            result("missing", "本地书架里没有这个版本。No matching file on this shelf.")
        )

    return search


def worker(stop):
    """Run the existing public queue and edition verifier in one process."""
    from .ops.open_worker import prepare
    from .public_supply import supply

    while not stop.is_set():
        task = supply.poll(seconds=1)
        if task:
            supply.complete(task["ticket"], prepare(task["id"]))


def mount(httpd, online=False):
    """Expose only the same-origin public API and the build manifest."""
    manifest = {"/findall/" + name: ROOM / name for name in assets()}
    manifest["/findall/"] = ROOM / "index.html"
    # Only the local server uses the two guides as offline suggestions.
    index = manifest["/findall/"].read_bytes()
    if not online:
        index = index.replace(b"<html ", b'<html data-offline="true" ', 1)
    mime = {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css",
        ".svg": "image/svg+xml",
        ".js": "application/javascript",
        ".mp4": "video/mp4",
        ".webp": "image/webp",
    }

    class ReadingRoom(httpd.RequestHandlerClass):
        def route(self):
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                self.send_error(403)
                return False
            path = urlsplit(self.path).path
            if self.command != "POST" and path in ("/", "/findall"):
                self.send_response(302)
                self.send_header("Location", "/findall/")
                self.end_headers()
                return False
            if self.command != "POST" and path in manifest:
                self.static(manifest[path])
                return False
            prefix = "/findall"
            allowed = (
                r"/(?:jobs|transfers/(?:start|confirm))"
                if self.command == "POST"
                else r"/(?:health|flow\.js|jobs/[0-9a-f]{32}|files/[0-9a-f]{64}\.(?:pdf|epub))"
            )
            if not re.fullmatch(prefix + allowed, path):
                self.send_error(404)
                return False
            self.path = path[len(prefix) :]
            return True

        def static(self, file):
            if (
                file.is_symlink()
                or not file.is_file()
                or not file.resolve().is_relative_to(ROOM)
            ):
                return self.send_error(404)
            html = file == manifest["/findall/"]
            size = len(index) if html else file.stat().st_size
            start, end = 0, size - 1
            part = self.headers.get("Range")
            if part:
                m = re.fullmatch(r"bytes=(\d{1,12})-(\d{0,12})", part)
                if not m or int(m[1]) >= size or (m[2] and int(m[2]) < int(m[1])):
                    return self.send_error(416)
                start, end = int(m[1]), min(end, int(m[2] or end))
            self.send_response(206 if part else 200)
            self.send_header("Content-Type", mime[file.suffix])
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            if part:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if self.command == "HEAD":
                return
            try:
                with io.BytesIO(index) if html else file.open("rb") as stream:
                    stream.seek(start)
                    while stream.tell() <= end:
                        block = stream.read(min(128 * 1024, end + 1 - stream.tell()))
                        if not block:
                            break
                        self.wfile.write(block)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_HEAD(self):
            if self.route():
                super().do_HEAD()

        def do_GET(self):
            if self.route():
                super().do_GET()

        def do_POST(self):
            if self.route():
                super().do_POST()

    httpd.RequestHandlerClass = ReadingRoom
    return httpd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8874)
    parser.add_argument(
        "--online",
        action="store_true",
        help="Enable the public catalogue and text worker",
    )
    parser.add_argument(
        "--library",
        type=Path,
        help="Directory of Author/Title.pdf or Author/Title.epub",
    )
    args = parser.parse_args()
    if args.library and not args.library.is_dir():
        parser.error("--library must be an existing folder")
    pg_catalog.CACHE.mkdir(exist_ok=True, parents=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="reading-room-") as tmp:
        count = index_library(Path(tmp), args.library)
        books = Books(Engine(), None, public=True)
        jobs = Jobs(books, finder=finder(args.online))
        stop = threading.Event()
        with mount(
            make_server(args.port, engine=books.engine, jobs=jobs), args.online
        ) as httpd:
            if args.online:
                threading.Thread(target=worker, args=(stop,), daemon=True).start()
            print(
                f"Find Book · http://127.0.0.1:{httpd.server_port}/findall/ · {count} local titles",
                flush=True,
            )
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                jobs.pool.shutdown(wait=True)
                stop.set()


if __name__ == "__main__":
    main()
