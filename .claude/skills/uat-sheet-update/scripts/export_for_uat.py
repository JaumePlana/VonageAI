"""Export a plan for uat-tests, read-only, leaving out schedule custom days that are only for testing.

usage: python export_for_uat.py <account> "<plan>" <out folder> [--drop-custom-day NAME ...]

The export holds Data Connector definitions (credentials): write it to a scratch folder and delete it after use.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
VCCFLOW = ROOT / ".venv" / "Scripts" / "vccflow.exe"

ap = argparse.ArgumentParser()
ap.add_argument("account")
ap.add_argument("plan")
ap.add_argument("out")
ap.add_argument("--drop-custom-day", action="append", default=[], help="custom day name to leave out (repeatable)")
args = ap.parse_args()

r = subprocess.run([str(VCCFLOW), "export-plan", "-a", args.account, args.plan, "--out", args.out],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
if r.returncode != 0:
    print(r.stdout[-2000:], r.stderr[-2000:], sep="\n")
    sys.exit("EXPORT FAILED")
plan_file = Path(args.out) / "plan.json"
doc = json.loads(plan_file.read_text(encoding="utf-8"))
drop = {d.lower() for d in args.drop_custom_day}
for s in (doc.get("requires") or {}).get("schedules") or []:
    days = s.get("customDays") or []
    print(f"SCHEDULE {s.get('name')}: custom days " + (", ".join(f"{d['name']} ({d.get('date')})" for d in days) or "none"))
    gone = [d for d in days if d["name"].lower() in drop]
    if gone:
        s["customDays"] = [d for d in days if d not in gone]
        used = {d.get("dayDefinition") for d in s["customDays"]}
        for d in gone:
            if d.get("dayDefinition") not in used:
                (s.get("dayDefinitions") or {}).pop(d.get("dayDefinition"), None)
        print(f"  LEFT OUT: {', '.join(d['name'] for d in gone)}")
plan_file.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"EXPORTED {args.plan} -> {args.out}")
