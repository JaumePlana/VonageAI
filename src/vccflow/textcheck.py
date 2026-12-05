"""Characters that look like an ordinary space, or like nothing, in names and values.

VCC compares data sources, their values and applet names character by character: a non-breaking space copied
from Visio, Word or Outlook looks like a space but does not equal one, so a Data Router rule or a lookup quietly
fails (user, 2026-12-05: warn about them; newlines and tabs are expected only in Data Connectors, whose
definitions hold JavaScript code or SOQL statements).
"""

from __future__ import annotations

import re
from typing import Any, Iterator

# What each character is called in a warning; shown as [NAME] where it is.
ODD = {
    " ": "NBSP", " ": "NARROW NBSP", " ": "FIGURE SPACE", "⁠": "WORD JOINER",
    "​": "ZERO-WIDTH SPACE", "‌": "ZERO-WIDTH NON-JOINER", "‍": "ZERO-WIDTH JOINER",
    "﻿": "BOM", "­": "SOFT HYPHEN", "　": "IDEOGRAPHIC SPACE",
    "\t": "TAB", "\n": "NEWLINE", "\r": "CARRIAGE RETURN", " ": "LINE SEPARATOR", " ": "PARAGRAPH SEPARATOR",
    **{chr(c): "WIDE SPACE" for c in range(0x2000, 0x200B) if chr(c) != " "},
}
LINE_BREAKS = {"\t", "\n", "\r"}  # expected in Data Connector definitions
DESCRIPTION = {
    "NBSP": "a non-breaking space", "NARROW NBSP": "a narrow non-breaking space", "FIGURE SPACE": "a figure space",
    "WORD JOINER": "a word joiner", "ZERO-WIDTH SPACE": "a zero-width space",
    "ZERO-WIDTH NON-JOINER": "a zero-width non-joiner", "ZERO-WIDTH JOINER": "a zero-width joiner",
    "BOM": "a byte order mark", "SOFT HYPHEN": "a soft hyphen", "IDEOGRAPHIC SPACE": "an ideographic space",
    "TAB": "a tab", "NEWLINE": "a newline", "CARRIAGE RETURN": "a carriage return",
    "LINE SEPARATOR": "a line separator", "PARAGRAPH SEPARATOR": "a paragraph separator",
    "WIDE SPACE": "a typographic space",
}
DATA_CONNECTOR = "Data Connector"
# Values never shown: they may hold credentials (as compare.SENSITIVE).
SENSITIVE = re.compile(r"ApiInteractionDefinition|secret|password|token|bearer|authorization|api_?key", re.I)


def odd_characters(text: str, allow: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """The descriptions of the odd characters in text, in order of first appearance."""
    out: list[str] = []
    for c in text:
        if c in ODD and c not in allow and DESCRIPTION[ODD[c]] not in out:
            out.append(DESCRIPTION[ODD[c]])
    return out


def visible(text: str, allow: set[str] | frozenset[str] = frozenset(), width: int = 120) -> str:
    """text with each odd character shown as [NAME], cut around the first one if long."""
    shown = "".join(f"[{ODD[c]}]" if c in ODD and c not in allow else c for c in text)
    if len(shown) > width:
        at = max(shown.find("[") - width // 3, 0)
        shown = ("..." if at else "") + shown[at:at + width] + "..."
    return shown


def _strings(value: Any, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f"{path}[{i}]")


def problems(text: str, allow: set[str] | frozenset[str] = frozenset(), ends: bool = True) -> list[str]:
    """What is wrong with a name or value: odd characters, a space at its start or end (ends; user, 2026-12-05:
    Viessmann-test has "CallbackAnnouncement" and "CallbackAnnouncement " as two data sources), and a data source
    reference "$( name )" with a space inside its brackets."""
    out = odd_characters(text, allow)
    if ends and text != text.lstrip(" "):
        out.append("a space at the start")
    if ends and text != text.rstrip(" "):
        out.append("a space at the end")
    refs = [m for m in re.findall(r"\$\(([^()]*)\)", text) if m != m.strip(" ")]
    if refs:
        out.append("a space inside " + ", ".join(f"'$({m})'" for m in dict.fromkeys(refs)))
    return out


def plan_warnings(doc: dict) -> list[tuple[str | None, str]]:
    """(applet name or None for the plan, warning) for every odd character, and every space at the start or end,
    of a vccflow.plan/1 document's names and settings. Data Connectors may hold newlines and tabs, and their
    definitions (code) may start or end with spaces; values that may hold credentials are not shown."""
    out: list[tuple[str | None, str]] = []
    name = (doc.get("plan") or {}).get("name") or ""
    if bad := problems(name):
        out.append((None, f"the plan name {visible(name)!r} contains {', '.join(bad)}"))
    for a in doc.get("applets", []):
        connector = a.get("kind") == DATA_CONNECTOR
        allow = LINE_BREAKS if connector else frozenset()
        if bad := problems(a["name"]):
            out.append((a["name"], f"the applet name {visible(a['name'])!r} contains {', '.join(bad)}"))
        for path, v in _strings({"settings": a.get("settings"), "form": a.get("form")}, ""):
            if not (bad := problems(v, allow, ends=not connector)):
                continue
            path = path.split(".", 1)[1] if "." in path else path
            if connector or SENSITIVE.search(path):
                out.append((a["name"], f"{path} contains {', '.join(bad)} (value not shown)"))
            else:
                out.append((a["name"], f"{path} {visible(v)!r} contains {', '.join(bad)}"))
    return out


ADVICE = "it does not equal the same text with ordinary spaces only between words: correct it"
