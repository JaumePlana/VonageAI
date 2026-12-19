"""Compare two UAT workbooks cell by cell (values, fills, comments) and count the test cases' statuses.

usage: python compare_sheets.py <old.xlsx> <new.xlsx> [--max N]

Tells whether two files hold the same content (whatever Excel changed in the bytes), what a tester changed,
or what a merge changed. Status = column J of the "TC n:" rows of the sheets whose A1 is "Test-ID".
"""
import argparse
import collections
import warnings

import openpyxl
from openpyxl.cell.rich_text import CellRichText

warnings.filterwarnings("ignore")


def fill(c):
    f = c.fill
    if not (f and f.fill_type):
        return None
    g = f.fgColor
    return g.rgb if g.type == "rgb" else (g.type, g.theme if g.type == "theme" else g.indexed)


def text(v):
    v = str(v) if isinstance(v, CellRichText) else v
    return None if v is None or (isinstance(v, str) and v.strip() == "") else v


def statuses(wb):
    c = collections.Counter()
    for ws in wb:
        if ws["A1"].value != "Test-ID":
            continue
        for r in range(2, ws.max_row + 1):
            a = ws.cell(r, 1).value
            if isinstance(a, str) and a.startswith("TC "):
                c[ws.cell(r, 10).value or "(no status)"] += 1
    return dict(c)


ap = argparse.ArgumentParser()
ap.add_argument("old")
ap.add_argument("new")
ap.add_argument("--max", type=int, default=40, help="cells listed per sheet")
args = ap.parse_args()
A, B = openpyxl.load_workbook(args.old, rich_text=True), openpyxl.load_workbook(args.new, rich_text=True)
only_old = [s for s in A.sheetnames if s not in B.sheetnames]
only_new = [s for s in B.sheetnames if s not in A.sheetnames]
print(f"SHEETS only in old: {only_old or '-'}; only in new: {only_new or '-'}")
total = 0
for n in B.sheetnames:
    if n not in A.sheetnames:
        continue
    x, y = A[n], B[n]
    vals, fills = [], 0
    for r in range(1, max(x.max_row, y.max_row) + 1):
        for c in range(1, max(x.max_column, y.max_column) + 1):
            p, q = x.cell(r, c), y.cell(r, c)
            if text(p.value) != text(q.value):
                vals.append((q.coordinate, text(p.value), text(q.value)))
            if (p.comment.text if p.comment else None) != (q.comment.text if q.comment else None):
                vals.append((q.coordinate, "COMMENT", q.comment.text if q.comment else None))
            if fill(p) != fill(q):
                fills += 1
    if vals or fills:
        total += len(vals) + fills
        print(f"== {n}: {len(vals)} values, {fills} fills (rows {x.max_row} -> {y.max_row})")
        for coord, a, b in vals[:args.max]:
            print(f"   {coord}: {repr(a)[:200]} -> {repr(b)[:300]}")
        if len(vals) > args.max:
            print(f"   ... {len(vals) - args.max} more")
print(f"STATUS old: {statuses(A)}")
print(f"STATUS new: {statuses(B)}")
print("IDENTICAL CONTENT" if total == 0 and not only_old and not only_new else f"DIFFERENT: {total} cells")
