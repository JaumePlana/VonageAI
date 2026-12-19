"""Update the testers' UAT workbook with a newly generated one (vccflow uat-tests), keeping their work.

usage: python merge_sheet.py <testers.xlsx> <generated.xlsx> <out.xlsx> <changes.txt> --date YYYY-MM-DD
           [--rename "OLD=>NEW" ...] [--keep-data "TEXT" ...] [--note "SHEET=TEXT" ...] [--force-changed SHEET ...]

The testers' workbook is the base: its sheets that are not test sheets (instructions, progress, Issue List,
Change Request, IVR Flow, Agents & Skills, their own sheets) are kept as they are; Open Questions and Design
Coverage are replaced by the generated ones. Each test sheet (A1 = "Test-ID") is rebuilt from the generation and
its test cases are paired with the testers' by title (without "TC n:", spaces and letter case; --rename applies):
  same      the steps are identical: the testers' columns I..U (result, status, notes...) are carried over.
  wording   only names (--rename) or what the caller hears (quoted text) differ: carried over, changed cells yellow.
  changed   anything else: the TC's status becomes "Retest planned" if it had one (none stays none), and a dated
            note in column K says what changed; the testers' TC-row columns are kept, their step rows are not.
  new       no status; a --note for its sheet goes to K.
The testers' own test cases (no generated title matches) are kept after the others, renumbered. Rows for new
test sheets are added to "UAT % Progress". Cells are loaded with their rich text (formatting inside a cell).
"""
import argparse
import re
from copy import copy

import openpyxl
from openpyxl.cell.rich_text import CellRichText
from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import PatternFill
from openpyxl.worksheet.datavalidation import DataValidation, DataValidationList

ap = argparse.ArgumentParser()
ap.add_argument("testers")
ap.add_argument("generated")
ap.add_argument("out")
ap.add_argument("log")
ap.add_argument("--date", required=True)
ap.add_argument("--rename", action="append", default=[], help='"OLD=>NEW": a name changed without changing the test')
ap.add_argument("--keep-data", action="append", default=[],
                help="generic test data the generator writes where testers put their own (theirs is kept)")
ap.add_argument("--note", action="append", default=[], help='"SHEET=TEXT": the reason for that sheet\'s changes')
ap.add_argument("--force-changed", action="append", default=[], help="sheet whose TCs are all changed (route changed)")
args = ap.parse_args()

TODAY = args.date
YELLOW = PatternFill("solid", fgColor="FFFFFF00")
RETEST = "Retest planned"  # in the sheets' status list: Passed, Failed, Blocked, In Progress, Retest planned
TESTER_COLS = range(9, 22)  # I..U: actual result .. TCS
STEP_COLS = range(2, 8)  # B..G
RENAMES = tuple(tuple(r.split("=>", 1)) for r in args.rename)
GENERIC_DATA = {"Serial number of an Equipment in Salesforce", *args.keep_data}
NOTES = dict(n.split("=", 1) for n in args.note)
VC = "Voice Call record shows the info from the IVR"


def bare(t):
    return re.sub(r"^TC \d+:\s*", "", str(t or ""))


def cosmetic(text):
    t = str(text or "")
    for a, b in RENAMES:
        t = t.replace(a, b)
    return t


def norm(t):
    return re.sub(r"\s+", "", cosmetic(bare(t))).lower()


def mask(text):
    """The text without what the caller hears (quoted)."""
    return re.sub(r'"[^"]*"', '""', str(text or ""))


def plain(v):
    return str(v) if isinstance(v, CellRichText) else v


def tcs(ws):
    """[(title, header row, [step rows])] in sheet order."""
    out, cur = [], None
    for r in range(2, ws.max_row + 1):
        a = ws.cell(r, 1).value
        if isinstance(a, str) and a.startswith("TC "):
            cur = [a, r, []]
            out.append(cur)
        elif cur is not None and ws.cell(r, 2).value not in (None, ""):
            cur[2].append(r)
    return out


def step_values(ws, rows):
    return [tuple(plain(ws.cell(r, c).value) for c in STEP_COLS) for r in rows]


def classify(ows, o, nws, n):
    """('same' | 'wording' | 'changed', cells to mark yellow [(row, col)], test data to keep [(old row, new row, col)])."""
    so, sn = step_values(ows, o[2]), step_values(nws, n[2])
    if len(so) != len(sn):
        return "changed", [], []
    cells, keep = [], []
    for (ro, a), (rn, b) in zip(zip(o[2], so), zip(n[2], sn)):
        for i in range(1, 5):  # C..F
            if a[i] == b[i]:
                continue
            if i == 4 and b[i] in GENERIC_DATA:
                keep.append((ro, rn, 6))
            elif cosmetic(a[i]) == cosmetic(b[i]):
                cells.append((rn, i + 2))
            else:
                return "changed", [], []
        if a[5] != b[5]:
            if cosmetic(mask(a[5])) != cosmetic(mask(b[5])):
                return "changed", [], []
            cells.append((rn, 7))
    return ("wording" if cells else "same"), cells, keep


def why_changed(ows, o, nws, n):
    """What changed: steps added / gone, test data, the Voice Call lines the agent sees."""
    so, sn = step_values(ows, o[2]), step_values(nws, n[2])
    old = [str(v[2] or "").split("\n")[0] for v in so]
    new = [str(v[2] or "").split("\n")[0] for v in sn]
    parts = []
    added = [d for d in dict.fromkeys(new) if d not in old]
    gone = [d for d in dict.fromkeys(old) if d not in new]
    if added:
        parts.append("new steps: " + "; ".join(added)[:300])
    if gone:
        parts.append("steps no longer there: " + "; ".join(gone)[:200])

    def vc(values):
        return [ln for v in values if str(v[2] or "").startswith(VC) for ln in str(v[5] or "").split("\n")[1:]]
    ov, nv = vc(so), vc(sn)
    if ov != nv:
        plus = [ln.lstrip("- ") for ln in nv if ln not in ov]
        minus = [ln.lstrip("- ") for ln in ov if ln not in nv]
        if plus:
            parts.append("Voice Call shows: " + "; ".join(plus)[:300])
        if minus:
            parts.append("no longer in the Voice Call: " + "; ".join(minus)[:200])
    od = {str(v[4]) for v in so if v[4]}
    nd = [str(v[4]) for v in sn if v[4] and str(v[4]) not in od]
    if nd:
        parts.append("test data: " + "; ".join(dict.fromkeys(nd))[:200])
    if not parts:
        parts.append("expected results changed")
    return f"{TODAY}: design update, " + ", ".join(parts)


def copy_cell(src, dst):
    dst.value = copy(src.value)
    if src.has_style:
        dst.font, dst.fill, dst.border = copy(src.font), copy(src.fill), copy(src.border)
        dst.alignment, dst.number_format, dst.protection = copy(src.alignment), src.number_format, copy(src.protection)


old_wb, new_wb = openpyxl.load_workbook(args.testers, rich_text=True), openpyxl.load_workbook(args.generated)
log = []
counts = dict.fromkeys(("same", "wording", "changed", "new", "kept"), 0)
test_sheets = [ws.title for ws in new_wb.worksheets if ws["A1"].value == "Test-ID"]
gone_sheets = [ws.title for ws in old_wb.worksheets if ws["A1"].value == "Test-ID" and ws.title not in test_sheets]
for name in test_sheets:
    nws = new_wb[name]
    if name in old_wb.sheetnames:
        ows = old_wb[name]
        snapshot = openpyxl.Workbook().active  # the testers' sheet as it was, to read from while rewriting
        for row in ows.iter_rows():
            for c in row:
                copy_cell(c, snapshot.cell(c.row, c.column))
        for r, dim in ows.row_dimensions.items():
            snapshot.row_dimensions[r].height = dim.height
        old_tcs = tcs(snapshot)
        ws = ows
        ws.delete_rows(1, ws.max_row + 1)
    else:
        snapshot, old_tcs = None, []
        before = [s for s in test_sheets[:test_sheets.index(name)] if s in old_wb.sheetnames]
        index = old_wb.sheetnames.index(before[-1]) + 1 if before else len(old_wb.sheetnames)
        ws = old_wb.create_sheet(name, index)
        log.append(f"NEW SHEET {name}")
    for key, dim in nws.column_dimensions.items():
        ws.column_dimensions[key].width = dim.width
    for row in nws.iter_rows():
        for c in row:
            copy_cell(c, ws.cell(c.row, c.column))
    for r, dim in nws.row_dimensions.items():
        ws.row_dimensions[r].height = dim.height
    ws.freeze_panes = nws.freeze_panes
    ws.data_validations = DataValidationList()
    for dv in nws.data_validations.dataValidation:
        ws.add_data_validation(DataValidation(type=dv.type, formula1=dv.formula1, allow_blank=dv.allow_blank,
                                              sqref=dv.sqref))
    paired = {}
    for o in old_tcs:
        cand = [n for n in tcs(nws) if norm(n[0]) == norm(o[0]) and n[0] not in paired]
        if cand:
            paired[cand[0][0]] = o
    for n in tcs(nws):
        o = paired.get(n[0])
        if o is None:
            counts["new"] += 1
            if name in NOTES:
                ws.cell(n[1], 11).value = f"{TODAY}: {NOTES[name]}"
            log.append(f"NEW      {name} | {n[0]}")
            continue
        kind, cells, keep = classify(snapshot, o, nws, n)
        for ro, rn, c in keep:
            copy_cell(snapshot.cell(ro, c), ws.cell(rn, c))
        if name in args.force_changed:
            kind, cells = "changed", []
        counts[kind] += 1
        for c in TESTER_COLS:
            copy_cell(snapshot.cell(o[1], c), ws.cell(n[1], c))
        status = snapshot.cell(o[1], 10).value
        if kind in ("same", "wording"):
            for ro, rn in zip(o[2], n[2]):
                for c in TESTER_COLS:
                    copy_cell(snapshot.cell(ro, c), ws.cell(rn, c))
            for r, c in cells:
                ws.cell(r, c).fill = YELLOW
            if kind == "wording":
                log.append(f"WORDING  {name} | {n[0]} | status kept: {status} | {len(cells)} cells in yellow")
        else:
            if status not in (None, ""):
                ws.cell(n[1], 10).value = RETEST
            note = why_changed(snapshot, o, nws, n)
            if name in NOTES:
                note = f"{TODAY}: {NOTES[name]}; " + note.split("design update, ", 1)[1]
            k = ws.cell(n[1], 11)
            k.value = f"{plain(k.value)}\n{note}" if k.value else note
            log.append(f"RETEST   {name} | {n[0]} | was: {status} | {note}")
    # the testers' own test cases: kept after the others, renumbered
    extra = [o for o in old_tcs if o not in paired.values()]
    row = ws.max_row + 2
    number = len(tcs(nws))
    for o in extra:
        number += 1
        end = o[2][-1] if o[2] else o[1]
        for r in range(o[1], end + 1):
            for c in range(1, 22):
                copy_cell(snapshot.cell(r, c), ws.cell(row + r - o[1], c))
            if r in snapshot.row_dimensions:
                ws.row_dimensions[row + r - o[1]].height = snapshot.row_dimensions[r].height
        title = re.sub(r"^TC \d+:", f"TC {number}:", o[0])
        ws.cell(row, 1).value = title
        first = ws.cell(row + 1, 1)
        if str(first.value or "").isdigit():
            first.value = str(number)
        ws.add_data_validation(DataValidation(type="list", formula1=f'"Passed,Failed,Blocked,In Progress,{RETEST}"',
                                              allow_blank=True, sqref=f"J{row}"))
        counts["kept"] += 1
        log.append(f"KEPT     {name} | {o[0]} -> {title} (the testers' own, status {snapshot.cell(o[1], 10).value})")
        row += end - o[1] + 2
    rules = list(nws.conditional_formatting)
    ws.conditional_formatting = ConditionalFormattingList()
    if rules:
        ws.conditional_formatting.add(f"A2:U{ws.max_row}", FormulaRule(
            formula=['AND(LEFT($A2,3)="TC ",$J2="Passed")'], fill=copy(rules[0].rules[0].dxf.fill)))

# progress: rows for the new test sheets
if "UAT % Progress" in old_wb.sheetnames:
    pws = old_wb["UAT % Progress"]
    rows = {pws.cell(r, 1).value: r for r in range(3, pws.max_row + 1)}
    total = rows.get("Total")
    if total:
        listed = [pws.cell(r, 1).value for r in range(3, total)]
        missing = [s for s in test_sheets if s not in listed]
        if missing:
            pws.insert_rows(total, len(missing))
            for i, s in enumerate(missing):
                r = total + i
                q = f"'{s}'"
                values = [s, f'=COUNTIF({q}!$A:$A,"TC *:*")'] + [
                    f'=COUNTIFS({q}!$A:$A,"TC *:*",{q}!$J:$J,"{st}")'
                    for st in ("Failed", "In Progress", "Passed", RETEST, "Blocked")] + [f"=IF(B{r}=0,0,E{r}/B{r})"]
                for c, v in enumerate(values, 1):
                    copy_cell(pws.cell(3, c), pws.cell(r, c))
                    pws.cell(r, c).value = v
            t = total + len(missing)
            for c in range(2, 9):
                v = pws.cell(t, c).value
                if isinstance(v, str):
                    v = re.sub(r"([A-H])3:\1\d+", lambda m: f"{m.group(1)}3:{m.group(1)}{t - 1}", v)
                    v = re.sub(r"IF\(B\d+=0,0,E\d+/B\d+\)", f"IF(B{t}=0,0,E{t}/B{t})", v)
                    pws.cell(t, c).value = v
            log.append(f"PROGRESS rows added: {', '.join(missing)}")

for name in ("Open Questions", "Design Coverage"):
    if name in old_wb.sheetnames and name in new_wb.sheetnames:
        ws, nws = old_wb[name], new_wb[name]
        ws.delete_rows(1, ws.max_row + 1)
        for row in nws.iter_rows():
            for c in row:
                copy_cell(c, ws.cell(c.row, c.column))
        for key, dim in nws.column_dimensions.items():
            ws.column_dimensions[key].width = dim.width
for name in gone_sheets:
    log.append(f"NOT GENERATED ANY MORE (kept as it is): {name}")

old_wb.save(args.out)
log.insert(0, f"same {counts['same']}, wording only {counts['wording']}, retest {counts['changed']}, "
              f"new {counts['new']}, testers' own kept {counts['kept']}")
open(args.log, "w", encoding="utf-8").write("\n".join(log) + "\n")
print(log[0])
