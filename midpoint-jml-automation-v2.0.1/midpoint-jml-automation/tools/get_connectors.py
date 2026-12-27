#!/usr/bin/env python3
"""
Download the ConnId connectors that midPoint does not bundle, and verify them (standard library only).

    python3 tools/get_connectors.py          # make connectors

The jar goes to connectors/ (git-ignored), which docker-compose.yml mounts read-only as midPoint's
icf-connectors directory. The SHA-256 below is pinned: a changed or corrupted download is rejected.
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "connectors"

CONNECTORS = [
    {
        "name": "connector-keycloak 2.0.0 (openstandia, Apache-2.0)",
        "url": "https://repo1.maven.org/maven2/jp/openstandia/connector/connector-keycloak/2.0.0/"
               "connector-keycloak-2.0.0.jar",
        "file": "connector-keycloak-2.0.0.jar",
        "sha256": "7ee25c4d75b5ea2f61d0866842a215bfdb8de6c7a0e7be1103611f0b7042b75c",
    },
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    DEST.mkdir(exist_ok=True)
    for c in CONNECTORS:
        target = DEST / c["file"]
        if target.exists() and sha256(target) == c["sha256"]:
            print(f"OK  {c['name']} already present")
            continue
        print(f"> downloading {c['name']}")
        tmp = target.with_suffix(".part")
        with urllib.request.urlopen(c["url"], timeout=120) as resp, tmp.open("wb") as out:
            while chunk := resp.read(1 << 20):
                out.write(chunk)
        digest = sha256(tmp)
        if digest != c["sha256"]:
            tmp.unlink()
            print(f"!! checksum mismatch for {c['file']}: got {digest}, expected {c['sha256']}")
            return 1
        tmp.replace(target)
        print(f"OK  {target.relative_to(ROOT)} (sha256 verified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
