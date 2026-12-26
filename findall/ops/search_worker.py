"""Outbound bridge from the web queue to the existing FindAll engine on this Mini."""

from findall import live
import re
import os
import threading
import time

import requests

from findall import delivery, file_store, recovery, shelf, site_library
from findall.engine import result

MINI = os.environ.get("FIND_BOOK_ENGINE_URL", "http://127.0.0.1:8766").rstrip("/")
TOKEN = re.compile("[0-9a-f]{32}")
CHOICE = re.compile(r"[0-9a-f]{32}\.[0-9]")
UNSAFE = re.compile(r"https?://|www\.|file:|/Users/|sk-[a-z0-9]{15,}|[\x00-\x1f]", re.I)
PHASES = {"plan", "edition", "wave", "acquire", "fallback", "compose", "receiving"}


def text(s):
    return s[:240] if isinstance(s, str) and not UNSAFE.search(s) else ""


def file_path(key, uid=None):
    """Only a checked book file returned by the engine can enter the website cache."""
    if not site_library.KEY.fullmatch(key):
        raise ValueError("key")
    if live.ROLE:
        path = live.workspace(uid) / "out" / key
        if not path.is_symlink() and delivery.verified(path, path.stem):
            return path
        raise ValueError("unavailable")
    entry = shelf.resolve(key) or file_store.resolve(key)
    if entry:
        return entry[0]
    p = delivery.CACHE / "out" / key
    if delivery.verified(p, p.stem):
        return p
    if key == delivery.D2L_HASH + ".pdf" and delivery.textbook():
        return delivery.CACHE / "d2l.pdf"
    raise ValueError("unavailable")


def summary(answer):
    """Build a new response. URLs, logs, local names and provider IDs never cross."""
    state = answer["state"]
    if state == "download":
        source = answer["items"][0]
        files = []
        for f in source["files"]:
            path = f["path"]
            if path == "/files/" + delivery.OFFICIAL:
                path = "/files/" + delivery.D2L_HASH + ".pdf"
            if not path.startswith("/files/") or not site_library.KEY.fullmatch(
                path[7:]
            ):
                raise ValueError("path")
            files.append(
                dict(
                    path=path,
                    format=f["format"],
                    bytes=f["bytes"],
                    pages=f.get("pages"),
                )
            )
        note = " · ".join(
            s
            for s in text(source.get("note", "")).split(" · ")
            if s and "个人" not in s and "书库" not in s
        )
        author = text(source.get("author")) or (note.split(" · ")[0] if note else "")
        return result(
            "download",
            "",
            [dict(title=text(source["title"]), author=author, note=note, files=files)],
        )
    if state == "confirm":
        items = []
        for item in answer["items"]:
            if not CHOICE.fullmatch(item["choice"]):
                raise ValueError("choice")
            fields = {
                k: text(item[k])
                for k in ("title", "author", "isbn", "year", "choice", "edition")
                if k in item
            }
            if not fields.get("title"):
                raise ValueError("empty title")
            fields["ready"] = item.get("ready") is True
            fields["note"] = " · ".join(
                x
                for x in (
                    fields.get("author"),
                    fields.get("year"),
                    fields.get("edition"),
                )
                if x
            )
            items.append(fields)
        info = {
            k: text(answer[k])
            for k in ("intent", "writer", "series", "requested", "alternateFormat")
            if k in answer
        }
        message = text(answer.get("message"))
        if info.get("intent") == "acquire":
            message = (
                "本次只找到 PDF，是否改取 PDF？"
                if info.get("alternateFormat") == "PDF"
                else "请确认这个版本。"
            )
        if "个人" in message or "额度" in message:
            message = "请确认要找的版本。"
        return result("confirm", message, items, **info)
    if state == "retry":
        reason = answer.get("reason", "error")
        return recovery.retry("offline" if reason == "login" else reason)
    if state in ("invalid", "conflict", "clarify", "missing"):
        msg = text(answer.get("message"))
        if state == "missing" or not msg or "个人" in msg:
            msg = "这次没找到可下载的 PDF 或 EPUB。"
        extra = {
            k: text(answer[k])
            for k in ("tryFormat", "requested", "reason")
            if k in answer
        }
        return result(state, msg, **extra)
    return result("missing", "这次没找到可下载的 PDF 或 EPUB。")


class Worker:
    def __init__(self, host, token):
        self.host = host
        self.cloud = requests.Session()
        self.library = requests.Session()
        self.cloud.trust_env = False
        self.library.trust_env = False
        self.cloud.headers["X-Catalog-Worker"] = token

    def post(self, action, ticket="", data=None, *, file=None, key=""):
        headers = {"X-Book-Ticket": ticket, "X-Book-Key": key}
        url = self.host + "search-" + action
        params = dict(
            timeout=(8, 68 if file else 22), headers=headers, allow_redirects=False
        )
        if file:
            with file.open("rb") as body:
                response = self.cloud.post(url, data=body, **params)
        else:
            # Keep the original ticket. Only repeat idempotent notifications,
            # never the queue take or an acquisition when its outcome is unclear.
            for attempt in range(2):
                try:
                    response = self.cloud.post(url, json=data, **params)
                    if response.status_code not in (502, 503, 504):
                        break
                    raise requests.ConnectionError("notification")
                except requests.RequestException:
                    if attempt or action not in ("progress", "done"):
                        raise
                    time.sleep(0.35)
        if response.status_code != 200 or len(response.content) > 4096:
            raise requests.RequestException("website")
        return response.json()

    def lookup(self, task):
        q = task["query"]
        choice = task.get("choice")
        if (
            not isinstance(q, str)
            or not 1 <= len(q.strip()) <= 180
            or not q.isprintable()
            or not TOKEN.fullmatch(task["request"])
            or (choice and not CHOICE.fullmatch(choice))
        ):
            raise ValueError("input")
        # Never forward a visitor's HTTP fields, quota flags, arbitrary path, or destination.
        body = dict(q=q, choice=choice, requestId=task["request"], acquire=True)
        params = dict(timeout=(2, 7), allow_redirects=False)
        url = MINI + "/jobs"
        since = time.monotonic()
        # A timed-out long poll might have been reissued. The server must
        # accept this ticket before any work (including a quota use) begins.
        claimed = self.post("progress", task["ticket"], {"phase": "plan"})
        if claimed.get("ok") is not True:
            raise ValueError("claim")
        prev = ("plan", None)
        last = since
        job_id = None
        failures = 0
        # Include upstream lookup, bounded transfer and validation. The public
        # queue retains a separate window for uploading the verified files.
        while time.monotonic() - since < 655:
            try:
                if job_id:
                    r = self.library.get(url + "/" + job_id, **params)
                else:
                    r = self.library.post(url, json=body, **params)
                if r.status_code == 429:
                    return recovery.retry("busy")
                if r.status_code in (409, 404):
                    return recovery.retry("interrupted")
                if r.status_code not in (200, 202):
                    return recovery.retry("offline")
                reply = r.json()
                if not TOKEN.fullmatch(reply["id"]):
                    raise ValueError("job")
                job_id = reply["id"]
                failures = 0
            except requests.RequestException:
                failures += 1
                if failures >= 3:
                    return recovery.retry("offline")
                # A repeated POST may only resume the original Mini job.
                if not job_id:
                    body["resumeOnly"] = True
                time.sleep(0.35 * failures)
                continue
            if reply["status"] == "done":
                self.local_id = job_id
                return reply["result"]
            event = next(
                (e for e in reversed(reply["events"]) if e["stage"] in PHASES),
                {"stage": "plan"},
            )
            phase = event["stage"]
            payload = {"phase": phase}
            if phase == "receiving":
                payload["received"] = event["received"]
            if any(e["stage"] == "fallback" for e in reply["events"]):
                payload["switched"] = True
            marker = (phase, payload.get("received"))
            if marker != prev or time.monotonic() - last > 10:
                self.post("progress", task["ticket"], payload)
                prev, last = marker, time.monotonic()
            time.sleep(0.55)
        return recovery.retry("timeout")

    def process(self, task):
        ticket = task["ticket"]
        if not TOKEN.fullmatch(ticket):
            raise ValueError("ticket")
        self.local_id = None
        uploading = False
        try:
            answer = summary(self.lookup(task))
            if answer["state"] == "download":
                uploading = True
                files = answer["items"][0]["files"]
                reply = self.post("progress", ticket, dict(phase="upload", files=files))
                need = set(reply["needed"])
                for f in files:
                    key = f["path"][7:]
                    if key not in need:
                        continue
                    file = file_path(key, self.local_id) if live.ROLE else file_path(key)
                    if file.stat().st_size != f["bytes"]:
                        raise ValueError("size")
                    for attempt in range(2):
                        try:
                            self.post("file", ticket, file=file, key=key)
                            break
                        except requests.RequestException:
                            if attempt:
                                raise
        except (ValueError, KeyError, TypeError, IndexError):
            answer = recovery.retry("invalid_file")
        except (OSError, requests.RequestException):
            answer = recovery.retry("upload_failed" if uploading else "interrupted")
        finally:
            if live.ROLE and self.local_id:
                live.discard(self.local_id)
        self.post("done", ticket, answer)

    def run(self):
        while True:
            try:
                task = self.post("next")
                if task:
                    self.process(task)
            except Exception:
                time.sleep(3)


def start(host, token):
    for i in range(3):
        worker = Worker(host, token)
        threading.Thread(
            target=worker.run, name=f"book-search-{i}", daemon=True
        ).start()
