<p align="center">
  <img src="docs/img/banner.png" alt="midPoint JML Automation: HR feed to midPoint to OpenLDAP, PostgreSQL ERP and Keycloak SSO" width="100%">
</p>

# JML Automation with midPoint: GlobalTech Solutions IGA lab

[![CI](https://github.com/SoumikShield/midpoint-jml-automation/actions/workflows/ci.yml/badge.svg)](https://github.com/SoumikShield/midpoint-jml-automation/actions/workflows/ci.yml)
![midPoint 4.10](https://img.shields.io/badge/midPoint-4.10-1f6feb)
![OpenLDAP](https://img.shields.io/badge/OpenLDAP-directory-555)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-336791)
![Keycloak 26](https://img.shields.io/badge/Keycloak-26-4d4d4d)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776ab)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**An identity governance and administration (IGA) project that automates the full employee access lifecycle,
Joiner, Mover and Leaver, for a fictional 275-person company, and proves the result with automated tests in the
target systems themselves.**

<!--
  Walkthrough video: record a 3-5 minute demo and put the link here, for example
  **▶ [Watch the 4-minute walkthrough](https://youtu.be/YOUR-VIDEO-ID)**
-->

## At a glance

* **The problem:** when people join, change jobs, go on leave or leave a company, their access in every system
  has to follow them, without manual tickets, toxic combinations or forgotten accounts.
* **What I built:** an HR feed drives [Evolveum midPoint](https://evolveum.com/midpoint/), which provisions and
  removes access in a **directory (OpenLDAP)**, a **finance ERP database (PostgreSQL)** and **single sign-on
  (Keycloak)**, and adds segregation of duties, manager approvals, access reviews and orphan-account clean-up.
* **Proof that it works:** 80 automated tests in GitHub Actions. The end-to-end job runs the whole lab and checks
  that **all 277 identities** have exactly the access the role model says, in all three systems, then uploads
  the evidence ([latest runs](https://github.com/SoumikShield/midpoint-jml-automation/actions/workflows/ci.yml)).
* **Where to look first:** [JML design](docs/jml-design.md) ·
  [governance controls](docs/governance.md) ·
  [end-to-end tests](tests/test_jml_e2e.py) ·
  [SailPoint concept map](docs/sailpoint-comparison.md) ·
  [midPoint configuration](init/midpoint/post-initial-objects/)

## Skills demonstrated

| Area | Skills |
|---|---|
| **Identity governance (IGA)** | Joiner / Mover / Leaver lifecycle, RBAC role modelling (birthright, department, job, requestable roles), segregation of duties, access request and two-stage approval, access certification with remediation, reconciliation, orphan and drift handling |
| **IAM platforms and protocols** | Evolveum midPoint 4.10, LDAP / LDAPS (OpenLDAP), Keycloak SSO (OIDC clients, client-credentials service account, realm roles), mapping of every concept to SailPoint IdentityIQ / Identity Security Cloud |
| **Integration** | ConnId connectors (LDAP, DatabaseTable / JDBC, Keycloak REST), Groovy mappings and correlation, PostgreSQL triggers, login roles and GRANT / REVOKE |
| **Security** | Least-privilege service accounts, generated per-lab secrets, localhost-only ports, LDAPS hardened profile with a lab CA, checksum-pinned downloads, no secrets in git (enforced in CI) |
| **Engineering and automation** | Python (CLI, access-model test oracle, synthetic data generator, schema-aware linter), pytest, Docker Compose, GitHub Actions (three-stage pipeline with evidence artifacts), Make, Dev Containers |
| **Reporting** | Star-schema data model for an IAM dashboard, Power BI relationships and DAX measures |

## IAM dashboard

![IAM dashboard overview: identity lifecycle, accounts per system, access origin and access review decisions](docs/img/dashboard-overview.png)

<sub>Rendered with `make dashboard-img` from the simulated sample in [`reporting/sample/`](reporting/sample), which has
the same schema as a live `make export`. Data model, relationships and DAX measures for the Power BI version are in
[docs/reporting.md](docs/reporting.md).</sub>

<!--
  midPoint UI screenshots: add them to docs/img/ and list them here, for example
  ![User assignments set by HR](docs/img/midpoint-user-assignments.png)
  ![Approval routed to the line manager](docs/img/midpoint-approval-case.png)
-->

---

## Overview

**Identity governance and administration (IGA) lab for a fictional 275-person company, GlobalTech Solutions.**
An HR feed drives Joiner / Mover / Leaver automation in [Evolveum midPoint](https://evolveum.com/midpoint/) 4.10,
which provisions and deprovisions access in **three independent target systems**:

| Target | What it represents | What midPoint manages there |
|---|---|---|
| **OpenLDAP** | Corporate directory | Accounts, birthright and department groups, infrastructure groups (Git, production ops, prod DB admin) |
| **PostgreSQL** | Finance ERP database | Rows in the ERP's user table, enforced as **real PostgreSQL login roles** with GRANT/REVOKE of the ERP roles |
| **Keycloak** | Single sign-on for Jira, CRM and HRIS | SSO users and **realm roles** per application, through the Keycloak admin API |

On top of provisioning it enforces segregation of duties, routes privileged requests to the requester's
**individual line manager** and then to security, runs access certifications, detects and disables orphan
accounts, reverts out-of-band changes, and exports a reporting dataset for an IAM dashboard.
Everything runs in Docker, and the tests check the result **in the target systems themselves**.

> **Local lab only.** All secrets are generated into a git-ignored `.env` on your machine, every port is
> bound to `127.0.0.1`, and a hardened profile adds LDAPS. See [docs/security.md](docs/security.md).

---

## What this demonstrates

| IGA capability | How it is implemented here |
|---|---|
| **Authoritative source** | HR CSV feed (275 workers, 13 columns) with correlation on employee ID |
| **Joiner** | New HR row creates an identity with a unique username and e-mail, a directory account, an SSO account and the access of the job, in all three systems at once |
| **Mover** | A department, job or manager change swaps old access for new **in one operation** (mapping ranges scoped by assignment subtype), including the ERP database role |
| **Leave of absence** | `status=leave` suspends the identity: accounts disabled everywhere, access kept for a fast return |
| **Leaver** | `status=terminated` archives the identity: the LDAP account is deleted at once; ERP and Keycloak accounts are disabled and stripped of roles, then deleted after 30 days |
| **Line management** | HR `manager_id` builds individual reporting lines (one *team* Org per manager, created on demand). Approvals and reviews go to the direct line manager |
| **RBAC role model** | Birthright (worker type), department (Org inducements), 13 job roles, requestable application roles in three systems |
| **Non-directory provisioning** | DatabaseTable connector to PostgreSQL; a trigger turns each account row into a login role. Keycloak connector for SSO users and realm roles |
| **Onboarding existing accounts** | Pre-existing ERP and Keycloak accounts are correlated; orphans are **disabled for review**, a matched user's excess admin role is removed |
| **Reconciliation** | Out-of-band group memberships, attribute edits, database role escalations and realm roles are reverted; rogue directory accounts are removed |
| **Segregation of duties** | Accountant vs. Finance Manager, AP clerk vs. payment approver (also enforced inside the database), one ERP role per person |
| **Access request + approval** | Production DB admin (LDAP) and HRIS administrator (Keycloak): line manager, then security officer |
| **Access certification** | Quarterly manager review, plus a two-stage privileged access review with automatic remediation |
| **Reporting** | Star-schema CSV export for Power BI: lifecycle, provisioning results, access distribution, orphans, reviews, SoD, privileged access ([docs/reporting.md](docs/reporting.md)) |
| **Tested** | 49 offline tests, 7 target contract tests against real PostgreSQL and Keycloak, 24 end-to-end tests, including a check that **every one of the 277 workers** matches the access model in all three systems |

> Coming from SailPoint? See [docs/sailpoint-comparison.md](docs/sailpoint-comparison.md) for a concept-by-concept mapping.

---

## Architecture

```mermaid
flowchart LR
    HR[("HR system<br/>hr.csv · 275 workers")]
    subgraph MP["midPoint 4.10 (IGA engine)"]
        direction TB
        REC["HR reconciliation<br/>(every 5 min)"]
        ID["Identity<br/>lifecycleState · org · team · job · archetype"]
        POL["Policies<br/>SoD · approvals · certifications"]
        ROLES["Role model<br/>birthright · department · job · application"]
        REC --> ID --> ROLES
        POL -. governs .- ROLES
    end
    LDAP[("OpenLDAP<br/>accounts · groups")]
    ERP[("PostgreSQL ERP<br/>app_accounts → login roles")]
    KC[("Keycloak<br/>SSO users · realm roles")]
    HR -->|inbound mappings| REC
    ROLES -->|LDAP connector| LDAP
    ROLES -->|DatabaseTable connector| ERP
    ROLES -->|Keycloak connector| KC
    LDAP & ERP & KC -->|reconciliation<br/>drift · orphans| MP
    PG[(PostgreSQL<br/>repository + audit)] --- MP
    MP -->|tools/reporting.py| BI[["CSV star schema<br/>→ Power BI"]]
```

### Role model

```mermaid
flowchart TD
    U((Worker)) -->|worker_type| A1[Employee / Contractor archetype]
    U -->|department| O["Department Org (5)"]
    U -->|manager_id| T["Team Org of the line manager"]
    U -->|job_code| B["Business role (13 jobs)"]
    U -.->|request + approval| P["Privileged roles"]
    A1 --> G1["LDAP: all-staff / contractors"] & S["Keycloak: SSO account"]
    O --> G2["LDAP: dept-*"]
    B --> G3["LDAP: app-git-developers, app-prod-ops"]
    B --> E["ERP: erp_viewer / erp_ap_clerk / erp_payment_approver"]
    B --> K["Keycloak: jira-user, crm-user, crm-manager, hris-user"]
    P --> P1["LDAP: priv-prod-db-admin"] & P2["Keycloak: hris-admin"]
    T -. approver / reviewer .-> U
```

| Job (HR `job_code`) | Directory (LDAP) | Finance ERP (PostgreSQL) | SSO (Keycloak) |
|---|---|---|---|
| SWE Software Engineer, ENGMGR Engineering Manager | app-git-developers | | jira-user |
| SRE Site Reliability Engineer | app-git-developers, app-prod-ops | | jira-user |
| SYSADM Systems Administrator | app-prod-ops | | jira-user |
| ITSUP IT Support Engineer, DIR Department Director | | | jira-user |
| ACC Accountant | | erp_ap_clerk | |
| FINANL Financial Analyst | | erp_viewer | |
| FINMGR Finance Manager | | erp_payment_approver | |
| HRBP HR Business Partner, HRMGR HR Manager | | | hris-user |
| SALES Sales Representative | | | crm-user |
| SALESMGR Sales Manager | | | crm-manager |

Every worker also gets `all-staff` (employees) or `contractors`, their `dept-*` group and an SSO account.

---

## The dataset

`tools/generate_hr_data.py` produces a deterministic synthetic HR feed (`make hr-data`):

* **275 workers** in the baseline (277 after the joiner scenario) across **5 departments**:
  Engineering 100, Sales 70, Finance 40, IT 40, HR 25
* **13 job codes**, **35 contractors**, five locations
* A full **employee-to-manager hierarchy**: 5 department directors, 19 further people managers, every
  chain ends at a director (offline tests check there are no cycles and that the manager flags are consistent)
* **Lifecycle mix**: 253 active, 6 on leave, 16 terminated (with end dates)
* 12 named **storyline workers** (IDs 1001-1012) drive the scenarios; the generated population never
  collides with their usernames

| Scenario | Change |
|---|---|
| `00-baseline` | 275 workers; legacy ERP and Keycloak accounts are onboarded |
| `01-joiner` | Pooja Sharma (username collision → `psharma2`) and contractor Omar Haddad join Daniel Okafor's team |
| `02-mover` | Mei Tanaka promoted ACC → FINMGR; James Wilson moves Engineering → Sales and to a new line manager |
| `03-leave-of-absence` | Sofia Rossi goes on leave |
| `04-leaver` | Lucas Moreau is terminated (his report Mei keeps her team, now without an active manager) |
| `05-return-from-leave` | Sofia returns |

---

## Quick start

**Needs:** Docker with Compose v2.24+, about 6 GB of free RAM, Python 3.9+, `make` and internet access for
the images and the Keycloak connector. On Windows, run the commands from a WSL2 shell.

```bash
git clone https://github.com/SoumikShield/midpoint-jml-automation.git
cd midpoint-jml-automation

make init        # .env with random secrets, connector download, start, bootstrap (first run ~8-12 min)
make demo        # narrated joiner -> mover -> SoD -> approval -> leave -> leaver -> return
make test-e2e    # the same story as assertions against LDAP, PostgreSQL and Keycloak
make export      # reporting dataset for Power BI in reporting/out/
```

| What | Where | Credentials |
|---|---|---|
| midPoint UI | http://localhost:8080/midpoint | `administrator` / `MP_ADMIN_PASSWORD` from your `.env` |
| Security officer (approver, reviewer) | same | `secops` / `SECOPS_PASSWORD` from your `.env` |
| Keycloak admin console | http://localhost:8180 | `admin` / `KC_ADMIN_PASSWORD` from your `.env` |
| OpenLDAP | `ldap://localhost:1389` (laptop profile only) | `cn=admin,dc=globaltech,dc=example` / `LDAP_ADMIN_PASSWORD` |
| Finance ERP database | no host port | `docker compose exec erp_db psql -U erp_owner -d erp` |

**These credentials are local-only.** `make env` generates a unique random value for every secret on your
machine. Nothing in this repository is a usable password.

Hardened profile (LDAPS with a lab CA, no directory port on the host): `make env HARDENED=1 && make init`.

### Step by step

```bash
make scenario S=01-joiner                     # apply one HR snapshot and print the report
make report                                   # storyline workers: LDAP / ERP / Keycloak state + policy compliance
make report ALL=1                             # every identity
make request U=mtanaka R=ACC                  # SoD: rejected (Mei is Finance Manager)
make request U=psharma R=priv-prod-db-admin   # approval: Priya's line manager, then secops
make run T=erp                                # reconcile one target now: hr | ldap | erp | keycloak
python3 tools/access_model.py 1003            # what access should employee 1003 have, and why
make reset                                    # wipe all containers and data (keeps .env)
```

After the full storyline, `make report` should print something like this (abridged; the last lines summarise all identities):

```
EMP   USERNAME  LIFECYCLE  DEPT   JOB     MGR   LDAP      LDAP GROUPS                                      ERP ROLE              KEYCLOAK ROLES   POLICY
1003  mtanaka   active     FIN    FINMGR  1004  enabled   all-staff, dept-finance                          erp_payment_approver  (none)           yes
1004  lmoreau   archived   FIN    FINMGR  1014  DISABLED  (none)                                           (none) DISABLED       (none) DISABLED  yes
1010  jwilson   active     SALES  SALES   1006  enabled   all-staff, dept-sales                            -                     crm-user         yes
1011  psharma2  active     ENG    SWE     1002  enabled   all-staff, app-git-developers, dept-engineering  -                     jira-user        yes

Identities: 277 active=254 archived=17 suspended=6
Accounts:   LDAP 261  ERP 42  Keycloak 263
Orphans:    LDAP 0  ERP 3  Keycloak 2
Policy:     277/277 identities match the access model (100.0%)
```

### Things to show in the midPoint UI

* **Users → (any HR person) → Assignments**: subtypes `hr-department` / `hr-job` / `hr-team` mark what HR owns
* **Organization structure → Reporting lines**: one team per manager, created from the HR feed
* **Users → Projections**: the directory, ERP and SSO accounts of one person
* **Resources → Finance ERP → Accounts**: the three legacy accounts shown as *unmatched* and disabled
* **Cases / My work items**: the privileged access approval (stage 1 assigned to the line manager)
* **Certification → Campaign definitions → Privileged access review → Create campaign → Start**
* **Audit log viewer**: every change with the channel that caused it (reconciliation, user, …)

---

## Reporting and the IAM dashboard

`make export` writes eleven CSV tables (identities, accounts, entitlements, roles, SoD rules / violations /
blocked requests, provisioning events, approvals, access reviews, snapshot) that cover the seven dashboard
pages: lifecycle, provisioning success, application access, orphan accounts, access reviews, SoD and privileged
access. A **simulated sample** with the same schema is committed in [`reporting/sample/`](reporting/sample),
so the dashboard can be designed before the lab runs. The data model, relationships and suggested DAX
measures are in [docs/reporting.md](docs/reporting.md). `make dashboard-img` renders the one-page overview
shown at the top of this README from either dataset (`DATA=reporting/out` for a live export; needs matplotlib).

---

## Repository layout

```
docker-compose.yml                  OpenLDAP, PostgreSQL (ERP + midPoint repository), Keycloak, midPoint
docker-compose.hardened.yml         overlay: LDAPS with a lab CA, truststore for connectors, no LDAP host port
init/ldap/                          LDAP schema (midPointPerson aux class), overlays, base OUs, ACLs
init/erp/                           ERP schema, application roles, provisioning trigger, legacy accounts
init/keycloak/globaltech-realm.json realm, application roles and clients, least-privilege midPoint client
init/midpoint/resources/hr.csv      initial HR feed (= scenarios/00-baseline.csv)
init/midpoint/post-initial-objects/ all midPoint configuration, imported on first start
  000-007  archetypes               HR Person, Employee, Contractor, LDAP Group (meta-role), Business Role,
                                    Department, Team, Application Role
  100-130  resources                HR (CSV source), LDAP, Finance ERP (DatabaseTable), Keycloak
  200-210  orgs                     GlobalTech Solutions, five departments, Reporting lines
  300-314  directory group roles    birthright, department, infrastructure and privileged groups
  320-322  ERP roles                viewer, AP clerk, payment approver (SoD, one role per person)
  330-335  Keycloak roles           SSO account, Jira, CRM user / manager, HRIS user / admin (approval)
  350-362  business roles           one per HR job code
  400      object template          username, full name, e-mail
  500      secops user              approver and reviewer (password set at bootstrap)
  800-810  certification            manager review and privileged access review
  900-930  tasks                    recompute roles, HR / LDAP / ERP / Keycloak reconciliation, recompute users
scenarios/                          cumulative HR snapshots 00-05 (generated)
connectors/                         Keycloak connector jar (downloaded, SHA-256 pinned, git-ignored)
reporting/sample/                   simulated reporting dataset (same schema as `make export`)
tools/mpctl.py                      CLI: bootstrap, scenarios, reports, role requests (stdlib only)
tools/access_model.py               computes the expected access of any worker from the configuration
tools/reporting.py                  reporting export (live) and simulated sample
tools/render_dashboard.py           dashboard overview image (PNG) from the reporting dataset
tools/generate_hr_data.py           synthetic HR feed and scenarios
tools/mkenv.py, make_certs.sh       secret generation, lab CA and LDAPS certificate
tools/get_connectors.py             connector download with checksum verification
tools/lint_objects.py               schema-aware static checks for midPoint objects
tests/test_offline.py               configuration, data, security and reporting checks (no Docker)
tests/test_targets.py               ERP schema and Keycloak realm contract tests (PostgreSQL, Keycloak)
tests/test_jml_e2e.py               full lifecycle assertions against all three targets
docs/                               design, governance, security, reporting, SailPoint mapping, troubleshooting
docs/img/                           banner and dashboard images used in this README
```

## Documentation

* [docs/jml-design.md](docs/jml-design.md): how each lifecycle event is implemented, with edge cases
* [docs/governance.md](docs/governance.md): SoD, approvals, certifications, reconciliation and orphan handling
* [docs/security.md](docs/security.md): secret handling, the hardened profile, and the limits of a lab
* [docs/reporting.md](docs/reporting.md): reporting data model and the Power BI dashboard pages
* [docs/sailpoint-comparison.md](docs/sailpoint-comparison.md): midPoint ↔ SailPoint IdentityIQ / Identity Security Cloud
* [docs/hosting.md](docs/hosting.md): how to publish the project and (optionally) a live demo
* [docs/troubleshooting.md](docs/troubleshooting.md)

## Testing and CI

| Layer | What it proves | Where it runs |
|---|---|---|
| `make lint` | Well-formed objects, unique OIDs, every reference resolves; in CI every element name is checked against the **midPoint 4.10.5 XSDs** | every push |
| `make test` (49 tests) | HR data is reproducible and consistent (hierarchy, job codes, statuses); the role model gives everyone exactly one valid access set; the Keycloak realm and ERP schema match the midPoint roles; no committed secrets; ports bound to localhost; the reporting sample is current; README links resolve | every push |
| `tests/test_targets.py` (7 tests) | The ERP trigger really creates, grants, revokes, disables and drops PostgreSQL logins as the restricted connector account, and enforces SoD in the database; the Keycloak client can do exactly what the connector needs and cannot escalate | every push, against real PostgreSQL 17 and Keycloak 26 containers |
| `make test-e2e` (24 tests) | The full storyline, drift and orphan remediation, approvals routed to the line manager, and **every worker's real state in all three systems equals the access model** | on `main`, weekly and on demand; the JUnit report, final report and reporting export are uploaded as the `e2e-evidence` artifact |

## Limitations and next steps

* Passwords are not provisioned (HR identities have none). Self-service password reset, a password policy and
  SSO login for the applications themselves are natural extensions.
* Directory rogue accounts are deleted outright to keep the demo crisp; the ERP and Keycloak resources show the
  production-style alternative (disable and review).
* Keycloak runs in development mode (HTTP, embedded database) and the ERP database has no TLS; see
  [docs/security.md](docs/security.md) for the production checklist.
* Pre-hire (create accounts disabled before the start date via `validFrom`), notifications, and role-owner
  certification of birthright roles are on the roadmap.

## Credits

Built on [midPoint](https://github.com/Evolveum/midpoint) by Evolveum and the
[Keycloak connector](https://github.com/openstandia/connector-keycloak) by Nomura Research Institute / OpenStandia
(Apache 2.0, downloaded at build time). The LDAP `midPointPerson` schema and the memberOf overlay LDIF come from
[Evolveum/midpoint-samples](https://github.com/Evolveum/midpoint-samples) (Apache 2.0, see [NOTICE](NOTICE)).
Everything else is released under the [MIT licence](LICENSE). GlobalTech Solutions and all people in the data are fictional.

## Author

Built by **[SoumikShield](https://github.com/SoumikShield)**. I am interested in IAM and identity governance
engineering roles; feedback and questions are welcome through
[GitHub issues](https://github.com/SoumikShield/midpoint-jml-automation/issues).
