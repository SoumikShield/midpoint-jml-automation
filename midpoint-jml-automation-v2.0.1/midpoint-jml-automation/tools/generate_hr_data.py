#!/usr/bin/env python3
"""
Generate the synthetic GlobalTech Solutions HR feed and the cumulative JML scenarios.

    python3 tools/generate_hr_data.py            # rewrite init/midpoint/resources/hr.csv and scenarios/*.csv
    python3 tools/generate_hr_data.py --check    # exit 1 if the committed files differ from a fresh run
    python3 tools/generate_hr_data.py --out DIR  # write into another directory (used by the offline tests)

The output is deterministic (fixed seed), so the committed CSVs can always be reproduced.

Population (baseline): about 290 workers in five departments, employees and contractors, a full
employee-to-manager hierarchy (manager_id), and a realistic mix of active, on-leave and terminated
records. Twelve named "storyline" workers (1001-1012) drive the joiner / mover / leaver scenarios
and the end-to-end tests; their rows are fixed and never collide with the generated population.
"""
from __future__ import annotations

import argparse
import csv
import io
import random
import sys
from dataclasses import dataclass, fields
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED = 20261219

COLUMNS = ["employee_id", "first_name", "last_name", "department", "job_code", "job_title",
           "worker_type", "manager_id", "manager_flag", "location", "hire_date", "end_date", "status"]

JOB_TITLES = {
    "DIR": "Department Director",
    "SWE": "Software Engineer",
    "SRE": "Site Reliability Engineer",
    "ENGMGR": "Engineering Manager",
    "ACC": "Accountant",
    "FINANL": "Financial Analyst",
    "FINMGR": "Finance Manager",
    "HRBP": "HR Business Partner",
    "HRMGR": "HR Manager",
    "SALES": "Sales Representative",
    "SALESMGR": "Sales Manager",
    "ITSUP": "IT Support Engineer",
    "SYSADM": "Systems Administrator",
}

LOCATIONS = [("Bengaluru", 35), ("London", 20), ("New York", 20), ("Berlin", 15), ("Singapore", 10)]

# Department plan: managers below the director (job code, count) and the individual-contributor mix.
DEPARTMENTS = {
    "ENG":   {"size": 100, "managers": [("ENGMGR", 5)], "ics": [("SWE", 70), ("SRE", 30)], "contractors": 0.22},
    "FIN":   {"size": 40,  "managers": [("FINMGR", 2)], "ics": [("ACC", 55), ("FINANL", 45)], "contractors": 0.0},
    "HR":    {"size": 25,  "managers": [("HRMGR", 1)],  "ics": [("HRBP", 100)], "contractors": 0.0},
    "SALES": {"size": 70,  "managers": [("SALESMGR", 4)], "ics": [("SALES", 100)], "contractors": 0.10},
    "IT":    {"size": 40,  "managers": [("SYSADM", 2)], "ics": [("ITSUP", 60), ("SYSADM", 40)], "contractors": 0.25},
}

FIRST_NAMES = [
    "Aarav", "Abigail", "Adebayo", "Aditi", "Ahmed", "Akira", "Alejandro", "Alice", "Amara", "Ananya",
    "Andrei", "Anika", "Antonio", "Ayumi", "Beatriz", "Benjamin", "Bilal", "Bruno", "Camila", "Carlos",
    "Chen", "Chiara", "Chinedu", "Clara", "Dmitri", "Diego", "Divya", "Emeka", "Emily", "Emma",
    "Farah", "Fatima", "Felix", "Gabriel", "Grace", "Hamza", "Hana", "Hannah", "Haruto", "Ibrahim",
    "Ines", "Isabel", "Ishaan", "Ivan", "Jakub", "Javier", "Jia", "Joao", "Jonas", "Karan",
    "Kavya", "Kenji", "Kofi", "Laila", "Leon", "Lina", "Luca", "Maja", "Marco", "Maria",
    "Mateo", "Maya", "Meera", "Mohammed", "Nadia", "Naveen", "Nikhil", "Nina", "Noah", "Olga",
    "Oliver", "Paolo", "Pedro", "Rahul", "Riya", "Rohan", "Sakura", "Samuel", "Sana", "Sara",
    "Sebastian", "Shreya", "Siddharth", "Simone", "Sneha", "Sven", "Tanvi", "Thabo", "Valentina", "Vikram",
    "Wei", "Yara", "Yusuf", "Zainab", "Zoe",
]

LAST_NAMES = [
    "Abe", "Acharya", "Adeyemi", "Agarwal", "Alvarez", "Andersen", "Araujo", "Bajwa", "Banerjee", "Bauer",
    "Bianchi", "Bose", "Brennan", "Castro", "Chandra", "Chatterjee", "Chopra", "Costa", "Dasgupta", "Desai",
    "Dubois", "Eze", "Fernandes", "Fischer", "Fontaine", "Fujita", "Gallo", "Garcia", "Ghosh", "Gomez",
    "Gupta", "Hansen", "Hashimoto", "Hoffmann", "Horvat", "Hussain", "Iyer", "Jansen", "Joshi", "Kapoor",
    "Kaur", "Khan", "Kim", "Klein", "Kowalski", "Kruger", "Kumar", "Larsen", "Lee", "Lindqvist",
    "Lopez", "Malik", "Mancini", "Martin", "Menon", "Mishra", "Molina", "Morales", "Mukherjee", "Muller",
    "Murphy", "Nair", "Nakamura", "Nguyen", "Novak", "Nowak", "Obi", "Ogunleye", "Olsen", "Ortiz",
    "Owusu", "Pandey", "Park", "Patel", "Pereira", "Pillai", "Popescu", "Quinn", "Rao", "Reddy",
    "Reyes", "Ricci", "Rodrigues", "Romano", "Saito", "Santos", "Schmidt", "Schulz", "Sen", "Shah",
    "Silva", "Singh", "Sorensen", "Suzuki", "Tan", "Thomas", "Torres", "Tran", "Varga", "Verma",
    "Wagner", "Walsh", "Wang", "Weber", "Wong", "Yadav", "Yamamoto", "Zhang", "Zielinski", "Zimmermann",
]


@dataclass
class Worker:
    employee_id: str
    first_name: str
    last_name: str
    department: str
    job_code: str
    job_title: str
    worker_type: str
    manager_id: str
    manager_flag: str
    location: str
    hire_date: str
    end_date: str
    status: str

    def row(self) -> list[str]:
        return [getattr(self, f.name) for f in fields(self)]


def W(emp, first, last, dept, job, wtype, mgr, flag, loc, hired, status="active", end=""):
    return Worker(str(emp), first, last, dept, job, JOB_TITLES[job], wtype, str(mgr or ""), flag, loc,
                  hired, end, status)


def username_base(first: str, last: str) -> str:
    """Same rule as the midPoint object template: first initial + surname, a-z only, max 8 chars."""
    clean = lambda s: "".join(c for c in s.lower() if "a" <= c <= "z")
    return (clean(first)[:1] + clean(last))[:8]


# --------------------------------------------------------------------------- storyline
# Directors get IDs 1013-1017 so that the storyline managers can report to them.
DIRECTOR_ID = {"ENG": "1013", "FIN": "1014", "HR": "1015", "SALES": "1016", "IT": "1017"}


def storyline() -> list[Worker]:
    return [
        W(1001, "Priya", "Sharma", "ENG", "SWE", "employee", 1002, "N", "Bengaluru", "2021-04-12"),
        W(1002, "Daniel", "Okafor", "ENG", "SRE", "employee", DIRECTOR_ID["ENG"], "Y", "London", "2018-09-03"),
        W(1003, "Mei", "Tanaka", "FIN", "ACC", "employee", 1004, "N", "Singapore", "2020-02-17"),
        W(1004, "Lucas", "Moreau", "FIN", "FINMGR", "employee", DIRECTOR_ID["FIN"], "Y", "London", "2016-06-01"),
        W(1005, "Aisha", "Rahman", "HR", "HRBP", "employee", DIRECTOR_ID["HR"], "Y", "London", "2019-01-07"),
        W(1006, "Tom", "Becker", "SALES", "SALES", "employee", DIRECTOR_ID["SALES"], "Y", "Berlin", "2017-11-20"),
        W(1007, "Sofia", "Rossi", "SALES", "SALES", "employee", 1006, "N", "Berlin", "2022-05-09"),
        W(1008, "Arjun", "Mehta", "IT", "ITSUP", "employee", DIRECTOR_ID["IT"], "Y", "Bengaluru", "2019-08-26"),
        W(1009, "Elena", "Petrova", "ENG", "SWE", "contractor", 1002, "N", "Berlin", "2025-03-03"),
        W(1010, "James", "Wilson", "ENG", "SWE", "employee", 1002, "N", "New York", "2023-01-16"),
    ]


JOINERS = [
    W(1011, "Pooja", "Sharma", "ENG", "SWE", "employee", 1002, "N", "Bengaluru", "2026-12-21"),
    W(1012, "Omar", "Haddad", "ENG", "SRE", "contractor", 1002, "N", "Singapore", "2026-12-21"),
]


# --------------------------------------------------------------------------- population
def generate_population(rng: random.Random, taken_bases: set[str]) -> list[Worker]:
    def pick(weighted):
        items, weights = zip(*weighted)
        return rng.choices(items, weights=weights)[0]

    def new_name() -> tuple[str, str]:
        for _ in range(10_000):
            first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
            base = username_base(first, last)
            if base not in taken_bases:
                taken_bases.add(base)
                return first, last
        raise RuntimeError("name pool exhausted")

    def hire(start=date(2014, 1, 6), end=date(2026, 10, 30)) -> date:
        return start + timedelta(days=rng.randrange((end - start).days))

    story = {w.employee_id: w for w in storyline()}
    workers: list[Worker] = []
    next_id = 1013

    def alloc() -> str:
        nonlocal next_id
        emp = str(next_id)
        next_id += 1
        return emp

    # Directors first, so that their IDs are 1013-1017 (matches DIRECTOR_ID).
    for dept in DEPARTMENTS:
        emp = alloc()
        assert emp == DIRECTOR_ID[dept]
        first, last = new_name()
        workers.append(W(emp, first, last, dept, "DIR", "employee", "", "Y", pick(LOCATIONS),
                         hire(end=date(2019, 12, 31)).isoformat()))

    for dept, plan in DEPARTMENTS.items():
        director = DIRECTOR_ID[dept]
        managers = [w.employee_id for w in story.values() if w.department == dept and w.manager_flag == "Y"]
        for job, count in plan["managers"]:
            for _ in range(count):
                emp = alloc()
                first, last = new_name()
                workers.append(W(emp, first, last, dept, job, "employee", director, "Y", pick(LOCATIONS),
                                 hire(end=date(2022, 12, 31)).isoformat()))
                managers.append(emp)

        existing = sum(1 for w in story.values() if w.department == dept)
        n_ics = plan["size"] - existing - 1 - sum(c for _, c in plan["managers"])
        for i in range(n_ics):
            emp = alloc()
            first, last = new_name()
            contractor = rng.random() < plan["contractors"]
            hired = hire(start=date(2024, 1, 8) if contractor else date(2014, 1, 6))
            roll = rng.random()
            if roll < 0.065:
                status = "terminated"
                end = min(hired + timedelta(days=rng.randrange(120, 1400)), date(2026, 11, 27))
                if end <= hired:
                    end = hired + timedelta(days=30)
                end_date = end.isoformat()
            elif roll < 0.105:
                status, end_date = "leave", ""
            else:
                status, end_date = "active", ""
            workers.append(W(emp, first, last, dept, pick(plan["ics"]),
                             "contractor" if contractor else "employee",
                             managers[i % len(managers)], "N", pick(LOCATIONS), hired.isoformat(),
                             status, end_date))
    return workers


def baseline() -> list[Worker]:
    rng = random.Random(SEED)
    story = storyline()
    taken = {username_base(w.first_name, w.last_name) for w in story + JOINERS}
    population = generate_population(rng, taken)
    return sorted(story + population, key=lambda w: int(w.employee_id))


# --------------------------------------------------------------------------- scenarios (cumulative)
def scenarios() -> dict[str, list[Worker]]:
    def edit(workers, emp, **changes):
        out = []
        for w in workers:
            if w.employee_id == emp:
                d = {f.name: getattr(w, f.name) for f in fields(w)}
                d.update(changes)
                if "job_code" in changes:
                    d["job_title"] = JOB_TITLES[changes["job_code"]]
                w = Worker(**d)
            out.append(w)
        return out

    s00 = baseline()
    s01 = sorted(s00 + JOINERS, key=lambda w: int(w.employee_id))
    # Mover: Mei is promoted (ACC -> FINMGR, now a people manager); James transfers ENG -> SALES and
    # gets a new line manager (Daniel -> Tom).
    s02 = edit(s01, "1003", job_code="FINMGR")
    s02 = edit(s02, "1010", department="SALES", job_code="SALES", manager_id="1006")
    s03 = edit(s02, "1007", status="leave")
    s04 = edit(s03, "1004", status="terminated", end_date="2026-12-31")
    s05 = edit(s04, "1007", status="active")
    return {
        "00-baseline": s00,
        "01-joiner": s01,
        "02-mover": s02,
        "03-leave-of-absence": s03,
        "04-leaver": s04,
        "05-return-from-leave": s05,
    }


def to_csv(workers: list[Worker]) -> str:
    buf = io.StringIO()
    wr = csv.writer(buf, lineterminator="\n")
    wr.writerow(COLUMNS)
    for w in workers:
        wr.writerow(w.row())
    return buf.getvalue()


def render() -> dict[str, str]:
    """Relative path -> file content."""
    files = {f"scenarios/{name}.csv": to_csv(ws) for name, ws in scenarios().items()}
    files["init/midpoint/resources/hr.csv"] = files["scenarios/00-baseline.csv"]
    return files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    files = render()
    if a.check:
        stale = [rel for rel, text in files.items()
                 if not (ROOT / rel).exists() or (ROOT / rel).read_text() != text]
        if stale:
            print("out of date (run: python3 tools/generate_hr_data.py):\n  " + "\n  ".join(stale))
            return 1
        print(f"OK  {len(files)} HR files are up to date")
        return 0
    for rel, text in files.items():
        path = a.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    rows = len(files["scenarios/00-baseline.csv"].splitlines()) - 1
    print(f"wrote {len(files)} files ({rows} workers in the baseline feed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
