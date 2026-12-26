"""Mini-only semantic worker. Cannot submit acquisition or file tasks."""

import json
import re
import time
import requests
from findall import agent
from findall.intent_relay import Budget, safe, clean
from findall.engine import HERE


def listen(host, token):
    path = HERE.parent / "findall.env"
    if path.stat().st_mode & 0o077:
        return
    key = next(
        line.partition("=")[2].strip()
        for line in path.read_text().splitlines()
        if line.startswith("DEEPSEEK_API_KEY=")
    )
    model = agent.build(key)
    budget = Budget()
    from threading import Thread

    Thread(
        target=poll, args=(host, token, model, budget), daemon=True, name="book-hints-2"
    ).start()
    poll(host, token, model, budget)


def poll(host, token, model, budget):
    with requests.Session() as session:
        session.trust_env = False
        session.headers["X-Catalog-Worker"] = token

        def post(action, ticket="", reply=b""):
            with session.post(
                host + action,
                headers={"X-Book-Ticket": ticket},
                data=reply,
                stream=True,
                timeout=(6, 19),
                allow_redirects=False,
            ) as r:
                if r.status_code != 200:
                    raise ValueError("status")
                return json.loads(r.raw.read(4000, decode_content=True))

        while True:
            try:
                task = post("intent-next")
                if not task:
                    continue
                uid = task["ticket"]
                if not re.fullmatch("[a-f0-9]{32}", uid):
                    raise ValueError("ticket")
                payload = {}
                try:
                    q = task["query"]
                    if q and safe(q, 180) and budget.allow():
                        metrics = {}
                        plan = agent.invoke(model, q, clean, metrics)
                        payload = dict(plan=plan, tokens=metrics.get("tokens", 0))
                except Exception:
                    pass
                post(
                    "intent-done", uid, json.dumps(payload, ensure_ascii=False).encode()
                )
            except Exception:
                time.sleep(6)
