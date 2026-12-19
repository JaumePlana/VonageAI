"""Three-way merge: bring the testers' edits into the current workbook when both changed since the copy they got.

usage: python merge_testers.py <base.xlsx> <testers.xlsx> <current.xlsx> <out.xlsx>

  base      the version the testers started from (what they were given)
  testers   their returned copy
  current   the version edited meanwhile (by the user, or updated with merge_sheet.py)

Every cell the testers changed (value, fill, font, borders, alignment, number format, link) since the base is
taken into the current version, unless the current version changed that cell too in another way (a CONFLICT:
listed, not taken). Row heights the testers changed are taken. Test sheets (A1 = "Test-ID") are matched by test
case title, so a TC that moved (renumbered, rows shifted by an update) still gets the testers' result; a TC that
no longer exists is listed. Other sheets are matched cell by cell. Cells keep their rich text.
"""
import argparse
import re
from copy import copy

import openpyxl
from openpyxl.cell.rich_text import CellRichText

ap = argparse.ArgumentParser()
ap.add_argument("base")
ap.add_argument("testers")
ap.add_argument("current")
ap.add_argument("out")
args = ap.parse_args()


def load(f):
    return openpyxl.load_workbook(f, rich_text=True)


def txt(v):
    if v is None or str(v).strip() == "":
        return None
    return str(v) if isinstance(v, (str, CellRichText)) else v


def fill(c):
    f = c.fill
    if not (f and f.fill_type):
        return None
    g = f.fgColor
    return g.rgb if g.type == "rgb" else (g.type, g.theme if g.type == "theme" else g.indexed)


def style(c):
    return (fill(c), c.font.b, c.font.i, c.font.strike, c.font.color.rgb if c.font.color else None,
            c.border.bottom.style, c.alignment.wrap_text, c.alignment.vertical, c.number_format)


def take(s, d):
    d.value = copy(s.value)
    if s.hyperlink:
        d.hyperlink = copy(s.hyperlink)
    d.font, d.fill, d.border, d.alignment, d.number_format = (copy(s.font), copy(s.fill), copy(s.border),
                                                              copy(s.alignment), s.number_format)


def norm(t):
    return re.sub(r"\s+", "", re.sub(r"^TC \d+:\s*", "", str(t or ""))).lower()


def tc_rows(ws):
    """{title: (first row, last row)} of each TC block."""
    out, starts = {}, []
    for r in range(2, ws.max_row + 1):
        a = ws.cell(r, 1).value
        if isinstance(a, str) and a.startswith("TC "):
            starts.append((r, a))
    for i, (r, a) in enumerate(starts):
        end = starts[i + 1][0] - 1 if i + 1 < len(starts) else ws.max_row
        out.setdefault(norm(a), (r, end))
    return out


B, X, C = load(args.base), load(args.testers), load(args.current)
taken, conflicts, lost = [], [], []
for n in X.sheetnames:
    x = X[n]
    if n not in B.sheetnames:
        if n not in C.sheetnames:
            ws = C.create_sheet(n)
            for row in x.iter_rows():
                for q in row:
                    take(q, ws.cell(q.row, q.column))
            taken.append((n, "the whole sheet (new from the testers)"))
        continue
    if n not in C.sheetnames:
        lost.append((n, "sheet no longer in the current version"))
        continue
    b, c = B[n], C[n]
    test = x["A1"].value == "Test-ID"
    if test:
        bt, ct = tc_rows(b), tc_rows(c)

    def where(r):
        """The current row of the base row r (None: its TC is gone)."""
        if not test:
            return r
        for key, (s, e) in bt.items():
            if s <= r <= e:
                if key not in ct:
                    return None
                cs, ce = ct[key]
                return cs + (r - s) if cs + (r - s) <= ce else None
        return r if r == 1 else None

    for r in range(1, x.max_row + 1):
        for k in range(1, x.max_column + 1):
            p, q = b.cell(r, k), x.cell(r, k)
            vch, sch = txt(p.value) != txt(q.value), style(p) != style(q)
            if not (vch or sch):
                continue
            rr = where(r)
            if rr is None:
                lost.append((n, f"{q.coordinate} {str(q.value)[:60]!r} (its test case is no longer generated)"))
                continue
            d = c.cell(rr, k)
            if vch and txt(d.value) not in (txt(p.value), txt(q.value)):
                conflicts.append((n, d.coordinate, p.value, q.value, d.value))
                continue
            if not vch and style(d) not in (style(p), style(q)):
                conflicts.append((n, d.coordinate, "style", "style", "style"))
                continue
            take(q, d)
            taken.append((n, f"{d.coordinate}" + (f" <- {q.coordinate}" if rr != r else "") + (" value" if vch else " style")))
        hb, hx = b.row_dimensions[r].height, x.row_dimensions[r].height
        if hb != hx and where(r):
            c.row_dimensions[where(r)].height = hx
C.save(args.out)
for n, what in taken:
    print(f"TAKEN    {n} | {what}")
for n, coord, a, t, d in conflicts:
    print(f"CONFLICT {n} | {coord} | base {str(a)[:80]!r} | testers {str(t)[:80]!r} | current {str(d)[:80]!r}")
for n, what in lost:
    print(f"NOT PLACED {n} | {what}")
print(f"DONE taken {len(taken)}, conflicts {len(conflicts)}, not placed {len(lost)}")
