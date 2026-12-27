#!/usr/bin/env python3
"""
Access model oracle: what access SHOULD every HR worker have, computed only from the shipped midPoint
configuration (init/midpoint/post-initial-objects) and an HR row. Standard library only.

It follows the same inducement graph midPoint evaluates:

    worker_type -> Employee / Contractor archetype ─┐
    department  -> department Org                   ├─> inducements (transitively) ─> roles
    job_code    -> business role                    ┘
       roles with the "LDAP Group" archetype      -> directory groups (cn = role identifier)
       constructions on the ERP resource          -> ERP account + app_role
       constructions on the Keycloak resource     -> SSO account + realm roles

and the lifecycle rules (active: enabled; leave: disabled, access kept; terminated: no access).

Used by
  * tests/test_jml_e2e.py   compares every worker's real LDAP / ERP / Keycloak state with this model
  * tools/reporting.py      "expected vs actual" columns and the simulated sample dataset
  * tests/test_offline.py   sanity checks of the role model without Docker

    python3 tools/access_model.py 1003            # expected access of one worker in the baseline feed
    python3 tools/access_model.py --summary       # entitlement distribution across the baseline feed
"""
from __future__ import annotations

import argparse
import csv
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OBJECTS_DIR = ROOT / "init" / "midpoint" / "post-initial-objects"
C = "{http://midpoint.evolveum.com/xml/ns/public/common/common-3}"

ARCHETYPE = {
    "ldap_group": "9f4f4f3d-e14d-5076-b10b-c87f84a51ccd",
    "application_role": "67f5d4ac-7fe2-4647-ab25-1e60c87eac15",
    "business_role": "1ce8643f-d86b-5cad-a2a6-d9c211f3c4ea",
    "department": "9da61822-9883-5bd2-957a-91e6406f6fe4",
}
RESOURCE = {
    "LDAP": "58fc0e13-d326-581c-8dfd-ea1266e24a19",
    "ERP": "65c32387-fcc5-4927-b2db-911036ff3716",
    "Keycloak": "b4b98dcf-ce46-4405-ba33-176e483ca057",
}
SYSTEM_BY_RESOURCE = {v: k for k, v in RESOURCE.items()}
PRIVILEGED_RISK = {"high", "critical"}


@dataclass
class ConfigObject:
    kind: str                     # role / org / archetype / ...
    oid: str
    name: str
    identifier: str | None
    display_name: str | None
    risk_level: str | None
    requestable: bool
    archetypes: set[str] = field(default_factory=set)
    induces: list[str] = field(default_factory=list)                       # target OIDs
    constructions: list[tuple[str, dict[str, list[str]]]] = field(default_factory=list)  # (resource OID, attr -> values)
    exclusions: list[tuple[str, str]] = field(default_factory=list)        # (policy rule name, other role OID)
    has_approval: bool = False


@dataclass
class ExpectedAccess:
    employee_id: str
    status: str
    enabled: bool                 # accounts enabled?
    ldap_groups: set[str]
    erp_role: str | None
    kc_roles: set[str]
    has_ldap: bool
    has_erp: bool
    has_kc: bool
    roles: set[str]               # identifiers of every effective role (business + application + groups)

    def entitlements(self) -> list[tuple[str, str]]:
        out = [("LDAP", g) for g in sorted(self.ldap_groups)]
        if self.erp_role:
            out.append(("ERP", self.erp_role))
        out += [("Keycloak", r) for r in sorted(self.kc_roles)]
        return out


def _text(el, tag):
    found = el.find(C + tag)
    return found.text.strip() if found is not None and found.text else None


def load_objects(objects_dir: Path = OBJECTS_DIR) -> dict[str, ConfigObject]:
    objs: dict[str, ConfigObject] = {}
    for f in sorted(objects_dir.glob("*.xml")):
        root = ET.parse(f).getroot()
        kind = root.tag.replace(C, "")
        o = ConfigObject(
            kind=kind, oid=root.get("oid"), name=_text(root, "name") or "",
            identifier=_text(root, "identifier"), display_name=_text(root, "displayName"),
            risk_level=_text(root, "riskLevel"), requestable=(_text(root, "requestable") == "true"),
        )
        for a in root.findall(C + "assignment"):
            t = a.find(C + "targetRef")
            if t is not None and t.get("type", "").endswith("ArchetypeType"):
                o.archetypes.add(t.get("oid"))
            for rule in a.iter(C + "policyRule"):
                rname = _text(rule, "name") or ""
                for ex in rule.iter(C + "exclusion"):
                    tr = ex.find(C + "targetRef")
                    if tr is not None:
                        o.exclusions.append((rname, tr.get("oid")))
                if rule.find(f"{C}policyActions/{C}approval") is not None:
                    o.has_approval = True
        for ind in root.findall(C + "inducement"):
            order = _text(ind, "order")
            if order and order != "1":
                continue      # meta-role (higher-order) inducements apply to holders of *other* roles
            t = ind.find(C + "targetRef")
            if t is not None:
                o.induces.append(t.get("oid"))
            con = ind.find(C + "construction")
            if con is not None:
                res = con.find(C + "resourceRef").get("oid")
                attrs: dict[str, list[str]] = {}
                for at in con.findall(C + "attribute"):
                    ref = (_text(at, "ref") or "").split(":")[-1]
                    vals = [v.text.strip() for v in at.iter(C + "value") if v.text and v.text.strip()]
                    attrs.setdefault(ref, []).extend(vals)
                o.constructions.append((res, attrs))
        objs[o.oid] = o
    return objs


class AccessModel:
    def __init__(self, objects_dir: Path = OBJECTS_DIR):
        self.objects = load_objects(objects_dir)
        self.by_identifier: dict[tuple[str, str], ConfigObject] = {
            (o.kind, o.identifier): o for o in self.objects.values() if o.identifier}

    # ------------------------------------------------------------------ catalog
    def system_of(self, role: ConfigObject) -> str | None:
        if ARCHETYPE["ldap_group"] in role.archetypes:
            return "LDAP"
        for res, _ in role.constructions:
            if res in SYSTEM_BY_RESOURCE:
                return SYSTEM_BY_RESOURCE[res]
        return None

    def role_type(self, role: ConfigObject) -> str:
        if ARCHETYPE["ldap_group"] in role.archetypes:
            return "Directory group"
        if ARCHETYPE["application_role"] in role.archetypes:
            return "Application role"
        if ARCHETYPE["business_role"] in role.archetypes:
            return "Business role"
        return "Other"

    def roles(self) -> list[ConfigObject]:
        return [o for o in self.objects.values() if o.kind == "role"]

    def entitlement_catalog(self) -> dict[tuple[str, str], ConfigObject]:
        """(system, entitlement name as seen in the target) -> role that grants it."""
        out = {}
        for r in self.roles():
            system = self.system_of(r)
            if system == "LDAP":
                out[("LDAP", r.identifier)] = r
            for res, attrs in r.constructions:
                for v in attrs.get("app_role", []):
                    out[("ERP", v)] = r
                for v in attrs.get("realmRoles", []):
                    out[("Keycloak", v)] = r
        return out

    def sod_pairs(self) -> list[tuple[str, str, str]]:
        """(rule name, role identifier A, role identifier B) with A < B, deduplicated."""
        seen = {}
        for r in self.roles():
            for rule, other in r.exclusions:
                o = self.objects.get(other)
                if not o:
                    continue
                a, b = sorted([r.identifier, o.identifier])
                seen[(a, b)] = rule
        return [(rule, a, b) for (a, b), rule in sorted(seen.items())]

    # ------------------------------------------------------------------ evaluation
    def closure(self, start_oids: list[str]) -> list[ConfigObject]:
        seen, stack, out = set(), list(start_oids), []
        while stack:
            oid = stack.pop()
            if oid in seen or oid not in self.objects:
                continue
            seen.add(oid)
            o = self.objects[oid]
            out.append(o)
            stack.extend(o.induces)
        return out

    def start_points(self, row: dict) -> list[str]:
        pts = []
        for key, kind in (("worker_type", "archetype"), ("department", "org"), ("job_code", "role")):
            o = self.by_identifier.get((kind, row.get(key, "")))
            if o:
                pts.append(o.oid)
        return pts

    def entitlement_sources(self, row: dict) -> dict[tuple[str, str], str]:
        """(system, entitlement) -> "birthright" (worker type / department) or "job" (business role)."""
        out: dict[tuple[str, str], str] = {}
        catalog = self.entitlement_catalog()
        birthright = {o.oid for o in self.closure(self.start_points({**row, "job_code": ""}))}
        for o in self.closure(self.start_points(row)):
            for key, role in catalog.items():
                if role.oid == o.oid:
                    out[key] = "birthright" if o.oid in birthright else "job"
        return out

    def expected(self, row: dict) -> ExpectedAccess:
        status = (row.get("status") or "").strip().lower()
        objs = self.closure(self.start_points(row)) if status in ("active", "leave") else []
        ldap = {o.identifier for o in objs if o.kind == "role" and ARCHETYPE["ldap_group"] in o.archetypes}
        erp_vals, kc_vals = [], set()
        has_erp = has_kc = False
        for o in objs:
            for res, attrs in o.constructions:
                if res == RESOURCE["ERP"]:
                    has_erp = True
                    erp_vals += attrs.get("app_role", [])
                elif res == RESOURCE["Keycloak"]:
                    has_kc = True
                    kc_vals |= set(attrs.get("realmRoles", []))
        if len(set(erp_vals)) > 1:
            raise ValueError(f"{row.get('employee_id')}: more than one ERP role {sorted(set(erp_vals))}")
        return ExpectedAccess(
            employee_id=row.get("employee_id", ""), status=status, enabled=(status == "active"),
            ldap_groups=ldap, erp_role=(erp_vals[0] if erp_vals else None), kc_roles=kc_vals,
            has_ldap=bool(ldap), has_erp=has_erp, has_kc=has_kc,
            roles={o.identifier for o in objs if o.kind == "role" and o.identifier},
        )


def read_feed(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("employee_id", nargs="?")
    ap.add_argument("--feed", type=Path, default=ROOT / "scenarios" / "00-baseline.csv")
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args()
    model = AccessModel()
    rows = read_feed(a.feed)
    if a.summary or not a.employee_id:
        counts = Counter()
        for r in rows:
            for system, ent in model.expected(r).entitlements():
                counts[(system, ent)] += 1
        for (system, ent), n in sorted(counts.items()):
            print(f"{system:9} {ent:28} {n:4}")
        return 0
    row = next((r for r in rows if r["employee_id"] == a.employee_id), None)
    if not row:
        print("no such employee in the feed")
        return 1
    e = model.expected(row)
    print(f"{row['first_name']} {row['last_name']} ({row['job_code']}, {row['department']}, {row['status']})")
    print(f"  accounts enabled: {e.enabled}")
    print(f"  LDAP groups:      {', '.join(sorted(e.ldap_groups)) or '-'}")
    print(f"  ERP role:         {e.erp_role or '-'}")
    print(f"  Keycloak roles:   {', '.join(sorted(e.kc_roles)) or '-'}  (SSO account: {e.has_kc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
