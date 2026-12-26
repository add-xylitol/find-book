"""A separate queue for public book hints. Only text and bounded catalogue fields cross it."""

from collections import deque
import hashlib
import json
import re
from threading import Lock
from time import monotonic
from .broker import Broker

channel = Broker()
kinds = {"title", "author", "series", "topic", "clue", "unknown"}
forbidden = re.compile(r"https?://|www\.|sk-[a-z0-9]{15,}|[<>\x00-\x1f]", re.I)


def safe(text, limit):
    return isinstance(text, str) and len(text) <= limit and not forbidden.search(text)


def clean(data):
    if not isinstance(data, dict) or data.get("intent") not in kinds:
        raise ValueError("intent")
    out = {"intent": data["intent"], "uncertain": data.get("uncertain") is not False}
    for k, n in [("title", 155), ("author", 85), ("original", 165)]:
        if not safe(data.get(k, ""), n):
            raise ValueError("text")
        out[k] = data.get(k, "").strip()
    source = data.get("suggestions", [])
    limit = 9 if out["intent"] == "series" else 4
    out["suggestions"] = (
        [s for s in source[:limit] if safe(s, 145)] if isinstance(source, list) else []
    )
    return out


class Budget:
    """Upper bound independent of the number of visitors and outbound workers."""

    def __init__(self):
        self.calls = deque()
        self.lock = Lock()

    def allow(self):
        with self.lock:
            now = monotonic()
            while self.calls and now - self.calls[0] >= 3600:
                self.calls.popleft()
            if len(self.calls) >= 200 or (
                len(self.calls) >= 20 and now - self.calls[-20] < 60
            ):
                return False
            self.calls.append(now)
            return True


def resolver(engine):
    budget = Budget()

    def parse(query, metrics):
        def fetch():
            if not safe(query, 180) or not budget.allow():
                raise ValueError("unavailable")
            raw = channel.ask(query.encode(), timeout=14)
            if not raw:
                raise TimeoutError("model")
            answer = json.loads(raw)
            if type(answer.get("tokens")) is int and 0 < answer["tokens"] < 5000:
                metrics["tokens"] = answer["tokens"]
            return clean(answer["plan"])

        key = "intent-v3:" + hashlib.sha256(query.encode()).hexdigest()
        plan, via = engine.cache.get(key, fetch, ttl=6 * 3600)
        metrics.update(tool="find_books", understanding=via)
        return plan

    return parse


def handle(handler):
    if handler.path == "/catalog/intent-next":
        data = channel.take(5)
        return handler.send_data(
            {"ticket": data[:32].decode(), "query": data[32:].decode()} if data else {}
        )
    length = int(handler.headers.get("Content-Length", 0))
    ticket = handler.headers.get("X-Book-Ticket", "")
    if not re.fullmatch("[a-f0-9]{32}", ticket) or not 0 < length <= 4000:
        return handler.send_data({}, 400)
    handler.connection.settimeout(8)
    packet = handler.rfile.read(length)
    if len(packet) != length:
        raise ValueError("incomplete")
    return handler.send_data({"accepted": channel.finish(ticket, packet)})
