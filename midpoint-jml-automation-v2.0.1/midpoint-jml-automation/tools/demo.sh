#!/usr/bin/env bash
# Narrated JML walkthrough: applies each HR snapshot and shows the resulting state in LDAP, the ERP
# database and Keycloak (storyline workers; `make report ALL=1` lists everyone).
set -euo pipefail
cd "$(dirname "$0")/.."
MPCTL="${PY:-python3} tools/mpctl.py"

step() {
  echo
  echo "=================================================================================="
  echo " $1"
  echo "=================================================================================="
  echo "$2" | fold -s -w 82
  echo
}
pause() { [[ "${NONINTERACTIVE:-}" == "1" ]] || read -rp $'\n[enter] to continue ' _; }

step "0. BASELINE" "About 275 GlobalTech workers from HR. Each active worker gets a username, e-mail, a directory account with birthright groups, an SSO account in Keycloak and the application access of their job (Git, Jira, CRM, HRIS realm roles, ERP database roles). Workers on leave are disabled; people terminated before onboarding get nothing. Pre-existing ERP and Keycloak accounts were onboarded: orphans disabled, Tom Becker's excess HRIS admin role removed."
$MPCTL scenario 00-baseline; pause

step "1. JOINER" "Pooja Sharma (SWE) and contractor Omar Haddad (SRE) are hired, both reporting to Daniel Okafor. Pooja collides with Priya Sharma's username and becomes psharma2. Omar gets contractor birthright plus production access via the SRE job role."
$MPCTL scenario 01-joiner; pause

step "2. MOVER" "Mei is promoted Accountant -> Finance Manager: in the ERP database her login role loses erp_ap_clerk and gains erp_payment_approver in ONE operation, so the toxic combination never exists. James transfers Engineering -> Sales: Git and Jira access go, CRM comes, and his line manager changes from Daniel to Tom."
$MPCTL scenario 02-mover; pause

step "2b. SEGREGATION OF DUTIES" "Someone requests the Accountant job role for Mei, who is now Finance Manager. Policy blocks the request."
$MPCTL request mtanaka ACC || true; pause

step "2c. PRIVILEGED ACCESS REQUEST" "Production DB admin is requested for Priya. It is not granted until her line manager (Daniel, from the HR manager_id column) AND the security officer approve. Stage 1 is assigned to Daniel; HR identities have no midPoint password, so complete it as administrator (Cases > All work items), then stage 2 as secops (My work items).."
$MPCTL request psharma priv-prod-db-admin || true; pause

step "3. LEAVE OF ABSENCE" "Sofia goes on leave: identity suspended, directory and SSO accounts disabled, access kept for a fast return."
$MPCTL scenario 03-leave-of-absence; pause

step "4. LEAVER" "Lucas is terminated: every account is disabled immediately and stripped of its access. In the ERP database his PostgreSQL login loses LOGIN and its role. Accounts are deleted automatically after 30 days."
$MPCTL scenario 04-leaver; pause

step "5. RETURN FROM LEAVE" "Sofia returns: accounts re-enabled with exactly the access she had."
$MPCTL scenario 05-return-from-leave

echo
echo "Next: 'make test-e2e' for the asserted version of this story (including drift and orphan remediation"
echo "in all three targets), and 'make export' for the Power BI dataset."
