# Security

This is a **local lab**. It is built to show sound habits (no committed secrets, least-privilege service
accounts, TLS where it matters, nothing exposed beyond the laptop) but it is not a production deployment.
This page says what is done, how, and what is deliberately left out.

## Secrets

| Rule | How it is implemented |
|---|---|
| No default or demo passwords | `make env` (tools/mkenv.py) writes `.env` from `.env.example`, replacing every `__GENERATE__` with a random 24-character value. Every lab gets its own secrets. |
| Credentials only in `.env` | `docker-compose.yml` uses `${VAR:?run "make env"}` for every secret, so nothing starts without `.env` and there is no fallback value. |
| `.env` is never committed | `.gitignore` covers `.env`, `certs/`, downloaded jars and live exports; CI fails if any of them is tracked; an offline test fails if an old demo secret appears anywhere in the repository. |
| No secrets in configuration objects | Resource passwords are **midPoint constants** (`<const>ldapIdmPassword</const>` etc.) supplied as `MP_SET_midpoint_constants_*` environment variables. midPoint encrypts them when it evaluates the configuration and masks them in its start-up log. An offline test checks that no midPoint object contains `clearValue`. |
| Secrets that live in a target | The LDAP service account is created without a password and `mpctl bootstrap` sets it with `ldappasswd`; the `secops` password is set over the midPoint REST API; the ERP passwords are passed to the database init script as psql variables; the Keycloak client secret is substituted into the realm import by Keycloak itself (`${KC_MIDPOINT_CLIENT_SECRET}`). |

Secrets are applied when the lab is first initialised. To rotate one, change it in the system and in `.env`, or
run `make reset && make init`.

## Least privilege

| Account | Can do | Cannot do |
|---|---|---|
| LDAP `cn=idm,ou=administrators` (midPoint) | Write `ou=people` and `ou=groups` (init/ldap/ldif/300-acl.ldif) | Change the directory configuration or anything else |
| PostgreSQL `midpoint_connector` | SELECT / INSERT / UPDATE / DELETE on `erp.app_accounts` | Create roles, read business data, call the provisioning function (verified by `tests/test_targets.py`) |
| PostgreSQL `erp_provisioner` (trigger owner) | Create login roles and grant the three ERP roles (`ADMIN OPTION, INHERIT FALSE, SET FALSE`) | Log in; it is not a superuser and does not inherit ERP privileges |
| PostgreSQL `erp_reporting` | Read accounts, login-role view and provisioning log | Change anything |
| Keycloak client `midpoint-provisioner` | Users and realm-role mappings in the `globaltech` realm (view/query/manage-users, query-groups, view-realm) | Realm administration, client management, the master realm (verified by `tests/test_targets.py`) |
| midPoint `secops` | End-user role: approve, review | Administer midPoint |

## Network exposure

* Every published port is bound to **127.0.0.1**: midPoint 8080, Keycloak 8180, LDAP 1389 (laptop profile only)
  and phpLDAPadmin 8081 (optional tools profile).
* The ERP database and the midPoint repository publish **no port at all**; tooling uses `docker compose exec`.
* Ports can be moved in `.env` (`MP_HOST_PORT`, `KC_HOST_PORT`, `LDAP_HOST_PORT`).

## Hardened profile

```bash
make env HARDENED=1     # also writes COMPOSE_FILE=docker-compose.yml:docker-compose.hardened.yml and creates certs/
make init
```

* `tools/make_certs.sh` creates a private lab CA and a server certificate for the directory (SAN `ldap`, `localhost`).
* OpenLDAP serves **LDAPS only** (`LDAP_TLS_ENFORCE`, TLS 1.2+) and publishes no host port.
* midPoint connects with `connectionSecurity=ssl` on 636 and validates the certificate and host name. Connectors
  use the JVM default truststore, not midPoint's keystore, so a one-shot `truststore_init` container builds a
  truststore from the JDK's public CAs plus the lab CA and midPoint starts with `-Djavax.net.ssl.trustStore`.
  There is no "allow untrusted certificate" shortcut.
* `mpctl` detects the profile from `COMPOSE_FILE` and runs its LDAP checks over LDAPS as well.

## Known limitations (what production would add)

* **Keycloak in development mode**: HTTP and an embedded H2 database. Production: `kc.sh start` with TLS, a
  hostname, an external PostgreSQL database and the admin console on a separate network.
* **ERP database without TLS** on the internal Docker network. Production: `ssl=on` and `sslmode=verify-full`
  in the JDBC URL.
* **midPoint over HTTP** on localhost. Production: TLS at a reverse proxy, SSO for administrators, MFA.
* **Default midPoint keystore password** (`changeit`) protects the encryption keys in the midPoint home volume.
  Production: change it and back up the keystore separately.
* **Constants appear as `-D` system properties** of the midPoint JVM (visible to anyone who can inspect processes
  inside the container). Production: `MP_SET_..._FILE` with Docker secrets or a vault.
* **HR identities have no passwords** and cannot log in; approvals assigned to line managers are completed by the
  administrator in the demo.
* **Rogue directory accounts are deleted** immediately to keep the demo crisp. Production: start with
  `inactivateResourceObject` and a review queue, as the ERP and Keycloak resources already do.
* **Synthetic data only.** Never load real personal data into this lab.
