"""Compare two interaction plans, in the same account or in two accounts (read-only).

Reports, in both directions: applets missing on either side, applet types, paths
(connections), settings, audio files, the initial applet, the reporting group, connection
IDs that do not resolve inside their own plan, and data sources the target lacks.

Applet types vccflow cannot export yet are compared through the fields of their
editor page, so differences there (e.g. Skill Tagger skills) are still reported.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Any, Iterator

from vccflow import export, importer, textcheck
from vccflow.names import plus_as_and, same_name, why_same
from vccflow.portal import ACD_LABELS, PortalClient, skill_description

# Settings whose values may hold credentials: report that they differ, not their values.
SENSITIVE = re.compile(r"ApiInteractionDefinition|secret|password|token|bearer|authorization|api_?key", re.I)
MAX_SHOWN = 160
PLAN, ONE_SIDE, PAGE_FIELDS = "plan", "one side", "page fields"
# Skill Tagger skill lists: sets of skills by name (VCC ignores their order and letter case).
SKILL_LISTS = {"Skills": "skill", "DynamicSkills": "dynamic skill"}


class Finding(str):
    """A report line that also knows what it is about, so format_report() can group it.

    It is the full line, as before; `applet`, `kind` and `detail` (the line without the
    applet name) say which applet it belongs to, and `section` places lines that belong to
    no single applet (PLAN or ONE_SIDE: applets in one plan only) or that are listed
    together (PAGE_FIELDS).
    """

    applet: str | None
    kind: str | None
    detail: str
    section: str

    def __new__(cls, text: str, applet: str | None = None, kind: str | None = None,
                detail: str | None = None, section: str = PLAN) -> "Finding":
        f = super().__new__(cls, text)
        f.applet, f.kind, f.detail, f.section = applet, kind, detail or text, section
        return f


def _about(name: str, kind: str | None, detail: str, section: str = PLAN) -> Finding:
    """A line about one applet: "'<name>' <detail>"."""
    return Finding(f"'{name}' {detail}", name, kind, detail, section)


def _is_empty(v: Any) -> bool:
    return v is None or v == "" or v == [] or v == {}


def _norm(v: Any) -> str:
    """Scalar as text: the portal returns 10 or "10" for the same setting, and CRLF or LF. Characters that only
    look like a space count as one: a design (Visio) holds them where nobody typed them (user, 2026-12-05); in
    VCC they are reported as problems (textcheck), not as differences."""
    return SPACE_LIKE.sub(" ", str(v).replace("\r\n", "\n")).strip()


SPACE_LIKE = re.compile("[" + "".join(c for c in textcheck.ODD if c not in textcheck.LINE_BREAKS) + "]")


def _diff(a: Any, b: Any, path: str = "") -> Iterator[tuple[str, Any, Any]]:
    """Yield (path, a, b) for each difference; empty values all count as "not set"."""
    if _is_empty(a) and _is_empty(b):
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            yield from _diff(a.get(k), b.get(k), f"{path}.{k}" if path else str(k))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) == len(b) and a and all(isinstance(x, dict) for x in a + b):
            # Same number of entries (e.g. Data Router rules): report each changed field, in order.
            for i, (x, y) in enumerate(zip(a, b)):
                yield from _diff(x, y, f"{path}[{i}]")
        elif json.dumps(a, sort_keys=True, default=str) != json.dumps(b, sort_keys=True, default=str):
            yield path, a, b
    elif isinstance(a, (dict, list)) or isinstance(b, (dict, list)) or _norm(a) != _norm(b):
        yield path, a, b


def _show(v: Any) -> str:
    if _is_empty(v):
        return "(not set)"
    text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_SHOWN else f"{text[:MAX_SHOWN]}..."


def _case_only(a: Any, b: Any) -> bool:
    return json.dumps(a, default=str).lower() == json.dumps(b, default=str).lower()


def _setting_findings(applet: str, kind: str | None, a: Any, b: Any, report: dict, what: str = "setting") -> None:
    for path, x, y in _diff(a, b):
        if SENSITIVE.search(path) or SENSITIVE.search(str(x)) or SENSITIVE.search(str(y)):
            report["differences"].append(_about(applet, kind, f"{what} {path} differs (values hidden: may hold credentials)"))
        elif _case_only(x, y):
            report["notes"].append(_about(applet, kind, f"{what} {path} differs only in letter case: {_show(x)} / {_show(y)}"))
        elif isinstance(x, str) and isinstance(y, str) and (
                plus_as_and(x).lower() == plus_as_and(y).lower()
                or ("Applet" in path and same_name(x, y))):  # user, 2026-12-14: '+' is 'and'; cut applet names
            report["notes"].append(_about(applet, kind, f"{what} {path} is the same name written differently "
                                                        f"({why_same(x.lower(), y.lower())}): {_show(x)} / {_show(y)}"))
        else:
            report["differences"].append(_about(applet, kind, f"{what} {path}: source {_show(x)} | target {_show(y)}"))


def _requirement(skill: dict) -> str:
    """"optional", "mandatory" or "mandatory for 8 hours", as the Skill Tagger page says it."""
    return skill_description(skill).strip().removeprefix("is ").strip()


def _skill_findings(applet: str, kind: str | None, a: dict, b: dict, report: dict) -> None:
    """Compare the Skill Tagger's skills one by one, by name, rather than as whole lists."""
    for key, what in SKILL_LISTS.items():
        xs = {s["Name"].lower(): s for s in a.get(key) or []}
        ys = {s["Name"].lower(): s for s in b.get(key) or []}
        for k in sorted(set(xs) | set(ys)):
            x, y = xs.get(k), ys.get(k)
            if y is None:
                detail = f"{what} '{x['Name']}' is only in the source ({_requirement(x)})"
            elif x is None:
                detail = f"{what} '{y['Name']}' is only in the target ({_requirement(y)})"
            elif _requirement(x) != _requirement(y):
                detail = f"{what} '{x['Name']}': source {_requirement(x)} | target {_requirement(y)}"
            else:
                if x["Name"] != y["Name"]:
                    report["notes"].append(_about(applet, kind, f"{what} differs only in letter case: "
                                                                f"'{x['Name']}' / '{y['Name']}'"))
                continue
            report["differences"].append(_about(applet, kind, detail))


def keyed(entries: Any) -> bool:
    """Whether a Set Data Source's list can be compared by data source: each one has a key of its own."""
    if not entries or not isinstance(entries, list) or not all(
            isinstance(d, dict) and set(d) <= {"Key", "Value"} and isinstance(d.get("Key"), str) for d in entries):
        return False
    return len({d["Key"].lower() for d in entries}) == len(entries)


def _data_source_findings(applet: str, kind: str | None, a: list[dict], b: list[dict], report: dict) -> None:
    """Compare what a Set Data Source sets one by one, by data source (user, 2026-12-21). VCC ignores letter case
    in their names. Another order matters only if a value uses a data source of the same applet."""
    xs, ys = ({d["Key"].lower(): d for d in s} for s in (a, b))
    for k in [*xs, *(k for k in ys if k not in xs)]:
        x, y = xs.get(k), ys.get(k)
        if x is None or y is None:
            d, side = (x, "source") if y is None else (y, "target")
            secret = SENSITIVE.search(d["Key"]) or SENSITIVE.search(str(d.get("Value")))
            value = "(value hidden: may hold credentials)" if secret else _show(d.get("Value"))
            report["differences"].append(_about(applet, kind, f"data source '{d['Key']}' is only in the {side}: {value}"))
            continue
        if x["Key"] != y["Key"]:
            report["notes"].append(_about(applet, kind, f"data source differs only in letter case: "
                                                        f"'{x['Key']}' / '{y['Key']}'"))
        what = "setting data source"
        if SENSITIVE.search(x["Key"]):
            if any(_diff(x.get("Value"), y.get("Value"))):
                report["differences"].append(_about(applet, kind, f"{what} {x['Key']} differs (values hidden: may hold "
                                                                  "credentials)"))
        else:
            _setting_findings(applet, kind, {x["Key"]: x.get("Value")}, {x["Key"]: y.get("Value")}, report, what)
    both = [k for k in xs if k in ys]
    if both != [k for k in ys if k in xs]:
        used = " ".join(str(d.get("Value")) for d in (*a, *b)).lower()
        matters = any(f"$({k})" in used for k in both)
        report["differences" if matters else "notes"].append(_about(
            applet, kind, "sets the data sources both have in another order" + (
                ", and a value uses one of them" if matters else "; no value uses another of them")))


def _group(g: dict) -> str:
    """"Espagne (13102022002), overflow after 15 s": an ACD group as the report shows it."""
    overflow = g.get("TimedOverflow")
    return f"{g.get('Name')} ({g.get('DisplayId')})" + (f", overflow after {overflow} s" if overflow not in ("", None) else "")


def _acd_group_findings(applet: str, kind: str | None, a: dict, b: dict, report: dict) -> None:
    """Compare an ACD's groups slot by slot (the slot order is the overflow order), rather than as a list."""
    xs = {g["Slot"]: g for g in a.get("Groups") or []}
    ys = {g["Slot"]: g for g in b.get("Groups") or []}
    for slot in sorted(set(xs) | set(ys)):
        x, y = xs.get(slot), ys.get(slot)
        if y is None:
            detail = f"group {slot + 1} {_group(x)} is only in the source"
        elif x is None:
            detail = f"group {slot + 1} {_group(y)} is only in the target"
        elif _group(x) != _group(y):
            detail = f"group {slot + 1}: source {_group(x)} | target {_group(y)}"
        else:
            continue
        report["differences"].append(_about(applet, kind, detail))


def read_plan(portal: PortalClient, plan_id: str, plan_name: str, metadata: dict | None = None) -> dict:
    """Export a plan from VCC to a temporary folder and return the document."""
    with tempfile.TemporaryDirectory() as tmp:
        return export.export_plan(portal, plan_id, plan_name, Path(tmp), metadata=metadata, log=lambda _: None)


def load_export(folder: Path) -> dict:
    """Read a saved export. Exports made before audio hashes existed get them from their files."""
    doc = importer.load_plan(folder)
    for a in doc["applets"]:
        for m in a.get("media", []):
            if "sha256" not in m and (folder / m["file"]).exists():
                m["sha256"] = hashlib.sha256((folder / m["file"]).read_bytes()).hexdigest()
    return doc


def _outbound_clid_findings(source: dict, target: dict, report: dict) -> None:
    """The plan's Outbound CLID. A copy does not change it, so a difference stays after copying."""
    a, b = source["plan"], target["plan"]
    if "outboundClidBehaviour" not in a or "outboundClidBehaviour" not in b:
        report["notes"].append("outbound CLID not compared: not available for both plans")
        return
    x, y = a["outboundClidBehaviour"], b["outboundClidBehaviour"]
    if x != y:
        report["differences"].append(f"outbound CLID setting: source {_show(x)} | target {_show(y)}")
    n, m = a.get("outboundClid"), b.get("outboundClid")
    if not any(_diff(n, m)):
        return
    text = f"outbound CLID number: source {_show(n)} | target {_show(m)}"
    accounts = {(d.get("source") or {}).get("account") for d in (source, target)}
    # Numbers often differ per account by design; within an account a different number is a real difference.
    if len(accounts) > 1:
        report["notes"].append(f"{text} (different accounts: may be by design)")
    else:
        report["differences"].append(text)


def _condition(rule: dict) -> str:
    """A Data Router rule without where it goes, as a key: empty values and look-alike spaces do not count."""
    return json.dumps({k: _norm(v) for k, v in rule.items() if not _is_empty(v)}, sort_keys=True)


def _rule_value(rule: dict) -> Any:
    value = rule.get("RightHandFixedValue")
    return rule.get("RightHandFixedBooleanValue") if _is_empty(value) else value


def _rule_text(rule: dict) -> str:
    """"Team starts with AT"; a value that may hold credentials is hidden."""
    value = _rule_value(rule)
    shown = "" if _is_empty(value) else "(value hidden: may hold credentials)" if SENSITIVE.search(str(value)) \
        else _show(_norm(value))
    if not rule.get("LeftHandDataSource") and shown:  # a design's connector text, kept whole: "Team = AT"
        return shown
    return f"{rule.get('LeftHandDataSource') or '(no data source)'} {rule.get('OperatorType') or 'equals'} {shown}".strip()


def _split_text(rule: dict) -> dict:
    """A design's rule kept as its connector's text ("RoutingCountry = FR") as data source, operator and value."""
    m = re.fullmatch(r"([^=|\n]+?)\s*=\s*([^=|\n]+)", _norm(_rule_value(rule) or ""))
    if rule.get("LeftHandDataSource") or not m:
        return rule
    return {**rule, "LeftHandDataSource": m[1], "OperatorType": "equals", "RightHandFixedValue": m[2]}


def _exclusive(a: dict, b: dict) -> bool:
    """Whether no call can match both rules: the same data source equal to two texts, or starting with two that
    do not start with each other. Letter case and data sources in the values leave it open."""
    a, b = _split_text(a), _split_text(b)
    source = str(a.get("LeftHandDataSource") or "").lower()
    if not source or source != str(b.get("LeftHandDataSource") or "").lower():
        return False
    if a.get("DataType") != b.get("DataType"):
        return False
    x, y = _norm(_rule_value(a)).lower(), _norm(_rule_value(b)).lower()
    ops = {a.get("OperatorType"), b.get("OperatorType")}
    if "$(" in x + y or not ops <= {"equals", "starts with"}:
        return False
    if ops == {"equals"}:
        return x != y
    if a.get("OperatorType") == "equals":
        return not x.startswith(y)
    if b.get("OperatorType") == "equals":
        return not y.startswith(x)
    return not x.startswith(y) and not y.startswith(x)


def _rules_by_condition(a: dict, b: dict) -> bool:
    """Whether both applets are Data Routers whose rules the export holds in full (else: compared as paths)."""
    for x in (a, b):
        if x.get("type") != export.DATA_ROUTER or x.get("unsupported"):
            return False
        rules = (x.get("settings") or {}).get("RoutingRules") or []
        if not all(isinstance(r, dict) for r in rules) or any(
                k.startswith("RoutingRules.") and not (k[13:].isdigit() and int(k[13:]) < len(rules))
                for k in x.get("next") or {}):
            return False
    return True


def _router_findings(name: str, kind: str | None, a: dict, b: dict, report: dict) -> None:
    """Compare two Data Routers' rules by their condition, not by their position (user, 2026-12-15): one rule
    more or fewer is one difference. VCC takes the first rule that matches, so another order is a difference
    when a call could match two rules that go to different applets, else a note."""
    diffs, notes = report["differences"], report["notes"]
    xs, ys = ((x.get("settings") or {}).get("RoutingRules") or [] for x in (a, b))
    to_a, to_b = ([(x.get("next") or {}).get(f"RoutingRules.{i}", "") for i in range(len(rules))]
                  for x, rules in ((a, xs), (b, ys)))
    left, right = list(range(len(xs))), list(range(len(ys)))
    pairs: list[tuple[int, int]] = []

    def pair(key_a, key_b, unique: bool = False) -> list[tuple[int, int]]:
        """Pair the rules left with the same key: in order, or only where one on each side has it."""
        made = []
        for i in list(left):
            found = [j for j in right if key_b(j) == key_a(i)]
            if found and not (unique and (len(found) > 1 or sum(key_a(k) == key_a(i) for k in left) > 1)):
                made.append((i, found[0]))
                right.remove(found[0])
        for i, _ in made:
            left.remove(i)
        pairs.extend(made)
        return made

    def goes(to: str) -> str:
        return f"'{to}'" if to else "(no applet)"

    # The same condition and applet first, so that a condition written twice pairs with its own.
    pair(lambda i: (_condition(xs[i]), to_a[i]), lambda j: (_condition(ys[j]), to_b[j]))
    pair(lambda i: _condition(xs[i]), lambda j: _condition(ys[j]))
    for i, j in pair(lambda i: plus_as_and(_condition(xs[i])).lower(), lambda j: plus_as_and(_condition(ys[j])).lower()):
        notes.append(_about(name, kind, f"rule '{_rule_text(xs[i])}' is the same written differently "
                                        f"(letter case or '+' / 'and'): '{_rule_text(ys[j])}' in the target"))
    for i, j in sorted(pairs):
        if to_a[i] != to_b[j]:
            diffs.append(_about(name, kind, f"rule '{_rule_text(xs[i])}' goes to another applet: "
                                            f"source {goes(to_a[i])} | target {goes(to_b[j])}"))
    # The only rule left to an applet on each side: the same rule with another condition.
    for i, j in pair(lambda i: to_a[i] or None, lambda j: to_b[j] or 0, unique=True):
        x, y = _rule_text(xs[i]), _rule_text(ys[j])
        if x == y:  # the same words: another data type, or a hidden value
            x, y = (f"{t} (data type {r.get('DataType')})" for t, r in ((x, xs[i]), (y, ys[j])))
        diffs.append(_about(name, kind, f"rule to {goes(to_a[i])} has another condition: source '{x}' | target '{y}'"))
    for i in left:
        diffs.append(_about(name, kind, f"rule '{_rule_text(xs[i])}' to {goes(to_a[i])} is only in the source "
                                        f"(rule {i + 1} of {len(xs)})"))
    for j in right:
        diffs.append(_about(name, kind, f"rule '{_rule_text(ys[j])}' to {goes(to_b[j])} is only in the target "
                                        f"(rule {j + 1} of {len(ys)})"))

    ordered = sorted(pairs)
    swapped = [(p, q) for n, p in enumerate(ordered) for q in ordered[n + 1:] if p[1] > q[1]]
    # A call matching both goes to the first one's applet: p in the source, q in the target.
    matter = [(p, q) for p, q in swapped if to_a[p[0]] != to_b[q[1]]
              and not (_exclusive(xs[p[0]], xs[q[0]]) or _exclusive(ys[p[1]], ys[q[1]]))]
    what = "the rules both have" if left or right else "the same rules"
    if matter:
        p, q = matter[0]
        more = f" (and {len(matter) - 1} more pairs)" if len(matter) > 1 else ""
        diffs.append(_about(name, kind, f"has {what} in another order, which matters for a call that matches two of "
                                        f"them: '{_rule_text(xs[p[0]])}' is before '{_rule_text(xs[q[0]])}' in the "
                                        f"source and after it in the target{more}"))
    elif swapped:
        notes.append(_about(name, kind, f"has {what} in another order; no call can match two rules that go to "
                                        "different applets, so it routes the same"))


def pair_names(source: list[str], target: list[str]) -> dict[str, str]:
    """Target name -> source name for applets only one side has by name that are the same name written
    differently ('+' / 'and', a cut at VCC's 50 characters): each paired only when the match is unique."""
    only_s = [n for n in source if n not in set(target)]
    only_t = [n for n in target if n not in set(source)]
    pairs = {}
    for t in only_t:
        found = [n for n in only_s if same_name(n, t)]
        if len(found) == 1 and [x for x in only_t if same_name(found[0], x)] == [t]:
            pairs[t] = found[0]
    return pairs


def _renamed(doc: dict, renames: dict[str, str]) -> dict:
    """A copy of a document with its applets renamed (and every connection to them)."""
    if not renames:
        return doc
    doc = json.loads(json.dumps(doc, default=str))
    for a in doc["applets"]:
        a["name"] = renames.get(a["name"], a["name"])
        a["next"] = {k: renames.get(v, v) for k, v in (a.get("next") or {}).items()}
    plan = doc.get("plan") or {}
    if plan.get("initialApplet") in renames:
        plan["initialApplet"] = renames[plan["initialApplet"]]
    return doc


def compare_docs(source: dict, target: dict) -> dict:
    """Return {"differences": [...], "problems": [...], "notes": [...]} for two read_plan() documents."""
    report: dict[str, list[str]] = {"differences": [], "problems": [], "notes": []}
    renames = pair_names([a["name"] for a in source["applets"]], [a["name"] for a in target["applets"]])
    kinds = {a["name"]: a.get("kind") for a in source["applets"]}
    for t, s in sorted(renames.items(), key=lambda x: x[1]):
        report["notes"].append(_about(s, kinds.get(s), f"is named '{t}' in the target: the same name "
                                                       f"({why_same(s, t)})"))
    target = _renamed(target, renames)
    src = {a["name"]: a for a in source["applets"]}
    dst = {a["name"]: a for a in target["applets"]}

    for side, only in (("target", dst.keys() - src.keys()), ("source", src.keys() - dst.keys())):
        if importer.AUX_SDS in only:  # made by import-plan to keep missing data sources in the account
            only.discard(importer.AUX_SDS)
            keys = [d.get("Key") for d in ((dst if side == "target" else src)[importer.AUX_SDS].get("settings") or {})
                    .get("DataSources") or []]
            report["notes"].append(Finding(f"'{importer.AUX_SDS}' is only in the {side} plan: the auxiliary Set Data "
                                           f"Source vccflow keeps so that these data sources exist: "
                                           f"{', '.join(map(str, keys))}", section=ONE_SIDE))
        for name in sorted(only):
            where = "only in the target plan" if side == "target" else "missing in the target plan"
            kind = (dst if side == "target" else src)[name].get("kind")
            report["differences"].append(Finding(f"applet '{name}' ({kind}) is {where}", section=ONE_SIDE))

    for name in sorted(src.keys() & dst.keys()):
        a, b = src[name], dst[name]
        kind = a.get("kind")
        diffs = report["differences"]
        if kind != b.get("kind"):
            diffs.append(_about(name, None, f"applet type: source {kind} | target {b.get('kind')}"))
            continue
        an, bn = a.get("next", {}), b.get("next", {})
        by_condition = _rules_by_condition(a, b)
        if by_condition:
            _router_findings(name, kind, a, b, report)
            an = {k: v for k, v in an.items() if not k.startswith("RoutingRules.")}
            bn = {k: v for k, v in bn.items() if not k.startswith("RoutingRules.")}
        for key in sorted(set(an) | set(bn)):
            if key not in bn:
                diffs.append(_about(name, kind, f"path {key} is missing in the target (source goes to '{an[key]}')"))
            elif key not in an:
                diffs.append(_about(name, kind, f"path {key} is missing in the source (target goes to '{bn[key]}')"))
            elif an[key] != bn[key]:
                diffs.append(_about(name, kind, f"path {key} is different: source '{an[key]}' | target '{bn[key]}'"))
        if a.get("unsupported") or b.get("unsupported"):
            if "form" in a and "form" in b:
                report["notes"].append(_about(name, kind, f"({kind}) compared through its editor page fields only",
                                              PAGE_FIELDS))
                _setting_findings(name, kind, a["form"], b["form"], report, "field")
            else:
                report["notes"].append(_about(name, kind, f"({kind}) settings not compared: its editor page fields "
                                                          "are not in the export (made before they were saved)"))
        else:
            sa, sb = a.get("settings") or {}, b.get("settings") or {}
            if a.get("type") == b.get("type") == export.ACD:
                _acd_group_findings(name, kind, sa, sb, report)
                # Fixed choices as the page words them ("Random", "First Retry"); an unknown code stays as it is.
                sa = {k: ACD_LABELS.get(k, {}).get(str(v), v) for k, v in sa.items() if k != "Groups"}
                sb = {k: ACD_LABELS.get(k, {}).get(str(v), v) for k, v in sb.items() if k != "Groups"}
            if a.get("type") == b.get("type") == export.PRIORITY:
                # As the page words them ("Highest"): VCC sends 0.9 and the editor posts "0.9".
                sa = {k: export.PRIORITY_LABELS.get(str(v), v) if k == "Priority" else v for k, v in sa.items()}
                sb = {k: export.PRIORITY_LABELS.get(str(v), v) if k == "Priority" else v for k, v in sb.items()}
            if a.get("type") == b.get("type") == export.COLLECT_INPUT:
                # "Maximum input prompts" as the page words it: 0 is "Maximum".
                sa = {k: "Maximum" if k == "TimeoutCount" and str(v) == "0" else v for k, v in sa.items()}
                sb = {k: "Maximum" if k == "TimeoutCount" and str(v) == "0" else v for k, v in sb.items()}
            if a.get("type") == b.get("type") == export.SKILL_TAGGER:
                _skill_findings(name, kind, sa, sb, report)
                sa = {k: v for k, v in sa.items() if k not in SKILL_LISTS}
                sb = {k: v for k, v in sb.items() if k not in SKILL_LISTS}
            if keyed(sa.get("DataSources")) and keyed(sb.get("DataSources")):
                _data_source_findings(name, kind, sa["DataSources"], sb["DataSources"], report)
                sa, sb = ({k: v for k, v in x.items() if k != "DataSources"} for x in (sa, sb))
            if by_condition:
                sa = {k: v for k, v in sa.items() if k != "RoutingRules"}
                sb = {k: v for k, v in sb.items() if k != "RoutingRules"}
            _setting_findings(name, kind, sa, sb, report)
        am = {m["property"]: m for m in a.get("media", [])}
        bm = {m["property"]: m for m in b.get("media", [])}
        for prop in sorted(set(am) | set(bm)):
            if prop not in bm or prop not in am:
                side = "target" if prop not in bm else "source"
                diffs.append(_about(name, kind, f"audio {prop} is missing in the {side}"))
                continue
            # The content decides, not the label VCC keeps for an upload ("SSML30"; user, 2026-12-21).
            x, y = am[prop].get("name"), bm[prop].get("name")
            named = f"audio name: source '{x}' | target '{y}'"
            if not (am[prop].get("sha256") and bm[prop].get("sha256")):
                if x != y:
                    diffs.append(_about(name, kind, named))
            elif am[prop]["sha256"] == bm[prop]["sha256"]:
                if x != y:
                    report["notes"].append(_about(name, kind, f"{named}: the same audio, the content is identical"))
            elif x != y:
                diffs.append(_about(name, kind, f"audio {prop} has different content: source '{x}' | target '{y}'"))
            else:
                # Files VCC keeps under a GUID (ACD, Dial In Config) have no name: the slot says which one.
                what = f"'{x}'" if x else prop
                diffs.append(_about(name, kind, f"audio {what} has different content"))

    for key, label in (("initialApplet", "initial applet"), ("reportingGroupName", "reporting group")):
        x, y = source["plan"].get(key), target["plan"].get(key)
        if x != y and not (_is_empty(x) and _is_empty(y)):
            report["differences"].append(f"{label}: source {_show(x)} | target {_show(y)}")

    _outbound_clid_findings(source, target, report)

    for side, doc in (("source", source), ("target", target)):
        names = {a["name"] for a in doc["applets"]}
        for a in doc["applets"]:
            for key, to in a.get("next", {}).items():
                if to not in names:
                    detail = f"path {key} goes to '{to}', which is not in the plan"
                    report["problems"].append(Finding(f"{side}: '{a['name']}' {detail}", a["name"], a.get("kind"),
                                                      f"{side}: {detail}"))
            report["problems"] += [Finding(f"{side}: {p}", a["name"], a.get("kind"))
                                   for p in a.get("connectionProblems", [])]
            if (selected := export.dial_in_config_empty_selection(a)) is not None:
                detail = f"selects configuration {selected}, which is empty (no applet, alternative text or announcement)"
                report["problems"].append(Finding(f"{side}: '{a['name']}' {detail}", a["name"], a.get("kind"),
                                                  f"{side}: {detail}"))
        kinds = {a["name"]: a.get("kind") for a in doc["applets"]}
        for applet, warning in textcheck.plan_warnings(doc):
            detail = f"{side}: {warning}: {textcheck.ADVICE}"
            report["problems"].append(Finding(f"{side}: '{applet}' {warning}" if applet else f"{side}: {warning}",
                                              applet, kinds.get(applet), detail))
    return report


def compare_plans(source_portal: PortalClient, source_id: str, source_name: str,
                  target_portal: PortalClient, target_id: str, target_name: str,
                  source_metadata: dict | None = None, target_metadata: dict | None = None) -> dict:
    source = read_plan(source_portal, source_id, source_name, source_metadata)
    target = read_plan(target_portal, target_id, target_name, target_metadata)
    report = compare_docs(source, target)
    existing = target_portal.list_data_sources(target_id)
    if existing is None:
        report["notes"].append("could not read the target account's data sources: not checked")
    else:
        readable = [a for a in source["applets"] if not a.get("unsupported")]
        missing, notes = importer.check_data_sources(readable, existing)
        report["problems"] += missing
        report["notes"] += notes
    return report


def compare_exports(source_dir: Path, target_dir: Path) -> dict:
    """Compare two saved exports. The account's data source list is not in an export, so it is not checked."""
    report = compare_docs(load_export(source_dir), load_export(target_dir))
    report["notes"].append("compared saved exports: data sources in the target account not checked")
    return report


def _place(item: str) -> str:
    """Where a line goes: an applet name, or PLAN / ONE_SIDE / PAGE_FIELDS. Plain strings are plan-level."""
    section = getattr(item, "section", PLAN)
    applet = getattr(item, "applet", None)
    return section if section == PAGE_FIELDS or applet is None else applet


def _section(items: list[str], lines: list[str]) -> None:
    """Plan-level lines first, then applets in one plan only, then one block per applet."""
    groups: dict[str, list[str]] = {}
    for x in items:
        groups.setdefault(_place(x), []).append(x)
    for place, title in ((PLAN, "Plan"), (ONE_SIDE, "Applets in one plan only")):
        if place in groups:
            lines.append(f"  {title}")
            lines += [f"    {x}" for x in groups.pop(place)]
    if PAGE_FIELDS in groups:
        found = groups.pop(PAGE_FIELDS)
        by_kind: dict[str, list[str]] = {}
        for x in found:
            by_kind.setdefault(x.kind or "?", []).append(f"'{x.applet}'")
        lines.append(f"  Compared through their editor page fields only ({importer.count(len(found), 'applet')})")
        lines += [f"    {kind}: {', '.join(names)}" for kind, names in sorted(by_kind.items())]
    for name in sorted(groups, key=str.lower):
        found = groups[name]
        kind = next((x.kind for x in found if x.kind), None)
        lines.append(f"  '{name}'" + (f" ({kind})" if kind else "") + f": {len(found)}")
        lines += [f"    {x.detail}" for x in found]


def format_report(report: dict) -> str:
    """The report grouped: a summary line, then per section the plan-level lines and one block per applet."""
    diffs = report["differences"]
    places = [_place(x) for x in diffs]
    plan, one_side = places.count(PLAN), places.count(ONE_SIDE)
    applets = len(set(places) - {PLAN, ONE_SIDE})
    n = importer.count
    lines = [f"SUMMARY: {n(len(diffs), 'difference')} ({plan} plan-level, {n(one_side, 'applet')} in one plan only, "
             f"{len(diffs) - plan - one_side} in {n(applets, 'applet')}), "
             f"{n(len(report['problems']), 'problem')}, {n(len(report['notes']), 'note')}", ""]
    for key, title in (("differences", "DIFFERENCES"), ("problems", "PROBLEMS"), ("notes", "NOTES")):
        lines.append(f"{title} ({len(report[key])})")
        _section(report[key], lines)
    return "\n".join(lines)
