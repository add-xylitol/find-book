"""Private pilot telemetry. Count verified transfers, never grant paid access."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import re, sqlite3, time, threading, uuid
from zoneinfo import ZoneInfo

from .delivery import OFFICIAL, D2L_HASH

TZ = ZoneInfo("Asia/Shanghai")


class Ledger:
    def __init__(self, path, *, quality=None):
        self.quality = quality
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.active = {}
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS completed(
                token TEXT PRIMARY KEY, day TEXT, channel TEXT, digest TEXT, fmt TEXT, bytes INTEGER, finished INTEGER)""")
            db.execute(
                "CREATE INDEX IF NOT EXISTS downloads_daily ON completed(day,digest)"
            )
            db.commit()

    def start(self, body):
        key = body.get("path", "")
        channel = body.get("channel")
        if (
            not isinstance(key, str)
            or channel not in ("web", "wechat")
            or not (
                re.fullmatch(r"/files/[0-9a-f]{64}\.(?:epub|pdf)", key)
                or key == "/files/" + OFFICIAL
            )
        ):
            raise ValueError("file")
        now = time.monotonic()
        with self.lock:
            self.active = {k: v for k, v in self.active.items() if v["expires"] > now}
            if len(self.active) >= 200:
                raise OverflowError
            uid = uuid.uuid4().hex
            self.active[uid] = dict(
                path=key, channel=channel, expires=now + 1800, size=None, ranges=[]
            )
        if self.quality:
            self.quality.transfer("started", key)
        return {"id": uid}

    def mark(self, uid, path, total, start, last):
        with self.lock:
            x = self.active.get(uid)
            if (
                not x
                or x["path"] != path
                or not 0 <= start <= last < total
                or x["size"] not in (None, total)
                or len(x["ranges"]) > 1000
            ):
                return
            x["size"] = total
            merged = []
            for a, b in sorted(x["ranges"] + [[start, last]]):
                if not merged or a > merged[-1][1] + 1:
                    merged.append([a, b])
                else:
                    merged[-1][1] = max(merged[-1][1], b)
            x["ranges"] = merged

    def confirm(self, body):
        uid = body.get("id")
        if not isinstance(uid, str) or not re.fullmatch("[0-9a-f]{32}", uid):
            raise ValueError
        with self.lock, closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT digest FROM completed WHERE token=?", (uid,)
            ).fetchone()
            if row:
                return {"ok": row[0] == body.get("digest"), "counted": False}
            x = self.active.get(uid)
            if (
                not x
                or not x["size"]
                or x["expires"] <= time.monotonic()
                or x["ranges"] != [[0, x["size"] - 1]]
            ):
                return {"ok": False, "counted": False}
            digest = (
                D2L_HASH if x["path"] == "/files/" + OFFICIAL else Path(x["path"]).stem
            )
            if digest != body.get("digest"):
                return {"ok": False, "counted": False}
            now = datetime.now(TZ)
            with db:
                db.execute(
                    "INSERT INTO completed VALUES (?,?,?,?,?,?,?)",
                    (
                        uid,
                        now.date().isoformat(),
                        x["channel"],
                        digest,
                        Path(x["path"]).suffix[1:],
                        x["size"],
                        int(now.timestamp()),
                    ),
                )
            self.active.pop(uid, None)
        if self.quality:
            self.quality.transfer("received", x["path"])
        return {"ok": True, "counted": True}

    def summary(self):
        day = datetime.now(TZ).date().isoformat()
        with closing(sqlite3.connect(self.path)) as db:
            n, d, b, w = db.execute(
                "SELECT COUNT(*),COUNT(DISTINCT digest),COALESCE(SUM(bytes),0),COALESCE(SUM(channel='web'),0) FROM completed WHERE day=?",
                (day,),
            ).fetchone()
            return dict(
                day=day, completed=n, distinctFiles=d, bytes=b, web=w, wechat=n - w
            )
