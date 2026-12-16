"""When two names written differently are the same name (user, 2026-12-14).

- "+" and "and" are the same: VCC refuses "+" in applet names, so designs and plans write either
  ("Schedule FR Dispatching OT and Holidays" / schedule "FR Dispatching OT + Holidays").
- VCC accepts at most NAME_MAX characters in an applet name. A longer name is cut: by whoever typed it
  into the portal (the field stops at 50: "Set Failure Menu IVR for Dispatching Closed Callba") or at the
  last whole word that fits (vccflow's converter: "Set Failure Menu IVR for Dispatching Closed"). Both
  cuts of one name are the same name.

Used by the comparisons (applets paired by name, names in settings) and by imports and copies (schedules,
plans and applets looked up by name in the target account).
"""

from __future__ import annotations

import re
from typing import Iterable

NAME_MAX = 50
# A cut name keeps at least this much of the name: shorter prefixes are other names ("Set" vs "Set Failure ...").
MIN_CUT = NAME_MAX // 2


def plus_as_and(name: str) -> str:
    """The name with "+" written "and" and spaces in a row as one."""
    return re.sub(r"\s+", " ", re.sub(r"\s*\+\s*", " and ", str(name))).strip()


def _cut_of(short: str, long: str) -> bool:
    """Whether `short` is `long` cut at NAME_MAX characters, or cut back to a whole word, as VCC names are."""
    if len(short) < MIN_CUT or len(long) <= len(short) or not long.startswith(short):
        return False
    if len(long) < NAME_MAX:  # the longer one must be at the limit (cut) or over it (the full name)
        return False
    return len(short) == NAME_MAX or long[len(short)] == " " or short.endswith(" ")


def same_name(a: str, b: str, cut: bool = True) -> bool:
    """Whether a and b name the same thing: equal once "+" is "and" (letter case kept: a case-only
    difference is reported elsewhere), or, with `cut`, one is the other cut to VCC's length."""
    if a == b:
        return True
    x, y = plus_as_and(a), plus_as_and(b)
    if x == y:
        return True
    if not cut:
        return False
    short, long = (x, y) if len(x) <= len(y) else (y, x)
    return _cut_of(short, long)


def why_same(a: str, b: str) -> str:
    """How two names that same_name() pairs differ, for a note."""
    if re.sub(r"\s+", " ", str(a)).strip() == re.sub(r"\s+", " ", str(b)).strip():
        return "only the spaces differ"
    if plus_as_and(a) == plus_as_and(b):
        return "'+' is 'and'"
    return f"one is the other cut to {NAME_MAX} characters"


def find(name: str, candidates: Iterable[str], cut: bool = True) -> str | None:
    """The candidate that is `name`: the same text, else the only one same_name() pairs with it."""
    names = list(candidates)
    if name in names:
        return name
    found = [c for c in names if same_name(name, c, cut)]
    return found[0] if len(found) == 1 else None
