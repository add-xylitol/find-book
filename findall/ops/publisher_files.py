"""One-shot inventory of publisher-deposited PDFs. No user queries or credentials."""

import json
from pathlib import Path
import re
import sys
import time
import requests
from findall import publishers

AGENT = "FindAllBooks/0.4 (+https://github.com/add-xylitol/find-book)"


def metadata(r, row):
    match = re.fullmatch(
        r"(md5:[0-9a-f]{32}|sha256:[0-9a-f]{64})", r.get("checksum") or ""
    )
    if (
        not match
        or r.get("status") != "completed"
        or r.get("key") != row["work"] + "_book.pdf"
        or type(r.get("size")) is not int
        or r["size"] < 512
    ):
        raise ValueError("metadata")
    return dict(
        record=row["zenodo"], work=row["work"], size=r["size"], checksum=match[0]
    )


def inventory(path, pace=2.2):
    saved = json.loads(path.read_text()) if path.is_file() else {}
    with requests.Session() as session:
        session.headers["User-Agent"] = AGENT
        for n, row in publishers.CATALOG.items():
            key = row["code"]
            old = saved.get(key, {})
            if old.get("record") == row["zenodo"] and old.get("work") == row["work"]:
                continue
            try:
                url = next(publishers.links(row))[1].replace(
                    "/records/", "/api/records/"
                )
                with session.get(
                    url, stream=True, timeout=(6, 12), allow_redirects=False
                ) as res:
                    if res.status_code == 429:
                        print("rate limited, stopping", flush=True)
                        break
                    if (
                        res.status_code != 200
                        or "application/json" not in res.headers.get("Content-Type", "")
                    ):
                        raise ValueError(res.status_code)
                    raw = res.raw.read(64000, decode_content=True)
                    data = metadata(json.loads(raw), row)
                saved[key] = data
                tmp = path.with_suffix(".tmp")
                tmp.write_text(
                    json.dumps(dict(sorted(saved.items())), sort_keys=True, indent=2)
                    + "\n"
                )
                tmp.replace(path)
                print(key, data["size"], len(saved), flush=True)
            except (ValueError, TypeError, requests.RequestException, OSError) as exc:
                print(key, "skipped", type(exc).__name__, flush=True)
            time.sleep(pace)


if __name__ == "__main__":
    inventory(Path(sys.argv[1]))
