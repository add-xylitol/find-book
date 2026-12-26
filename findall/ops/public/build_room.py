"""Build the static public reading room in a staging directory. No application code or user data."""
from pathlib import Path
import hashlib
import shutil
import sys

ROOM = Path(__file__).resolve().parents[2] / "room"


def assets():
    yield from ("catalog.js", "room.js", "stage.js", "portrait.js", "matte.js", "sound.js", "room.css", "mark.svg")
    for name in "study rest breathe scratch scratchLeft pat listen wash doze left right reading".split():
        yield f"nocturne/{name}.webp"
    # Seven full-resolution portrait streams and 80 poses in pages of four.
    for name in "breathe scratch scratchLeft pat listen wash doze".split():
        yield f"nocturne/{name}.mp4"
    for side, pages in (("l", 6), ("r", 6), ("d", 8)):
        for page in range(pages):
            yield f"nocturne/poses/{side}{page}.webp"
    for aisle in ("fern", "luna", "atlas", "iris"):
        for frame in ("051", "169", "299", "377"):
            yield f"nocturne/{aisle}-{frame}.webp"
        for clip in ("track", "look", "carry", "question", "glance"):
            for size in ("", "mobile/"):
                yield f"nocturne/{size}{aisle}-{clip}.mp4"


def build(out):
    # Only published media and UI code. Every release is immutable, even for
    # a browser which still has the previous entrance open.
    index = (ROOM / "index.html").read_text()
    files = {}
    fingerprint = hashlib.sha256(index.encode())
    for path in assets():
        source = ROOM / path
        if not source.is_file() or source.is_symlink() or source.stat().st_size == 0:
            raise ValueError(path)
        files[path] = hashlib.sha256(source.read_bytes()).hexdigest()
        fingerprint.update((path + files[path]).encode())
    version = fingerprint.hexdigest()[:16]
    dest = out / "room" / version
    dest.mkdir(parents=True, exist_ok=True)
    for path, digest in files.items():
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            shutil.copyfile(ROOM / path, target)
    index = index.replace('"./', f'"/findall/room/{version}/')
    (dest / "index.html").write_text(index)
    files["index.html"] = hashlib.sha256(index.encode()).hexdigest()
    (out / "index.html").write_text(index)
    (out / "checksums").write_text("".join(f"{v}  {k}\n" for k, v in files.items()))
    return version


if __name__ == "__main__":
    print(build(Path(sys.argv[1])))
