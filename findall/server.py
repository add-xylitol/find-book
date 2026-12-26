"""Local catalog host or private Mini job host. No public listener."""

from . import live
import argparse
import os
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .engine import HERE, Engine


def make_server(
    port=8765, db=":memory:", engine=None, *, jobs=None, host="127.0.0.1", client=None
):
    service = engine or Engine(db)

    if host != "127.0.0.1" and not (jobs and client and host.startswith("100.")):
        raise ValueError("Require a private service address and client")

    cascade = jobs.books.cascade if jobs else None

    public = bool(jobs and jobs.books.public)
    ledger = None
    if cascade or public:
        from .transfers import Ledger
        from .pg_catalog import CACHE

        ledger = Ledger(
            CACHE / ("public-transfers.db" if public else "private-transfers.db"),
            quality=jobs.quality,
        )

    class PrivateServer(ThreadingHTTPServer):
        def verify_request(self, request, addr):
            return addr[0] in {"127.0.0.1", host, client}

    class Handler(BaseHTTPRequestHandler):
        timeout = 12
        transfers = ledger
        open_releases = public

        def log_message(self, *_):
            pass

        def send_data(self, data, code=200, mime="application/json"):
            if mime == "application/json":
                data = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_HEAD(self):
            if jobs and self.path.startswith("/files/"):
                from .delivery import serve

                return serve(self, private=bool(cascade))
            self.send_error(404)

        def do_GET(self):
            if jobs and self.path.startswith("/files/"):
                from .delivery import serve

                return serve(self, private=bool(cascade))
            if jobs and self.path.startswith("/jobs/"):
                job = jobs.get(self.path[6:])
                return self.send_data(job or {}, 200 if job else 404)
            if ledger and not public and self.path == "/usage":
                return self.send_data(ledger.summary())
            if self.path == "/health":
                return self.send_data(
                    {
                        "status": "ok",
                        "version": "20261224.1",
                        "app": "findall-agent" if jobs else "findall-local",
                    }
                )
            if self.path.split("?", 1)[0] == "/":
                page = (HERE / ("desk.html" if jobs else "web.html")).read_text()
                if public:
                    page = page.replace('data-scope="private"', 'data-scope="public"')
                    page = re.sub(
                        r"<!-- private -->.*?<!-- /private -->", "", page, flags=re.S
                    )
                    page = page.replace('src="/flow.js"', 'src="/findall/flow.js"')
                return self.send_data(
                    page.encode(),
                    mime="text/html",
                )
            if self.path == "/flow.js":
                return self.send_data(
                    (HERE / "miniprogram/flow.js").read_bytes(),
                    mime="application/javascript",
                )
            self.send_data({}, 404)

        def do_POST(self):
            if public and self.path in (
                "/catalog/next",
                "/catalog/done",
                "/catalog/intent-next",
                "/catalog/intent-done",
                "/catalog/search-next",
                "/catalog/search-progress",
                "/catalog/search-file",
                "/catalog/search-done",
            ):
                from .public_supply import handle

                return handle(self)
            if cascade and self.path.startswith("/private/file/"):
                from .ops.book_client import MAX_BYTES

                key = self.path.removeprefix("/private/file/")
                if (
                    self.client_address[0] != client
                    or self.headers.get("Origin")
                    or self.headers.get("Host") != f"{host}:{self.server.server_port}"
                    or self.headers.get("Content-Type") != "application/octet-stream"
                    or not re.fullmatch("[0-9a-f]{32}", key)
                    or not cascade.relay.receive(key)
                ):
                    return self.send_data({}, 403)
                try:
                    n = int(self.headers.get("Content-Length", 0))
                    if not 512 < n <= MAX_BYTES:
                        return self.send_data({}, 413)
                    data = self.rfile.read(n)
                    if len(data) != n:
                        return self.send_data({}, 400)
                    return self.send_data(
                        dict(accepted=cascade.relay.receive(key, data))
                    )
                except (ValueError, OSError):
                    return self.send_data({}, 400)
            relay = cascade and self.path in ("/private/next", "/private/done")
            tracking = ledger and self.path in (
                "/transfers/start",
                "/transfers/confirm",
            )
            if (
                not tracking
                and not relay
                and self.path != ("/jobs" if jobs else "/lookup")
            ):
                return self.send_data({}, 404)
            if self.headers.get_content_type() != "application/json":
                return self.send_data({}, 415)
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= (100000 if relay else 4096):
                    raise ValueError()
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError()
                if jobs:
                    if (
                        self.headers.get("Host") != f"{host}:{self.server.server_port}"
                        or self.headers.get("Sec-Fetch-Site") == "cross-site"
                    ):
                        return self.send_data({}, 403)
                    if tracking:
                        return self.send_data(
                            ledger.start(body)
                            if self.path.endswith("start")
                            else ledger.confirm(body)
                        )
                    if relay:
                        if self.client_address[0] != client or self.headers.get(
                            "Origin"
                        ):
                            return self.send_data({}, 403)
                        if self.path == "/private/next":
                            return self.send_data(cascade.relay.poll())
                        return self.send_data(
                            dict(accepted=cascade.relay.complete(body))
                        )
                    return self.send_data(
                        jobs.submit(
                            body.get("q"),
                            acquire=body.get("acquire") is True,
                            choice=body.get("choice"),
                            request_id=body.get("requestId"),
                            resume_only=body.get("resumeOnly") is True,
                            stored_only=body.get("storedOnly") is True,
                        ),
                        202,
                    )
                result = service.search(body.get("q"), body.get("online") is True)
            except LookupError:
                return self.send_data({"error": "候选已过期，请重新查找。"}, 409)
            except OverflowError:
                return self.send_data({"error": "任务较多，请稍后重试。"}, 429)
            except (ValueError, TypeError):
                return self.send_data(
                    {"error": "每次请提交一条 1 至 180 字的书名。"}, 400
                )
            except Exception:
                return self.send_data({"error": "查询暂时不可用。"}, 503)
            self.send_data(result)

    return PrivateServer((host, port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--agent", action="store_true")
    parser.add_argument("--public-library", action="store_true")
    parser.add_argument("--private-library", action="store_true")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--client")
    args = parser.parse_args()
    from .pg_catalog import CACHE as folder
    folder.mkdir(exist_ok=True, parents=True)
    if args.public_library or args.private_library:
        live.start("web" if args.public_library else "mini")
    engine = Engine(":memory:" if live.ROLE else folder / ("agent.sqlite3" if args.agent else "books.sqlite3"))
    jobs = None
    if args.public_library:
        if args.private_library or args.agent or args.host != "127.0.0.1":
            raise SystemExit("Public catalogue runs only through the local web proxy")
        from .tasks import Books, Jobs

        from .intent_relay import resolver

        from . import shared_search

        jobs = Jobs(
            Books(engine, None, public=True, interpret=resolver(engine)),
            finder=shared_search.run,
        )
    elif args.agent:
        from .agent import build
        from .tasks import Books, Jobs

        path = HERE.parent / "findall.env"
        if path.stat().st_mode & 0o077:
            raise SystemExit("Restrict findall.env permissions")
        key = next(
            line.partition("=")[2].strip()
            for line in path.read_text().splitlines()
            if line.startswith("DEEPSEEK_API_KEY=")
        )
        if args.private_library and (args.host, args.client) != (
            os.environ.get("FIND_BOOK_PRIVATE_HOST"),
            os.environ.get("FIND_BOOK_PRIVATE_CLIENT", ""),
        ):
            raise SystemExit("Private library requires the paired devices")
        jobs = Jobs(Books(engine, build(key), private=args.private_library))
    if jobs and (args.public_library or args.private_library):
        from .quality import Quality

        jobs.quality = Quality(folder / "quality.db")
    with make_server(
        args.port, engine=engine, jobs=jobs, host=args.host, client=args.client
    ) as server:
        print(f"找一切 · http://{args.host}:{server.server_port}/", flush=True)
        if args.open:
            import webbrowser

            webbrowser.open("http://127.0.0.1:%d/" % server.server_port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
