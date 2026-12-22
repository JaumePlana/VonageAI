---
name: custom-configuration-usage
description: Find where the Custom Configurations of a VCC account are read across all its Interaction Plans, read-only, and which ones are unused or missing. Use when the user asks which applets or plans use a Custom Configuration (#(Name), e.g. "SalesforceMyDomain"), whether one is used at all, which ones an account has, or which ones the plans read but the account lacks, e.g. "where is the Custom Configuration SalesforceClientID used in Viessmann-test". The account is a name from accounts.toml.
---

# Custom Configuration usage

Read-only: this skill never changes anything in VCC. Run commands from the project root.

Custom Configurations are account-wide values that Vonage sets up on request (the user cannot create them or change their values in the portal). Plans only **read** them, written as `#(Name)`, mostly in Data Connector definitions: the URL, headers or body of a web service call (e.g. `#(SalesforceMyDomain)` in the URL, `client_id=#(SalesforceClientID)` in the body). No applet sets them: there is no "initialized" side to report, unlike data sources. The account's list holds names only; the values are never read or shown.

The skill uses the applet scan of the **data-source-usage** skill (`exports/<account>/applet-scan/`), which keeps every applet's settings and the account's Custom Configuration list (from the Data Connector editor). One script:

- `scripts/cc_usage.py <account> "Name" ...` lists, for each Custom Configuration, the applets that read it, the field, and for a definition the XML element and the header or body parameter (e.g. `ApiInteractionDefinition <Request> > <Body> parameter client_id`), with the applets that lead to it and that it leads to. Letter case is ignored, and differences in letter case or spaces are flagged. `--like "text"` matches every name that contains the text. `--all` gives one line per Custom Configuration with the number of applets and plans and the fields, then those in the account that no applet reads.

## 1. Check the account and the scan

Check the account name with `.venv/Scripts/vccflow.exe accounts`. If the user didn't name one, or it isn't listed, ask. If the user didn't name a Custom Configuration, use `--all`.

Then follow step 1 and, if needed, step 2 of `.claude/skills/data-source-usage/SKILL.md` (scan date, login check, scanning with `.claude/skills/data-source-usage/scripts/scan_applets.py`). The scan is the same one: a scan made today for data sources serves here too, and the other way round.

## 2. Analyse

```
.venv/Scripts/python.exe .claude/skills/custom-configuration-usage/scripts/cc_usage.py <account> "Name 1" "Name 2"
.venv/Scripts/python.exe .claude/skills/custom-configuration-usage/scripts/cc_usage.py <account> --all
```

- Check the `SCAN` and `APPLETS` header lines: the scan must be complete. List any `UNREADABLE` applets in the report: they weren't searched.
- `ACCOUNT LIST` gives the account's Custom Configurations. `unknown` means the scan has no Data Connector; `vccflow list-custom-configurations -a <account>` reads the list live (portal login, read-only). An empty list while plans read some (`NOT IN THE ACCOUNT'S LIST`) means those calls send an empty or literal value: report it as a finding, and say the user can't confirm the values, only Vonage can.
- `NOT FOUND`: run again with `--like` and a distinctive part of the name, and say which names exist.
- `>> ` lines are findings: always report them (a name the account doesn't have, other letter case than the account's list, spaces).
- Use the script's rows and counts exactly. Don't recount or estimate.

## 3. Write the report

**Opening line:** the account, read-only, when the scan was made, the plans and applets searched, and the account's Custom Configurations (names only). Mention any unreadable applets.

**A table** for `--all`, or one section per Custom Configuration: Plan | Applet (type) | Where (field, element, parameter) | Reached from | Next applet. When the same applet (e.g. "Get Salesforce Access Token") reads it in many plans, say so once and list the plans, instead of one row per plan.

**Observations**, only what the data shows, most important first:
- Names the plans read that the account doesn't have, and names in the account that no plan reads.
- A Custom Configuration in a place that doesn't match its name (e.g. `#(RTTSentimentThreshold)` sent as `client_secret`): say what the data shows, and that it may be intended.
- The same applet repeated in many plans: a candidate for one shared Function plan (say it only as a remark).

**Closing:** the scan covers Interaction Plan applets only. Offer one useful next step, e.g. the same check on the account's Test or PROD counterpart, or the data sources the same Data Connectors set (data-source-usage).

## Rules

- Never print credentials, Data Connector definitions or the text around a reference: the script prints field, element and parameter names only. Don't open or quote scan files beyond what the script prints.
- Custom Configuration values are never available to vccflow: don't guess them.
- `exports/` is git-ignored: the scans stay there, private.
- Comparing two accounts: run the analysis for each and report where they differ.
