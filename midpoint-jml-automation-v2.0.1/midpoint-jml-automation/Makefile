# GlobalTech midPoint JML lab - common commands.  Run `make help`.
# On Windows, run these from a WSL2 shell (Docker Desktop with the WSL2 backend).
SHELL := /bin/bash
PY    ?= python3
MPCTL := $(PY) tools/mpctl.py

.DEFAULT_GOAL := help
.PHONY: help env certs connectors up bootstrap init demo scenario report request run test test-e2e lint \
        hr-data sample-data export dashboard-img ldap-ui logs down reset

help:  ## Show this help
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-12s\033[0m %s\n",$$1,$$2}'

env:   ## Create .env with random secrets (once). HARDENED=1 selects the LDAPS profile
	@$(PY) tools/mkenv.py $(if $(HARDENED),--hardened,)
	@if [ -n "$(HARDENED)" ] || grep -q hardened .env 2>/dev/null; then ./tools/make_certs.sh; fi

certs: ## Create the lab CA and LDAPS certificate (hardened profile)
	./tools/make_certs.sh

connectors:  ## Download non-bundled connectors (Keycloak) and verify their SHA-256
	@$(PY) tools/get_connectors.py

up: env connectors  ## Start OpenLDAP, PostgreSQL (ERP + repository), Keycloak and midPoint
	docker compose up -d
	$(MPCTL) wait

bootstrap:  ## First run: service passwords, LDAP groups, HR import, reconcile LDAP / ERP / Keycloak
	$(MPCTL) bootstrap

init: up bootstrap  ## up + bootstrap

demo:  ## Walk through joiner -> mover -> SoD -> approval -> leave -> leaver -> return
	./tools/demo.sh

scenario:  ## Apply one HR snapshot, e.g. make scenario S=02-mover
	@test -n "$(S)" || (echo "usage: make scenario S=<name from scenarios/>"; exit 1)
	$(MPCTL) scenario $(S)

report:  ## Identity vs. LDAP / ERP / Keycloak report with policy compliance (ALL=1 for every worker)
	$(MPCTL) report $(if $(ALL),--all,)

request:  ## Request a role, e.g. make request U=mtanaka R=ACC  (SoD / approval demo)
	$(MPCTL) request $(U) $(R)

run:  ## Run a task now: make run T=hr|ldap|erp|keycloak|roles|users
	$(MPCTL) run $(T)

export:  ## Export the reporting dataset (CSV) from the running lab to reporting/out
	$(PY) tools/reporting.py export

dashboard-img:  ## Render docs/img/dashboard-overview.png (DATA=reporting/out for a live export; needs matplotlib)
	$(PY) tools/render_dashboard.py $(if $(DATA),--data $(DATA) --out $(DATA)/dashboard-overview.png,)

sample-data:  ## Regenerate the simulated reporting dataset in reporting/sample
	$(PY) tools/reporting.py simulate

hr-data:  ## Regenerate the synthetic HR feed and scenarios (deterministic)
	$(PY) tools/generate_hr_data.py

lint:  ## Static checks of all midPoint objects
	$(PY) tools/lint_objects.py

test:  ## Offline tests (no Docker needed)
	$(PY) -m pytest -q tests/test_offline.py

test-e2e:  ## Full JML end-to-end tests against the running lab
	E2E=1 $(PY) -m pytest -v --junitxml=reports/e2e-junit.xml tests/test_jml_e2e.py

ldap-ui:  ## Start phpLDAPadmin on http://localhost:8081 (laptop profile only)
	docker compose --profile tools up -d ldap_ui

logs:  ## Follow midPoint logs
	docker compose logs -f midpoint_server

down:  ## Stop containers (keep data)
	docker compose --profile tools down

reset:  ## Stop and DELETE all data (fresh lab next time; .env and secrets are kept)
	docker compose --profile tools down -v
