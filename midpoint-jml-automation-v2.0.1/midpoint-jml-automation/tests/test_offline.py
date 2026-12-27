"""
Offline checks: run in CI without Docker.

They make sure the HR data, the midPoint configuration, the target-system setup (ERP schema, Keycloak
realm), the security conventions and the tooling agree with each other.
"""
from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import access_model  # noqa: E402
import mkenv  # noqa: E402
import mpctl  # noqa: E402
import reporting  # noqa: E402

OBJECTS = ROOT / "init" / "midpoint" / "post-initial-objects"
C = "{http://midpoint.evolveum.com/xml/ns/public/common/common-3}"
HR_COLUMNS = ["employee_id", "first_name", "last_name", "department", "job_code", "job_title", "worker_type",
              "manager_id", "manager_flag", "location", "hire_date", "end_date", "status"]
SCENARIOS = sorted((ROOT / "scenarios").glob("*.csv"))
STORYLINE = {str(i) for i in range(1001, 1013)}
MODEL = access_model.AccessModel()


def objects_of(kind: str) -> dict[str, ET.Element]:
    out = {}
    for f in OBJECTS.glob("*.xml"):
        root = ET.parse(f).getroot()
        if root.tag == C + kind:
            out[root.get("oid")] = root
    return out


def identifiers(kind: str, archetype_oid: str | None = None) -> set[str]:
    ids = set()
    for root in objects_of(kind).values():
        if archetype_oid:
            arch = {a.find(C + "targetRef").get("oid") for a in root.findall(C + "assignment")
                    if a.find(C + "targetRef") is not None}
            if archetype_oid not in arch:
                continue
        ident = root.find(C + "identifier")
        if ident is not None:
            ids.add(ident.text)
    return ids


def read_feed(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def tracked_text_files() -> list[Path]:
    skip = {".git", "__pycache__", ".pytest_cache", "reporting", "certs", "connectors"}
    out = []
    for p in ROOT.rglob("*"):
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & skip) and p.name != ".env" \
                and p.suffix not in (".jar", ".png", ".pyc"):
            out.append(p)
    return out


# ============================================================================ configuration
def test_lint_objects_passes():
    res = subprocess.run([sys.executable, str(ROOT / "tools" / "lint_objects.py")], capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_tooling_oids_exist_in_configuration():
    defined = {ET.parse(f).getroot().get("oid") for f in OBJECTS.glob("*.xml")}
    missing = {k: v for k, v in mpctl.OID.items() if v not in defined}
    assert not missing, missing


def test_every_ldap_group_role_has_unique_cn():
    ids = [r.find(C + "identifier").text for r in objects_of("role").values()
           if r.find(C + "identifier") is not None and r.find(C + "name").text.startswith("LDAP: ")]
    assert len(ids) == len(set(ids))
    assert all(i == i.lower() and " " not in i for i in ids), "group cn must be lower-case, no spaces"


def test_sod_rules_are_symmetric():
    pairs = set()
    for oid, role in objects_of("role").items():
        for excl in role.iter(C + "exclusion"):
            pairs.add((oid, excl.find(C + "targetRef").get("oid")))
    assert pairs, "no SoD rules found"
    for a, b in pairs:
        assert (b, a) in pairs, f"SoD rule {a} -> {b} has no counterpart"


def test_every_job_code_has_a_business_role_and_vice_versa():
    jobs = identifiers("role", access_model.ARCHETYPE["business_role"])
    used = {r["job_code"] for f in SCENARIOS for r in read_feed(f)}
    assert used == jobs, f"unused roles: {jobs - used}, missing roles: {used - jobs}"


def test_applications_are_spread_over_three_target_systems():
    systems = Counter(MODEL.system_of(r) for r in MODEL.roles() if MODEL.role_type(r) != "Business role")
    assert systems["ERP"] >= 3 and systems["Keycloak"] >= 5 and systems["LDAP"] >= 8, systems


def test_privileged_roles_require_two_stage_approval():
    for r in MODEL.roles():
        if r.risk_level == "critical" and r.requestable:
            assert r.has_approval, f"{r.identifier} is critical and requestable but has no approval rule"


# ============================================================================ HR data
def test_hr_data_is_reproducible_from_the_generator():
    res = subprocess.run([sys.executable, str(ROOT / "tools" / "generate_hr_data.py"), "--check"],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stdout


def test_seed_feed_equals_baseline_scenario():
    seed = (ROOT / "init" / "midpoint" / "resources" / "hr.csv").read_text()
    assert seed == (ROOT / "scenarios" / "00-baseline.csv").read_text()


@pytest.mark.parametrize("feed", SCENARIOS, ids=lambda p: p.stem)
def test_feed_is_consistent_with_configuration(feed):
    rows = read_feed(feed)
    assert rows, "empty feed"
    assert list(rows[0].keys()) == HR_COLUMNS
    depts = identifiers("org", access_model.ARCHETYPE["department"])
    jobs = identifiers("role", access_model.ARCHETYPE["business_role"])
    worker_types = identifiers("archetype")
    ids = {r["employee_id"] for r in rows}
    seen = set()
    for r in rows:
        emp = r["employee_id"]
        assert emp not in seen, f"duplicate employee_id {emp}"
        seen.add(emp)
        assert r["department"] in depts, f"{emp}: no Org for department {r['department']}"
        assert r["job_code"] in jobs, f"{emp}: no business role for job {r['job_code']}"
        assert r["worker_type"] in worker_types
        assert r["manager_flag"] in ("Y", "N")
        assert r["status"] in ("active", "leave", "terminated")
        assert not r["manager_id"] or r["manager_id"] in ids, f"{emp}: unknown manager {r['manager_id']}"
        assert r["manager_id"] != emp
        if r["status"] == "terminated":
            assert r["end_date"], f"{emp}: terminated without end_date"


@pytest.mark.parametrize("feed", SCENARIOS, ids=lambda p: p.stem)
def test_reporting_lines_form_a_tree(feed):
    rows = {r["employee_id"]: r for r in read_feed(feed)}
    reports = Counter(r["manager_id"] for r in rows.values() if r["manager_id"])
    for emp, r in rows.items():
        # no cycles: walking up always ends at a department head
        cur, hops = emp, 0
        while rows[cur]["manager_id"]:
            cur = rows[cur]["manager_id"]
            hops += 1
            assert hops < 10, f"cycle above {emp}"
        assert rows[cur]["job_code"] == "DIR", f"{emp}: chain ends at {cur}, not a department director"
        if r["manager_flag"] == "Y":
            assert reports[emp] > 0, f"{emp} is flagged as manager but has no reports"
        if reports[emp]:
            assert r["manager_flag"] == "Y", f"{emp} has reports but manager_flag=N"


def test_baseline_population_is_enterprise_sized_and_varied():
    rows = read_feed(ROOT / "scenarios" / "00-baseline.csv")
    assert 250 <= len(rows) <= 500
    assert len({r["department"] for r in rows}) == 5
    assert len({r["job_code"] for r in rows}) >= 12
    c = Counter(r["worker_type"] for r in rows)
    assert c["contractor"] >= 20 and c["employee"] >= 200
    s = Counter(r["status"] for r in rows)
    assert s["active"] and s["leave"] and s["terminated"]
    assert sum(1 for r in rows if r["manager_flag"] == "Y") >= 15
    assert sum(1 for r in rows if not r["manager_id"]) == 5, "exactly one head per department"


def test_scenarios_are_cumulative_and_never_drop_workers():
    """A worker never disappears from the feed; leavers arrive as status=terminated."""
    previous: set[str] = set()
    for feed in SCENARIOS:
        ids = {r["employee_id"] for r in read_feed(feed)}
        assert previous <= ids, f"{feed.name} drops {sorted(previous - ids)}"
        previous = ids


def test_scenarios_only_change_storyline_workers():
    base = {r["employee_id"]: r for r in read_feed(SCENARIOS[0])}
    for feed in SCENARIOS[1:]:
        for r in read_feed(feed):
            if r["employee_id"] not in STORYLINE:
                assert r == base[r["employee_id"]], f"{feed.name} changes generated worker {r['employee_id']}"


def test_only_the_intended_username_collision_exists():
    rows = read_feed(ROOT / "scenarios" / "05-return-from-leave.csv")
    names = reporting._usernames(rows)
    assert names["1001"] == "psharma" and names["1011"] == "psharma2"
    suffixed = [n for n in names.values() if n[-1].isdigit()]
    assert suffixed == ["psharma2"], suffixed


# ============================================================================ access model
def test_access_model_gives_every_active_worker_directory_and_sso_accounts():
    for r in read_feed(ROOT / "scenarios" / "00-baseline.csv"):
        e = MODEL.expected(r)   # raises if anyone would get two ERP roles
        if r["status"] in ("active", "leave"):
            assert e.has_ldap and e.has_kc, r["employee_id"]
            assert ("all-staff" in e.ldap_groups) == (r["worker_type"] == "employee")
        else:
            assert not (e.ldap_groups or e.erp_role or e.kc_roles)
        if e.has_erp:
            assert r["department"] == "FIN", f"{r['employee_id']}: ERP access outside Finance"


def test_access_model_storyline_expectations():
    rows = {r["employee_id"]: r for r in read_feed(ROOT / "scenarios" / "02-mover.csv")}
    mei, james = MODEL.expected(rows["1003"]), MODEL.expected(rows["1010"])
    assert mei.erp_role == "erp_payment_approver"
    assert james.ldap_groups == {"all-staff", "dept-sales"} and james.kc_roles == {"crm-user"}
    omar = MODEL.expected(rows["1012"])
    assert omar.ldap_groups == {"contractors", "dept-engineering", "app-git-developers", "app-prod-ops"}


def test_policy_comparison_logic():
    exp = MODEL.expected({"employee_id": "x", "worker_type": "employee", "department": "SALES",
                          "job_code": "SALES", "status": "active"})
    ldap = mpctl.LdapAccount("x", True, {"all-staff", "dept-sales"}, {})
    kc = mpctl.KcUser("x", "id", True, None, {"crm-user"}, None)
    assert mpctl.matches_policy(exp, ldap, None, kc)
    kc_extra = mpctl.KcUser("x", "id", True, None, {"crm-user", "hris-admin"}, None)
    assert not mpctl.matches_policy(exp, ldap, None, kc_extra)
    assert not mpctl.matches_policy(exp, None, None, kc), "missing directory account"
    gone = MODEL.expected({"employee_id": "x", "worker_type": "employee", "department": "SALES",
                           "job_code": "SALES", "status": "terminated"})
    assert mpctl.matches_policy(gone, mpctl.LdapAccount("x", False, set(), {}), None, None)
    assert not mpctl.matches_policy(gone, ldap, None, None)


# ============================================================================ target systems
def test_erp_schema_roles_match_midpoint_erp_roles():
    sql = (ROOT / "init" / "erp" / "sql" / "erp-schema.sql").read_text()
    check = re.search(r"app_role\s+text CHECK \(app_role IN \(([^)]*)\)\)", sql)
    db_roles = set(re.findall(r"'([a-z_]+)'", check.group(1)))
    mp_roles = {ent for (system, ent) in MODEL.entitlement_catalog() if system == "ERP"}
    assert db_roles == mp_roles
    for r in db_roles:
        assert re.search(rf"CREATE ROLE {r}\b", sql), f"no PostgreSQL group role {r}"


def test_keycloak_realm_matches_midpoint_roles_and_is_least_privilege():
    realm = json.loads((ROOT / "init" / "keycloak" / "globaltech-realm.json").read_text())
    realm_roles = {r["name"] for r in realm["roles"]["realm"]}
    mp_roles = {ent for (system, ent) in MODEL.entitlement_catalog() if system == "Keycloak"}
    assert realm_roles == mp_roles
    client = next(c for c in realm["clients"] if c["clientId"] == "midpoint-provisioner")
    assert client["secret"] == "${KC_MIDPOINT_CLIENT_SECRET}", "secret must come from the environment"
    assert client["serviceAccountsEnabled"] and not client["publicClient"] and not client["standardFlowEnabled"]
    sa = next(u for u in realm["users"] if u.get("serviceAccountClientId") == "midpoint-provisioner")
    granted = set(sa["clientRoles"]["realm-management"])
    assert granted <= {"view-users", "query-users", "manage-users", "query-groups", "view-realm"}
    assert not granted & {"realm-admin", "manage-realm", "manage-clients"}


def test_resource_constants_are_supplied_by_compose():
    compose = (ROOT / "docker-compose.yml").read_text()
    consts = set()
    for f in OBJECTS.glob("1*-resource-*.xml"):
        consts |= set(re.findall(r"<const>(\w+)</const>", f.read_text()))
    assert {"ldapIdmPassword", "erpConnectorPassword", "keycloakClientSecret"} <= consts
    for c in consts:
        assert f"MP_SET_midpoint_constants_{c}:" in compose, f"constant {c} not set in docker-compose.yml"


def test_connector_checksum_is_pinned():
    import get_connectors
    for c in get_connectors.CONNECTORS:
        assert re.fullmatch(r"[0-9a-f]{64}", c["sha256"])
        assert c["url"].startswith("https://repo1.maven.org/")


# ============================================================================ security conventions
OLD_DEMO_SECRETS = ["Test5ecr3t", "admin-s3cret", "idm-s3cret", "Secops.Demo.2026", "db.secret.pw.007"]


def test_no_default_or_demo_secrets_in_the_repository():
    for p in tracked_text_files():
        if p.name == "test_offline.py":
            continue
        text = p.read_text(errors="ignore")
        for s in OLD_DEMO_SECRETS:
            assert s not in text, f"{p.relative_to(ROOT)} contains the old demo secret {s!r}"


def test_no_clear_text_passwords_in_midpoint_objects():
    for f in OBJECTS.glob("*.xml"):
        assert "clearValue" not in f.read_text(), f"{f.name} stores a clear-text secret"
    assert "userPassword" not in (ROOT / "init" / "ldap" / "ldif" / "100-base.ldif").read_text()


def test_compose_requires_secrets_and_binds_ports_to_localhost():
    for name in ("docker-compose.yml", "docker-compose.hardened.yml"):
        text = "\n".join(l for l in (ROOT / name).read_text().splitlines() if not l.lstrip().startswith("#"))
        for var in re.findall(r"\$\{(\w*(?:PASSWORD|SECRET)\w*)([^}]*)\}", text):
            assert var[1].startswith(":?"), f"{name}: ${{{var[0]}}} must be required (:?), not defaulted"
        for port in re.findall(r'^\s*-\s*"([^"]+:\d+)"\s*$', text, re.M):
            if re.match(r"^[\w${}:.-]+:\d+$", port) and "/" not in port:
                assert port.startswith("127.0.0.1:"), f"{name}: port {port} is not bound to localhost"


def test_gitignore_protects_secrets_and_downloads():
    ignored = (ROOT / ".gitignore").read_text().splitlines()
    for entry in (".env", "certs/", "connectors/*.jar", "reporting/out/"):
        assert entry in ignored, entry


def test_env_template_has_only_placeholders_for_secrets():
    for line in (ROOT / ".env.example").read_text().splitlines():
        if "=" in line and not line.startswith("#") and re.search(r"PASSWORD|SECRET", line.split("=")[0]):
            assert line.split("=", 1)[1] == "__GENERATE__", line


def test_mkenv_generates_strong_unique_secrets():
    text = mkenv.render((ROOT / ".env.example").read_text(), hardened=True)
    values = [l.split("=", 1)[1] for l in text.splitlines()
              if "=" in l and re.search(r"PASSWORD|SECRET", l.split("=")[0])]
    assert values and len(set(values)) == len(values)
    assert all(re.fullmatch(r"[A-Za-z0-9]{24}", v) for v in values)
    settings = [l for l in text.splitlines() if l and not l.startswith("#")]
    assert not any("__GENERATE__" in l for l in settings)
    assert any(l.startswith("COMPOSE_FILE=") and "docker-compose.hardened.yml" in l for l in settings)


# ============================================================================ reporting
def test_sample_reporting_dataset_is_up_to_date():
    res = subprocess.run([sys.executable, str(ROOT / "tools" / "reporting.py"), "simulate", "--check"],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_sample_dataset_covers_every_dashboard_page():
    sample = ROOT / "reporting" / "sample"
    t = {n: read_feed(sample / f"{n}.csv") for n in reporting.TABLES}
    for name, cols in reporting.TABLES.items():
        with (sample / f"{name}.csv").open() as fh:
            assert next(csv.reader(fh)) == cols, name
    assert {i["lifecycle_state"] for i in t["identities"]} == {"active", "suspended", "archived"}
    assert {e["status"] for e in t["provisioning_events"]} >= {"success", "fatal_error"}
    assert {e["system"] for e in t["entitlements"]} == {"LDAP", "ERP", "Keycloak"}
    assert sum(a["is_orphan"] == "true" for a in t["accounts"]) == 5
    assert t["access_reviews"] and t["sod_rules"] and t["approvals"]
    assert any(e["is_privileged"] == "true" for e in t["entitlements"])
    assert not t["sod_violations"]


def test_hierarchy_and_sod_helpers():
    feed = {"1": {"manager_id": ""}, "2": {"manager_id": "1"}, "3": {"manager_id": "2"}}
    assert reporting.hierarchy(feed) == {"1": ("1", 1), "2": ("1", 2), "3": ("1", 3)}
    v = reporting.sod_violations(MODEL, {"9": ("bad", {"erp_ap_clerk", "erp_payment_approver"})})
    assert [x["rule_name"] for x in v] == ["sod-erp-invoice-vs-payment"]


# ============================================================================ tooling
def test_ldif_parser_handles_base64_and_multivalues():
    text = (
        "dn: uid=x,ou=people,dc=globaltech,dc=example\n"
        "uid: x\n"
        "cn:: SsO2cmcgTcO8bGxlcg==\n"
        "memberOf: cn=a,ou=groups,dc=globaltech,dc=example\n"
        "memberOf: cn=b,ou=groups,dc=globaltech,dc=example\n"
        "\n"
        "dn: uid=y,ou=people,dc=globaltech,dc=example\n"
        "uid: y\n"
    )
    entries = mpctl._parse_ldif(text)
    assert len(entries) == 2
    assert entries[0]["cn"] == ["Jörg Müller"]
    assert len(entries[0]["memberof"]) == 2


@pytest.mark.parametrize("value,expected", [
    ("psharma", "psharma"),
    ({"orig": "Mei", "norm": "mei"}, "Mei"),
    ([{"orig": "ENG", "norm": "eng"}], "ENG"),
    (None, None),
])
def test_polystring_unwrapping(value, expected):
    assert mpctl.poly(value) == expected


def test_live_export_code_path_with_a_fake_lab(monkeypatch, tmp_path):
    """Runs reporting.build_live() against an in-memory stand-in of the lab (no Docker)."""
    rows = read_feed(ROOT / "scenarios" / "05-return-from-leave.csv")
    names = reporting._usernames(rows)
    role_oid = {r.identifier: r.oid for r in MODEL.roles()}
    idents, ldap, erp, kc = [], {}, {}, {}
    for r in rows:
        e = MODEL.expected(r)
        name = names[r["employee_id"]]
        lifecycle = reporting.LIFECYCLE[r["status"]]
        idents.append(mpctl.Identity(
            oid=f"oid-{r['employee_id']}", name=name, personal_number=r["employee_id"], lifecycle=lifecycle,
            effective_status="enabled" if e.enabled else "disabled", org_unit=[r["department"]], title=r["job_code"],
            assignments=[{"targetRef": {"oid": role_oid[r["job_code"]]}, "subtype": "hr-job"}],
            role_membership=[role_oid[x] for x in e.roles if x in role_oid]))
        if r["status"] == "terminated":
            continue
        ldap[name] = mpctl.LdapAccount(name, e.enabled, set(e.ldap_groups),
                                       {"employeenumber": [r["employee_id"]], "createtimestamp": ["20261214020000Z"]})
        kc[name] = mpctl.KcUser(name, "id", e.enabled, None, set(e.kc_roles), "2026-12-14T02:00:00Z")
        if e.has_erp:
            erp[name] = mpctl.ErpAccount(name, e.enabled, e.erp_role, r["employee_id"], e.enabled,
                                         {e.erp_role}, "2026-12-14 02:00:00+00")
    erp["legacy_admin"] = mpctl.ErpAccount("legacy_admin", False, "erp_payment_approver", None, False,
                                           {"erp_payment_approver"}, "2024-03-01")
    audit = ("event_time,event_id,channel,initiator,username,system,object_kind,operation,status,message\n"
             "2026-12-14T02:00:00Z,1,reconciliation,administrator,psharma,Finance ERP (PostgreSQL),account,add,success,\n")

    class Done:
        returncode, stderr = 0, ""
        stdout = audit

    monkeypatch.setattr(mpctl, "current_hr_feed", lambda: rows)
    monkeypatch.setattr(mpctl, "hr_identities", lambda: idents)
    monkeypatch.setattr(mpctl, "ldap_accounts", lambda: ldap)
    monkeypatch.setattr(mpctl, "erp_accounts", lambda: erp)
    monkeypatch.setattr(mpctl, "kc_users", lambda: kc)
    monkeypatch.setattr(mpctl, "compose", lambda *a, **k: Done())
    monkeypatch.setattr(mpctl, "search", lambda *a, **k: [])

    tables = reporting.build_live()
    reporting.write_tables(tmp_path, tables)
    assert len(tables["identities"]) == len(rows)
    assert all(i["policy_compliant"] for i in tables["identities"])
    assert [a["account_name"] for a in tables["accounts"] if a["is_orphan"]] == ["legacy_admin"]
    assert {e["origin"] for e in tables["entitlements"]} == {"birthright", "job", "unmanaged"}
    assert tables["provisioning_events"][0]["system"] == "ERP"
    assert not tables["sod_violations"]


# ------------------------------------------------------------------ README and published assets
def test_readme_links_and_images_resolve():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    visible = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    assert "YOUR-GITHUB-USER" not in visible
    targets = re.findall(r"\]\(([^)\s]+)\)", visible) + re.findall(r'<img[^>]+src="([^"]+)"', visible)
    local = [t.split("#")[0] for t in targets if not re.match(r"[a-z]+:", t) and not t.startswith("#")]
    assert local, "expected relative links in the README"
    missing = sorted({t for t in local if t and not (ROOT / t).exists()})
    assert not missing, f"README links to missing files: {missing}"


def test_dashboard_renderer_reads_the_sample():
    import render_dashboard
    m = render_dashboard.compute(ROOT / "reporting" / "sample")
    assert m["source"] == "simulated"
    assert m["identities"] == sum(sum(c.values()) for c in m["lifecycle"].values())
    assert set(m["accounts"]) == {"LDAP", "ERP", "Keycloak"}
