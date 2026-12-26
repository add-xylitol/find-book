"""One-shot, serial source evaluation for the project sample. Only public book titles leave this machine."""

import csv, json, time
from pathlib import Path
from .sources import wiki, title_only, doab_sample, check_reading, Unavailable

HERE = Path(__file__).resolve().parent
SAMPLE = HERE.parent / "docs" / "findall" / "书源对照测试.csv"


def save(name, data):
    final = HERE / "reports" / name
    temp = final.with_suffix(".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    temp.replace(final)


def run():
    report = HERE / "reports" / "wiki.json"
    previous = json.loads(report.read_text()) if report.exists() else []
    timings = [r for r in previous if r["result"] != "unavailable"]
    done = {x["case"] for x in timings}
    for row in list(csv.reader(SAMPLE.open(encoding="utf-8-sig")))[1:53]:
        if row[0] in done:
            continue
        title = title_only(row[2])
        t = time.monotonic()
        item = {"case": row[0], "query": title, "ts": int(time.time())}
        try:
            item["hits"] = wiki(title)
            item["result"] = "candidate" if item["hits"] else "empty"
        except Exception as ex:
            item["result"] = "unavailable"
            item["reason"] = (
                str(ex) if isinstance(ex, Unavailable) else type(ex).__name__
            )
        item["ms"] = round((time.monotonic() - t) * 1000)
        timings.append(item)
        save("wiki.json", sorted(timings, key=lambda t: t["case"]))
        print(row[0], item["result"], item.get("reason", ""), flush=True)
        if item.get("reason") in ("rate_limited", "maxlag"):
            break
        time.sleep(7)


if __name__ == "__main__":
    import sys

    if "--doab" in sys.argv:
        records = doab_sample(1000)
        if len(records) != 1000:
            raise Unavailable("incomplete")
        save("doab.json", records)
    elif "--reading" in sys.argv:
        save("reading.json", check_reading())
    else:
        run()
