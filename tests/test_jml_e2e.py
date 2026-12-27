"""
End-to-end JML tests against the running lab (make init, then make test-e2e).

The tests run in file order and walk through the identity lifecycle. Every assertion is made on the
*target systems themselves* (OpenLDAP entries, PostgreSQL rows and login roles, Keycloak users and realm
roles), not only on midPoint's view of them:

    baseline (275 workers, legacy accounts onboarded) -> joiner -> mover -> SoD block -> approvals
             -> leave -> leaver -> return from leave -> drift / orphan remediation in all three targets
             -> every worker matches the access model -> reporting export

Run:  make test-e2e     (or: E2E=1 pytest -v tests/test_jml_e2e.py)
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import access_model  # noqa: E402
import mpctl  # noqa: E402

pytestmark = pytest.mark.skipif(os.environ.get("E2E") != "1",
                                reason="end-to-end tests need the running lab; set E2E=1")

ORG = {"ENG": "a89ca30a-1c85-5268-9af7-b45a107e01f3", "FIN": "0c5fe5f7-917a-5cb5-8646-654d0d9ed6af",
       "SALES": "78628bd7-bf09-53c1-b1db-52b718e98403"}
JOB = {"SWE": "80d3256b-3491-549f-8cf6-bfb750672966", "ACC": "985e9572-8ae5-51e9-bb2d-30baccb6721f",
       "FINMGR": "c82a0943-b46b-58ed-abc3-972d0e7dd56e", "SALES": "9f351297-9575-588e-b338-a3297f73ac61"}
PROD_DB_ROLE = "43611376-cfa6-5759-9558-7b34d0d38d2c"
HRIS_ADMIN_ROLE = "7017f02b-8467-4ea4-b832-89f68780b86d"

DIRECTORY_GROUPS = {
    "all-staff", "contractors", "dept-engineering", "dept-finance", "dept-people", "dept-sales", "dept-it",
    "app-git-developers", "app-prod-ops", "priv-prod-db-admin",
}
SWE_LDAP = {"all-staff", "dept-engineering", "app-git-developers"}


def feed(scenario: str) -> list[dict]:
    return access_model.read_feed(ROOT / "scenarios" / f"{scenario}.csv")


def groups(uid: str) -> set[str]:
    acc = mpctl.ldap_account(uid)
    assert acc is not None, f"no LDAP account for {uid}"
    return acc.groups


def user(emp_id: str) -> mpctl.Identity:
    u = mpctl.identity_by_employee_id(emp_id)
    assert u is not None, f"no identity for employee {emp_id}"
    return u


def team_oid(manager_emp_id: str) -> str:
    org = mpctl.org_by_identifier(f"team-{manager_emp_id}")
    assert org is not None, f"team org of {manager_emp_id} was not created"
    return org["oid"]


# ----------------------------------------------------------------------------------------- setup
@pytest.fixture(scope="module", autouse=True)
def baseline():
    mpctl.wait_for_midpoint(timeout=900)
    mpctl.run_task("roles", quiet=True)
    mpctl.apply_scenario("00-baseline")
    for task in ("ldap", "erp", "keycloak"):
        mpctl.run_task(task, quiet=True)


# ----------------------------------------------------------------------------------------- baseline
def test_01_directory_groups_are_provisioned_from_roles():
    assert DIRECTORY_GROUPS <= mpctl.ldap_group_names()


def test_02_every_hr_worker_has_an_identity():
    ids = {u.personal_number: u.name for u in mpctl.hr_identities()}
    assert set(ids) >= {r["employee_id"] for r in feed("00-baseline")}
    assert ids["1001"] == "psharma"
    assert ids["1009"] == "epetrova"


def test_03_employee_gets_access_in_three_systems():
    assert groups("psharma") == SWE_LDAP
    acc = mpctl.ldap_account("psharma")
    assert acc.enabled
    assert acc.attrs["mail"] == ["priya.sharma@globaltech.example"]
    assert acc.attrs["employeenumber"] == ["1001"]
    kc = mpctl.kc_user("psharma")
    assert kc is not None and kc.enabled and kc.realm_roles == {"jira-user"}
    assert kc.email == "priya.sharma@globaltech.example"
    assert mpctl.erp_account("psharma") is None, "no ERP access without an ERP role"


def test_04_contractor_gets_contractor_birthright_not_all_staff():
    g = groups("epetrova")
    assert "contractors" in g and "all-staff" not in g


def test_05_line_manager_comes_from_hr_manager_id():
    team = team_oid("1002")
    assert team in user("1001").targets(), "Priya is a member of Daniel's team"
    assert team in user("1002").targets("manager"), "Daniel manages his team"
    assert team not in user("1001").targets("manager")


def test_06_erp_account_is_a_real_database_login():
    erp = mpctl.erp_account("mtanaka")
    assert erp is not None and erp.enabled
    assert erp.app_role == "erp_ap_clerk" and erp.employee_number == "1003"
    assert erp.can_login and erp.granted_roles == {"erp_ap_clerk"}
    ops = [(r["operation"], r["detail"]) for r in mpctl.erp_provisioning_log("mtanaka")]
    assert ("CREATE_LOGIN", "") in ops and ("GRANT_ROLE", "erp_ap_clerk") in ops
    assert all(r["actor"] == "midpoint_connector" for r in mpctl.erp_provisioning_log("mtanaka"))


def test_07_worker_terminated_before_onboarding_gets_nothing():
    row = next(r for r in feed("00-baseline") if r["status"] == "terminated")
    u = user(row["employee_id"])
    assert u.lifecycle == "archived"
    assert mpctl.ldap_account(u.name) is None
    assert mpctl.erp_account(u.name) is None
    assert mpctl.kc_user(u.name) is None


def test_08_worker_on_leave_in_baseline_is_disabled_everywhere():
    row = next(r for r in feed("00-baseline") if r["status"] == "leave")
    u = user(row["employee_id"])
    assert u.lifecycle == "suspended"
    acc = mpctl.ldap_account(u.name)
    assert acc is not None and not acc.enabled and acc.groups
    kc = mpctl.kc_user(u.name)
    assert kc is not None and not kc.enabled


def test_09_existing_accounts_are_onboarded():
    # ERP and Keycloak accounts with no owner: disabled and kept for review (not deleted)
    for name in ("legacy_admin", "tmp_audit_2024", "svc_reporting"):
        erp = mpctl.erp_account(name)
        assert erp is not None and not erp.enabled and not erp.can_login, name
    for name in ("contractor.legacy", "test.admin"):
        kc = mpctl.kc_user(name)
        assert kc is not None and not kc.enabled, name
    # pre-existing Keycloak user of a known worker: linked by username, excess privilege removed
    tom = mpctl.kc_user("tbecker")
    assert tom is not None and tom.enabled
    assert tom.realm_roles == {"crm-user"}, "hris-admin was granted outside governance"


# ----------------------------------------------------------------------------------------- joiner
def test_10_joiner_with_username_collision():
    mpctl.apply_scenario("01-joiner")
    pooja = user("1011")
    assert pooja.name == "psharma2", "second P. Sharma must get a unique username"
    assert groups("psharma2") == SWE_LDAP
    assert mpctl.kc_user("psharma2").realm_roles == {"jira-user"}
    assert team_oid("1002") in pooja.targets()


def test_11_contractor_joiner_with_privileged_job_access():
    assert groups("ohaddad") == {"contractors", "dept-engineering", "app-git-developers", "app-prod-ops"}
    assert mpctl.kc_user("ohaddad").realm_roles == {"jira-user"}


# ----------------------------------------------------------------------------------------- mover
def test_20_promotion_swaps_toxic_access_atomically():
    mpctl.apply_scenario("02-mover")
    mei = user("1003")
    assert JOB["FINMGR"] in mei.targets() and JOB["ACC"] not in mei.targets()
    erp = mpctl.erp_account("mtanaka")
    assert erp.app_role == "erp_payment_approver" and erp.granted_roles == {"erp_payment_approver"}
    ops = [(r["operation"], r["detail"]) for r in mpctl.erp_provisioning_log("mtanaka")]
    assert ("REVOKE_ROLE", "erp_ap_clerk") in ops and ("GRANT_ROLE", "erp_payment_approver") in ops
    assert mpctl.ldap_account("mtanaka").attrs["title"] == ["FINMGR"]


def test_21_department_transfer_moves_access_and_line_manager():
    james = user("1010")
    assert ORG["SALES"] in james.targets() and ORG["ENG"] not in james.targets()
    assert groups("jwilson") == {"all-staff", "dept-sales"}
    assert mpctl.kc_user("jwilson").realm_roles == {"crm-user"}
    assert mpctl.ldap_account("jwilson").attrs["departmentnumber"] == ["SALES"]
    assert team_oid("1006") in james.targets() and team_oid("1002") not in james.targets()


# ----------------------------------------------------------------------------------------- governance
def test_30_sod_blocks_toxic_combination_request():
    mei = user("1003")  # Finance Manager now
    with pytest.raises(mpctl.MidPointError):
        mpctl.request_role(mei.oid, JOB["ACC"])
    assert JOB["ACC"] not in user("1003").targets()
    assert mpctl.erp_account("mtanaka").app_role == "erp_payment_approver"


def test_31_privileged_request_goes_to_the_line_manager_first():
    priya = user("1001")
    mpctl.request_role(priya.oid, PROD_DB_ROLE)
    assert PROD_DB_ROLE not in user("1001").targets(), "must not be granted before approval"
    cases = mpctl.open_cases_for(priya.oid)
    assert cases, "an approval case must be open"
    daniel = user("1002")
    assignees = set()
    candidates = {c["oid"] for c in cases}
    for c in cases:  # approval work items live in the child cases of the request
        candidates |= {mpctl.unwrap(x, "case")["oid"]
                       for x in mpctl.search("cases", f'parentRef matches (oid = "{c["oid"]}")')}
    for oid in candidates:
        full = mpctl.unwrap(mpctl.rest("GET", f"cases/{oid}")[1], "case")
        for wi in mpctl.as_list(full.get("workItem")):
            assignees.add((wi.get("assigneeRef") or {}).get("oid"))
    assert daniel.oid in assignees, "stage 1 approver must be Priya's line manager (from HR manager_id)"
    assert "priv-prod-db-admin" not in groups("psharma")


def test_32_keycloak_privileged_role_also_requires_approval():
    aisha = user("1005")
    mpctl.request_role(aisha.oid, HRIS_ADMIN_ROLE)
    assert HRIS_ADMIN_ROLE not in user("1005").targets()
    assert mpctl.open_cases_for(aisha.oid)
    assert "hris-admin" not in mpctl.kc_user("arahman").realm_roles


# ----------------------------------------------------------------------------------------- leave / leaver
def test_40_leave_of_absence_disables_but_keeps_access():
    mpctl.apply_scenario("03-leave-of-absence")
    assert user("1007").lifecycle == "suspended"
    acc = mpctl.ldap_account("srossi")
    assert acc is not None and not acc.enabled
    assert acc.groups == {"all-staff", "dept-sales"}
    kc = mpctl.kc_user("srossi")
    assert not kc.enabled and kc.realm_roles == {"crm-user"}


def test_41_leaver_is_disabled_and_stripped_of_access_everywhere():
    mpctl.apply_scenario("04-leaver")
    assert user("1004").lifecycle == "archived"
    acc = mpctl.ldap_account("lmoreau")
    assert acc is not None, "account is kept (disabled) for the 30-day retention window"
    assert not acc.enabled and acc.groups == set()
    erp = mpctl.erp_account("lmoreau")
    assert erp is not None and not erp.enabled and erp.app_role is None
    assert not erp.can_login and erp.granted_roles == set(), "PostgreSQL login role revoked and disabled"
    kc = mpctl.kc_user("lmoreau")
    assert kc is not None and not kc.enabled and kc.realm_roles == set()


def test_42_return_from_leave_restores_access():
    mpctl.apply_scenario("05-return-from-leave")
    assert user("1007").lifecycle == "active"
    acc = mpctl.ldap_account("srossi")
    assert acc.enabled and acc.groups == {"all-staff", "dept-sales"}
    kc = mpctl.kc_user("srossi")
    assert kc.enabled and kc.realm_roles == {"crm-user"}


# ----------------------------------------------------------------------------------------- drift
def test_50_directory_reconciliation_reverts_out_of_band_changes():
    mpctl.ldap_modify(
        "dn: cn=app-prod-ops,ou=groups,dc=globaltech,dc=example\n"
        "changetype: modify\nadd: member\nmember: uid=psharma,ou=people,dc=globaltech,dc=example\n")
    mpctl.ldap_modify(
        "dn: uid=psharma,ou=people,dc=globaltech,dc=example\n"
        "changetype: modify\nreplace: title\ntitle: CTO\n")
    mpctl.ldap_modify(
        "dn: uid=rogue,ou=people,dc=globaltech,dc=example\n"
        "objectClass: inetOrgPerson\nuid: rogue\ncn: Rogue Account\nsn: Account\n", add=True)
    assert "app-prod-ops" in groups("psharma")

    mpctl.run_task("ldap")

    acc = mpctl.ldap_account("psharma")
    assert "app-prod-ops" not in acc.groups
    assert acc.attrs["title"] == ["SWE"]
    assert mpctl.ldap_account("rogue") is None


def test_51_erp_reconciliation_reverts_privilege_escalation_and_disables_rogue_rows():
    analyst = next(r for r in feed("05-return-from-leave") if r["job_code"] == "FINANL" and r["status"] == "active")
    name = user(analyst["employee_id"]).name
    assert mpctl.erp_account(name).app_role == "erp_viewer"
    mpctl.erp_execute(f"UPDATE erp.app_accounts SET app_role = 'erp_payment_approver' WHERE username = '{name}'")
    mpctl.erp_execute("INSERT INTO erp.app_accounts (username, full_name, app_role) "
                      "VALUES ('shadow_it', 'Created directly in the ERP', 'erp_payment_approver')")
    assert mpctl.erp_account(name).granted_roles == {"erp_payment_approver"}

    mpctl.run_task("erp")

    fixed = mpctl.erp_account(name)
    assert fixed.app_role == "erp_viewer" and fixed.granted_roles == {"erp_viewer"}
    rogue = mpctl.erp_account("shadow_it")
    assert rogue is not None and not rogue.enabled and not rogue.can_login


def test_52_keycloak_reconciliation_removes_roles_granted_outside_governance():
    mpctl.kc_grant_realm_role("psharma", "hris-admin")
    assert "hris-admin" in mpctl.kc_user("psharma").realm_roles

    mpctl.run_task("keycloak")

    assert mpctl.kc_user("psharma").realm_roles == {"jira-user"}


# ----------------------------------------------------------------------------------------- whole population
def test_60_every_worker_matches_the_access_model():
    """Every identity's real LDAP / ERP / Keycloak state equals what the role model prescribes."""
    model = access_model.AccessModel()
    rows = {r["employee_id"]: r for r in feed("05-return-from-leave")}
    ldap, erp, kc = mpctl.ldap_accounts(), mpctl.erp_accounts(), mpctl.kc_users()
    bad = []
    for i in mpctl.hr_identities():
        row = rows.get(i.personal_number)
        if row and not mpctl.matches_policy(model.expected(row), ldap.get(i.name), erp.get(i.name), kc.get(i.name)):
            bad.append(f"{i.personal_number} {i.name}")
    assert len(rows) >= 250
    assert not bad, f"{len(bad)} identities differ from the access model: {bad[:15]}"


def test_70_reporting_export_contains_the_governance_evidence():
    import reporting

    tables = reporting.build_live()
    with tempfile.TemporaryDirectory() as tmp:
        reporting.write_tables(Path(tmp), tables)
        assert all((Path(tmp) / f"{n}.csv").exists() for n in reporting.TABLES)
    orphans = {(a["system"], a["account_name"]) for a in tables["accounts"] if a["is_orphan"]}
    assert {("ERP", "legacy_admin"), ("ERP", "shadow_it"), ("Keycloak", "test.admin")} <= orphans
    assert not tables["sod_violations"]
    assert tables["provisioning_events"], "audit trail of provisioning operations"
    assert {e["system"] for e in tables["provisioning_events"]} >= {"LDAP", "ERP", "Keycloak"}
    print(f"SoD-blocked requests found in the audit log: {len(tables['sod_blocked_requests'])}")
    assert sum(1 for i in tables["identities"] if i["policy_compliant"]) == len(tables["identities"])
