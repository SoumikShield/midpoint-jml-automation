# midPoint ↔ SailPoint concept map

The IGA patterns in this lab are product-neutral. This table maps the midPoint implementation to the
equivalent concepts in SailPoint IdentityIQ (IIQ) and SailPoint Identity Security Cloud (ISC, formerly
IdentityNow). It is useful when discussing the project with teams that deliver SailPoint.

| Concern | This lab (midPoint) | SailPoint IdentityIQ | SailPoint ISC |
|---|---|---|---|
| Identity record | User (focus object) | Identity Cube | Identity |
| Authoritative source | HR resource (CSV connector) | Authoritative Application | Authoritative Source + Identity Profile |
| Read accounts from a system | Reconciliation / import task | Account Aggregation | Account Aggregation |
| Re-evaluate policy for identities | Recompute task | Identity Refresh | Identity refresh / processing |
| Attribute mapping and transformation | Inbound / outbound mappings (Groovy) | Identity attribute mappings, Rules (BeanShell) | Identity Profile mappings, Transforms |
| Matching accounts to identities | Correlation (`personalNumber`, `employeeNumber`) | Correlation rules / attributes | Correlation config |
| Username generation | Object template + iteration token | Rule (e.g. in provisioning policy) | Transforms / account create profile |
| Joiner / Mover / Leaver | HR status → `lifecycleState` (active / suspended / archived); mover via mapping ranges | Lifecycle Events (Joiner, Mover, Leaver) launching workflows | Lifecycle states on the Identity Profile + role / access profile assignment criteria |
| Birthright access | Archetype and Org inducements, HR-derived job roles | Birthright / business roles with assignment rules | Roles with membership criteria |
| Role hierarchy | Business role → application roles in LDAP, the ERP database and Keycloak | Business roles → IT roles (entitlement bundles) | Roles → Access Profiles → Entitlements |
| Line manager | HR `manager_id` → team Org with a `manager` relation | Manager correlation (identity attribute `manager`) | Manager correlation on the Identity Profile |
| Meta-role pattern | LDAP Group archetype (order 1 and 2 inducements) | Provisioning policies / IT role profiles | Access Profiles per source |
| Provisioning targets | LDAP (ConnId LDAP), PostgreSQL ERP (DatabaseTable / JDBC), Keycloak (REST connector) | Applications with LDAP, JDBC and Web Services connectors | Sources with LDAP, JDBC and Web Services / SaaS connectors |
| Leaver account handling | `delayedDelete` (disable now, delete after 30 days) | Leaver workflow: disable, then deferred delete | Lifecycle state "inactive" + disable / delete settings |
| SoD | `exclusion` policy constraints with `enforcement` | Role SoD / Entitlement SoD policies | SoD policies |
| Access request + approval | Approval policy rule, two-stage (manager, security) | LCM Access Request + approval workflow | Access Request + approval settings |
| Access review | Certification campaign definitions (manager, privileged) | Certifications (Manager, Targeted, Role composition) | Certification campaigns |
| Revocation from review | Automated remediation | Remediation / revocation provisioning | Remediation |
| Drift and rogue accounts | Reconciliation reactions (`tolerant=false`, `unmatched` → delete in LDAP, disable in ERP / Keycloak) | Aggregation + policy violations / uncorrelated accounts | Uncorrelated accounts, identity refresh |
| Reporting | CSV star schema (`tools/reporting.py`) for Power BI | Reports, Advanced Analytics | Search, Reports, Access Insights |

## How the work transfers

* **Modelling** carries over directly: birthright vs. requested access, source-owned assignments, a
  role-to-entitlement hierarchy, and leaver as a state rather than a script. These are the same design
  decisions made in IIQ or ISC implementations.
* **Mapping logic** in Groovy corresponds to BeanShell rules in IIQ and Transforms in ISC.
* **Testing approach**: asserting end state in the *target system* after each lifecycle event is how
  you would build UAT test packs for a SailPoint rollout.
