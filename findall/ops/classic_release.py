"""Offline deployment helper for the pinned public editions, never for owner files.

Run build on a Mac with the native compositor. Run import on the release host as
the findall service user. Transfer only the resulting *.pair files and manifest.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import tempfile

from findall import classics, public_supply


def build(directory, skip):
    from findall.ops import open_worker

    def make(n):
        path = directory / f"{n}.pair"
        data = open_worker.generate(n)
        header, payload = data.split(b"\n", 1)
        meta = json.loads(header)
        public_supply.verify_package(n, payload[meta["cut"] :])
        if meta["id"] != n or hashlib.sha256(payload).hexdigest() != meta["digest"]:
            raise ValueError("corrupt frame")
        with tempfile.TemporaryDirectory(dir=directory) as d:
            tmp = Path(d) / "verified"
            tmp.write_bytes(data)
            tmp.replace(path)
        print("OK", n, len(data), flush=True)
        return str(n), hashlib.sha256(data).hexdigest()

    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with ThreadPoolExecutor(3) as pool:
        manifest = dict(
            pool.map(
                make,
                [n for n, row in classics.CATALOG.items() if row["title"] not in skip],
            )
        )
    (directory / "release.json").write_text(json.dumps(manifest, sort_keys=True))


def install(directory):
    manifest = json.loads((directory / "release.json").read_text())
    if not manifest or not set(manifest).issubset({str(n) for n in classics.CATALOG}):
        raise ValueError("unknown edition")
    for key, expected in manifest.items():
        n = int(key)
        if public_supply.cached(n):
            continue
        path = directory / f"{n}.pair"
        if path.is_symlink() or path.stat().st_size > public_supply.MAX:
            raise ValueError("unexpected file")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("release hash")
        public_supply.store(n, data)
        if not public_supply.cached(n):
            raise ValueError("publication failed")
    print("Verified", len(manifest), "public pairs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("build", "import"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--skip", nargs="*", default=[])
    args = parser.parse_args()
    if args.action == "build":
        build(args.directory, args.skip)
    else:
        install(args.directory)
