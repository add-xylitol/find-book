"""Local aggregate counters. No query, token, URL, filename, title or client identifier."""

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
import json
import sqlite3
from zoneinfo import ZoneInfo

from .pg_catalog import CACHE
from .recovery import ISSUES, MESSAGES, FILE_STAGES, CHECKS, source_failed

TZ = ZoneInfo("Asia/Shanghai")
PROVIDERS = frozenset(
    (
        "我的书库",
        "已排版书库",
        "公开原文",
        "中文公开原文",
        "公开文件",
        "公开版本",
        "作者官网",
        "作者发布页",
        "古登堡正文",
        "滑铁卢大学镜像",
        "Open Book Publishers",
        "Zenodo",
        "Cambridge",
        "传硕公版书",
        "传硕公版书 镜像",
        "Chinese Poetry",
        "Chinese Poetry 镜像",
        "个人客户端",
        "个人客户端下载",
        "Z-Library",
        "安娜档案",
        "LibGen",
        "微信读书",
        "维基文库",
        "汉籍库",
        "中文维基文库",
        "法律文本",
        "维基数据",
        "出版登记",
        "电子书目录",
        "开放书库",
        "古登堡计划",
    )
)
STATES = frozenset(
    ("download", "retry", "missing", "confirm", "invalid", "conflict", "clarify")
)


class Quality:
    def __init__(self, path):
        self.path = path

    def add(self, rows):
        # Metrics have a small fixed vocabulary. Never interfere with a result.
        try:
            today = datetime.now(TZ).date()
            with closing(sqlite3.connect(self.path, timeout=0.3)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS totals(
                    day TEXT, category TEXT, outcome TEXT, n INTEGER, PRIMARY KEY(day,category,outcome))""")
                db.execute(
                    "DELETE FROM totals WHERE day<?",
                    ((today - timedelta(days=29)).isoformat(),),
                )
                db.executemany(
                    """INSERT INTO totals VALUES (?,?,?,?) ON CONFLICT(day,category,outcome)
                    DO UPDATE SET n = totals.n + excluded.n""",
                    [
                        (today.isoformat(), category, outcome, n)
                        for (category, outcome), n in Counter(rows).items()
                    ],
                )
        except (sqlite3.Error, OSError):
            pass

    def job(self, job):
        if not job.answer:
            return
        state = job.answer.get("state")
        elapsed = job.events[-1]["ms"]
        rows = [
            ("result", state if state in STATES else "other"),
            (
                "latency",
                next(
                    (str(x) + "s" for x in (1, 3, 10, 30, 90) if elapsed <= 1000 * x),
                    ">90s",
                ),
            ),
        ]
        if state == "download":
            origin = job.metrics.get("file_origin")
            rows.append(
                (
                    "ready",
                    origin
                    if origin in ("network", "live", "cache", "text", "shared")
                    else "local",
                )
            )
        intent = job.metrics.get("intent")
        if intent in {
            "author",
            "series",
            "clue",
            "section",
            "topic",
            "edition",
            "acquire",
        }:
            rows.append(("intent", intent))
        if "catalog_rows" in job.metrics:
            rows.append(
                (
                    "private_candidates",
                    "seen" if job.metrics["catalog_rows"] else "none",
                )
            )
        if job.metrics.get("edition_match"):
            rows.append(("private_candidates", "matched"))
        if job.selected:
            rows.append(("after_choice", state if state in STATES else "other"))
        if job.metrics.get("fallback"):
            rows.append(("issue", "model"))
        reason = job.answer.get("reason")
        check = job.metrics.get("validation")
        if check in CHECKS:
            rows.append(("validation", check))
        if reason in MESSAGES or reason == "format":
            rows.append(("reason", reason))
        if state in {"download", "confirm"} and (
            source_failed(job)
            or job.metrics.get("fallback")
            or any(job.metrics.get(key) for key in FILE_STAGES)
        ):
            rows.append(("recovered", state))
        for outcome in job.metrics.get("archive_outcomes", ()):
            if outcome in ISSUES or outcome in {"ok", "missing", "upstream"}:
                rows.append(("archive_transfer", outcome))
        if job.metrics.get("archive_rechecked"):
            rows.append(
                (
                    "archive_recheck",
                    "ok" if job.metrics["archive_outcomes"][-1] == "ok" else "failed",
                )
            )
        for field in (*FILE_STAGES, "error"):
            issue = job.metrics.get(field)
            if issue:
                rows.append(
                    ("issue", field + "/" + (issue if issue in ISSUES else "error"))
                )
        for event in job.events:
            provider = event.get("label")
            if event["stage"] != "source" or provider not in PROVIDERS:
                continue
            via = event.get("via")
            if via in ISSUES or via == "skip":
                outcome = via
            elif event.get("count"):
                outcome = "cache" if via in ("cache", "shared") else "hit"
            else:
                outcome = "empty"
            rows.append((provider, outcome))
        self.add(rows)

    def transfer(self, stage, path):
        self.add([("transfer", stage + ("_pdf" if path.endswith(".pdf") else "_epub"))])

    def report(self, days=1):
        if not self.path.is_file():
            return {}
        start = datetime.now(TZ).date() - timedelta(days=min(30, max(1, days)) - 1)
        result = {}
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            for category, outcome, count in db.execute(
                "SELECT category,outcome,SUM(n) FROM totals WHERE day>=? GROUP BY category,outcome ORDER BY 1,2",
                (start.isoformat(),),
            ):
                result.setdefault(category, {})[outcome] = count
        return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=1)
    args = parser.parse_args()
    print(
        json.dumps(
            Quality(CACHE / "quality.db").report(args.days),
            ensure_ascii=False,
            indent=2,
        )
    )
