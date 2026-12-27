# Troubleshooting

**midPoint takes a long time to start.** The first start initialises the repository and imports about 60
objects. Allow 3-5 minutes, then the first HR reconciliation creates about 275 identities with their accounts
in three systems (another 5-10 minutes). `make logs` shows progress; `mpctl wait` polls until REST answers.

**`required variable ... is missing a value: run "make env"`.** There is no `.env` yet. `make env` creates it
with random secrets.

**Keycloak resource: "connector not found".** The connector jar is missing from `connectors/`. Run
`make connectors` (it verifies the SHA-256), then `docker compose restart midpoint_server`.

**Keycloak or ERP resource test fails after changing `.env`.** Secrets are applied on first initialisation.
Either restore the old values or `make reset && make init`.

**Out of memory or the container restarts.** Give Docker at least 6 GB. Adjust `MP_MEM_MAX` in `.env`.

**Port 8080, 8180 or 1389 already in use.** Set `MP_HOST_PORT`, `KC_HOST_PORT` or `LDAP_HOST_PORT` in `.env`;
`mpctl` follows automatically.

**No groups in `ou=groups`.** The roles were imported before LDAP was reachable. Run `make run T=roles`.

**LDAP resource: "invalid credentials".** The `cn=idm` service account gets its password during bootstrap.
Run `python3 tools/mpctl.py set-passwords`.

**Hardened profile: LDAP resource fails with a certificate error.** Check that `certs/ldap/` exists (`make certs`),
that the `truststore_init` container completed, and that the certificate SAN contains `ldap`.

**Users exist but have no LDAP account.** Check the LDAP resource in the UI: **Resources → Corporate LDAP
→ Test connection**. Then run `make run T=users` to recompute.

**A task "finished" with fatal_error.** In the UI go to **Server tasks → (task) → Operation statistics /
Errors**. The most common cause is a connection problem to LDAP.

**I changed XML in `init/midpoint/post-initial-objects` but nothing happened.** Post-initial objects are
imported once, on first start (midPoint renames them to `.done`). Either import the file in the UI
(**Import object**, overwrite) or `make reset && make init`.

**The image tag doesn't exist.** midPoint changed its Docker tag scheme in 2026. Set `MP_VER` in `.env`
to a published tag, e.g. `4.11-latest` or `latest`.

**Start completely fresh.** `make reset` removes all containers and volumes.

**End-to-end tests fail on a lab that has already run scenarios.** The suite replays the storyline from the
baseline and expects a fresh lab. Run `make reset && make init && make test-e2e` (CI always starts fresh).

**`make` is not available on Windows.** Use a WSL2 shell with Docker Desktop's WSL2 integration, or run the
Python tools directly (`python3 tools/mkenv.py`, `python3 tools/get_connectors.py`, `docker compose up -d`,
`python3 tools/mpctl.py bootstrap`).
