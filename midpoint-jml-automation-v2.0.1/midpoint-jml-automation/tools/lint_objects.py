#!/usr/bin/env python3
"""
Static checks for the midPoint objects in init/midpoint/post-initial-objects.

  1. Every file is well-formed XML with exactly one top-level midPoint object.
  2. OIDs are unique and syntactically valid.
  3. Every object reference (targetRef, resourceRef, archetypeRef, ...) points to an object
     defined in this repo or to a built-in midPoint object (0000...-prefixed OIDs).
  4. Optional (--xsd-dir): every element in the midPoint common-3 namespace is declared somewhere
     in the midPoint XSDs of the pinned version. Catches typos such as <assigment> or elements
     that were renamed between midPoint versions.
  5. Post-initial objects are flat files (midPoint does not import sub-directories, MID-11201).

Usage:
    python3 tools/lint_objects.py
    python3 tools/lint_objects.py --xsd-dir /path/to/midpoint/infra/schema/src/main/resources/xml/ns/public
"""
from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OBJECTS_DIR = ROOT / "init" / "midpoint" / "post-initial-objects"
C = "http://midpoint.evolveum.com/xml/ns/public/common/common-3"
OID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
BUILTIN_PREFIX = "00000000-0000-0000-0000-"
REF_ELEMENTS = {
    "targetRef", "resourceRef", "archetypeRef", "objectTemplateRef", "ownerRef",
    "approverRef", "defaultReviewerRef", "additionalReviewerRef", "parentOrgRef",
}


def local(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def ns(tag: str) -> str:
    return tag[1:].split("}", 1)[0] if tag.startswith("{") else ""


def load_xsd_element_names(xsd_dir: Path) -> set[str]:
    names = set()
    for xsd in xsd_dir.rglob("*.xsd"):
        names.update(re.findall(r'<xsd:element\s+name="([^"]+)"', xsd.read_text(encoding="utf-8")))
    return names


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xsd-dir", type=Path, help="midPoint XSD root for element-name checks")
    args = ap.parse_args()

    errors: list[str] = []
    defined: dict[str, str] = {}
    refs: list[tuple[str, str, str]] = []
    xsd_names = load_xsd_element_names(args.xsd_dir) if args.xsd_dir else None
    if xsd_names is not None and len(xsd_names) < 500:
        errors.append(f"XSD dir {args.xsd_dir} looks wrong ({len(xsd_names)} element names found)")

    subdirs = [p for p in OBJECTS_DIR.iterdir() if p.is_dir()]
    for d in subdirs:
        errors.append(f"{d.relative_to(ROOT)}: sub-directories are not imported by midPoint, keep files flat")

    files = sorted(OBJECTS_DIR.glob("*.xml"))
    if not files:
        errors.append("no objects found")
    for f in files:
        rel = f.relative_to(ROOT)
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError as exc:
            errors.append(f"{rel}: not well-formed: {exc}")
            continue
        if ns(root.tag) != C:
            errors.append(f"{rel}: root element is not in the midPoint common-3 namespace")
        oid = root.get("oid")
        if not oid or not OID_RE.match(oid):
            errors.append(f"{rel}: missing or invalid oid {oid!r}")
        elif oid in defined:
            errors.append(f"{rel}: duplicate oid {oid} (also in {defined[oid]})")
        else:
            defined[oid] = str(rel)
        if root.find(f"{{{C}}}name") is None:
            errors.append(f"{rel}: object has no <name>")

        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            if local(el.tag) in REF_ELEMENTS and ns(el.tag) == C and el.get("oid"):
                refs.append((str(rel), local(el.tag), el.get("oid")))
            if xsd_names is not None and ns(el.tag) == C and local(el.tag) not in xsd_names:
                errors.append(f"{rel}: <{local(el.tag)}> is not declared in the midPoint schema")

    for rel, kind, oid in refs:
        if oid.startswith(BUILTIN_PREFIX) or oid in defined:
            continue
        errors.append(f"{rel}: {kind} -> {oid} does not resolve to any object in this repo")

    if errors:
        print("\n".join(f"ERROR  {e}" for e in errors))
        print(f"\n{len(errors)} problem(s) in {len(files)} objects")
        return 1
    print(f"OK  {len(files)} objects, {len(refs)} references"
          + (f", element names checked against {len(xsd_names)} schema declarations" if xsd_names else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
