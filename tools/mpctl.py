#!/usr/bin/env python3
"""
mpctl - drive the GlobalTech midPoint JML lab from the command line (Python 3.9+, standard library only).

  python3 tools/mpctl.py wait                  wait until midPoint's REST API answers
  python3 tools/mpctl.py bootstrap             first run: set service passwords, provision groups, import HR,
                                               reconcile every target, start the schedules
  python3 tools/mpctl.py scenario 02-mover     load scenarios/02-mover.csv as the HR feed and reconcile it
  python3 tools/mpctl.py run hr|ldap|erp|keycloak|roles|users   run a task now and wait for it
  python3 tools/mpctl.py report [--all]        identity vs. LDAP / ERP / Keycloak report (+ policy compliance)
  python3 tools/mpctl.py request <user> <role-identifier>       request a role (SoD / approval demo)

Reporting exports for Power BI live in tools/reporting.py (make export).

Talks to midPoint and Keycloak over REST (localhost ports from .env), and to OpenLDAP and the ERP database
through `docker compose exec`, so nothing needs to be installed and no database port is published.
"""
from __future__ import annotations

import argparse
import base64
import csv
import io
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))


# --------------------------------------------------------------------------- configuration
def _load_env_file(path: Path) -> dict[str, str]:
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


_ENV = _load_env_file(ROOT / ".env")


def cfg(key: str, default: str | None = None) -> str:
    value = os.environ.get(key) or _ENV.get(key) or default
    if value is None or value == "__GENERATE__":
        raise SystemExit(f"{key} is not set: run `make env` to create .env (secrets are generated there)")
    return value


MP_URL = os.environ.get("MP_URL") or f"http://localhost:{_ENV.get('MP_HOST_PORT', '8080')}/midpoint"
KC_URL = os.environ.get("KC_URL") or f"http://localhost:{_ENV.get('KC_HOST_PORT', '8180')}"
KC_REALM = "globaltech"
KC_CLIENT = "midpoint-provisioner"
HARDENED = "hardened" in (os.environ.get("COMPOSE_FILE") or _ENV.get("COMPOSE_FILE", ""))

BASE_DN = "dc=globaltech,dc=example"
LDAP_ADMIN_DN = f"cn=admin,{BASE_DN}"
LDAP_IDM_DN = f"cn=idm,ou=administrators,{BASE_DN}"
PEOPLE_DN = f"ou=people,{BASE_DN}"
GROUPS_DN = f"ou=groups,{BASE_DN}"
LDAP_URI = "ldaps://ldap:636" if HARDENED else "ldap://localhost"
LDAP_CA_IN_CONTAINER = "/container/service/slapd/assets/certs/ca.crt"
HR_CSV_IN_CONTAINER = "/opt/midpoint/var/resources/hr.csv"
SECOPS_OID = "5e7c0000-0000-4000-8000-000000000501"

# OIDs of objects shipped in init/midpoint/post-initial-objects
OID = {
    "task.roles": "01d464b7-08a5-5ca2-afaf-b34bd458146e",
    "task.hr": "eb68ee2e-4dcc-5db0-a8c7-b43c3b000ea6",
    "task.ldap": "93c43bab-daf6-5145-aae4-ef19faea33e7",
    "task.erp": "0f3ebf97-9e79-48d0-b3c5-efd83243db70",
    "task.keycloak": "80b49c6c-b2cd-4cd7-9c1b-96bf013ef1db",
    "task.users": "d9b06336-9f52-5a36-a322-7480cc9f174e",
    "resource.hr": "27f897e1-cc8f-53a5-8dee-b81bbe337844",
    "resource.ldap": "58fc0e13-d326-581c-8dfd-ea1266e24a19",
    "resource.erp": "65c32387-fcc5-4927-b2db-911036ff3716",
    "resource.keycloak": "b4b98dcf-ce46-4405-ba33-176e483ca057",
    "archetype.hr_person": "bfc49341-3772-5db7-9f71-d6ed7c6ab520",
    "archetype.team": "b2879f9c-5e66-4a3b-aa6d-16417dbd022f",
    "user.secops": SECOPS_OID,
}
TASK_ALIASES = {"roles": "task.roles", "hr": "task.hr", "ldap": "task.ldap", "erp": "task.erp",
                "keycloak": "task.keycloak", "users": "task.users"}
TASK_TIMEOUT = {"hr": 2400}


class MidPointError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:500]}")
        self.status = status
        self.body = body


# --------------------------------------------------------------------------- midPoint REST client
def rest(method: str, path: str, body: dict | None = None, timeout: int = 120) -> tuple[int, dict | None]:
    url = f"{MP_URL}/ws/rest/{path.lstrip('/')}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    token = base64.b64encode(f"{cfg('MP_ADMIN_USER', 'administrator')}:{cfg('MP_ADMIN_PASSWORD')}".encode()).decode()
    req.add_header("Authorization", f"Basic {token}")
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode() or ""
            return resp.status, (json.loads(raw) if raw.strip().startswith("{") else None)
    except urllib.error.HTTPError as exc:
        raise MidPointError(exc.code, exc.read().decode(errors="replace")) from None


def unwrap(doc: dict | None, key: str) -> dict:
    """midPoint JSON wraps objects as {"user": {...}}; tolerate both shapes."""
    if not doc:
        return {}
    return doc.get(key, doc)


def poly(v) -> str | None:
    """PolyString values come back either as plain strings or as {"orig": ..., "norm": ...}."""
    if v is None:
        return None
    if isinstance(v, dict):
        return v.get("orig") or v.get("norm")
    if isinstance(v, list):
        return poly(v[0]) if v else None
    return str(v)


def as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def search(type_path: str, axiom: str | None = None, max_size: int = 10000, include: str | None = None) -> list[dict]:
    query: dict = {"paging": {"maxSize": max_size}}
    if axiom:
        query["filter"] = {"text": axiom}
    path = f"{type_path}/search" + (f"?include={include}" if include else "")
    _, doc = rest("POST", path, {"query": query})
    holder = (doc or {}).get("object", {})
    items = holder.get("object", []) if isinstance(holder, dict) else holder
    return as_list(items)


def wait_for_midpoint(timeout: int = 600) -> None:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            rest("GET", "self", timeout=10)
            print("midPoint REST API is up")
            return
        except (MidPointError, urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            msg = str(exc)
            if msg != last:
                print(f"  waiting for midPoint ... ({msg[:80]})")
                last = msg
            time.sleep(5)
    raise SystemExit("midPoint did not become ready in time (check: docker compose logs midpoint_server)")


def test_resource(key: str) -> str:
    try:
        _, doc = rest("POST", f"resources/{OID[key]}/test")
        return unwrap(doc, "operationResult").get("status", "?") if doc else "?"
    except MidPointError as exc:
        return f"error {exc.status}"


def set_user_password(user_oid: str, password: str) -> None:
    rest("PATCH", f"users/{user_oid}", {
        "objectModification": {
            "itemDelta": {"modificationType": "replace", "path": "credentials/password/value", "value": password}
        }
    })


# --------------------------------------------------------------------------- tasks
def get_task(oid: str) -> dict:
    _, doc = rest("GET", f"tasks/{oid}")
    return unwrap(doc, "task")


def run_task(alias_or_oid: str, timeout: int | None = None, quiet: bool = False) -> dict:
    oid = OID.get(TASK_ALIASES.get(alias_or_oid, ""), alias_or_oid)
    timeout = timeout or TASK_TIMEOUT.get(alias_or_oid, 900)
    before = get_task(oid)
    name = poly(before.get("name"))
    started = before.get("lastRunFinishTimestamp")
    if not quiet:
        print(f"> running task: {name}")
    if before.get("executionState") == "suspended":
        try:
            rest("POST", f"tasks/{oid}/resume")
        except MidPointError as exc:
            print(f"  (resume: {exc})")
    try:
        rest("POST", f"tasks/{oid}/run")
    except MidPointError as exc:
        # Usually "already running" because resume kicked it off; that is fine, we just wait.
        if not quiet:
            print(f"  (run: HTTP {exc.status}, waiting for the current run instead)")
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(3)
        t = get_task(oid)
        finished = t.get("lastRunFinishTimestamp")
        if finished and finished != started and t.get("executionState") != "running":
            status = t.get("resultStatus", "unknown")
            if not quiet:
                print(f"  finished: {status}")
            if status not in ("success", "handled_error", "warning", "unknown"):
                print(f"  !! task ended with {status}; open Server tasks > '{name}' in the UI for details")
            return t
    raise SystemExit(f"task {name} did not finish within {timeout}s")


# --------------------------------------------------------------------------- identities
@dataclass
class Identity:
    oid: str
    name: str
    personal_number: str | None
    lifecycle: str
    effective_status: str | None
    org_unit: list[str]
    title: str | None
    full_name: str | None = None
    assignments: list[dict] = field(default_factory=list)
    role_membership: list[str] = field(default_factory=list)
    parent_orgs: list[dict] = field(default_factory=list)

    def targets(self, relation: str | None = None) -> set[str]:
        out = set()
        for a in self.assignments:
            ref = a.get("targetRef") or {}
            rel = (ref.get("relation") or "default").split(":")[-1].split("#")[-1]
            if ref.get("oid") and (relation is None or rel == relation):
                out.add(ref["oid"])
        return out

    def assignments_with_subtype(self, subtype: str) -> list[dict]:
        return [a for a in self.assignments if subtype in as_list(a.get("subtype"))]


def to_identity(u: dict) -> Identity:
    u = unwrap(u, "user")
    act = u.get("activation") or {}
    return Identity(
        oid=u.get("oid"),
        name=poly(u.get("name")),
        personal_number=u.get("personalNumber"),
        lifecycle=u.get("lifecycleState") or "active",
        effective_status=act.get("effectiveStatus"),
        org_unit=[poly(x) for x in as_list(u.get("organizationalUnit"))],
        title=poly(u.get("title")),
        full_name=poly(u.get("fullName")),
        assignments=as_list(u.get("assignment")),
        role_membership=[r.get("oid") for r in as_list(u.get("roleMembershipRef")) if isinstance(r, dict)],
        parent_orgs=[r for r in as_list(u.get("parentOrgRef")) if isinstance(r, dict)],
    )


def hr_identities() -> list[Identity]:
    users = search("users", f'archetypeRef matches (oid = "{OID["archetype.hr_person"]}")')
    return sorted((to_identity(u) for u in users), key=lambda i: int(i.personal_number or 0))


def identity_by_employee_id(emp_id: str) -> Identity | None:
    found = search("users", f'personalNumber = "{emp_id}"')
    return to_identity(found[0]) if found else None


def identity_by_name(name: str) -> Identity | None:
    found = search("users", f'name = "{name}"')
    return to_identity(found[0]) if found else None


def role_by_identifier(identifier: str) -> dict | None:
    found = search("roles", f'identifier = "{identifier}"')
    return unwrap(found[0], "role") if found else None


def org_by_identifier(identifier: str) -> dict | None:
    found = search("orgs", f'identifier = "{identifier}"')
    return unwrap(found[0], "org") if found else None


def team_orgs() -> dict[str, str]:
    """team org OID -> manager employee ID (identifier team-<employee_id>)."""
    out = {}
    for o in search("orgs", f'archetypeRef matches (oid = "{OID["archetype.team"]}")'):
        o = unwrap(o, "org")
        ident = o.get("identifier") or ""
        if ident.startswith("team-"):
            out[o["oid"]] = ident[len("team-"):]
    return out


def manager_employee_id(identity: Identity, teams: dict[str, str]) -> str | None:
    for a in identity.assignments_with_subtype("hr-team"):
        oid = (a.get("targetRef") or {}).get("oid")
        if oid in teams:
            return teams[oid]
    return None


def request_role(user_oid: str, role_oid: str) -> int:
    """Adds a direct role assignment as the administrator. Returns the HTTP status."""
    status, _ = rest("PATCH", f"users/{user_oid}", {
        "objectModification": {
            "itemDelta": {
                "modificationType": "add",
                "path": "assignment",
                "value": {"targetRef": {"oid": role_oid, "type": "RoleType"}},
            }
        }
    })
    return status


def open_cases_for(user_oid: str) -> list[dict]:
    cases = search("cases", f'objectRef matches (oid = "{user_oid}")')
    return [unwrap(c, "case") for c in cases if (unwrap(c, "case").get("state") or "open") != "closed"]


# --------------------------------------------------------------------------- docker compose helpers
def compose(*args: str, stdin: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", *args], cwd=ROOT, input=stdin, text=True,
                          capture_output=True, check=check)


# --------------------------------------------------------------------------- OpenLDAP
def _parse_ldif(text: str) -> list[dict[str, list[str]]]:
    entries, cur = [], {}
    for line in text.splitlines():
        if not line.strip():
            if cur:
                entries.append(cur)
                cur = {}
            continue
        if line.startswith("#"):
            continue
        if "::" in line:
            k, v = line.split("::", 1)
            v = base64.b64decode(v.strip()).decode()
        else:
            k, v = line.split(":", 1)
            v = v.strip()
        cur.setdefault(k.strip().lower(), []).append(v)
    if cur:
        entries.append(cur)
    return entries


def _ldap_tool(tool: str, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    exec_env = ["-e", f"LDAPTLS_CACERT={LDAP_CA_IN_CONTAINER}"] if HARDENED else []
    return compose("exec", "-T", *exec_env, "ldap", tool, "-x", "-H", LDAP_URI,
                   "-D", LDAP_ADMIN_DN, "-w", cfg("LDAP_ADMIN_PASSWORD"), *args, stdin=stdin, check=False)


def ldap_search(base: str, flt: str, *attrs: str) -> list[dict[str, list[str]]]:
    res = _ldap_tool("ldapsearch", "-LLL", "-o", "ldif-wrap=no", "-b", base, flt, *attrs)
    if res.returncode not in (0, 32):  # 32 = no such object
        raise RuntimeError(f"ldapsearch failed: {res.stderr.strip()}")
    return _parse_ldif(res.stdout)


def ldap_modify(ldif: str, add: bool = False) -> None:
    res = _ldap_tool("ldapadd" if add else "ldapmodify", stdin=ldif)
    if res.returncode != 0:
        raise RuntimeError(f"ldap{'add' if add else 'modify'} failed: {res.stderr.strip()}")


def ldap_set_password(dn: str, password: str) -> None:
    res = _ldap_tool("ldappasswd", "-s", password, dn)
    if res.returncode != 0:
        raise RuntimeError(f"ldappasswd failed: {res.stderr.strip()}")


@dataclass
class LdapAccount:
    uid: str
    enabled: bool
    groups: set[str]
    attrs: dict[str, list[str]]


ACCOUNT_ATTRS = ("uid", "cn", "mail", "employeeNumber", "departmentNumber", "title",
                 "midPointAccountStatus", "memberOf", "createTimestamp")


def _to_ldap_account(e: dict[str, list[str]]) -> LdapAccount:
    groups = {dn.split(",")[0].split("=", 1)[1] for dn in e.get("memberof", [])
              if dn.lower().endswith(GROUPS_DN)}
    status = (e.get("midpointaccountstatus") or ["enabled"])[0].lower()
    return LdapAccount(uid=e["uid"][0], enabled=status != "disabled", groups=groups, attrs=e)


def ldap_account(uid: str) -> LdapAccount | None:
    found = [e for e in ldap_search(PEOPLE_DN, f"(uid={uid})", *ACCOUNT_ATTRS) if "uid" in e]
    return _to_ldap_account(found[0]) if found else None


def ldap_accounts() -> dict[str, LdapAccount]:
    return {e["uid"][0]: _to_ldap_account(e)
            for e in ldap_search(PEOPLE_DN, "(objectClass=inetOrgPerson)", *ACCOUNT_ATTRS) if "uid" in e}


def ldap_group_names() -> set[str]:
    return {e["cn"][0] for e in ldap_search(GROUPS_DN, "(objectClass=groupOfNames)", "cn") if "cn" in e}


# --------------------------------------------------------------------------- Finance ERP (PostgreSQL)
def erp_query(sql: str) -> list[dict[str, str]]:
    res = compose("exec", "-T", "erp_db", "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-U", "erp_owner",
                  "-d", "erp", "--csv", "-c", sql, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"psql failed: {res.stderr.strip()}")
    return list(csv.DictReader(io.StringIO(res.stdout)))


def erp_execute(sql: str) -> None:
    res = compose("exec", "-T", "erp_db", "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-U", "erp_owner",
                  "-d", "erp", "-c", sql, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"psql failed: {res.stderr.strip()}")


@dataclass
class ErpAccount:
    username: str
    enabled: bool
    app_role: str | None
    employee_number: str | None
    can_login: bool
    granted_roles: set[str]
    created_at: str | None


ERP_SQL = """
SELECT a.username, a.account_status, coalesce(a.app_role, '') AS app_role,
       coalesce(a.employee_number, '') AS employee_number, a.created_at,
       coalesce(v.can_login, false) AS can_login, coalesce(v.granted_roles, '') AS granted_roles
  FROM erp.app_accounts a LEFT JOIN erp.v_login_roles v ON v.username = a.username
"""


def _to_erp_account(r: dict[str, str]) -> ErpAccount:
    return ErpAccount(username=r["username"], enabled=r["account_status"] == "enabled",
                      app_role=r["app_role"] or None, employee_number=r["employee_number"] or None,
                      can_login=r["can_login"] in ("t", "true"),
                      granted_roles={g for g in r["granted_roles"].split(",") if g},
                      created_at=r.get("created_at"))


def erp_account(username: str) -> ErpAccount | None:
    rows = erp_query(ERP_SQL + f" WHERE a.username = '{username.replace(chr(39), '')}'")
    return _to_erp_account(rows[0]) if rows else None


def erp_accounts() -> dict[str, ErpAccount]:
    return {r["username"]: _to_erp_account(r) for r in erp_query(ERP_SQL)}


def erp_provisioning_log(username: str | None = None) -> list[dict[str, str]]:
    where = f" WHERE username = '{username.replace(chr(39), '')}'" if username else ""
    return erp_query(f"SELECT id, at, operation, username, coalesce(detail,'') AS detail, actor "
                     f"FROM erp.provisioning_log{where} ORDER BY id")


# --------------------------------------------------------------------------- Keycloak
_KC_TOKEN: dict = {}


def _kc_http(method: str, url: str, body=None, form: dict | None = None, token: str | None = None):
    headers = {"Accept": "application/json"}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Keycloak {method} {url}: HTTP {exc.code} {exc.read().decode(errors='replace')[:300]}")


def kc_token() -> str:
    """Client-credentials token of the midPoint service client (same least-privilege account as the connector)."""
    if _KC_TOKEN.get("exp", 0) > time.time() + 10:
        return _KC_TOKEN["token"]
    _, doc = _kc_http("POST", f"{KC_URL}/realms/{KC_REALM}/protocol/openid-connect/token", form={
        "grant_type": "client_credentials", "client_id": KC_CLIENT,
        "client_secret": cfg("KC_MIDPOINT_CLIENT_SECRET")})
    _KC_TOKEN.update(token=doc["access_token"], exp=time.time() + int(doc.get("expires_in", 60)))
    return _KC_TOKEN["token"]


def kc_admin(method: str, path: str, body=None):
    return _kc_http(method, f"{KC_URL}/admin/realms/{KC_REALM}/{path.lstrip('/')}", body=body, token=kc_token())[1]


@dataclass
class KcUser:
    username: str
    id: str
    enabled: bool
    email: str | None
    realm_roles: set[str]
    created: str | None


def _kc_roles_of(user_id: str) -> set[str]:
    roles = kc_admin("GET", f"users/{user_id}/role-mappings/realm") or []
    return {r["name"] for r in roles if not r["name"].startswith("default-roles-")}


def _to_kc_user(u: dict) -> KcUser:
    ts = u.get("createdTimestamp")
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts / 1000)) if ts else None
    return KcUser(username=u["username"], id=u["id"], enabled=bool(u.get("enabled")), email=u.get("email"),
                  realm_roles=_kc_roles_of(u["id"]), created=created)


def kc_user(username: str) -> KcUser | None:
    found = kc_admin("GET", f"users?username={urllib.parse.quote(username)}&exact=true") or []
    return _to_kc_user(found[0]) if found else None


def kc_users() -> dict[str, KcUser]:
    out, first = {}, 0
    while True:
        page = kc_admin("GET", f"users?first={first}&max=200&briefRepresentation=false") or []
        for u in page:
            if u.get("serviceAccountClientId") or u["username"].startswith("service-account-"):
                continue
            out[u["username"]] = _to_kc_user(u)
        if len(page) < 200:
            return out
        first += 200


def kc_grant_realm_role(username: str, role: str) -> None:
    u = kc_user(username)
    rep = kc_admin("GET", f"roles/{urllib.parse.quote(role)}")
    kc_admin("POST", f"users/{u.id}/role-mappings/realm", [rep])


# --------------------------------------------------------------------------- workflows
def load_hr_feed(scenario: str) -> Path:
    path = Path(scenario)
    if not path.exists():
        path = ROOT / "scenarios" / (scenario if scenario.endswith(".csv") else f"{scenario}.csv")
    if not path.exists():
        raise SystemExit(f"no such scenario: {scenario} (see scenarios/)")
    compose("exec", "-T", "midpoint_server", "sh", "-c", f"cat > {HR_CSV_IN_CONTAINER}",
            stdin=path.read_text())
    print(f"> HR feed replaced with {path.relative_to(ROOT)}")
    return path


def current_hr_feed() -> list[dict[str, str]]:
    res = compose("exec", "-T", "midpoint_server", "cat", HR_CSV_IN_CONTAINER, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"cannot read the HR feed from the container: {res.stderr.strip()}")
    return list(csv.DictReader(io.StringIO(res.stdout)))


def apply_scenario(scenario: str) -> None:
    load_hr_feed(scenario)
    run_task("hr")


def set_service_passwords() -> None:
    """Applies the generated secrets that cannot be expressed in the shipped configuration."""
    ldap_set_password(LDAP_IDM_DN, cfg("LDAP_IDM_PASSWORD"))
    print("> directory service account cn=idm: password set from .env")
    set_user_password(SECOPS_OID, cfg("SECOPS_PASSWORD"))
    print("> midPoint user secops: password set from .env")


def import_missing_objects() -> None:
    """Imports any shipped archetype or role that the first start did not load, and shows why if it fails."""
    import re

    folder = Path(__file__).resolve().parent.parent / "init" / "midpoint" / "post-initial-objects"
    token = base64.b64encode(f"{cfg('MP_ADMIN_USER', 'administrator')}:{cfg('MP_ADMIN_PASSWORD')}".encode()).decode()
    failed = []
    # XML files, or the .done names midPoint gives them after importing
    for f in sorted(folder.glob("0*-archetype-*.xml*")) + sorted(folder.glob("3*-role-*.xml*")):
        xml = f.read_text(encoding="utf-8")
        match = re.search(r'<(archetype|role)\s+oid="([0-9a-f-]+)"', xml)
        if not match:
            continue
        collection, oid = match.group(1) + "s", match.group(2)
        try:
            rest("GET", f"{collection}/{oid}")
            continue  # already there
        except MidPointError as exc:
            if exc.status != 404:
                raise
        req = urllib.request.Request(f"{MP_URL}/ws/rest/{collection}", data=xml.encode(), method="POST")
        req.add_header("Authorization", f"Basic {token}")
        req.add_header("Content-Type", "application/xml")
        req.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=120):
                print(f"> imported missing object {f.name}")
        except urllib.error.HTTPError as exc:
            print(f"  !! could not import {f.name}: HTTP {exc.code} {exc.read().decode(errors='replace')[:1500]}")
            failed.append(f.name)
    if failed:
        raise SystemExit(f"{len(failed)} objects could not be imported: {', '.join(failed)}")

def bootstrap() -> None:
    wait_for_midpoint()
    set_service_passwords()
    import_missing_objects()
    for res in ("resource.hr", "resource.ldap", "resource.erp", "resource.keycloak"):
        print(f"> test connection {res}: {test_resource(res)}")
    run_task("roles")      # creates one LDAP group per LDAP Group role
    run_task("hr")         # joiners: identities + accounts in LDAP, ERP and Keycloak from the HR feed
    run_task("ldap")       # links / cleans LDAP, establishes the baseline
    run_task("erp")        # onboards the ERP account table: orphans are disabled for review
    run_task("keycloak")   # links pre-existing SSO users, removes excess realm roles, disables orphans
    print("\nBootstrap complete. HR recon now runs every 5 min; LDAP, ERP and Keycloak recon every 30 min.")
    report()


# --------------------------------------------------------------------------- report
def report(show_all: bool = False) -> None:
    from access_model import AccessModel  # local module

    model = AccessModel()
    feed = {r["employee_id"]: r for r in current_hr_feed()}
    identities = hr_identities()
    ldap, erp, kc = ldap_accounts(), erp_accounts(), kc_users()
    teams = team_orgs()

    rows, compliant, checked = [], 0, 0
    for i in identities:
        acc, ea, ku = ldap.get(i.name), erp.get(i.name), kc.get(i.name)
        row = feed.get(i.personal_number or "")
        ok = None
        if row:
            exp = model.expected(row)
            ok = matches_policy(exp, acc, ea, ku)
            checked += 1
            compliant += ok
        if show_all or int(i.personal_number or 0) <= 1012:
            rows.append((
                i.personal_number or "", i.name or "", i.lifecycle,
                ",".join(filter(None, i.org_unit)), i.title or "",
                manager_employee_id(i, teams) or "-",
                "-" if acc is None else ("enabled" if acc.enabled else "DISABLED"),
                "-" if acc is None else ", ".join(sorted(acc.groups)) or "(none)",
                "-" if ea is None else f"{ea.app_role or '(none)'}{'' if ea.enabled else ' DISABLED'}",
                "-" if ku is None else f"{', '.join(sorted(ku.realm_roles)) or '(none)'}{'' if ku.enabled else ' DISABLED'}",
                "" if ok is None else ("yes" if ok else "NO"),
            ))
    head = ("EMP", "USERNAME", "LIFECYCLE", "DEPT", "JOB", "MGR", "LDAP", "LDAP GROUPS", "ERP ROLE",
            "KEYCLOAK ROLES", "POLICY")
    _print_table(head, rows)
    if not show_all:
        print(f"\n(storyline workers only; `mpctl report --all` lists all {len(identities)} identities)")

    by_state = {}
    for i in identities:
        by_state[i.lifecycle] = by_state.get(i.lifecycle, 0) + 1
    owners = {i.name for i in identities}
    print(f"\nIdentities: {len(identities)} " + " ".join(f"{k}={v}" for k, v in sorted(by_state.items())))
    print(f"Accounts:   LDAP {len(ldap)}  ERP {len(erp)}  Keycloak {len(kc)}")
    print("Orphans:    LDAP {}  ERP {}  Keycloak {}".format(
        len(set(ldap) - owners), len(set(erp) - owners), len(set(kc) - owners)))
    if checked:
        print(f"Policy:     {compliant}/{checked} identities match the access model "
              f"({100.0 * compliant / checked:.1f}%)")


def matches_policy(exp, acc, ea, ku) -> bool:
    """Actual target state vs. tools/access_model.py for one identity."""
    if exp.status == "terminated":
        return all(x is None or (not x.enabled and not _entitlements_of(x)) for x in (acc, ea, ku))
    want_enabled = exp.enabled

    def ok(account, should_exist, entitlements):
        if not should_exist:
            return account is None or not account.enabled
        return account is not None and account.enabled == want_enabled and _entitlements_of(account) == entitlements

    return (ok(acc, exp.has_ldap, exp.ldap_groups)
            and ok(ea, exp.has_erp, {exp.erp_role} if exp.erp_role else set())
            and ok(ku, exp.has_kc, exp.kc_roles))


def _entitlements_of(account) -> set[str]:
    if isinstance(account, LdapAccount):
        return set(account.groups)
    if isinstance(account, ErpAccount):
        return {account.app_role} if account.app_role else set()
    if isinstance(account, KcUser):
        return set(account.realm_roles)
    return set()


def _print_table(head: tuple, rows: list[tuple]) -> None:
    widths = [max(len(str(r[c])) for r in rows + [head]) for c in range(len(head))]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*head))
    print(fmt.format(*("-" * w for w in widths)))
    for r in rows:
        print(fmt.format(*r))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("wait")
    sub.add_parser("bootstrap")
    sub.add_parser("set-passwords")
    p = sub.add_parser("report")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("scenario")
    p.add_argument("name")
    p = sub.add_parser("run")
    p.add_argument("task", choices=sorted(TASK_ALIASES))
    p = sub.add_parser("request")
    p.add_argument("username")
    p.add_argument("role_identifier")
    a = ap.parse_args()

    if a.cmd == "wait":
        wait_for_midpoint()
    elif a.cmd == "bootstrap":
        bootstrap()
    elif a.cmd == "set-passwords":
        set_service_passwords()
    elif a.cmd == "report":
        report(show_all=a.all)
    elif a.cmd == "scenario":
        apply_scenario(a.name)
        report()
    elif a.cmd == "run":
        run_task(a.task)
    elif a.cmd == "request":
        user = identity_by_name(a.username)
        role = role_by_identifier(a.role_identifier)
        if not user or not role:
            raise SystemExit("unknown user or role identifier")
        try:
            status = request_role(user.oid, role["oid"])
            after = identity_by_name(a.username)
            if role["oid"] in after.targets():
                print(f"granted (HTTP {status})")
            elif open_cases_for(user.oid):
                print(f"submitted for approval (HTTP {status}); stage 1 is assigned to the line manager "
                      "(complete it as administrator under All work items), stage 2 to secops")
            else:
                print(f"not granted (HTTP {status})")
        except MidPointError as exc:
            print(f"rejected by policy: HTTP {exc.status}\n{exc.body[:600]}")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
