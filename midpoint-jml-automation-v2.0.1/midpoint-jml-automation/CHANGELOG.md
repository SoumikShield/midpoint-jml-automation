# Changelog

## 2.0.1 - 2026-12-21

### Added
* README header for first-time readers: project card, badges, *At a glance*, *Skills demonstrated*, dashboard
  image and an *Author* section.
* `tools/render_dashboard.py` and `make dashboard-img`: one-page dashboard PNG from the reporting dataset
  (sample or live export); `docs/img/banner.png` for the README and the GitHub social preview.
* Offline test that every relative link and image in the README resolves and that no placeholders remain.

### Changed
* README badge and clone URL point to `SoumikShield/midpoint-jml-automation`; `docs/hosting.md` lists the
  repository settings (description, topics, social preview, pin, release).

## 2.0.0 - 2026-12-19

### Added
* **Two non-directory targets.** Finance ERP on PostgreSQL (bundled DatabaseTable connector; a trigger turns
  each account row into a real login role with GRANT / REVOKE, LOGIN / NOLOGIN) and Keycloak SSO (openstandia
  connector 2.0.0, client-credentials service account, realm roles per application).
* **Enterprise-sized HR dataset**: 275 synthetic workers (277 after joiners), 5 departments, 13 job codes,
  contractors, active / leave / terminated, hire and end dates, locations, generated deterministically.
* **Individual line managers** (`manager_id`): team Orgs created on demand; approvals and manager reviews go to
  the direct manager. Manager changes are movers.
* **Onboarding of existing accounts**: legacy ERP and Keycloak accounts are correlated or disabled as orphans.
* **Access model oracle** (`tools/access_model.py`) and an end-to-end test that every worker's real state in all
  three systems matches it.
* **Reporting dataset** for Power BI (`make export`, simulated sample in `reporting/sample/`, `docs/reporting.md`).
* **Target contract tests** against real PostgreSQL and Keycloak containers in CI.
* **Hardened profile**: LDAPS with a lab CA, JVM truststore for connectors, no directory port on the host.
* Codespaces dev container, `docs/security.md`, `docs/hosting.md`.

### Changed
* Company renamed to **GlobalTech Solutions** (directory `dc=globaltech,dc=example`, e-mail `@globaltech.example`).
* Jira, CRM and HRIS access moved from LDAP groups to Keycloak realm roles; ERP access moved from LDAP groups to
  the ERP database.
* All secrets are generated per lab into `.env` (`make env`); no default passwords remain in the repository;
  resource passwords are midPoint constants; every port is bound to 127.0.0.1.
* CI runs the end-to-end suite on `main` and uploads the evidence (JUnit, final report, reporting export).

### Removed
* LDAP roles `app-jira-users`, `app-crm-users`, `app-hris-users`, `app-erp-ap-clerk`, `app-erp-payment-approver`
  (replaced by Keycloak and ERP roles).
* Department-level `manager_flag` mapping (replaced by individual reporting lines).

## 1.0.0
* midPoint 4.11 lab with HR (CSV) → OpenLDAP JML automation, SoD, approvals, certifications, reconciliation.
