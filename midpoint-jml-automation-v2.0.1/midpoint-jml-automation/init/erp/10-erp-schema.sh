#!/usr/bin/env bash
# GlobalTech Finance ERP (PostgreSQL), the second provisioning target.
#
# Runs once, on the first start of the erp_db container (docker-entrypoint-initdb.d).
# Secrets come from the container environment (.env), never from this file.
#
#   erp.app_accounts      the application's user table. midPoint manages it with the bundled
#                         DatabaseTable connector (one row per account, one application role per account).
#   erp_viewer / erp_ap_clerk / erp_payment_approver
#                         real PostgreSQL group roles that carry the application privileges.
#   erp.sync_login_role() trigger that turns every account row into a real PostgreSQL login role:
#                         create / rename / LOGIN or NOLOGIN / GRANT or REVOKE the app role / DROP.
#                         It runs as erp_provisioner (CREATEROLE, no superuser), so the midPoint
#                         connector account itself can only touch the account table.
#   erp.provisioning_log  target-side evidence of every change (used by tests and reporting).
#
# Runs in a subshell so that it behaves the same whether the entrypoint executes or sources it.
(
    set -euo pipefail
    : "${ERP_CONNECTOR_PASSWORD:?ERP_CONNECTOR_PASSWORD must be set (make env)}"
    : "${ERP_REPORTING_PASSWORD:?ERP_REPORTING_PASSWORD must be set (make env)}"
    psql -q -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
         -v connector_password="$ERP_CONNECTOR_PASSWORD" \
         -v reporting_password="$ERP_REPORTING_PASSWORD" \
         -f /docker-entrypoint-initdb.d/sql/erp-schema.sql
)
