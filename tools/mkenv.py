#!/usr/bin/env python3
"""
Create .env from .env.example with freshly generated secrets (standard library only).

    python3 tools/mkenv.py              # create .env (refuses to overwrite an existing one)
    python3 tools/mkenv.py --hardened   # also set COMPOSE_FILE to load docker-compose.hardened.yml
    python3 tools/mkenv.py --force      # overwrite (only before `make init`: running services keep old secrets)

Every value written as __GENERATE__ in the template becomes a random 24-character alphanumeric string.
Alphanumeric only, so the values are safe in YAML, shell arguments, JDBC URLs and LDAP tools.
"""
from __future__ import annotations

import argparse
import os
import secrets
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = "__GENERATE__"
ALPHABET = string.ascii_letters + string.digits
HARDENED_FILES = "docker-compose.yml:docker-compose.hardened.yml"


def secret(length: int = 24) -> str:
    # At least one digit, one lower and one upper case letter (satisfies typical password policies).
    while True:
        value = "".join(secrets.choice(ALPHABET) for _ in range(length))
        if any(c.isdigit() for c in value) and any(c.islower() for c in value) and any(c.isupper() for c in value):
            return value


def render(template: str, hardened: bool) -> str:
    out = []
    for line in template.splitlines():
        key, sep, value = line.partition("=")
        if sep and not line.lstrip().startswith("#") and value.strip() == PLACEHOLDER:
            line = f"{key}={secret()}"
        out.append(line)
    if hardened:
        out += ["", "# --- hardened profile (LDAPS, no directory port on the host) ---",
                f"COMPOSE_FILE={HARDENED_FILES.replace(':', os.pathsep)}"]
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hardened", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--template", type=Path, default=ROOT / ".env.example")
    ap.add_argument("--out", type=Path, default=ROOT / ".env")
    a = ap.parse_args()

    if a.out.exists() and not a.force:
        print(f"{a.out.name} already exists, keeping it (use --force to regenerate before `make init`)")
        return 0
    a.out.write_text(render(a.template.read_text(), a.hardened))
    try:
        a.out.chmod(0o600)
    except OSError:
        pass
    print(f"wrote {a.out} with generated secrets" + (" (hardened profile)" if a.hardened else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
