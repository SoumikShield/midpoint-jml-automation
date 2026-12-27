#!/usr/bin/env python3
"""
IAM reporting dataset for Power BI (or any BI tool): a small star schema as CSV files.

    python3 tools/reporting.py export   [--out reporting/out]       from the RUNNING lab
    python3 tools/reporting.py simulate [--out reporting/sample]    offline, from the HR scenarios + role model
    python3 tools/reporting.py simulate --check                     is the committed sample up to date?

Both commands write the same tables with the same columns (see TABLES and docs/reporting.md), so a
dashboard built on the simulated sample works unchanged on a live export.

  identities            one row per HR worker: HR attributes, line manager, hierarchy, lifecycle, compliance
  accounts              one row per account in LDAP / ERP / Keycloak, owner or orphan
  entitlements          one row per group / app role / realm role held by an account, with risk and origin
  roles                 role catalog: type, target system, risk, requestable, approval
  sod_rules             toxic role pairs enforced by midPoint
  sod_violations        detective check: holders of both sides of a rule (expected: none)
  sod_blocked_requests  requests midPoint rejected because of an SoD rule (audit)
  provisioning_events   every operation midPoint executed on a target, with its result (audit)
  approvals             access request approval cases
  access_reviews        certification campaign items and decisions
  snapshot              when and how the dataset was produced
"""
from __future__ import annotations

import argparse
import csv
import io
import random
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from access_model import PRIVILEGED_RISK, AccessModel, read_feed  # noqa: E402

TABLES: dict[str, list[str]] = {
    "identities": ["employee_id", "username", "full_name", "department", "job_code", "job_title", "worker_type",
                   "manager_employee_id", "director_employee_id", "hierarchy_level", "is_people_manager",
                   "location", "hire_date", "end_date", "hr_status", "lifecycle_state", "account_status",
                   "policy_compliant"],
    "accounts": ["system", "account_name", "owner_employee_id", "status", "created_at", "is_orphan",
                 "entitlement_count", "has_privileged_entitlement"],
    "entitlements": ["system", "account_name", "owner_employee_id", "entitlement", "role_identifier",
                     "role_name", "risk_level", "is_privileged", "origin", "account_status"],
    "roles": ["role_identifier", "role_name", "role_type", "system", "risk_level", "is_privileged",
              "requestable", "requires_approval"],
    "sod_rules": ["rule_name", "role_a", "role_b", "role_a_name", "role_b_name"],
    "sod_violations": ["employee_id", "username", "rule_name", "role_a", "role_b"],
    "sod_blocked_requests": ["event_time", "username", "requested_role", "rule_name", "message"],
    "provisioning_events": ["event_time", "event_id", "channel", "initiator", "username", "system",
                            "object_kind", "operation", "status", "message"],
    "approvals": ["case_name", "username", "requested_role", "state", "outcome", "current_stage",
                  "opened_at", "closed_at", "approvers"],
    "access_reviews": ["campaign", "definition", "campaign_state", "employee_id", "username", "role_identifier",
                       "risk_level", "reviewer", "decision", "decided_at", "remediated"],
    "snapshot": ["generated_at", "source", "hr_feed", "identities", "accounts", "notes"],
}

LIFECYCLE = {"active": "active", "leave": "suspended", "terminated": "archived"}
SYSTEMS = ("LDAP", "ERP", "Keycloak")


def write_tables(out: Path, tables: dict[str, list[dict]]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, cols in TABLES.items():
        rows = tables.get(name, [])
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
            w.writeheader()
            for r in rows:
                w.writerow({c: _fmt(r.get(c)) for c in cols})


def _fmt(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return "" if v is None else v


def hierarchy(feed: dict[str, dict]) -> dict[str, tuple[str, int]]:
    """employee_id -> (top-level manager, level); level 1 = department head."""
    out = {}
    for emp in feed:
        chain, cur, seen = [], emp, set()
        while cur and cur in feed and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            cur = feed[cur].get("manager_id") or ""
        out[emp] = (chain[-1], len(chain))
    return out


def identity_row(row: dict, username: str, lifecycle: str, account_status: str, compliant, hier, managers) -> dict:
    top, level = hier[row["employee_id"]]
    return {
        "employee_id": row["employee_id"], "username": username,
        "full_name": f"{row['first_name']} {row['last_name']}", "department": row["department"],
        "job_code": row["job_code"], "job_title": row.get("job_title", ""), "worker_type": row["worker_type"],
        "manager_employee_id": row.get("manager_id", ""), "director_employee_id": top, "hierarchy_level": level,
        "is_people_manager": row["employee_id"] in managers, "location": row.get("location", ""),
        "hire_date": row.get("hire_date", ""), "end_date": row.get("end_date", ""), "hr_status": row["status"],
        "lifecycle_state": lifecycle, "account_status": account_status, "policy_compliant": compliant,
    }


def role_tables(model: AccessModel) -> tuple[list[dict], list[dict]]:
    roles = []
    for r in sorted(model.roles(), key=lambda r: r.identifier or ""):
        roles.append({"role_identifier": r.identifier, "role_name": r.display_name or r.name,
                      "role_type": model.role_type(r), "system": model.system_of(r) or "",
                      "risk_level": r.risk_level or "", "is_privileged": (r.risk_level in PRIVILEGED_RISK),
                      "requestable": r.requestable, "requires_approval": r.has_approval})
    names = {r["role_identifier"]: r["role_name"] for r in roles}
    sod = [{"rule_name": rule, "role_a": a, "role_b": b, "role_a_name": names.get(a, ""),
            "role_b_name": names.get(b, "")} for rule, a, b in model.sod_pairs()]
    return roles, sod


def entitlement_row(model, catalog, system, account, owner_emp, ent, origin, status) -> dict:
    role = catalog.get((system, ent))
    risk = (role.risk_level if role else "") or ""
    return {"system": system, "account_name": account, "owner_employee_id": owner_emp or "",
            "entitlement": ent, "role_identifier": role.identifier if role else "",
            "role_name": (role.display_name or role.name) if role else "(not in role model)",
            "risk_level": risk, "is_privileged": risk in PRIVILEGED_RISK, "origin": origin,
            "account_status": status}


def account_row(system, name, owner, status, created, ents, catalog) -> dict:
    priv = any((catalog.get((system, e)) and catalog[(system, e)].risk_level in PRIVILEGED_RISK) for e in ents)
    return {"system": system, "account_name": name, "owner_employee_id": owner or "", "status": status,
            "created_at": created or "", "is_orphan": not owner, "entitlement_count": len(ents),
            "has_privileged_entitlement": priv}


def sod_violations(model: AccessModel, holders: dict[str, tuple[str, set[str]]]) -> list[dict]:
    """holders: employee_id -> (username, effective role identifiers)."""
    out = []
    for emp, (username, roles) in sorted(holders.items()):
        for rule, a, b in model.sod_pairs():
            if a in roles and b in roles:
                out.append({"employee_id": emp, "username": username, "rule_name": rule, "role_a": a, "role_b": b})
    return out


# =========================================================================== live export
AUDIT_EVENTS_SQL = """
SELECT to_char(e.timestamp AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS event_time,
       e.id AS event_id,
       coalesce(substring(e.channel from '#(.*)$'), e.channel, '') AS channel,
       coalesce(e.initiatorName, '') AS initiator,
       coalesce(e.targetOwnerName, e.targetName, '') AS username,
       coalesce(d.resourceNameOrig, '') AS system,
       lower(coalesce(d.shadowKind::text, '')) AS object_kind,
       lower(d.deltaType::text) AS operation,
       lower(coalesce(d.status::text, e.outcome::text, '')) AS status,
       left(coalesce(e.message, ''), 300) AS message
  FROM ma_audit_event e
  JOIN ma_audit_delta d ON d.recordId = e.id AND d.timestamp = e.timestamp
 WHERE e.eventStage = 'EXECUTION' AND d.resourceOid IS NOT NULL
 ORDER BY e.timestamp, e.id
"""

AUDIT_SOD_SQL = """
SELECT to_char(min(e.timestamp) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS event_time,
       coalesce(e.targetName, '') AS username,
       left(max(e.message), 300) AS message
  FROM ma_audit_event e
 WHERE e.outcome = 'FATAL_ERROR'
   AND (e.message ILIKE '%exclu%' OR e.message ILIKE '%SoD%' OR e.message ILIKE '%segregation%')
 GROUP BY coalesce(e.requestIdentifier, e.id::text), coalesce(e.targetName, '')
 ORDER BY 1
"""


def audit_query(sql: str) -> list[dict]:
    import mpctl
    res = mpctl.compose("exec", "-T", "midpoint_data", "psql", "-X", "-q", "-U", "midpoint", "-d", "midpoint",
                        "--csv", "-c", sql, check=False)
    if res.returncode != 0:
        print(f"  ! audit query failed: {res.stderr.strip()[:200]}")
        return []
    return list(csv.DictReader(io.StringIO(res.stdout)))


RESOURCE_SYSTEM = {"Corporate LDAP": "LDAP", "Finance ERP (PostgreSQL)": "ERP",
                   "Keycloak SSO (globaltech realm)": "Keycloak", "HR System": "HR"}


def _resource_system(name: str) -> str:
    return RESOURCE_SYSTEM.get(name, name)


def build_live() -> dict[str, list[dict]]:
    import mpctl
    model = AccessModel()
    catalog = model.entitlement_catalog()
    print("> reading the HR feed, midPoint, LDAP, ERP and Keycloak ...")
    feed = {r["employee_id"]: r for r in mpctl.current_hr_feed()}
    identities = mpctl.hr_identities()
    by_emp = {i.personal_number: i for i in identities if i.personal_number}
    by_name = {i.name: i for i in identities}
    ldap, erp, kc = mpctl.ldap_accounts(), mpctl.erp_accounts(), mpctl.kc_users()
    hier = hierarchy(feed)
    managers = {r["manager_id"] for r in feed.values() if r.get("manager_id")}
    role_by_oid = {o.oid: o for o in model.roles()}

    tables: dict[str, list[dict]] = defaultdict(list)
    tables["roles"], tables["sod_rules"] = role_tables(model)

    # requested (non-HR) role assignments, per identity
    requested: dict[str, set[str]] = {}
    effective: dict[str, tuple[str, set[str]]] = {}
    for i in identities:
        req = set()
        for a in i.assignments:
            oid = (a.get("targetRef") or {}).get("oid")
            subtypes = mpctl.as_list(a.get("subtype"))
            if oid in role_by_oid and not any(str(s).startswith("hr-") for s in subtypes):
                req.add(role_by_oid[oid].identifier)
        requested[i.name] = req
        effective[i.personal_number or i.name] = (
            i.name, {role_by_oid[o].identifier for o in i.role_membership if o in role_by_oid})

    for emp, row in sorted(feed.items(), key=lambda kv: int(kv[0])):
        i = by_emp.get(emp)
        if not i:
            continue
        exp = model.expected(row)
        ok = mpctl.matches_policy(exp, ldap.get(i.name), erp.get(i.name), kc.get(i.name))
        tables["identities"].append(identity_row(row, i.name, i.lifecycle, i.effective_status or "", ok,
                                                 hier, managers))

    def owner_of(system: str, name: str, emp_hint: str | None) -> tuple[str | None, str | None]:
        ident = by_emp.get(emp_hint) if emp_hint else None
        ident = ident or by_name.get(name)
        return (ident.personal_number, ident.name) if ident else (None, None)

    def add_account(system, name, emp_hint, enabled, created, ents):
        owner_emp, owner_name = owner_of(system, name, emp_hint)
        status = "enabled" if enabled else "disabled"
        tables["accounts"].append(account_row(system, name, owner_emp, status, created, ents, catalog))
        sources = model.entitlement_sources(feed[owner_emp]) if owner_emp in feed else {}
        for ent in sorted(ents):
            if (system, ent) in sources:
                origin = sources[(system, ent)]
            elif owner_name and catalog.get((system, ent)) and catalog[(system, ent)].identifier in requested.get(owner_name, set()):
                origin = "requested"
            else:
                origin = "unmanaged"
            tables["entitlements"].append(entitlement_row(model, catalog, system, name, owner_emp, ent, origin, status))

    for uid, a in sorted(ldap.items()):
        created = (a.attrs.get("createtimestamp") or [""])[0]
        if len(created) >= 14:
            created = f"{created[0:4]}-{created[4:6]}-{created[6:8]}T{created[8:10]}:{created[10:12]}:{created[12:14]}Z"
        add_account("LDAP", uid, (a.attrs.get("employeenumber") or [None])[0], a.enabled, created, a.groups)
    for name, a in sorted(erp.items()):
        add_account("ERP", name, a.employee_number, a.enabled, a.created_at,
                    {a.app_role} if a.app_role else set())
    for name, a in sorted(kc.items()):
        add_account("Keycloak", name, None, a.enabled, a.created, a.realm_roles)

    tables["sod_violations"] = sod_violations(model, effective)

    for e in audit_query(AUDIT_EVENTS_SQL):
        e["system"] = _resource_system(e["system"])
        tables["provisioning_events"].append(e)
    held_by_name = {name: roles for name, roles in effective.values()}
    for e in audit_query(AUDIT_SOD_SQL):
        msg = e["message"]
        named = {r.identifier for r in model.roles()
                 if r.identifier and (f'"{r.name}"' in msg or f'"{r.display_name}"' in msg)}
        pair = next(((rule, a, b) for rule, a, b in model.sod_pairs() if {a, b} <= named), None)
        not_held = sorted(named - held_by_name.get(e["username"], set()))
        tables["sod_blocked_requests"].append({
            **e, "rule_name": pair[0] if pair else "",
            "requested_role": not_held[0] if not_held else ", ".join(sorted(named))})

    tables["approvals"] = live_approvals(role_by_oid, {i.oid: i for i in identities})
    tables["access_reviews"] = live_access_reviews(role_by_oid, {i.oid: i for i in identities})
    tables["snapshot"] = [{"generated_at": _now(), "source": "live", "hr_feed": "current",
                           "identities": len(tables["identities"]), "accounts": len(tables["accounts"]),
                           "notes": "exported from the running lab by tools/reporting.py export"}]
    return tables


def live_approvals(role_by_oid, users_by_oid) -> list[dict]:
    import mpctl
    out = []
    try:
        cases = [mpctl.unwrap(c, "case") for c in mpctl.search("cases")]
    except Exception as exc:  # noqa: BLE001 - reporting must not fail on one source
        print(f"  ! approvals not exported: {exc}")
        return out
    for c in cases:
        ctx = c.get("approvalContext")
        if not ctx and not c.get("workItem"):
            continue
        target = (c.get("targetRef") or {}).get("oid")
        obj = (c.get("objectRef") or {}).get("oid")
        approvers = sorted({(w.get("assigneeRef") or {}).get("oid", "") for w in mpctl.as_list(c.get("workItem"))})
        out.append({
            "case_name": mpctl.poly(c.get("name")) or "",
            "username": users_by_oid[obj].name if obj in users_by_oid else "",
            "requested_role": role_by_oid[target].identifier if target in role_by_oid else "",
            "state": c.get("state", ""), "outcome": (c.get("outcome") or "").split("#")[-1],
            "current_stage": c.get("stageNumber", ""),
            "opened_at": (c.get("metadata") or {}).get("createTimestamp", ""),
            "closed_at": c.get("closeTimestamp", ""),
            "approvers": ";".join(users_by_oid[a].name if a in users_by_oid else a for a in approvers if a),
        })
    return out


def live_access_reviews(role_by_oid, users_by_oid) -> list[dict]:
    import mpctl
    out = []
    try:
        campaigns = [mpctl.unwrap(c, "accessCertificationCampaign")
                     for c in mpctl.search("accessCertificationCampaigns", include="case")]
    except Exception as exc:  # noqa: BLE001
        print(f"  ! access reviews not exported: {exc}")
        return out
    for camp in campaigns:
        for case in mpctl.as_list(camp.get("case")):
            obj = (case.get("objectRef") or {}).get("oid")
            tgt = (case.get("targetRef") or {}).get("oid")
            role = role_by_oid.get(tgt)
            items = mpctl.as_list(case.get("workItem")) or [{}]
            for wi in items:
                user = users_by_oid.get(obj)
                reviewer = (wi.get("assigneeRef") or wi.get("originalAssigneeRef") or {}).get("oid", "")
                out.append({
                    "campaign": mpctl.poly(camp.get("name")) or "",
                    "definition": (camp.get("definitionRef") or {}).get("oid", ""),
                    "campaign_state": camp.get("state", ""),
                    "employee_id": user.personal_number if user else "", "username": user.name if user else "",
                    "role_identifier": role.identifier if role else "", "risk_level": role.risk_level if role else "",
                    "reviewer": users_by_oid[reviewer].name if reviewer in users_by_oid else reviewer,
                    "decision": ((wi.get("output") or {}).get("outcome") or case.get("currentStageOutcome")
                                 or "pending").split("#")[-1],
                    "decided_at": wi.get("closeTimestamp", ""),
                    "remediated": bool(case.get("remediedTimestamp")),
                })
    return out


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# =========================================================================== simulated sample
SIM_START = datetime(2026, 12, 14, 2, 0, tzinfo=timezone.utc)
LEGACY = [("ERP", "legacy_admin", {"erp_payment_approver"}), ("ERP", "tmp_audit_2024", {"erp_viewer"}),
          ("ERP", "svc_reporting", {"erp_viewer"}), ("Keycloak", "contractor.legacy", {"crm-user"}),
          ("Keycloak", "test.admin", {"hris-admin"})]


def _usernames(rows: list[dict]) -> dict[str, str]:
    """Same rule as the midPoint object template: first initial + surname (8), then 2, 3, ... on collision."""
    out, taken = {}, set()
    for r in rows:
        clean = lambda s: "".join(c for c in s.lower() if "a" <= c <= "z")
        base = (clean(r["first_name"])[:1] + clean(r["last_name"]))[:8]
        name, n = base, 1
        while name in taken:
            n += 1
            name = f"{base}{n}"
        taken.add(name)
        out[r["employee_id"]] = name
    return out


def build_simulated(scenario_dir: Path = ROOT / "scenarios") -> dict[str, list[dict]]:
    model = AccessModel()
    catalog = model.entitlement_catalog()
    rng = random.Random(4711)
    scenarios = sorted(scenario_dir.glob("*.csv"))
    tables: dict[str, list[dict]] = defaultdict(list)
    tables["roles"], tables["sod_rules"] = role_tables(model)

    usernames: dict[str, str] = {}
    state: dict[tuple[str, str], dict] = {}          # (system, account) -> {"enabled", "ents", "owner", "created"}
    event_id = 1000

    def event(ts, username, system, kind, op, status="success", msg="", channel="reconciliation"):
        nonlocal event_id
        event_id += 1
        tables["provisioning_events"].append({
            "event_time": ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "event_id": event_id, "channel": channel,
            "initiator": "administrator", "username": username, "system": system, "object_kind": kind,
            "operation": op, "status": status, "message": msg})

    # legacy accounts that pre-date IGA onboarding (see init/erp and init/keycloak)
    for system, name, ents in LEGACY:
        state[(system, name)] = {"enabled": True, "ents": set(ents), "owner": None,
                                 "created": "2024-03-01T09:00:00Z"}
    state[("Keycloak", "tbecker")] = {"enabled": True, "ents": {"crm-user", "hris-admin"}, "owner": None,
                                      "created": "2025-06-10T09:00:00Z"}

    rows: list[dict] = []
    for step, path in enumerate(scenarios):
        ts0 = SIM_START + timedelta(days=step)
        rows = read_feed(path)
        for eid, name in _usernames(rows).items():
            usernames.setdefault(eid, name)
        for n, row in enumerate(rows):
            ts = ts0 + timedelta(seconds=2 * n)
            user = usernames[row["employee_id"]]
            exp = model.expected(row)
            wanted = {"LDAP": (exp.has_ldap, exp.ldap_groups),
                      "ERP": (exp.has_erp, {exp.erp_role} if exp.erp_role else set()),
                      "Keycloak": (exp.has_kc, exp.kc_roles)}
            for system in SYSTEMS:
                should, ents = wanted[system]
                key = (system, user)
                cur = state.get(key)
                if cur is None:
                    if should:
                        # transient connector errors on first provisioning, retried by the next run
                        if rng.random() < 0.012:
                            event(ts, user, system, "account", "add", "fatal_error",
                                  "Connection timed out (retried on the next reconciliation)")
                        state[key] = {"enabled": exp.enabled, "ents": set(ents), "owner": row["employee_id"],
                                      "created": ts.strftime("%Y-%m-%dT%H:%M:%SZ")}
                        event(ts, user, system, "account", "add")
                    continue
                if cur["owner"] is None:          # pre-existing account linked by correlation
                    cur["owner"] = row["employee_id"]
                    event(ts, user, system, "account", "modify", msg="linked to existing account")
                target_ents = set(ents) if should else set()
                target_enabled = exp.enabled if should else False
                if cur["ents"] != target_ents or cur["enabled"] != target_enabled:
                    cur["ents"], cur["enabled"] = target_ents, target_enabled
                    event(ts, user, system, "account", "modify")
        # orphan handling: first ERP / Keycloak reconciliation disables unowned accounts
        if step == 0:
            for (system, name), cur in state.items():
                if cur["owner"] is None and cur["enabled"]:
                    cur["enabled"] = False
                    event(ts0 + timedelta(hours=1), "", system, "account", "modify",
                          msg=f"orphan account {name} disabled for review")

    # requests during the storyline (02-mover): SoD block for Mei, approval for Priya
    t_mover = SIM_START + timedelta(days=2, hours=3)
    tables["sod_blocked_requests"].append({
        "event_time": t_mover.strftime("%Y-%m-%dT%H:%M:%SZ"), "username": "mtanaka", "requested_role": "ACC",
        "rule_name": "sod-accountant-vs-finance-manager",
        "message": 'Violation of SoD policy: "Job: Accountant" excludes "Job: Finance Manager"'})
    tables["approvals"].append({
        "case_name": "Assigning role \"LDAP: priv-prod-db-admin\" to user \"psharma\"", "username": "psharma",
        "requested_role": "priv-prod-db-admin", "state": "open", "outcome": "", "current_stage": 1,
        "opened_at": (t_mover + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"), "closed_at": "",
        "approvers": "dokafor"})

    feed = {r["employee_id"]: r for r in rows}
    hier = hierarchy(feed)
    managers = {r["manager_id"] for r in feed.values() if r.get("manager_id")}
    holders = {}
    for row in rows:
        user = usernames[row["employee_id"]]
        exp = model.expected(row)
        status = "enabled" if exp.enabled else "disabled"
        tables["identities"].append(identity_row(row, user, LIFECYCLE.get(row["status"], "draft"), status, True,
                                                 hier, managers))
        holders[row["employee_id"]] = (user, exp.roles)

    for (system, name), cur in sorted(state.items()):
        owner = cur["owner"]
        status = "enabled" if cur["enabled"] else "disabled"
        tables["accounts"].append(account_row(system, name, owner, status, cur["created"], cur["ents"], catalog))
        sources = model.entitlement_sources(feed[owner]) if owner in feed else {}
        for ent in sorted(cur["ents"]):
            origin = sources.get((system, ent), "unmanaged")
            tables["entitlements"].append(entitlement_row(model, catalog, system, name, owner, ent, origin, status))
    tables["sod_violations"] = sod_violations(model, holders)

    # a quarterly privileged access review in progress (stage 1, line managers)
    by_emp = {r["employee_id"]: r for r in rows}
    for e in tables["entitlements"]:
        if e["is_privileged"] and e["owner_employee_id"] and e["account_status"] == "enabled":
            row = by_emp[e["owner_employee_id"]]
            roll = rng.random()
            decision = "accept" if roll < 0.78 else "revoke" if roll < 0.83 else "pending"
            reviewer = usernames.get(row.get("manager_id") or "", "secops")
            tables["access_reviews"].append({
                "campaign": "Privileged access review 2026-Q4", "definition": "Privileged access review",
                "campaign_state": "inReviewStage", "employee_id": row["employee_id"],
                "username": usernames[row["employee_id"]], "role_identifier": e["role_identifier"],
                "risk_level": e["risk_level"], "reviewer": reviewer, "decision": decision,
                "decided_at": "" if decision == "pending" else
                (SIM_START + timedelta(days=4, hours=rng.randrange(1, 40))).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "remediated": False})

    tables["snapshot"] = [{"generated_at": "2026-12-19T00:00:00Z", "source": "simulated",
                           "hr_feed": scenarios[-1].name if scenarios else "",
                           "identities": len(tables["identities"]), "accounts": len(tables["accounts"]),
                           "notes": "SIMULATED from the HR scenarios and the role model (tools/reporting.py simulate). "
                                    "Same schema as a live export; use it to design the dashboard before running the lab."}]
    return tables


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["export", "simulate"])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--check", action="store_true", help="simulate: compare with the committed sample")
    a = ap.parse_args()

    if a.mode == "export":
        out = a.out or ROOT / "reporting" / "out"
        tables = build_live()
    else:
        out = a.out or ROOT / "reporting" / "sample"
        tables = build_simulated()
        if a.check:
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                write_tables(Path(tmp), tables)
                stale = [n for n in TABLES if not (out / f"{n}.csv").exists()
                         or (out / f"{n}.csv").read_text() != (Path(tmp) / f"{n}.csv").read_text()]
            if stale:
                print("sample dataset out of date (run: make sample-data): " + ", ".join(stale))
                return 1
            print(f"OK  sample dataset in {out.relative_to(ROOT)} is up to date")
            return 0
    write_tables(out, tables)
    print(f"wrote {len(TABLES)} tables to {out}")
    for name in TABLES:
        print(f"  {name:22} {len(tables.get(name, [])):6} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
