"""Save a finished resume into profile/past_resumes/ so future resumes can start from it.

    .venv\\Scripts\\python src\\past_resumes.py add <tex> --company "Acme" --role "Data Science Intern"
                                             --track Data [--notes "..."]
    .venv\\Scripts\\python src\\past_resumes.py list [--company Acme] [--track Data]

Tracks: SWE, ML, Data, Systems, Other.
"""

from __future__ import annotations

import argparse
import csv
import filecmp
import shutil
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "profile" / "past_resumes"
INDEX = FOLDER / "index.csv"
FIELDS = ["company", "role", "track", "date", "filename", "notes"]
TRACKS = ["SWE", "ML", "Data", "Systems", "Other"]


def read_rows() -> list[dict]:
    if not INDEX.exists():
        return []
    with open(INDEX, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_rows(rows: list[dict]) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    with open(INDEX, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in FIELDS} for r in rows)


def add(tex: Path, company: str, role: str, track: str, notes: str) -> int:
    if not tex.exists():
        print(f"File not found: {tex}")
        return 1
    dest = FOLDER / tex.name
    if dest.exists() and not filecmp.cmp(tex, dest, shallow=False):
        dest = FOLDER / f"{tex.stem}_{date.today():%Y%m%d}{tex.suffix}"
    FOLDER.mkdir(parents=True, exist_ok=True)
    shutil.copy2(tex, dest)
    rows = [r for r in read_rows() if r["filename"] != dest.name]
    rows.append({"company": company, "role": role, "track": track, "date": f"{date.today():%Y-%m-%d}",
                 "filename": dest.name, "notes": notes})
    write_rows(rows)
    print(f"Saved profile/past_resumes/{dest.name} and updated index.csv ({len(rows)} resumes).")
    return 0


def list_rows(company: str | None, track: str | None) -> int:
    rows = read_rows()
    if company:
        rows = [r for r in rows if company.lower() in r["company"].lower()]
    if track:
        rows = [r for r in rows if r["track"].lower() == track.lower()]
    for r in rows:
        print(f"{r['date']:<11} {r['track']:<7} {r['company']:<22} {r['role'][:45]:<45} {r['filename']}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("tex", type=Path)
    a.add_argument("--company", required=True)
    a.add_argument("--role", required=True)
    a.add_argument("--track", required=True, choices=TRACKS)
    a.add_argument("--notes", default="")
    l = sub.add_parser("list")
    l.add_argument("--company")
    l.add_argument("--track")
    args = p.parse_args()
    if args.cmd == "add":
        return add(args.tex.resolve(), args.company, args.role, args.track, args.notes)
    return list_rows(args.company, args.track)


if __name__ == "__main__":
    sys.exit(main())
