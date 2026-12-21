"""Applet settings for the UI: secrets replaced before anything is shown or saved, and settings as rows."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from typing import Any

from vccflow import compare, export, portal
from vccflow.ui import texts

SENSITIVE = compare.SENSITIVE
REFERENCE = re.compile(r"[$#]\([^()]*\)")  # $(data source) and #(custom configuration) name a value, they don't hold it
# Fields that name something: the sibling "Value" of a sensitive name is hidden, the name itself is not.
NAMES = re.compile(r"^(key|name|label|metabasekey|crmfield|.*datasource(name)?)$", re.I)
VALUES = re.compile(r"value$", re.I)
KEY_FILE = "ui-cache.key"
MAX_SHOWN = 4000
RULE = "Rule: "
SOURCE = "Data source: "
# The settings that are entries of a list, by how their name starts.
ENTRIES = (RULE, SOURCE, "Skill: ", "Dynamic skill: ", "Group ", "Audio: ", f"{texts.F_PROPERTY} ",
           f"{texts.F_SPECIAL_DAY} ")
CHECKSUM = " (checksum "  # of an audio file's content: what is compared, not the name
WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def hash_key() -> bytes:
    """This computer's key for the hashes of hidden values, kept with the logins (never in git or an export).
    Without it, a short password could be guessed from its hash in a saved result."""
    folder = portal.SESSIONS_DIR
    path = folder / KEY_FILE
    if not path.exists():
        folder.mkdir(exist_ok=True)
        try:
            with path.open("xb") as f:  # both panels may get here at once: the first one's key counts
                f.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
    return path.read_bytes()


def hidden(value: Any, key: bytes) -> str:
    """What replaces a secret: equal secrets give equal texts, so a comparison still sees a difference. The
    word "password" in it makes compare.py treat it as sensitive too."""
    digest = hmac.new(key, compare._norm(value).encode("utf-8"), hashlib.sha256).hexdigest()
    return f"(hidden: may hold a password; mark {digest[:12]})"


def scrub(value: Any, key: bytes, secret: bool = False) -> Any:
    """The value with everything that may hold a credential replaced by hidden()."""
    if isinstance(value, dict):
        named = any(isinstance(v, str) and NAMES.match(str(k)) and SENSITIVE.search(v) for k, v in value.items())
        out = {}
        for k, v in value.items():
            name = str(k)
            if NAMES.match(name) and isinstance(v, str) and not secret:
                out[k] = v
            else:
                out[k] = scrub(v, key, secret or bool(SENSITIVE.search(name)) or (named and bool(VALUES.search(name))))
        return out
    if isinstance(value, list):
        return [scrub(v, key, secret) for v in value]
    if value is None or isinstance(value, bool) or value == "":
        return value
    if REFERENCE.fullmatch(str(value).strip()):
        return value
    if secret or (isinstance(value, str) and SENSITIVE.search(value)):
        return hidden(value, key)
    return value


def scrub_applet(entry: dict, key: bytes) -> dict:
    """An applet from export.read_applet() without secrets; names and connections stay as they are."""
    return {k: scrub(v, key) if k in ("settings", "form") else v for k, v in entry.items()}


def shown(value: Any) -> str:
    if compare._is_empty(value):
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_SHOWN else f"{text[:MAX_SHOWN]}…"


def _flat(value: Any, path: str, out: dict[str, str]) -> None:
    if compare._is_empty(value):
        return
    if isinstance(value, dict):
        for k, v in value.items():
            _flat(v, f"{path}.{k}" if path else str(k), out)
    elif isinstance(value, list) and all(isinstance(x, dict) for x in value):
        for i, x in enumerate(value, 1):
            _flat(x, f"{path} {i}", out)
    else:
        out[path] = shown(value)


def _put(out: dict[str, str], name: str, text: str) -> None:
    """Add a row; a second row of the same name (a rule written twice) keeps its own."""
    n, key = 2, name
    while key in out:
        key, n = f"{name} ({n})", n + 1
    out[key] = text


def flatten(entry: dict | None, rules_at: dict[str, int] | None = None) -> dict[str, str]:
    """An applet as {setting: text}. Rules, skills and groups are named by what they are, not by their position,
    so that the two sides line up the way compare.py compares them. rules_at gets the number of each rule."""
    if not entry:
        return {}
    out: dict[str, str] = {}
    settings = dict((entry.get("form") if entry.get("unsupported") else entry.get("settings")) or {})
    nxt = dict(entry.get("next") or {})
    kind = None if entry.get("unsupported") else entry.get("type")
    if kind == export.DATA_ROUTER:
        rules = settings.get("RoutingRules") or []
        if all(isinstance(r, dict) for r in rules):
            settings.pop("RoutingRules", None)
            for i, r in enumerate(rules):
                _put(out, f"{RULE}{compare._rule_text(r)}", f"→ {nxt.pop(f'RoutingRules.{i}', '') or '(no applet)'}")
                if rules_at is not None:
                    rules_at[list(out)[-1]] = i + 1
    if compare.keyed(settings.get("DataSources")):
        for d in settings.pop("DataSources"):
            out[SOURCE + d["Key"]] = shown(d.get("Value"))
    if kind == export.SKILL_TAGGER:
        for key, what in compare.SKILL_LISTS.items():
            for s in settings.pop(key, None) or []:
                _put(out, f"{what.capitalize()}: {s['Name'].lower()}", compare._requirement(s))
    if kind == export.ACD:
        for g in settings.pop("Groups", None) or []:
            _put(out, f"Group {g['Slot'] + 1}", compare._group(g))
        settings = {k: portal.ACD_LABELS.get(k, {}).get(str(v), v) for k, v in settings.items()}
    if kind == export.PRIORITY and "Priority" in settings:
        settings["Priority"] = export.PRIORITY_LABELS.get(str(settings["Priority"]), settings["Priority"])
    _flat(settings, "", out)
    for k, v in nxt.items():
        _put(out, f"→ {k}", str(v))
    for m in entry.get("media") or []:
        checksum = f"{CHECKSUM}{m['sha256'][:8]})" if m.get("sha256") else ""
        _put(out, f"Audio: {m['property']}", f"{m.get('name') or 'audio file'}{checksum}")
    return out


def alphabetical(name: str) -> tuple:
    """Sort key: letter case ignored, numbers by value ("Group 2" before "Group 10"), weekdays as in the week."""
    low = name.lower()
    if low in WEEK:
        return [(1, 0, WEEK[0])], WEEK.index(low)
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p) for p in re.split(r"(\d+)", low) if p], 0


def difference(name: str, a: dict[str, str], b: dict[str, str]) -> str:
    """"" (the same), "different", or "one side": an entry of a list (a rule, a data source...) that only one of
    them has (user, 2026-12-21). Another setting without a value is a difference: both have the setting."""
    if (name in a) != (name in b) and name.startswith(ENTRIES):
        return "one side"
    x, y = a.get(name, ""), b.get(name, "")
    if CHECKSUM in x and CHECKSUM in y:
        x, y = (v.rsplit(CHECKSUM, 1)[1] for v in (x, y))
    return "different" if compare._norm(x) != compare._norm(y) else ""


def applet_rows(left: dict | None, right: dict | None) -> list[tuple[str, str, str, str]]:
    """(setting, left, right, difference()), alphabetically; a Data Router's rules come first, in the
    left one's order and with their number (user, 2026-12-21). A number that is another one on the right is
    said there: one rule more moves all the next ones, which is no difference by itself."""
    at_left, at_right = {}, {}
    a, b = flatten(left, at_left), flatten(right, at_right)
    rules = side_by_side({k: a[k] for k in at_left}, {k: b[k] for k in at_right})
    out = []
    for k, x, y in rules:
        n, m = at_left.get(k), at_right.get(k)
        number = n or (m if left is None else None)
        label = f"Rule {number}: {k.removeprefix(RULE)}" if number else k
        out.append((label, x, f"{y} (rule {m} here)" if m and m != number else y, difference(k, a, b)))
    rest = {k for k in (*a, *b) if k not in at_left and k not in at_right}
    for k in sorted(rest, key=alphabetical):
        out.append((k, a.get(k, ""), b.get(k, ""), difference(k, a, b)))
    return out


def side_by_side(left: dict[str, str], right: dict[str, str]) -> list[tuple[str, str, str]]:
    """The rows of two flatten() results: the left's order, with the right's own rows after the one they follow."""
    order = list(left)
    at = -1
    for k in right:
        if k in left:
            at = order.index(k)
        else:
            at += 1
            order.insert(at, k)
    return [(k, left.get(k, ""), right.get(k, "")) for k in order]
