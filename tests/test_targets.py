"""
Contract tests for the two application targets, without midPoint.

They exercise the target systems exactly the way the midPoint connectors do, so a broken database
trigger or a missing Keycloak permission is caught in minutes instead of after a full lab start.

  ERP (PostgreSQL):  TARGET_PG=1 with PGHOST/PGPORT/PGUSER (a superuser) set; a scratch database is created.
                     Loads init/erp/sql/erp-schema.sql, then plays joiner / mover / leave / leaver / rename /
                     delete as the restricted midpoint_connector role and checks the real login roles.
  Keycloak:          TARGET_KC_URL=http://localhost:8180 and KC_MIDPOINT_CLIENT_SECRET of a Keycloak that
                     imported init/keycloak/globaltech-realm.json. Uses the midpoint-provisioner client the
                     same way the connector does (create user, map / unmap realm roles, disable, delete).

CI runs both against throw-away containers (.github/workflows/ci.yml, job "targets").
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

# =========================================================================== ERP / PostgreSQL
pg = pytest.mark.skipif(os.environ.get("TARGET_PG") != "1", reason="set TARGET_PG=1 and PG* variables")


def psql(sql: str, db: str, user: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-At", "-F", "|", "-d", db, "-c", sql]
    if user:
        cmd[1:1] = ["-U", user]
        env = dict(os.environ)
    if user:  # each restricted role has its own password
        env["PGPASSWORD"] = {"midpoint_connector": "test-connector", "erp_reporting": "test-reporting"}[user]
    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if check and res.returncode != 0:
        raise AssertionError(res.stderr)
    return res


@pytest.fixture(scope="module")
def erp_db():
    # Scratch cluster expected (CI service container): the schema creates cluster-wide roles and
    # grants CONNECT on database "erp", so the database is recreated under that name.
    subprocess.run(["dropdb", "--if-exists", "--force", "erp"], check=True, capture_output=True)
    leftovers = subprocess.run(
        ["psql", "-X", "-At", "-d", "postgres", "-c",
         "SELECT rolname FROM pg_roles WHERE rolname <> current_user AND rolname NOT LIKE 'pg\\_%' "
         "AND (rolname LIKE 'erp\\_%' OR rolname IN ('midpoint_connector') OR oid IN (SELECT member FROM "
         "pg_auth_members WHERE roleid IN (SELECT oid FROM pg_roles WHERE rolname LIKE 'erp\\_%')))"],
        capture_output=True, text=True, check=True).stdout.split()
    # members first, then the application roles themselves
    for role in sorted(leftovers, key=lambda r: r.startswith("erp_")):
        subprocess.run(["psql", "-X", "-q", "-d", "postgres", "-c", f'DROP ROLE IF EXISTS "{role}"'],
                       capture_output=True)
    subprocess.run(["createdb", "erp"], check=True)
    subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-d", "erp",
                    "-v", "connector_password=test-connector", "-v", "reporting_password=test-reporting",
                    "-f", str(ROOT / "init" / "erp" / "sql" / "erp-schema.sql")], check=True, capture_output=True)
    yield "erp"


def login(db: str, name: str) -> tuple[bool, set[str]] | None:
    out = psql(f"SELECT can_login, granted_roles FROM erp.v_login_roles WHERE username = '{name}'", db).stdout.strip()
    if not out:
        return None
    can, granted = out.split("|")
    return can == "t", {g for g in granted.split(",") if g}


def conn(sql: str, db: str) -> subprocess.CompletedProcess:
    return psql(sql, db, user="midpoint_connector")


@pg
def test_erp_legacy_accounts_are_real_logins(erp_db):
    assert login(erp_db, "legacy_admin") == (True, {"erp_payment_approver"})
    assert login(erp_db, "svc_reporting") == (True, {"erp_viewer"})


@pg
def test_erp_joiner_mover_leaver_as_the_connector(erp_db):
    conn("INSERT INTO app_accounts (username, full_name, employee_number, department, app_role, account_status) "
         "VALUES ('jdoe', 'J Doe', '9001', 'FIN', 'erp_ap_clerk', 'enabled')", erp_db)
    assert login(erp_db, "jdoe") == (True, {"erp_ap_clerk"})
    conn("UPDATE app_accounts SET app_role = 'erp_payment_approver' WHERE username = 'jdoe'", erp_db)      # mover
    assert login(erp_db, "jdoe") == (True, {"erp_payment_approver"})
    conn("UPDATE app_accounts SET account_status = 'disabled' WHERE username = 'jdoe'", erp_db)            # leave
    assert login(erp_db, "jdoe") == (False, {"erp_payment_approver"})
    conn("UPDATE app_accounts SET account_status = 'enabled' WHERE username = 'jdoe'", erp_db)             # return
    conn("UPDATE app_accounts SET account_status = 'disabled', app_role = NULL WHERE username = 'jdoe'", erp_db)  # leaver
    assert login(erp_db, "jdoe") == (False, set())
    conn("UPDATE app_accounts SET username = 'jdoe2' WHERE username = 'jdoe'", erp_db)                     # rename
    assert login(erp_db, "jdoe") is None and login(erp_db, "jdoe2") == (False, set())
    conn("DELETE FROM app_accounts WHERE username = 'jdoe2'", erp_db)                                      # delete
    assert psql("SELECT count(*) FROM pg_roles WHERE rolname = 'jdoe2'", erp_db).stdout.strip() == "0"
    ops = psql("SELECT operation FROM erp.provisioning_log WHERE username IN ('jdoe','jdoe2') ORDER BY id",
               erp_db).stdout.split()
    assert ops == ["CREATE_LOGIN", "ENABLE_LOGIN", "GRANT_ROLE", "REVOKE_ROLE", "GRANT_ROLE", "DISABLE_LOGIN",
                   "ENABLE_LOGIN", "DISABLE_LOGIN", "REVOKE_ROLE", "RENAME_LOGIN", "DROP_LOGIN"]


@pg
def test_erp_application_roles_enforce_segregation_of_duties(erp_db):
    conn("INSERT INTO app_accounts (username, app_role) VALUES ('asmith', 'erp_payment_approver')", erp_db)
    ok = psql("SET ROLE asmith; SELECT count(*) FROM erp.vendor_invoices; INSERT INTO erp.payments (invoice_id) VALUES (2)",
              erp_db, check=False)
    assert ok.returncode == 0, ok.stderr
    denied = psql("SET ROLE asmith; INSERT INTO erp.vendor_invoices (vendor, amount) VALUES ('x', 1)", erp_db, check=False)
    assert denied.returncode != 0 and "permission denied" in denied.stderr


@pg
def test_erp_connector_account_is_least_privilege(erp_db):
    for sql in ("CREATE ROLE intruder", "SELECT * FROM erp.vendor_invoices", "SELECT erp.sync_login_role()",
                "ALTER ROLE legacy_admin SUPERUSER"):
        res = psql(sql, erp_db, user="midpoint_connector", check=False)
        assert res.returncode != 0, f"connector should not be allowed to: {sql}"
    assert psql("DELETE FROM erp.app_accounts", erp_db, user="erp_reporting", check=False).returncode != 0


# =========================================================================== Keycloak
kc = pytest.mark.skipif(not os.environ.get("TARGET_KC_URL"), reason="set TARGET_KC_URL and KC_MIDPOINT_CLIENT_SECRET")


@pytest.fixture(scope="module")
def kcapi():
    os.environ.setdefault("KC_URL", os.environ.get("TARGET_KC_URL", ""))
    import importlib
    import mpctl
    importlib.reload(mpctl)
    return mpctl


@kc
def test_keycloak_realm_was_imported_with_the_secret_from_the_environment(kcapi):
    assert kcapi.kc_token()
    users = kcapi.kc_users()
    assert {"tbecker", "contractor.legacy", "test.admin"} <= set(users)
    assert users["tbecker"].realm_roles == {"crm-user", "hris-admin"}


@kc
def test_keycloak_service_client_can_do_what_the_connector_needs(kcapi):
    name = f"ci{uuid.uuid4().hex[:6]}"
    kcapi.kc_admin("POST", "users", {"username": name, "email": f"{name}@globaltech.example", "firstName": "C",
                                     "lastName": "I", "enabled": True})
    u = kcapi.kc_user(name)
    for role in ("jira-user", "hris-admin"):
        rep = kcapi.kc_admin("GET", f"roles/{role}")           # connector: roles().get(name).toRepresentation()
        kcapi.kc_admin("POST", f"users/{u.id}/role-mappings/realm", [rep])
    assert kcapi.kc_user(name).realm_roles == {"jira-user", "hris-admin"}
    rep = kcapi.kc_admin("GET", "roles/hris-admin")
    kcapi.kc_admin("DELETE", f"users/{u.id}/role-mappings/realm", [rep])
    full = kcapi.kc_admin("GET", f"users/{u.id}")
    full["enabled"] = False
    kcapi.kc_admin("PUT", f"users/{u.id}", full)
    after = kcapi.kc_user(name)
    assert not after.enabled and after.realm_roles == {"jira-user"}
    kcapi.kc_admin("DELETE", f"users/{u.id}")
    assert kcapi.kc_user(name) is None


@kc
def test_keycloak_service_client_cannot_escalate(kcapi):
    with pytest.raises(RuntimeError, match="HTTP 403"):
        kcapi._kc_http("GET", f"{kcapi.KC_URL}/admin/realms/master/users", token=kcapi.kc_token())
    with pytest.raises(RuntimeError, match="HTTP 403"):
        kcapi.kc_admin("GET", "clients")
