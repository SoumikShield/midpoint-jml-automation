-- GlobalTech Finance ERP: schema, application roles, provisioning trigger, legacy data.
-- Executed by 10-erp-schema.sh with psql variables :connector_password and :reporting_password.
\set ON_ERROR_STOP on

CREATE SCHEMA erp;

-- ----------------------------------------------------------------------------- business data
CREATE TABLE erp.vendor_invoices (
    id          bigserial PRIMARY KEY,
    vendor      text           NOT NULL,
    amount      numeric(12, 2) NOT NULL CHECK (amount > 0),
    status      text           NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'paid')),
    created_by  text           NOT NULL DEFAULT current_user,
    created_at  timestamptz    NOT NULL DEFAULT now()
);

CREATE TABLE erp.payments (
    id          bigserial PRIMARY KEY,
    invoice_id  bigint      NOT NULL REFERENCES erp.vendor_invoices (id),
    approved_by text        NOT NULL DEFAULT current_user,
    approved_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO erp.vendor_invoices (vendor, amount, status, created_by) VALUES
    ('Northwind Traders', 12500.00, 'paid', 'erp_owner'),
    ('Contoso Cloud',      4800.50, 'approved', 'erp_owner'),
    ('Fabrikam Office',     920.00, 'submitted', 'erp_owner');
INSERT INTO erp.payments (invoice_id, approved_by) VALUES (1, 'erp_owner');

-- ----------------------------------------------------------------------------- application roles
-- Segregation of duties is built into the role design: clerks create invoices, approvers release
-- payments, and both can read. midPoint additionally enforces one ERP role per person.
CREATE ROLE erp_viewer           NOLOGIN;
CREATE ROLE erp_ap_clerk         NOLOGIN IN ROLE erp_viewer;
CREATE ROLE erp_payment_approver NOLOGIN IN ROLE erp_viewer;

GRANT USAGE ON SCHEMA erp TO erp_viewer;
GRANT SELECT ON erp.vendor_invoices, erp.payments TO erp_viewer;
GRANT INSERT, UPDATE (vendor, amount, status) ON erp.vendor_invoices TO erp_ap_clerk;
GRANT USAGE ON SEQUENCE erp.vendor_invoices_id_seq TO erp_ap_clerk;
GRANT INSERT ON erp.payments TO erp_payment_approver;
GRANT UPDATE (status) ON erp.vendor_invoices TO erp_payment_approver;
GRANT USAGE ON SEQUENCE erp.payments_id_seq TO erp_payment_approver;

-- ----------------------------------------------------------------------------- account administration
-- The application's own user table. midPoint owns the rows; the trigger below owns the login roles.
CREATE TABLE erp.app_accounts (
    username        text PRIMARY KEY CHECK (username ~ '^[a-z][a-z0-9_]{0,62}$'),
    full_name       text,
    email           text,
    employee_number text UNIQUE,
    department      text,
    app_role        text CHECK (app_role IN ('erp_viewer', 'erp_ap_clerk', 'erp_payment_approver')),
    account_status  text NOT NULL DEFAULT 'enabled' CHECK (account_status IN ('enabled', 'disabled')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE erp.app_accounts IS 'ERP user administration. Managed by midPoint (DatabaseTable connector).';

CREATE TABLE erp.provisioning_log (
    id         bigserial PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    operation  text        NOT NULL,
    username   text        NOT NULL,
    detail     text,
    actor      text        NOT NULL DEFAULT session_user
);
COMMENT ON TABLE erp.provisioning_log IS 'Every change applied to ERP login roles (target-side audit trail).';

-- Owner of the provisioning trigger: may create and manage login roles, nothing else.
CREATE ROLE erp_provisioner NOLOGIN CREATEROLE;
GRANT erp_viewer, erp_ap_clerk, erp_payment_approver TO erp_provisioner WITH ADMIN OPTION, INHERIT FALSE, SET FALSE;
GRANT USAGE ON SCHEMA erp TO erp_provisioner;
GRANT INSERT ON erp.provisioning_log TO erp_provisioner;
GRANT USAGE ON SEQUENCE erp.provisioning_log_id_seq TO erp_provisioner;

CREATE FUNCTION erp.touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$;

CREATE FUNCTION erp.sync_login_role() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    app_roles CONSTANT text[] := ARRAY['erp_viewer', 'erp_ap_clerk', 'erp_payment_approver'];
    r         text;
    is_member boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = OLD.username) THEN
            EXECUTE format('DROP ROLE %I', OLD.username);
        END IF;
        INSERT INTO erp.provisioning_log (operation, username, detail) VALUES ('DROP_LOGIN', OLD.username, 'account deleted');
        RETURN OLD;
    END IF;

    IF TG_OP = 'UPDATE' AND NEW.username IS DISTINCT FROM OLD.username
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = OLD.username) THEN
        EXECUTE format('ALTER ROLE %I RENAME TO %I', OLD.username, NEW.username);
        INSERT INTO erp.provisioning_log (operation, username, detail) VALUES ('RENAME_LOGIN', NEW.username, 'was ' || OLD.username);
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = NEW.username) THEN
        -- No password: people authenticate through SSO / certificates in a real deployment.
        EXECUTE format('CREATE ROLE %I NOLOGIN', NEW.username);
        INSERT INTO erp.provisioning_log (operation, username, detail) VALUES ('CREATE_LOGIN', NEW.username, NULL);
    END IF;

    IF TG_OP = 'INSERT' OR NEW.account_status IS DISTINCT FROM OLD.account_status THEN
        IF NEW.account_status = 'enabled' THEN
            EXECUTE format('ALTER ROLE %I LOGIN', NEW.username);
            INSERT INTO erp.provisioning_log (operation, username, detail) VALUES ('ENABLE_LOGIN', NEW.username, NULL);
        ELSE
            EXECUTE format('ALTER ROLE %I NOLOGIN', NEW.username);
            INSERT INTO erp.provisioning_log (operation, username, detail) VALUES ('DISABLE_LOGIN', NEW.username, NULL);
        END IF;
    END IF;

    -- Exactly the role in app_role, nothing else. A disabled account keeps its role (leave of absence);
    -- midPoint clears app_role when the access itself is revoked.
    FOREACH r IN ARRAY app_roles LOOP
        SELECT EXISTS (SELECT 1 FROM pg_auth_members m
                         JOIN pg_roles g ON g.oid = m.roleid
                         JOIN pg_roles u ON u.oid = m.member
                        WHERE g.rolname = r AND u.rolname = NEW.username) INTO is_member;
        IF r = NEW.app_role AND NOT is_member THEN
            EXECUTE format('GRANT %I TO %I', r, NEW.username);
            INSERT INTO erp.provisioning_log (operation, username, detail) VALUES ('GRANT_ROLE', NEW.username, r);
        ELSIF r IS DISTINCT FROM NEW.app_role AND is_member THEN
            EXECUTE format('REVOKE %I FROM %I', r, NEW.username);
            INSERT INTO erp.provisioning_log (operation, username, detail) VALUES ('REVOKE_ROLE', NEW.username, r);
        END IF;
    END LOOP;
    RETURN NEW;
END $$;

ALTER FUNCTION erp.sync_login_role() OWNER TO erp_provisioner;
REVOKE ALL ON FUNCTION erp.sync_login_role() FROM PUBLIC;
REVOKE ALL ON FUNCTION erp.touch_updated_at() FROM PUBLIC;

CREATE TRIGGER app_accounts_touch BEFORE UPDATE ON erp.app_accounts
    FOR EACH ROW EXECUTE FUNCTION erp.touch_updated_at();
CREATE TRIGGER app_accounts_sync AFTER INSERT OR UPDATE OR DELETE ON erp.app_accounts
    FOR EACH ROW EXECUTE FUNCTION erp.sync_login_role();

-- ----------------------------------------------------------------------------- service accounts
-- midPoint connector: read/write the account table only (it cannot create roles itself).
CREATE ROLE midpoint_connector LOGIN PASSWORD :'connector_password';
ALTER ROLE midpoint_connector SET search_path = erp;
GRANT CONNECT ON DATABASE erp TO midpoint_connector;
GRANT USAGE ON SCHEMA erp TO midpoint_connector;
GRANT SELECT, INSERT, UPDATE, DELETE ON erp.app_accounts TO midpoint_connector;

-- Read-only reporting account (tests, Power BI): accounts, login roles and the audit trail.
CREATE ROLE erp_reporting LOGIN PASSWORD :'reporting_password';
GRANT CONNECT ON DATABASE erp TO erp_reporting;
GRANT USAGE ON SCHEMA erp TO erp_reporting;
GRANT SELECT ON erp.app_accounts, erp.provisioning_log TO erp_reporting;

CREATE VIEW erp.v_login_roles AS
SELECT u.rolname                                   AS username,
       u.rolcanlogin                               AS can_login,
       coalesce(string_agg(g.rolname, ',' ORDER BY g.rolname), '') AS granted_roles,
       a.username IS NOT NULL                      AS has_account_row
  FROM pg_roles u
  LEFT JOIN pg_auth_members m ON m.member = u.oid
  LEFT JOIN pg_roles g ON g.oid = m.roleid AND g.rolname LIKE 'erp\_%'
  LEFT JOIN erp.app_accounts a ON a.username = u.rolname
 WHERE u.rolname NOT LIKE 'erp\_%'
   AND (a.username IS NOT NULL
        OR u.oid IN (SELECT member FROM pg_auth_members
                      WHERE roleid IN (SELECT oid FROM pg_roles WHERE rolname LIKE 'erp\_%')))
 GROUP BY u.rolname, u.rolcanlogin, a.username;
COMMENT ON VIEW erp.v_login_roles IS 'Database-level view of ERP logins: detects login roles that bypassed the account table.';
GRANT SELECT ON erp.v_login_roles TO erp_reporting;

-- ----------------------------------------------------------------------------- legacy accounts
-- Accounts that existed before IGA onboarding. None belongs to an HR identity, so the first ERP
-- reconciliation reports them as orphans and disables them (they stay for review, not deleted).
INSERT INTO erp.app_accounts (username, full_name, email, employee_number, department, app_role) VALUES
    ('legacy_admin',   'ERP Legacy Administrator', NULL,                           NULL, 'FIN', 'erp_payment_approver'),
    ('tmp_audit_2024', 'External Auditor 2024',    'audit@kpmg-partner.example',   NULL, 'FIN', 'erp_viewer'),
    ('svc_reporting',  'Reporting service (old)',  NULL,                           NULL, NULL,  'erp_viewer');
