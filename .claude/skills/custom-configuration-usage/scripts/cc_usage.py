"""Where Custom Configurations are read, from a scan by data-source-usage's scan_applets.py (offline, read-only).

Usage (from the project root):
    python cc_usage.py <account> "Name 1" "Name 2"   exact names (letter case ignored, spellings that differ are flagged)
    python cc_usage.py <account> --like "text"        every Custom Configuration whose name contains the text
    python cc_usage.py <account> --all                one line per Custom Configuration, then the problems

Vonage sets Custom Configurations and their values up on request; plans only read them, as #(Name), mostly
in Data Connector definitions (URL, headers, body). Their values are not in the scan and are never shown.
The definitions hold credentials: this script prints where a reference is (the field, and in a definition
the XML element and header name), never the text around it.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
REFERENCE = re.compile(r"#\(([^()]*)\)")
TAG = re.compile(r"<(/?)([A-Za-z_][\w.:-]*)((?:\s+[\w:.-]+\s*=\s*\"[^\"]*\")*)\s*/?>")
NAME_ATTRIBUTE = re.compile(r"\b(?:name|key)\s*=\s*\"([^\"]*)\"", re.I)
FORM_KEY = re.compile(r"([\w.\[\]-]{1,60})=$")  # client_id=#(Name) in a form-encoded body
JSON_KEY = re.compile(r"\"([^\"\\]{1,60})\"\s*:\s*\"?[^\"{}\[\],]*$")


def _ds_usage():
    """The data-source-usage helpers (scan loading, links between applets, the scan's structure)."""
    path = ROOT / ".claude/skills/data-source-usage/scripts/ds_usage.py"
    spec = importlib.util.spec_from_file_location("ds_usage", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ds = _ds_usage()


def show(name: str) -> str:
    return f'"{name}"'


def norm(name: str) -> str:
    return " ".join(name.split()).lower()


def where_in_text(text: str, start: int) -> str:
    """The open XML elements at a position (e.g. "<Header name=Authorization>"), and a JSON key if the
    reference is a JSON value. Names only, never values."""
    stack: list[str] = []
    for m in TAG.finditer(text, 0, start):
        closing, tag, attrs = m.groups()
        if m.group(0).endswith("/>"):
            continue
        if closing:
            while stack and stack.pop().split(" ")[0] != tag:
                pass
        else:
            named = NAME_ATTRIBUTE.search(attrs or "")
            stack.append(f"{tag} {named.group(1)}" if named else tag)
    place = " > ".join(f"<{s}>" for s in stack[-2:])
    after_tag = text[:start].rsplit(">", 1)[-1]
    key = JSON_KEY.search(after_tag[-300:])
    if key:
        place += f' JSON key "{key.group(1)}"'
    elif form := FORM_KEY.search(after_tag[-61:]):
        place += f" parameter {form.group(1)}"
    return place or "(top level)"


def references(applet: dict) -> list[dict]:
    """Every #(Name) of the applet: {name, field, place}."""
    body = {k: v for k, v in applet.items() if k in ("state", "dc", "form")}
    found = []
    for path, v in ds.walk(body):
        if not isinstance(v, str) or ds.DROPDOWNS.search(path) or "CustomAccountConfigs" in path:
            continue
        for m in REFERENCE.finditer(v):
            field = ds.field(path)
            place = where_in_text(v, m.start()) if "<" in v else ""
            found.append({"name": m.group(1), "field": field, "place": place})
    return found


def account_list(plans: list[dict]) -> list[str] | None:
    """The account's Custom Configuration names, as the Data Connector editor lists them."""
    for p in plans:
        for a in p["applets"]:
            names = ((a.get("dc") or {}).get("model") or {}).get("CustomAccountConfigs")
            if isinstance(names, list):
                return [n for n in names if isinstance(n, str)]
    return None


def main() -> int:
    os.chdir(ROOT)
    ap = argparse.ArgumentParser()
    ap.add_argument("account")
    ap.add_argument("names", nargs="*")
    ap.add_argument("--like", action="append", default=[], help="name contains this text (repeatable)")
    ap.add_argument("--all", action="store_true", help="every Custom Configuration")
    args = ap.parse_args()
    if not (args.names or args.like or args.all):
        ap.error("give names, --like or --all")

    manifest, plans = ds.load_scan(args.account)
    unreadable = [(p["plan"]["interactionPlanName"], a["listing"]["name"]) for p in plans
                  for a in p["applets"] if "formError" in a]
    status = "complete" if manifest.get("finished") else "INCOMPLETE (scan did not finish)"
    print(f"SCAN: {args.account}, {len(plans)}/{manifest.get('plans')} plans, {status}, "
          f"started {manifest.get('started')}, finished {manifest.get('finished')}")
    print(f"APPLETS: {sum(len(p['applets']) for p in plans)}, unreadable: {len(unreadable)}")
    for pn, an in unreadable:
        print(f"  UNREADABLE: {pn} | {an}")
    configured = account_list(plans)
    if configured is None:
        print("ACCOUNT LIST: unknown (no Data Connector in the scan)")
    else:
        print(f"ACCOUNT LIST: {len(configured)} Custom Configurations: {', '.join(show(n) for n in sorted(configured, key=str.lower))}")
    known = {n.lower() for n in configured or []}
    known_norm = {norm(n) for n in configured or []}

    exact = {n.lower() for n in args.names}
    trimmed = {norm(n) for n in args.names}
    likes = [s.lower() for s in args.like]

    def match(name: str) -> bool:
        n = name.lower()
        return args.all or n in exact or norm(n) in trimmed or any(s in n for s in likes)

    rows = defaultdict(list)  # name (lower case) -> rows
    spellings = defaultdict(set)
    for p in plans:
        pn = p["plan"]["interactionPlanName"]
        for a in p["applets"]:
            hits = [r for r in references(a) if match(r["name"])]
            if not hits:
                continue
            prev, nxt = ([], []) if args.all else ds.links(p["applets"], a)
            for r in hits:
                spellings[r["name"].lower()].add(r["name"])
                rows[r["name"].lower()].append({**r, "plan": pn, "applet": a["listing"]["name"],
                                                "type": a["listing"]["appletType"], "from": prev, "next": nxt})

    def label(key: str) -> str:
        return " / ".join(show(n) for n in sorted(spellings[key]))

    def problems(key: str) -> list[str]:
        out = []
        names = spellings[key]
        if len(names) > 1:
            out.append("written with different letter case in different places")
        if configured is not None and key not in known:
            out.append("NOT IN THE ACCOUNT'S LIST" + (" (the same but for spaces is)" if norm(key) in known_norm else
                                                      ": the plans read a Custom Configuration that doesn't exist"))
        elif configured is not None and not any(n in configured for n in names):
            out.append("the account's list writes it with other letter case: "
                       + ", ".join(show(n) for n in configured if n.lower() == key))
        if any(n != n.strip() or re.search(r"\S\s{2,}\S", n) for n in names):
            out.append("leading, trailing or double spaces in the name")
        return out

    if args.all:
        print("\nCUSTOM CONFIGURATION | read by applets | plans | fields")
        for key in sorted(rows, key=lambda k: (norm(k), k)):
            rs = rows[key]
            fields = sorted({r["field"] + (f" {r['place']}" if r["place"] else "") for r in rs})
            flag = "".join(f"  >> {x}" for x in problems(key))
            print(f"{label(key)} | {len({(r['plan'], r['applet']) for r in rs})} | {len({r['plan'] for r in rs})} | "
                  f"{'; '.join(fields)}{flag}")
        if configured is not None:
            unused = [n for n in sorted(configured, key=str.lower) if n.lower() not in rows]
            print(f"\nIN THE ACCOUNT BUT NO APPLET READS THEM ({len(unused)} of {len(configured)}):")
            for n in unused:
                print("  " + show(n))
        return 0

    for n in sorted(args.names, key=str.lower):
        if not any(norm(k) == norm(n) for k in rows):
            where = "" if configured is None else (
                ": it is in the account's list, unused by the plans" if n.lower() in known
                else ": it isn't in the account's list either")
            print(f"\nNOT FOUND: no applet reads {show(n)}{where}")
    for key in sorted(rows, key=lambda k: (norm(k), k)):
        rs = rows[key]
        print(f"\n=== {label(key)}")
        for x in problems(key):
            print(f"  >> {x}")
        if key not in exact and norm(key) in trimmed:
            print(f"  >> differs from the requested name only by spaces")
        applets = {(r["plan"], r["applet"]) for r in rs}
        print(f"--- READ: {len(applets)} applets in {len({r['plan'] for r in rs})} plans")
        merged: dict[tuple, list[str]] = defaultdict(list)
        first: dict[tuple, dict] = {}
        for r in rs:
            k = (r["plan"], r["applet"])
            first.setdefault(k, r)
            place = r["field"] + (f" {r['place']}" if r["place"] else "")
            if place not in merged[k]:
                merged[k].append(place)
        for k in sorted(merged, key=lambda k: (k[0].lower(), k[1].lower())):
            r = first[k]
            print(f"  {r['plan']} | {r['applet']} ({r['type']}) | in {'; '.join(merged[k])}")
            print(f"      from: {', '.join(r['from']) or '-'}")
            print(f"      next: {', '.join(r['next']) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
