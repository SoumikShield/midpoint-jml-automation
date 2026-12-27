#!/usr/bin/env python3
"""Render a one-page IAM dashboard overview (PNG) from the reporting dataset.

    python3 tools/render_dashboard.py                              # reporting/sample -> docs/img/dashboard-overview.png
    python3 tools/render_dashboard.py --data reporting/out --out reporting/out/dashboard.png

It reads the same CSV star schema as the Power BI report (see docs/reporting.md), so it works on the
simulated sample and on a live `make export`. The source (simulated / live) is printed on the image.
Needs matplotlib (`pip install matplotlib`); everything else is the standard library.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Validated default categorical slots (light surface), chart ink and gridlines.
S1, S2, S3 = "#257de0", "#f47230", "#00b894"
INK, INK2, GRID, AXIS, SURFACE, PAGE = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#ffffff", "#f9f9f9"
DEPT_NAMES = {"ENG": "Engineering", "SALES": "Sales", "FIN": "Finance", "IT": "IT", "HR": "HR"}


def read(data: Path, name: str) -> list[dict]:
    with open(data / f"{name}.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def truthy(v: str) -> bool:
    return str(v).strip().lower() in {"true", "1", "yes"}


def compute(data: Path) -> dict:
    ids, accts = read(data, "identities"), read(data, "accounts")
    ents, events = read(data, "entitlements"), read(data, "provisioning_events")
    reviews, sod_v = read(data, "access_reviews"), read(data, "sod_violations")
    sod_b, snap = read(data, "sod_blocked_requests"), read(data, "snapshot")

    lifecycle = defaultdict(Counter)
    for r in ids:
        lifecycle[r["department"]][r["lifecycle_state"]] += 1

    acct = defaultdict(Counter)
    for r in accts:
        key = "orphan" if truthy(r["is_orphan"]) else ("enabled" if r["status"] == "enabled" else "disabled")
        acct[r["system"]][key] += 1

    origin = defaultdict(Counter)
    for r in ents:
        origin[r["system"]][r["origin"]] += 1

    ok = sum(1 for e in events if e["status"] == "success")
    decided = sum(1 for r in reviews if r["decision"] != "pending")
    return {
        "source": (snap[0].get("source") if snap else "unknown") or "unknown",
        "generated": (snap[0].get("generated_at", "")[:10] if snap else ""),
        "identities": len(ids),
        "compliant": sum(1 for r in ids if truthy(r["policy_compliant"])),
        "events": len(events), "events_ok": ok,
        "orphans": sum(1 for r in accts if truthy(r["is_orphan"])),
        "orphans_enabled": sum(1 for r in accts if truthy(r["is_orphan"]) and r["status"] == "enabled"),
        "sod_violations": len(sod_v), "sod_blocked": len(sod_b),
        "reviews": len(reviews), "reviews_decided": decided,
        "decisions": Counter(r["decision"] for r in reviews),
        "lifecycle": lifecycle, "accounts": acct, "origin": origin,
    }


def style_axis(ax, title: str, subtitle: str) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=10, length=0)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.set_title(title, loc="left", fontsize=13, color=INK, fontweight="bold", pad=40)
    ax.text(0, 1.115, subtitle, transform=ax.transAxes, fontsize=9.5, color=INK2, va="bottom")


def stacked(ax, labels, series, colors, names):
    left = [0] * len(labels)
    for vals, color, name in zip(series, colors, names):
        ax.barh(labels, vals, left=left, color=color, edgecolor=SURFACE, linewidth=2, height=0.62, label=name)
        left = [a + b for a, b in zip(left, vals)]
    for y, total in enumerate(left):
        ax.text(total + max(left) * 0.01, y, f"{total}", va="center", fontsize=10, color=INK)
    ax.set_xlim(0, max(left) * 1.12)
    ax.invert_yaxis()
    ax.legend(loc="lower left", frameon=False, fontsize=9.5, labelcolor=INK2, ncol=len(names),
              bbox_to_anchor=(-0.01, 0.995), handlelength=1.0, borderaxespad=0.2, columnspacing=1.4)


def render(m: dict, out: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.family"] = "DejaVu Sans"
    fig = plt.figure(figsize=(16, 10), dpi=110, facecolor=PAGE)
    fig.text(0.04, 0.955, "GlobalTech Solutions: IAM dashboard overview", fontsize=20, fontweight="bold", color=INK)
    src = "SIMULATED sample dataset" if m["source"] == "simulated" else f"{m['source']} export"
    fig.text(0.04, 0.925, f"midPoint JML lab  ·  {src}  ·  {m['generated']}  ·  all people are fictional",
             fontsize=11, color=INK2)

    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"
    kpis = [
        ("Identities", f"{m['identities']}", "from the HR feed"),
        ("Policy compliance", pct(m["compliant"], m["identities"]), "match the access model"),
        ("Provisioning success", pct(m["events_ok"], m["events"]), f"{m['events_ok']} of {m['events']} operations"),
        ("Orphan accounts", f"{m['orphans']}", f"{m['orphans_enabled']} still enabled"),
        ("SoD violations", f"{m['sod_violations']}", f"{m['sod_blocked']} request{'' if m['sod_blocked'] == 1 else 's'} blocked"),
        ("Review completion", pct(m["reviews_decided"], m["reviews"]), f"{m['reviews_decided']} of {m['reviews']} items decided"),
    ]
    w, gap, x0 = 0.145, 0.0084, 0.04
    for k, (label, value, note) in enumerate(kpis):
        ax = fig.add_axes([x0 + k * (w + gap), 0.75, w, 0.135])
        ax.set_xticks([]); ax.set_yticks([])
        ax.set_facecolor(SURFACE)
        for s in ax.spines.values():
            s.set_color("#e2e2e2")
        ax.text(0.08, 0.74, label, fontsize=11, color=INK2, transform=ax.transAxes)
        ax.text(0.08, 0.34, value, fontsize=26, color=INK, fontweight="bold", transform=ax.transAxes)
        ax.text(0.08, 0.12, note, fontsize=8.8, color=INK2, transform=ax.transAxes)

    depts = sorted(m["lifecycle"], key=lambda d: -sum(m["lifecycle"][d].values()))
    ax = fig.add_axes([0.11, 0.40, 0.36, 0.23])
    style_axis(ax, "Identity lifecycle by department", "Identities per lifecycle state")
    stacked(ax, [DEPT_NAMES.get(d, d) for d in depts],
            [[m["lifecycle"][d][s] for d in depts] for s in ("active", "suspended", "archived")],
            [S1, S2, S3], ["Active", "Suspended (leave)", "Archived (leaver)"])

    systems = ["LDAP", "Keycloak", "ERP"]
    ax = fig.add_axes([0.60, 0.40, 0.36, 0.23])
    style_axis(ax, "Accounts in target systems", "Managed accounts and orphans (orphans are disabled for review)")
    stacked(ax, systems, [[m["accounts"][s][k] for s in systems] for k in ("enabled", "disabled", "orphan")],
            [S1, S2, S3], ["Enabled", "Disabled (leaver / leave)", "Orphan"])

    ax = fig.add_axes([0.11, 0.06, 0.36, 0.21])
    style_axis(ax, "Why people have access", "Entitlements per system by origin")
    stacked(ax, systems, [[m["origin"][s][k] for s in systems] for k in ("birthright", "job", "unmanaged")],
            [S1, S2, S3], ["Birthright", "Job role", "Unmanaged (orphan)"])

    order = ["accept", "revoke", "pending"]
    vals = [m["decisions"].get(d, 0) for d in order]
    ax = fig.add_axes([0.60, 0.06, 0.36, 0.21])
    style_axis(ax, "Privileged access review", "Reviewer decisions in the current campaign")
    ax.barh([d.capitalize() for d in order], vals, color=S1, edgecolor=SURFACE, linewidth=2, height=0.62)
    for y, v in enumerate(vals):
        ax.text(v + max(vals) * 0.01, y, f"{v}", va="center", fontsize=10, color=INK)
    ax.set_xlim(0, max(vals) * 1.12)
    ax.invert_yaxis()

    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor=PAGE)
    print(f"wrote {out}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data", type=Path, default=ROOT / "reporting" / "sample")
    p.add_argument("--out", type=Path, default=ROOT / "docs" / "img" / "dashboard-overview.png")
    a = p.parse_args()
    render(compute(a.data), a.out)


if __name__ == "__main__":
    main()
