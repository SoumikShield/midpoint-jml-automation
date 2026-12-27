# Reporting data model and IAM dashboard

`tools/reporting.py` produces a small star schema as CSV files. The same tables come from two sources:

| Command | Source | Output |
|---|---|---|
| `make export` | the running lab: HR feed, midPoint REST (identities, cases, campaigns), midPoint audit tables, OpenLDAP, the ERP database, Keycloak | `reporting/out/` (git-ignored) |
| `make sample-data` | offline simulation of the six HR scenarios through the role model (`tools/access_model.py`) | `reporting/sample/` (committed) |

The sample lets you build the dashboard before you run the lab. Point the report at `reporting/out/` later and
refresh: the column names and types are identical (an offline test enforces this). The sample's `snapshot.csv`
says `source = simulated`; a live export says `live`.

## Tables

| Table | Grain | Key columns |
|---|---|---|
| `identities` | one HR worker | `employee_id` (key), `username` (unique), `department`, `job_code`, `worker_type`, `manager_employee_id`, `director_employee_id`, `hierarchy_level`, `is_people_manager`, `location`, `hire_date`, `end_date`, `hr_status`, `lifecycle_state` (active / suspended / archived), `account_status`, `policy_compliant` |
| `accounts` | one account in one system | `system` (LDAP / ERP / Keycloak), `account_name`, `owner_employee_id` (blank = orphan), `status`, `created_at`, `is_orphan`, `entitlement_count`, `has_privileged_entitlement` |
| `entitlements` | one group / app role / realm role on one account | `system`, `account_name`, `owner_employee_id`, `entitlement`, `role_identifier`, `role_name`, `risk_level`, `is_privileged`, `origin` (birthright / job / requested / unmanaged), `account_status` |
| `roles` | one midPoint role | `role_identifier` (key), `role_name`, `role_type`, `system`, `risk_level`, `is_privileged`, `requestable`, `requires_approval` |
| `sod_rules` | one toxic pair | `rule_name`, `role_a`, `role_b` |
| `sod_violations` | one person holding both sides of a rule | `employee_id`, `username`, `rule_name` (expected: empty, because the rules are preventive) |
| `sod_blocked_requests` | one rejected request | `event_time`, `username`, `requested_role`, `rule_name` |
| `provisioning_events` | one operation midPoint executed on a target | `event_time`, `channel` (reconciliation / user / …), `username`, `system`, `operation` (add / modify / delete), `status` (success / fatal_error / partial_error / …) |
| `approvals` | one access-request approval case | `username`, `requested_role`, `state`, `outcome`, `current_stage`, `opened_at`, `closed_at`, `approvers` |
| `access_reviews` | one certification decision | `campaign`, `employee_id`, `role_identifier`, `risk_level`, `reviewer`, `decision` (accept / revoke / pending …), `decided_at`, `remediated` |
| `snapshot` | one row | `generated_at`, `source`, `hr_feed`, row counts |

`entitlements.origin` explains *why* someone has access: **birthright** (worker type or department),
**job** (their business role), **requested** (an approved request) or **unmanaged** (on an orphan account, or
granted outside midPoint and not yet reconciled).

## Quick look without Power BI

`make dashboard-img` renders a one-page overview (KPIs, lifecycle by department, accounts and orphans per system,
access origin, review decisions) to `docs/img/dashboard-overview.png` with `tools/render_dashboard.py`. Pass
`DATA=reporting/out` to render a live export instead; the image says which source it came from.

## Model in Power BI

1. **Get data → Folder** (`reporting/sample` or `reporting/out`) → *Combine & Transform* is not needed; load each
   CSV as its own query (or use **Text/CSV** eleven times). Set `*_date`, `*_at`, `event_time` to Date/Time and
   the `is_*`, `policy_compliant`, `requestable`, `requires_approval`, `remediated` columns to True/False.
2. Add a **Date** table (`CALENDARAUTO()` or Power Query) and mark it as a date table.
3. Relationships (single direction, one-to-many):

| From (one) | To (many) | Notes |
|---|---|---|
| `identities[employee_id]` | `accounts[owner_employee_id]` | orphans fall into the blank member |
| `identities[employee_id]` | `entitlements[owner_employee_id]` | |
| `identities[employee_id]` | `access_reviews[employee_id]` | |
| `identities[username]` | `provisioning_events[username]` | |
| `identities[username]` | `approvals[username]` | |
| `roles[role_identifier]` | `entitlements[role_identifier]` | |
| `roles[role_identifier]` | `access_reviews[role_identifier]` | |
| `Date[Date]` | `provisioning_events[event_time]` (date part) | active |
| `Date[Date]` | `identities[hire_date]`, `identities[end_date]` | inactive, use `USERELATIONSHIP` |

4. Reporting-line hierarchy: add calculated columns on `identities`
   `Path = PATH(identities[employee_id], identities[manager_employee_id])` and
   `Level 1 = LOOKUPVALUE(identities[full_name], identities[employee_id], PATHITEM(identities[Path], 1, INTEGER))`
   (repeat for levels 2-4) to drill from directors to their teams.

## Measures (DAX)

```DAX
Identities              = COUNTROWS ( identities )
Active identities       = CALCULATE ( [Identities], identities[lifecycle_state] = "active" )
Suspended identities    = CALCULATE ( [Identities], identities[lifecycle_state] = "suspended" )
Archived identities     = CALCULATE ( [Identities], identities[lifecycle_state] = "archived" )
Joiners                 = CALCULATE ( [Identities], USERELATIONSHIP ( 'Date'[Date], identities[hire_date] ) )
Leavers                 = CALCULATE ( [Identities], USERELATIONSHIP ( 'Date'[Date], identities[end_date] ) )
Policy compliance %     = DIVIDE ( CALCULATE ( [Identities], identities[policy_compliant] = TRUE () ), [Identities] )

Provisioning operations = COUNTROWS ( provisioning_events )
Failed operations       = CALCULATE ( [Provisioning operations], provisioning_events[status] IN { "fatal_error", "partial_error" } )
Provisioning success %  = DIVIDE ( CALCULATE ( [Provisioning operations], provisioning_events[status] = "success" ), [Provisioning operations] )
Leaver deprovisioning   = CALCULATE ( [Provisioning operations], identities[lifecycle_state] = "archived",
                                      provisioning_events[operation] <> "add" )

Accounts                = COUNTROWS ( accounts )
Orphan accounts         = CALCULATE ( [Accounts], accounts[is_orphan] = TRUE () )
Enabled orphans         = CALCULATE ( [Orphan accounts], accounts[status] = "enabled" )
Orphan rate %           = DIVIDE ( [Orphan accounts], [Accounts] )

Entitlements            = COUNTROWS ( entitlements )
Privileged entitlements = CALCULATE ( [Entitlements], entitlements[is_privileged] = TRUE () )
Privileged holders      = CALCULATE ( DISTINCTCOUNT ( entitlements[owner_employee_id] ),
                                      entitlements[is_privileged] = TRUE (), entitlements[owner_employee_id] <> "" )
Contractors w/ privilege = CALCULATE ( [Privileged holders], identities[worker_type] = "contractor" )

Review items            = COUNTROWS ( access_reviews )
Review completion %     = DIVIDE ( CALCULATE ( [Review items], access_reviews[decision] <> "pending" ), [Review items] )
Revocations             = CALCULATE ( [Review items], access_reviews[decision] = "revoke" )

SoD violations          = COUNTROWS ( sod_violations ) + 0
SoD requests blocked    = COUNTROWS ( sod_blocked_requests ) + 0
Open approvals          = CALCULATE ( COUNTROWS ( approvals ), approvals[state] <> "closed" )
```

## Dashboard pages

| # | Page | Visuals | Fields / measures |
|---|---|---|---|
| 1 | **Identity lifecycle** | KPI cards; stacked bar by department × lifecycle state; line of joiners / leavers by month; table of suspended and archived identities | `[Active identities]`, `[Suspended identities]`, `[Archived identities]`, `[Joiners]`, `[Leavers]`, `identities[department]`, `identities[worker_type]` |
| 2 | **Provisioning & deprovisioning** | success-rate gauge; operations by system and status (clustered bar); failures table with message; leaver deprovisioning count | `[Provisioning success %]`, `[Failed operations]`, `provisioning_events[system]`, `[status]`, `[channel]` |
| 3 | **Application access distribution** | matrix department × entitlement; treemap by system → role; bar of entitlements by origin | `[Entitlements]`, `entitlements[system]`, `[entitlement]`, `[origin]`, `identities[department]`, `identities[job_code]` |
| 4 | **Orphan accounts** | KPI orphan count / rate; table of orphan accounts with system, status, entitlements, created; bar by system | `[Orphan accounts]`, `[Enabled orphans]`, `accounts` filtered on `is_orphan`, related `entitlements` |
| 5 | **Access reviews** | completion donut; decisions by reviewer (bar); pending items table; revocations | `[Review completion %]`, `[Revocations]`, `access_reviews[reviewer]`, `[decision]`, `[risk_level]` |
| 6 | **Segregation of duties** | rules table; violations card (0 is the goal); blocked requests table | `sod_rules`, `[SoD violations]`, `[SoD requests blocked]` |
| 7 | **Privileged access** | holders by role and department; contractors with privilege; privileged access by origin (job vs requested); open approvals | `[Privileged holders]`, `[Contractors w/ privilege]`, `entitlements[risk_level]`, `[Open approvals]` |

Useful slicers on every page: department, worker type, location, system.

## Facts worth calling out in the dashboard

* All three orphan types appear: legacy ERP accounts (including a payment approver), Keycloak test and contractor
  accounts. They are disabled, not deleted, so they stay visible for review.
* Tom Becker's pre-existing Keycloak account had `hris-admin`; onboarding removed it (a `modify` event).
* Lucas Moreau left: his accounts remain disabled with no entitlements for 30 days (retention window).
* Mei Tanaka's report line points to a manager who has left: a governance finding for HR.
* `sod_violations` is empty while `sod_blocked_requests` is not: the controls are preventive.

## Live export notes

* Audit-based tables read the midPoint audit tables through `docker compose exec midpoint_data psql`; no database
  port is exposed.
* `access_reviews` is empty until you create and start a certification campaign in the UI
  (see [governance.md](governance.md)).
* Re-run `make export` after each scenario if you want a time series; keep the folders side by side and add the
  `snapshot` table as a dimension.
