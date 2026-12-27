# Governance: SoD, approvals, certification, reconciliation

## Birthright vs. requested access

| | Birthright (HR-derived) | Requested |
|---|---|---|
| Source | HR attributes via inbound mappings | Access request (UI / REST) |
| Marker | assignment subtype `hr-*` | no subtype |
| Removed by | HR change (mover / leaver) | certification revoke, manual removal, leaver |
| Reviewed in | role design (owner review of role content) | manager and privileged certifications |

Certifying birthright per user is noise: a revoke would be re-granted by the next HR reconciliation. Both
campaign definitions therefore exclude `hr-*` assignments in their `itemSelectionExpression`, and the
reviews focus on exceptions.

## Segregation of duties

Toxic pair: **ERP Accounts Payable clerk** (create invoices) vs. **ERP Payment approver** (release payments).

* Enforced on both the business roles (`Job: Accountant` ↔ `Job: Finance Manager`) and the ERP application
  roles (`erp_ap_clerk` ↔ `erp_payment_approver`), as symmetric `exclusion` constraints with an `enforcement`
  action. Two more exclusions keep the ERP at one role per person.
* The ERP database enforces the same split itself: an approver's login role can read invoices and insert
  payments but cannot create invoices (`tests/test_targets.py`).
* A request that would create the combination is rejected (`make request U=mtanaka R=ACC`).
* A promotion through HR is not blocked because the mover removes the old job role in the same operation.

## Access request with approval

`priv-prod-db-admin` (directory) and `hris-admin` (Keycloak), both riskLevel `critical`, carry an approval
policy rule:

1. **Line manager**: computed with `midpoint.getManagersOidsExceptUser(object)`, which returns the manager of the
   requester's team Org, i.e. the person in HR `manager_id`. Skipped if the requester has no manager.
2. **Security officer**: user `secops`.

HR identities have no midPoint password in this lab, so complete stage 1 as `administrator`
(**Cases → All work items**) and stage 2 as `secops` (**My work items**).

Try it:

```bash
make request U=psharma R=priv-prod-db-admin
```

After the final approval the role is assigned and Priya's account joins `cn=priv-prod-db-admin` in LDAP.

## Access certification

| Definition | Scope | Stages | Remediation |
|---|---|---|---|
| Quarterly manager access review | all requested (non `hr-*`) role assignments of HR identities | 1: direct line manager from HR (fallback: administrator) | automated |
| Privileged access review | requested assignments of roles with riskLevel `high` / `critical` | 1: line manager, 2: security officer; one deny revokes | automated |

### Running a campaign (UI)

1. Grant some requested access first, e.g. approve the prod-db request above, or assign `Jira: User` to a
   Sales user as administrator.
2. **Certification → Campaign definitions → Privileged access review → Create campaign**.
3. Open the campaign → **Start campaign**. Cases are generated and assigned to reviewers.
4. **Certification → My certification items** (or *All certification items* as administrator): accept or revoke.
5. **Close stage** / **Start remediation**: revoked assignments are removed and the LDAP membership disappears.

## Reconciliation, drift and orphan accounts

| Drift | Detected by | Result |
|---|---|---|
| Membership added directly in LDAP | LDAP recon (association `tolerant=false`) | membership removed |
| Governed attribute edited (`title`, `departmentNumber`, `cn`, …) | LDAP recon (strong mappings, `tolerant=false` on multi-valued attributes) | value restored |
| Directory account created outside midPoint | LDAP recon, situation `unmatched` | account deleted |
| ERP role escalated directly in the database | ERP recon (`app_role` `tolerant=false`) | role restored, trigger revokes the PostgreSQL role |
| ERP account row created outside midPoint, or legacy account | ERP recon, situation `unmatched` | **disabled** (`NOLOGIN`) and kept for review |
| Realm role granted directly in Keycloak | Keycloak recon (`realmRoles` `tolerant=false`) | role removed |
| Keycloak user with no owner | Keycloak recon, situation `unmatched` | **disabled** and kept for review |
| Pre-existing account of a known worker | situation `unlinked` (ERP: `employee_number`, LDAP: `employeeNumber`, Keycloak: username) | linked, then governed |
| Entitled account deleted in a target | situation `deleted` | re-created |
| Group deleted in LDAP | situation `deleted` on the group | re-created from the role |

The ERP and Keycloak orphans are the production-style pattern: disable, keep, review. They appear in
`make report` (Orphans line), in midPoint under **Resources → (resource) → Accounts** as *unmatched*, and in the
reporting export (`accounts.is_orphan`).

Schedules: HR reconciliation every 5 minutes; LDAP, ERP and Keycloak reconciliation every 30 minutes; role and
user recompute daily (all in `900`-`930` task files). `make run T=ldap|erp|keycloak` runs one now.
