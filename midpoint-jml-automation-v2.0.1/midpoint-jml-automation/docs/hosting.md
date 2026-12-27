# Publishing the project

The lab needs about 6 GB of RAM and five containers, so most people who look at a portfolio will not run it.
Make the evidence visible without them having to, and keep any live instance private.

## Recommended setup

| What | Where | Why |
|---|---|---|
| Code, docs, diagrams | **Public GitHub repository** | Mermaid diagrams render on GitHub; reviewers can read the configuration directly |
| Proof that it runs | **GitHub Actions** (`ci.yml`) | Every push runs lint, 49 offline tests and the PostgreSQL / Keycloak contract tests; `main` runs the full end-to-end suite and uploads `e2e-evidence` (JUnit report, final state report, reporting export). The badge in the README links to it |
| Versioned result | **GitHub Release** (for example `v1.0`) | Attach the `e2e-evidence` zip of a green run and the dashboard PDF to the release |
| Dashboard | **`docs/img/dashboard-overview.png`** (`make dashboard-img`), plus Power BI screenshots, a PDF in `docs/img/` and the `.pbix` in `reporting/powerbi/` | Works for everyone. Build it on `reporting/sample/` or a live export; the data is synthetic |
| Interactive dashboard (optional) | Power BI service **Publish to web** | Needs a work or school Power BI account and a tenant that allows it; the report becomes public, which is acceptable only because the data is synthetic |
| Walkthrough | **3-5 minute screen recording** (YouTube unlisted or Loom), linked at the top of the README | The fastest way for a reviewer to see joiner, mover, leaver, approval, orphan handling and the dashboard |
| Try it yourself | **GitHub Codespaces** (`.devcontainer/`) | "Code → Codespaces → Create" on a 4-core / 16 GB machine, then `make init`. Ports stay private to the codespace owner |

The README badge and clone URL point to `github.com/SoumikShield/midpoint-jml-automation`. If you fork or rename
the repository, update them (`sed -i 's#SoumikShield/midpoint-jml-automation#<user>/<repo>#g' README.md`).

Before sharing the link: push, open **Actions** and run the `ci` workflow once (or push to `main`), and check
that the end-to-end job is green. Then, in the repository settings:

* **About** (gear icon on the repository page): description, website (the walkthrough video), and the topics
  `iam`, `iga`, `identity-governance`, `identity-management`, `midpoint`, `sailpoint`, `keycloak`, `ldap`,
  `provisioning`, `rbac`, `docker`, `github-actions`.
* **Settings → General → Social preview**: upload `docs/img/banner.png` (1280 × 640), so links shared on
  LinkedIn and chat apps show the architecture card.
* **Pin** the repository on your profile, and attach the `e2e-evidence` zip of the green run to a release.

## A live instance (only if you really need one)

A permanently running lab costs money and puts an identity-management admin UI on the internet. If you want one
for an interview:

* a small x86_64 VM with 8 GB RAM (check that every image in `docker-compose.yml` supports the VM's CPU architecture),
* `make env HARDENED=1 && make init`, so the directory is LDAPS-only and nothing listens on a public interface,
* access through a tunnel with identity checks in front (for example Cloudflare Tunnel with Cloudflare Access,
  or Tailscale), never by opening ports 8080 / 8180,
* start it before the interview, `make reset` afterwards, and destroy the VM when you no longer need it.

Never publish `.env`, `certs/`, or a live export taken from anything other than this synthetic dataset.
