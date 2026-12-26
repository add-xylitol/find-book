"""Build a small title/author index, without downloading the text collection."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import tarfile

from findall.engine import norm

REV = "781711923e2ce6f82f6dacfb8576cd80774b7ec0"
SOURCE = f"https://github.com/kanripo/KR-Catalog/tree/{REV}/KR"
LICENSE = "https://creativecommons.org/licenses/by-sa/4.0/"


def catalog(path):
    from opencc import OpenCC

    cc = OpenCC("t2s")
    entries = {}
    with tarfile.open(path, "r:gz") as tf:
        if tf.pax_headers.get("comment") != REV:
            raise ValueError("catalogue revision")
        for member in tf:
            group = re.fullmatch(
                r"KR-Catalog-[^/]+/KR/(KR[1-4][a-z])\.txt", member.name
            )
            if not group or not member.isfile() or member.size > 8_000_000:
                continue
            data = tf.extractfile(member).read().decode()
            for record in re.split(r"^\*\*\* ", data, flags=re.M)[1:]:
                head = record.splitlines()[0].strip()
                if "四庫全書 文淵閣版" not in record or not re.search(
                    r"^\*{5} WYG\s*$", record, re.M
                ):
                    continue
                parsed = re.fullmatch(
                    r"(KR[1-4][a-z]\d{4}) ([^-\n]+)-([^-]*)-([^-]+)", head
                )
                if not parsed or not parsed[1].startswith(group[1]):
                    continue
                key, title, dynasty, author = [x.strip() for x in parsed.groups()]
                if not (2 <= len(norm(title)) <= 52 and 1 <= len(author) <= 34):
                    continue
                if re.search(r'[\[\]/*{}<>"?\\|:#]', title + author) or author in {
                    "闕名",
                    "佚名",
                    "不詳",
                }:
                    continue
                # Large encyclopedias cannot fit the existing two-format worker packet.
                count = re.search(r":EXTENT:\s*(\d+)\s*卷", record)
                if count and int(count[1]) > 90:
                    continue
                if key in entries:
                    raise ValueError("duplicate entry")
                entries[key] = [cc.convert(title), cc.convert(author), title, author]
    if len(entries) < 1800:
        raise ValueError("unexpectedly small index")
    return dict(
        source=SOURCE,
        license=LICENSE,
        credit="Kanseki Repository. Filtered WYG catalogue with simplified search keys.",
        entries=entries,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    data = catalog(args.archive)
    args.out.write_text(
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    )
    print(
        len(data["entries"]),
        "text records",
        hashlib.sha256(args.out.read_bytes()).hexdigest()[:12],
    )
