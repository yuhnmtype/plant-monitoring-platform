"""Download the BATADAL files and check their SHA-256 (docs/specs/m4.md, BATADAL design detail 4).

Standard library only. Files go to the git-ignored data/external/batadal/; none is committed.
BATADAL is a public benchmark of simulated data. The URLs and hashes are read from
docs/benchmarks/batadal-files.json. Run from the repo root:
    python scripts/download_batadal.py

A file replaces the earlier copy only when its hash matches, so a mismatch stops with an error
and leaves the earlier copy as it was.
"""

import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

RECORD = Path("docs/benchmarks/batadal-files.json")
TARGET = Path("data/external/batadal")


def store(name: str, data: bytes, expected: str) -> None:
    """Write data to TARGET/name only if its SHA-256 is the expected one."""
    actual = hashlib.sha256(data).hexdigest()
    print(f"{name}  {actual}  {'match' if actual == expected else 'MISMATCH'}")
    if actual != expected:
        sys.exit(f"{name}: SHA-256 {actual} differs from {expected}; earlier copy kept")
    temporary = TARGET / (name + ".part")
    temporary.write_bytes(data)
    temporary.replace(TARGET / name)


def main() -> None:
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    member = record["zip_member"]
    TARGET.mkdir(parents=True, exist_ok=True)
    for path, expected in record["downloads"].items():
        with urllib.request.urlopen(record["base_url"] + path, timeout=60) as response:
            data = response.read()
        name = path.rsplit("/", 1)[1]
        store(name, data, expected)
        if name.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                store(member["name"], archive.read(member["name"]), member["sha256"])


if __name__ == "__main__":
    main()
