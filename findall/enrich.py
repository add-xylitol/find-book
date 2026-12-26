"""Fetch author labels in two bounded requests; never infer a matching edition."""

import time
import requests
from .engine import read
from .probe import save
from .sources import WIKI, UA


def entities(ids, props):
    r = requests.get(
        WIKI,
        params={
            "action": "wbgetentities",
            "ids": "|".join(sorted(ids)),
            "props": props,
            "languages": "zh|zh-hans|en",
            "format": "json",
            "maxlag": 30,
        },
        timeout=18,
        headers=UA,
    )
    r.raise_for_status()
    return r.json()["entities"]


def refresh():
    ids = {hit["id"] for row in read("wiki") for hit in row.get("hits", [])}
    if not 0 < len(ids) <= 50:
        raise ValueError("Use a small sample")
    works = entities(ids, "claims|labels")
    authors = {}
    for qid, value in works.items():
        authors[qid] = [
            c["mainsnak"]["datavalue"]["value"]["id"]
            for c in value.get("claims", {}).get("P50", [])
            if "datavalue" in c["mainsnak"]
        ]
    ids = {q for keys in authors.values() for q in keys}
    if not 0 < len(ids) <= 50:
        raise ValueError("Unknown author set size")
    time.sleep(7)
    names = entities(ids, "labels")

    def labels(obj):
        return sorted(set(v["value"] for v in obj.get("labels", {}).values()))

    out = {
        q: {
            "titles": labels(w),
            "authors": [n for i in authors[q] for n in labels(names.get(i, {}))],
        }
        for q, w in works.items()
    }
    save("authors.json", out)
    print(
        len(out),
        "records",
        sum(bool(w["authors"]) for w in out.values()),
        "with author",
    )


if __name__ == "__main__":
    refresh()
