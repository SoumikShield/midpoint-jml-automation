# JML design

This page explains how each lifecycle event is implemented and why. File references point to
`init/midpoint/post-initial-objects/`.

## Principles

1. **HR is authoritative for who someone is and what job they do.** midPoint never writes back to HR.
2. **Access is derived, not granted by hand.** Birthright follows worker type, department access follows
   Org membership, and application access follows the job role. Only privileged or exceptional access is requested.
3. **HR owns only what HR created.** Every HR-derived assignment carries a subtype (`hr-department`,
   `hr-job`, `hr-worker-type`, `hr-team`, `hr-team-manager`), and each inbound mapping has a *range* that matches
   only its own subtype. HR changes can therefore remove stale HR access without touching requested access.
4. **Lifecycle is a state, not a script.** HR status maps to midPoint's built-in `lifecycleState`, and
   midPoint's lifecycle model decides what is active. No custom "disable user" workflows.
5. **Targets are reconciled, not trusted.** LDAP, the ERP database and Keycloak are compared with policy on a
   schedule, and deviations are reverted.
6. **One role model, many systems.** A job role bundles entitlements in the directory, the ERP database and
   Keycloak. A mover changes all three in the same operation.

## Data flow

```
hr.csv row ──► HR resource (100-resource-hr.xml)
               ├─ employee_id  → personalNumber          (correlation key)
               ├─ first/last   → givenName / familyName  → object template → name, fullName, e-mail
               ├─ department   → organizationalUnit + department Org      [range: hr-department]
               ├─ job_code     → title + business role assignment         [range: hr-job]
               ├─ worker_type  → Employee / Contractor archetype          [range: hr-worker-type]
               ├─ manager_id   → member of team-<manager_id> Org          [range: hr-team]
               ├─ manager_flag → manager of team-<own employee_id> Org    [range: hr-team-manager]
               ├─ location     → locality
               └─ status       → lifecycleState
                                   │
          archetypes / orgs / job roles ──► application roles
               ├─ LDAP Group meta-role       ──► 110-resource-ldap.xml      account + group memberships
               ├─ ERP roles (construction)   ──► 120-resource-erp.xml       row in erp.app_accounts (app_role)
               │                                  └─ trigger: PostgreSQL login role, GRANT/REVOKE, LOGIN/NOLOGIN
               └─ Keycloak roles (construction) ─► 130-resource-keycloak.xml SSO user + realm roles
```

## Reporting lines (individual line managers)

HR systems store the line manager per worker. midPoint resolves managers through organisational units, so the
HR resource turns each people manager into a small **team Org**:

* `manager_id = 1002` makes the worker a member of `team-1002`, created on demand under *Reporting lines*
  (archetype *Team*, no access attached).
* `manager_flag = Y` gives the worker the `manager` relation to their own `team-<employee_id>`.

midPoint's standard functions then return the **direct line manager**: `midpoint.getManagersOidsExceptUser()`
for approval stage 1 and `useObjectManager` for the manager certification. Department Orgs carry access only and
no manager relation, so a department head is never added as a second approver. When HR changes `manager_id`
(James Wilson in `02-mover`), the old team membership is removed and the new one added in the same operation.
Department heads have no `manager_id`; their approvals skip stage 1 and go straight to security.

## Joiner

* **Trigger:** an HR row whose `employee_id` matches no identity (situation `unmatched`, reaction `addFocus`).
* **Identity:** structural archetype *HR Person* binds the object template (`400-object-template-person.xml`):
  * username `first initial + surname`, ASCII lower-case, maximum 8 characters, made unique by midPoint
    iteration (`psharma` → `psharma2`). It is a *weak* mapping, so a later surname change doesn't rename the account.
  * `fullName` (strong) and `emailAddress` (weak, generated once)
* **Access:** archetype → `all-staff` or `contractors` and an SSO account; department Org → `dept-*`;
  job role → infrastructure groups, ERP role and/or Keycloak realm roles. Every LDAP group role has the LDAP Group
  archetype, so holding one implies a directory account; ERP and Keycloak roles carry their own constructions.
* **Fail-safe:** an unknown `status` value maps to `draft`, which is not an active state, so nothing is provisioned.

## Mover

* **Trigger:** `department` or `job_code` changes on a linked row (`linked` → `synchronize`).
* **Mechanism:** the inbound mapping produces the new Org or role assignment. Because the mapping range
  covers every existing assignment with the same `hr-*` subtype, midPoint computes *remove old + add new*
  in one delta, then recomputes accounts and memberships in the same operation.
* **Why it matters:** in the promotion `ACC → FINMGR`, the ERP account's `app_role` changes from
  `erp_ap_clerk` to `erp_payment_approver` in one update; the database trigger revokes one PostgreSQL role and
  grants the other in the same transaction. The toxic combination never exists, not even for one
  reconciliation interval, so the SoD rule is satisfied without an exception.
* **Requested access survives a move.** It has no `hr-*` subtype, so it is outside the HR mappings' range. It is
  reviewed in the next certification instead (see [governance.md](governance.md)).

## Leave of absence

* `status=leave` → `lifecycleState=suspended` (midPoint 4.8+). The focus is not active, so its effective
  status is *disabled*, but its **assignments stay active**.
* LDAP: `administrativeStatus` follows the effective status, so the account is disabled
  (`midPointAccountStatus=disabled`) while group memberships stay in place. Keycloak: `enabled=false`, realm
  roles kept. ERP: `account_status=disabled`, so the trigger sets the login role to `NOLOGIN` but keeps its role.
  Return is instant and lossless.

## Leaver

* `status=terminated` → `lifecycleState=archived`. Assignments of an archived focus are **not active**.
* Every account therefore loses its last justification. With `assignmentPolicyEnforcement=full` and
  `delayedDelete (P30D)` on all three targets, each account is:
  1. **disabled immediately**, with all access removed: LDAP group memberships, Keycloak realm roles, and the
     ERP `app_role` (the PostgreSQL login loses `LOGIN` and its role)
  2. **deleted 30 days later** by midPoint's trigger scanner. A rehire within the window gets the same
     account back.
* The identity and its assignment history are retained for audit.

## Edge cases

| Case | Behaviour |
|---|---|
| Username collision | Iteration token: `psharma`, `psharma2`, `psharma3` … (e-mail gets the same suffix) |
| Surname change | `fullName`, `cn`, `sn` update; username and e-mail don't (weak mappings) |
| Row disappears from HR | `deleted` → `inactivateFocus`: identity disabled, not deleted, for investigation |
| Rehire within 30 days | `terminated` → `active`: same identity, same account re-enabled, access recomputed from the new HR data |
| Contractor converts to employee | `worker_type` change swaps the archetype: `contractors` out, `all-staff` in |
| Department without an Org | Assignment search finds nothing, so no department access (offline tests prevent this in the shipped data) |
| Manager leaves | The manager's team relation goes inactive with the archive; reports keep their team, approvals for them skip stage 1 and certifications fall back to the default reviewer (shown in the dashboard as a finding) |
| Manager changes | `manager_id` change swaps the team membership in one operation (range `hr-team`) |
| Terminated before onboarding | Identity created archived; no account is ever created in any target |
| Pre-existing target account | ERP: correlated on `employee_number`; Keycloak: on username. Matched accounts are linked and governed (excess roles removed); unmatched ones are disabled for review |

## LDAP specifics

* OpenLDAP has no native account-disable flag. The `midPointPerson` auxiliary class (Evolveum schema)
  provides `midPointAccountStatus`, configured as the activation capability.
* `groupOfNames` must have a member, so the connector maintains a placeholder member in empty groups.
* The memberOf overlay lets the connector read memberships from the account side (`ri:group` reference
  attribute via `managedAssociationPairs`).

## ERP and Keycloak specifics

* The DatabaseTable connector writes one row per account to `erp.app_accounts`. A `SECURITY DEFINER` trigger owned
  by `erp_provisioner` (CREATEROLE, not superuser) turns that row into a PostgreSQL login role, so access is
  enforced by the database, not only recorded. `erp.provisioning_log` keeps target-side evidence of each change.
* The ERP stores one application role per account. midPoint guarantees it with exclusion rules between the three
  ERP roles (one SoD rule, two "one role per person" rules).
* Keycloak realm roles are multi-valued and contributed by several roles; `tolerant=false` removes roles granted
  outside midPoint, while `tolerantValuePattern default-roles-.*` leaves the realm's default composite alone.
* Realm roles are read with `fetchStrategy=explicit` (the connector does not return them by default).
