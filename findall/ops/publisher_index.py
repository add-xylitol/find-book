"""Produce a reviewable English OA monograph index using the public Thoth catalogue."""

from datetime import date
import json
import re
from pathlib import Path

import requests

from findall.engine import isbn13

PUBLISHER = "85fd969a-a16c-480b-b641-cb9adf979c3b"
QUERY = """
query Titles {
  works(publishers: ["PUBLISHER_ID"], limit: 750, workTypes: [MONOGRAPH, EDITED_BOOK, TEXTBOOK]) {
    workId doi title fullTitle publicationDate license
    languages { languageCode languageRelation }
    contributions(limit: 6) { firstName lastName mainContribution contributionType }
    publications { isbn publicationType locations { fullTextUrl } }
  }
}
"""


def compile_works(rows):
    output = []
    for w in rows:
        doi = re.fullmatch(r"https://doi.org/10\.11647/OBP\.([0-9]{4})", w["doi"] or "")
        if (
            not doi
            or not re.fullmatch(
                r"https?://creativecommons\.org/licenses/by/4\.0/?", w["license"] or ""
            )
            or not w["publicationDate"]
            or w["publicationDate"] > date.today().isoformat()
            or w["languages"]
            != [{"languageCode": "ENG", "languageRelation": "ORIGINAL"}]
        ):
            continue
        authors = [
            " ".join(filter(None, (c["firstName"], c["lastName"])))
            for c in w["contributions"]
            if c["mainContribution"]
            and c["contributionType"] in {"AUTHOR", "EDITOR"}
            and c["lastName"]
        ]
        if not authors or not 5 <= len(w["title"]) <= 90 or len(w["fullTitle"]) > 155:
            continue
        for pub in w["publications"]:
            isbn = isbn13(pub["isbn"] or "")
            if pub["publicationType"] != "PDF" or not isbn:
                continue
            links = {v["fullTextUrl"] for v in pub["locations"] if v["fullTextUrl"]}
            key = doi[1]
            base = f"https://books.openbookpublishers.com/10.11647/obp.{key}.pdf"
            if base not in links:
                continue
            # Export only fixed identifiers, not arbitrary third-party URLs.
            zenodo = next(
                (
                    m[1]
                    for url in links
                    if (
                        m := re.fullmatch(
                            r"https://zenodo\.org/records/([0-9]+)/files/"
                            + re.escape(w["workId"])
                            + r"_book\.pdf",
                            url,
                        )
                    )
                ),
                None,
            )
            if not zenodo or not re.fullmatch("[a-f0-9-]{36}", w["workId"]):
                continue
            cambridge = next(
                (
                    m[1]
                    for url in links
                    if (
                        m := re.fullmatch(
                            r"https://thoth-arch\.lib\.cam\.ac\.uk/bitstreams/([a-f0-9-]{36})/download",
                            url,
                        )
                    )
                ),
                None,
            )
            output.append(
                dict(
                    code=key,
                    title=w["title"].strip(),
                    full=w["fullTitle"].strip(),
                    authors=authors,
                    year=w["publicationDate"][:4],
                    isbn=isbn,
                    zenodo=zenodo,
                    work=w["workId"],
                    cambridge=cambridge,
                )
            )
            break
    if len({r["code"] for r in output}) != len(output):
        raise ValueError("duplicate DOI")
    return sorted(output, key=lambda r: r["code"])


def fetch():
    query = QUERY.replace("PUBLISHER_ID", PUBLISHER)
    response = requests.post(
        "https://api.thoth.pub/graphql",
        json={"query": query},
        timeout=(5, 45),
        allow_redirects=False,
    )
    response.raise_for_status()
    rows = response.json()["data"]["works"]
    if len(rows) >= 750:
        raise ValueError("paginate before replacing the catalogue")
    return rows


def write(rows, destination):
    entries = compile_works(rows)
    if len(entries) < 100:
        raise ValueError("incomplete catalogue")
    destination.write_text(
        "[\n" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in entries) + "\n]\n"
    )
    print(len(entries), "PDF records")


if __name__ == "__main__":
    import sys

    write(fetch(), Path(sys.argv[1]))
