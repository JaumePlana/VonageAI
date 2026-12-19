---
name: uat-sheet-update
description: Update a UAT test sheet (Excel) after a design change, keeping the testers' work. Generates a new sheet from the updated Visio design and its live Interaction Plan (vccflow uat-tests, read-only on VCC), then merges it into the most recent test sheet so that the testers' statuses (Passed, Failed...), results, notes, progress, Issue List, Change Requests, own test cases and edits stay; changed test cases become "Retest planned" with a note, new ones have no status, wording-only changes are yellow. Also merges a copy the testers returned while the sheet was edited meanwhile, and compares two versions of a test sheet. Use when the user says the design changed and the test sheet must follow, e.g. "update the FR TestSheet with the new design", "merge the testers' copy", "compare these two TestSheets".
argument-hint: <design.vsdx> "<page>" <account> <test sheet.xlsx>
---

# UAT test sheet update

Read-only on VCC. Run from the project root with `.venv/Scripts/python.exe` / `.venv/Scripts/vccflow.exe`. Scripts in `.claude/skills/uat-sheet-update/scripts/`:

- `export_for_uat.py <account> "<plan>" <out> [--drop-custom-day NAME ...]`: exports the plan and leaves out schedule custom days that are only there for testing. It lists every custom day it finds.
- `merge_sheet.py <testers.xlsx> <generated.xlsx> <out.xlsx> <changes.txt> --date YYYY-MM-DD [--rename "OLD=>NEW"] [--keep-data "TEXT"] [--note "SHEET=TEXT"] [--force-changed SHEET]`: the update itself. Its docstring says exactly what it keeps.
- `merge_testers.py <base.xlsx> <testers.xlsx> <current.xlsx> <out.xlsx>`: a three-way merge, for when the testers edited a copy while the sheet was changed too.
- `compare_sheets.py <old.xlsx> <new.xlsx> [--max N]`: every value, fill and comment that differs, plus status counts. It ends with `IDENTICAL CONTENT` or `DIFFERENT: n cells`.

Work in the session's scratchpad until the result is checked. The export holds Data Connector definitions (credentials): delete it when done, and never print it.

## 1. Find the inputs

- **The design:** the .vsdx and the page, e.g. `exports/Visio-Viessmann/VCC Interaction Plan FR.vsdx`, "FR Hotline Voice". The plan name in VCC is the page's plan name unless the user says otherwise.
- **The account:** the test account the testers use, e.g. Viessmann-test. Check the login with `vccflow session -a <account>`. If it has expired, ask the user whether to log in (`vccflow login -a <account>`, 320000 ms timeout). Never log out.
- **Settings files:** the `--settings` TOMLs used before, e.g. `exports/Tests-Viessmann/Viessmann.uat.toml` and `"<page>.uat.toml"`. Their first lines hold the full command.
- **The most recent test sheet:** usually the one PROGRESS.md names. If the user brings new files, or several candidates exist, compare them with `compare_sheets.py` and say which is which: identical content, the testers' copy, the user's copy. Excel changes the bytes on every save, so compare the content, not the files.
  - The testers returned a copy, and the sheet was also changed after they got it (a design update, or the user's own edits)? Merge their copy first with `merge_testers.py`. The base is the version they were given (the backup made when it was sent). Report every `CONFLICT` and `NOT PLACED`, and ask the user before going on if there are any.
- **What the update is about:** ask what the user expects testers to see. If the design does not hold it, it goes into the page's settings TOML before generating:
  - `[[announcement]]`: texts played by CORE plans.
  - `[[question]]`: answers to open questions.
  - `[[lookup]]`: a CORE plan that looks up what the caller entered and fills Voice Call fields shown to the agent.

  See the docstring of `src/vccflow/uat_tests.py`.

## 2. Generate

```
.venv/Scripts/python.exe .claude/skills/uat-sheet-update/scripts/export_for_uat.py <account> "<plan>" "<scratch>/uat-export" [--drop-custom-day temp]
.venv/Scripts/vccflow.exe uat-tests "<design.vsdx>" --page "<page>" --export "<scratch>/uat-export" --settings <...> --settings <...> --out "<scratch>/generated.xlsx"
```

- Custom days the user added only to test (FR: "temp", see PROGRESS.md) are not a test case: leave them out with `--drop-custom-day`. If you aren't sure what a custom day is for, ask.
- Check the output: `Coverage: ... all covered or explained`, and the number of TCs per sheet.
- Read the sheets the design change touches (open the generated workbook with openpyxl). The expected results must say what the user expects, e.g. the Voice Call lines the agent sees. If a result is wrong, fix the settings or the generator first. A generator fix needs its tests (`pytest`).

## 3. Merge

1. Back up the test sheet first, without overwriting: `<name> backup <date>.xlsx` next to it.
2. Run the merge:

   ```
   .venv/Scripts/python.exe .claude/skills/uat-sheet-update/scripts/merge_sheet.py "<test sheet>.xlsx" "<scratch>/generated.xlsx" "<scratch>/merged.xlsx" "<scratch>/changes.txt" --date <today>
   ```

   Options:
   - `--rename "OLD=>NEW"`: a name that changed without changing the test, such as a schedule renamed. It keeps those TCs paired, and their status stays.
   - `--note "SHEET=reason"`: the reason the user gave, for the changes on that sheet.
   - `--force-changed SHEET`: when a route changed but the caller's steps didn't.
   - `--keep-data`: generic test data that the testers replace with their own.

   The notes are otherwise built from the steps added or gone, the Voice Call lines and the test data.
3. Check the result with `compare_sheets.py "<test sheet>.xlsx" "<scratch>/merged.xlsx"`:
   - Sheets that are not test sheets are unchanged, except Open Questions and Design Coverage, which are regenerated.
   - "Passed" goes down only by the TCs that `changes.txt` lists as RETEST.
   - The `WORDING` lines are what the caller hears: list the distinct texts that changed. A wording change keeps its status.
   - Look for TCs that no longer exist. Tests not generated any more are dropped unless they are the testers' own, which are kept and renumbered.
4. Copy the merged file over the test sheet. Save the change list as `<prefix> changes <date>.txt` in the same folder.
5. Delete `<scratch>/uat-export`. Don't change the files the user brought (e.g. `..._Old.xlsx`).

## 4. Report

- **The files:** the updated sheet, the backup, the change list.
- **The counts:** same, wording only (status kept, yellow), changed (Retest planned, or still none if never tested, each with a note in K), new (no status), and the testers' own kept. Also say how many "Passed" are untouched.
- **Details:** the changed and new TCs by sheet, with the reason. Then the distinct wording changes.
- **Findings for the user:** placeholders still in the design (e.g. an English text where French is expected), announcements missing, and open questions.

Then offer to update PROGRESS.md and to commit and push. Commit only code and docs: `exports/` (test sheets, settings) stays out of git.

## Rules

- Changed TCs: "Retest planned" (the value in the sheet's list), plus a dated note in Notes (column K) saying what changed. New TCs: no status. Wording only: status kept, changed cells in yellow. The testers' own TCs, sheets, results, Issue List, Change Requests and test data are kept.
- Load the testers' workbooks with `rich_text=True` (the scripts do), so formatting inside cells is not lost.
- No writes to VCC. Don't print credentials, exports or Data Connector definitions.
- Don't propose scheduledHolidays or IVR Slots.
