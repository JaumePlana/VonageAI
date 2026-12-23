"""The tree both panels show: each row is one thing in the left account, the right one or both. No Qt.

Workspace holds what was read of both accounts and turns it into rows; a row's state gives its colour.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterator

from vccflow import compare
from vccflow.importer import AUX_SDS
from vccflow.names import same_name
from vccflow.ui import settings, texts
from vccflow.ui.inventory import AUDIO, CONTAINERS, PLANS, Container, Item, PlanData, applet_key


class State(Enum):
    NEUTRAL = "neutral"      # nothing to compare with: one account connected, or a list that could not be read
    EQUAL = "equal"
    ONE_SIDE = "one side"
    DIFFERENT = "different"
    UNKNOWN = "unknown"      # in both, not compared yet


# What the usage of an item of these lists is made of: see inventory.uses().
DATA_SOURCES = "data-sources"
USAGE = {DATA_SOURCES: ("set", "read"), "custom-configurations": ("config",)}
# Lists whose items have properties: each sets a data source by its key.
PROPERTY_LISTS = ("plans", "mappings", "destinations")
PROPERTY = f"{texts.F_PROPERTY} "
PATH = " / "  # as the title of the details


def where(row: "Row") -> str:
    """Where the row is in the tree: "Interaction Plans / FR Hotline Voice / Announcer Emergency"."""
    parts = []
    while row is not None and row.kind != ROOT:
        it = row.items[0] or row.items[1]
        parts.insert(0, texts.CONTAINERS[row.container] if row.kind == CONTAINER else it.label or it.name or texts.NO_NAME)
        row = row.parent
    return PATH.join(parts)


ROOT, CONTAINER, ITEM, PLAN, APPLET, FOLDER = "root", "container", "item", "plan", "applet", "folder"
_ids = itertools.count(1)


@dataclass(eq=False)
class Row:
    kind: str
    items: list[Item | None]
    parent: "Row | None" = None
    container: str = ""
    children: list["Row"] = field(default_factory=list)
    state: State = State.NEUTRAL
    differences: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    expanded: bool = False
    position: int = 0  # among its parent's children
    id: int = field(default_factory=lambda: next(_ids))

    @property
    def both(self) -> bool:
        return self.items[0] is not None and self.items[1] is not None

    def below(self) -> Iterator["Row"]:
        """Every row under this one."""
        for c in self.children:
            yield c
            yield from c.below()

    def adopt(self, children: list["Row"]) -> None:
        self.children = children
        for i, c in enumerate(children):
            c.parent, c.position = self, i


@dataclass
class Side:
    """What has been read of one account."""

    account: str | None = None
    lists: dict[str, list[Item]] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)  # container -> why its list could not be read
    plans: dict[str, PlanData] = field(default_factory=dict)

    def plan(self, plan_id: str) -> PlanData:
        return self.plans.setdefault(plan_id, PlanData())


def _order(pair: list[Item | None]) -> tuple:
    i = pair[0] or pair[1]
    return i.name.lower(), i.name, i.hint


def pair(container: Container, left: list[Item], right: list[Item]) -> list[list[Item | None]]:
    """The items of both accounts as pairs, sorted by name; what one account lacks is None."""
    pairs: list[list[Item | None]] = []
    a, b = list(left), list(right)
    for key in container.passes:
        waiting: dict = {}
        for y in b:
            if (k := key(y)) is not None:
                waiting.setdefault(k, []).append(y)
        rest, taken = [], set()
        for x in a:
            k = key(x)
            if k is not None and waiting.get(k):
                y = waiting[k].pop(0)
                taken.add(id(y))
                pairs.append([x, y])
            else:
                rest.append(x)
        a, b = rest, [y for y in b if id(y) not in taken]
    return sorted(pairs + [[x, None] for x in a] + [[None, y] for y in b], key=_order)


def pair_applets(left: list[dict], right: list[dict]) -> list[list[Item | None]]:
    """A plan's applets paired by name as compare-plans does ('+' is 'and', names cut at 50 characters)."""
    def item(a: dict) -> Item:
        return Item(a["name"], applet_key(a), hint=a["appletType"], raw=a)

    renames = compare.pair_names([a["name"] for a in left], [a["name"] for a in right])
    xs, ys = {a["name"]: item(a) for a in left}, {renames.get(a["name"], a["name"]): item(a) for a in right}
    return sorted(([xs.get(n), ys.get(n)] for n in xs.keys() | ys.keys()), key=_order)


def folders(files: list[Row]) -> list[Row]:
    """The audio files as a tree of their folders (user, 2026-12-21); in each, its folders first."""
    top = Row(FOLDER, [None, None])
    made: dict[tuple[str, ...], Row] = {(): top}
    inside: dict[int, list[Row]] = {top.id: []}
    for f in files:
        above = top
        parts = (f.items[0] or f.items[1]).name.split("/")[:-1]
        for n in range(1, len(parts) + 1):
            key = tuple(p.lower() for p in parts[:n])  # as the files are paired: letter case is no difference
            if key not in made:
                made[key] = Row(FOLDER, [None, None], container=f.container)
                inside[made[key].id] = []
                inside[above.id].append(made[key])
            above = made[key]
            for i, it in enumerate(f.items):
                if it and above.items[i] is None:
                    above.items[i] = Item(it.name.split("/")[n - 1], "folder:" + "/".join(key))
        inside[above.id].append(f)
    for row in made.values():
        row.adopt(sorted(inside[row.id], key=lambda r: (r.kind != FOLDER, _order(r.items))))
    return top.children


def _same(key: str, a, b) -> bool:
    if key == texts.F_INITIAL_APPLET and a and b and same_name(a, b):
        return True
    return not any(compare._diff(a, b))


def _keys(a: dict, b: dict) -> list[str]:
    return list(a) + [k for k in b if k not in a]


class Workspace:
    def __init__(self) -> None:
        self.sides = [Side(), Side()]
        self.root = Row(ROOT, [None, None])
        self.root.adopt([Row(CONTAINER, [Item(c.key), Item(c.key)], container=c.key)
                         for c in sorted(CONTAINERS, key=lambda c: texts.CONTAINERS[c.key].lower())])
        self._defs = {c.key: c for c in CONTAINERS}

    def container(self, key: str) -> Row:
        return next(r for r in self.root.children if r.container == key)

    def comparing(self, key: str) -> bool:
        """Whether both accounts have given this list."""
        return all(s.account and key in s.lists for s in self.sides)

    # --- rows ---

    def item_rows(self, key: str) -> list[Row]:
        """New rows for a container, with their states. A plan or folder that was expanded stays so."""
        old = {(i, it.id) for r in self.container(key).below() if r.expanded for i, it in enumerate(r.items) if it}
        rows = []
        for items in pair(self._defs[key], *(s.lists.get(key, []) for s in self.sides)):
            row = Row(PLAN if key == PLANS else ITEM, items, container=key)
            if key == PLANS:
                row.expanded = any((i, it.id) in old for i, it in enumerate(items) if it)
                row.adopt(self.applet_rows(row))
            rows.append(row)
        if key == AUDIO:
            rows = folders(rows)
            for folder in (x for r in rows for x in (r, *r.below()) if x.kind == FOLDER):
                folder.expanded = any((i, it.id) in old for i, it in enumerate(folder.items) if it)
        for row in rows:
            self.evaluate(row)
        return rows

    def listed(self, plan: Row) -> bool:
        """Whether the applets of the row's plan are known, on every side that has it."""
        return all(it.id in s.plans and s.plans[it.id].listing is not None
                   for s, it in zip(self.sides, plan.items) if it)

    def applet_rows(self, plan: Row) -> list[Row]:
        if not self.listed(plan):
            return []
        lists = [s.plans[it.id].listing if it else [] for s, it in zip(self.sides, plan.items)]
        return [Row(APPLET, items, container=plan.container) for items in pair_applets(*lists)]

    def entry(self, applet: Row, side: int) -> dict | None:
        """The applet's settings on one side, once read."""
        it, plan = applet.items[side], applet.parent.items[side]
        if it is None or plan is None or plan.id not in self.sides[side].plans:
            return None
        found = self.sides[side].plans[plan.id].entries.get(it.id)
        return found["entry"] if found else None

    # --- states ---

    def evaluate(self, row: Row) -> None:
        """Set the state of a row from what has been read, its children first."""
        for child in row.children:
            self.evaluate(child)
        self.settle(row)

    def settle(self, row: Row) -> None:
        """Set the state of a row whose children already have theirs."""
        row.differences, row.notes = [], []
        if not self.comparing(row.container):
            # Two accounts, and nothing in the way of reading the list of both: grey. Else nothing to say.
            waiting = row.kind == CONTAINER and all(s.account and row.container not in s.errors for s in self.sides)
            row.state = State.UNKNOWN if waiting else State.NEUTRAL
        elif row.kind == CONTAINER:
            row.state = self._rollup(row)
        elif not row.both:
            row.state = State.ONE_SIDE
        elif row.kind == FOLDER:
            row.state = self._rollup(row)
        elif row.kind == APPLET:
            self._applet(row)
        else:
            a, b = row.items
            row.differences = [k for k in _keys(a.data, b.data) if not _same(k, a.data.get(k), b.data.get(k))]
            if a.name != b.name and row.container != "groups":  # a group's name is one of its settings
                row.notes = [texts.NAMES_DIFFER.format(a.name, b.name)]
            row.state = State.DIFFERENT if row.differences else State.EQUAL
            if row.kind == PLAN and not row.differences:
                row.state = self._rollup(row) if self.listed(row) else State.UNKNOWN

    def _rollup(self, row: Row) -> State:
        # The auxiliary applet import-plan adds in one account is no difference, as in compare-plans.
        states = {c.state for c in row.children if not any(i and i.name == AUX_SDS for i in c.items)}
        if states & {State.DIFFERENT, State.ONE_SIDE}:
            return State.DIFFERENT
        return State.UNKNOWN if State.UNKNOWN in states else State.EQUAL

    def _applet(self, row: Row) -> None:
        x, y = row.items
        if x.hint != y.hint:
            row.differences = [texts.TYPES_DIFFER.format(x.hint, y.hint)]
            row.state = State.DIFFERENT
            return
        a, b = (self.entry(row, i) for i in (0, 1))
        if a is None or b is None:
            row.state = State.UNKNOWN
            return
        # The right plan's applets under the left plan's names, so that connections to them compare as equal.
        renames = {c.items[1].name: c.items[0].name for c in row.parent.children
                   if c.both and c.items[0].name != c.items[1].name}
        report = compare.compare_docs({"plan": {}, "applets": [a]},
                                      compare._renamed({"plan": {}, "applets": [b]}, renames))
        # Lines about the plan as a whole mean nothing for a document with one applet: only the applet's own.
        row.differences, row.notes = ([f.detail for f in report[k] if getattr(f, "applet", None)]
                                      for k in ("differences", "notes"))
        if x.name != y.name:
            row.notes.insert(0, texts.NAMES_DIFFER.format(x.name, y.name))
        row.state = State.DIFFERENT if row.differences else State.EQUAL

    # --- usage of a data source or a Custom Configuration (user, 2026-12-22) ---

    def plans_read(self, side: int) -> tuple[int, int] | None:
        """(plans whose applets have all been read, plans), or None without the list of plans."""
        s = self.sides[side]
        if not s.account or PLANS not in s.lists:
            return None
        return sum(self._plan_read(side, p.id) for p in s.lists[PLANS]), len(s.lists[PLANS])

    def _plan_read(self, side: int, plan_id: str) -> bool:
        s = self.sides[side]
        data = s.plans.get(plan_id)
        if plan_id in s.errors:
            return True
        if data is None or data.listing is None:
            return False
        return all(applet_key(a) in data.entries or f"{plan_id}/{applet_key(a)}" in s.errors for a in data.listing)

    def _uses(self, applet: Row, side: int, names: set[str], kinds: tuple[str, ...]) -> list[str] | None:
        """How the applet uses one of the names on one side; None if it is not read yet."""
        it, plan = applet.items[side], applet.parent.items[side]
        found = self.sides[side].plans[plan.id].entries.get(it.id) if plan and plan.id in self.sides[side].plans else None
        if found is None:
            return None
        used = found.get("uses") or {}
        return [k for k in kinds if any(n.lower() in names for n in used.get(k, ()))]

    def data_source(self, name: str) -> Row | None:
        """The data source's row in the tree, by name without letter case (as VCC matches them), once listed."""
        lower = name.lower()
        return next((r for r in self.container(DATA_SOURCES).children
                     if any(it and it.name.lower() == lower for it in r.items)), None)

    def usage(self, row: Row, targets: list[Row] | None = None) -> list[tuple[str, str, str, State]]:
        """(where in the tree, how the left one uses it, how the right one, state), for an item of USAGE, sorted
        by where: a plan's own properties come just before its applets. targets gets the row of each, in order."""
        kinds = USAGE[row.container]
        names = {it.name.lower() for it in row.items if it}
        found = self._property_usage(names) if "set" in kinds else []
        for plan in self.container(PLANS).children:
            for applet in plan.children:
                roles = [None if not applet.items[i] else self._uses(applet, i, names, kinds) for i in (0, 1)]
                if not any(roles):
                    continue
                cells = []
                for i, r in enumerate(roles):
                    if not self.sides[i].account:
                        cells.append("")
                    elif r is None:
                        missing = not applet.items[i]
                        cells.append(texts.USE_NO_PLAN if not plan.items[i] else texts.USE_NO_APPLET if missing
                                     else texts.USE_NOT_READ)
                    else:
                        cells.append(", ".join(dict.fromkeys(texts.USE[k] for k in r)))
                state = State.NEUTRAL
                if all(s.account for s in self.sides):
                    absent = [not applet.items[i] or roles[i] == [] for i in (0, 1)]
                    if any(absent):
                        state = State.ONE_SIDE
                    elif None not in roles and roles[0] != roles[1]:
                        state = State.DIFFERENT
                it = applet.items[0] or applet.items[1]
                found.append(((f"{where(applet)} ({it.hint})", *cells, state), applet))
        found.sort(key=lambda f: f[0][0].lower())
        if targets is not None:
            targets[:] = [t for _, t in found]
        return [r for r, _ in found]

    def _property_usage(self, names: set[str]) -> list[tuple[tuple[str, str, str, State], Row]]:
        """A property of a plan, a mapping or a destination sets the data source of its key (user, 2026-12-22)."""
        out = []
        for key in PROPERTY_LISTS:
            for row in self.container(key).below():
                if row.kind not in (ITEM, PLAN):
                    continue
                cells, uses = [], []
                for i, it in enumerate(row.items):
                    found = it is not None and any(
                        k.startswith(PROPERTY) and k[len(PROPERTY):].lower() in names for k in it.data)
                    uses.append(found)
                    cells.append(texts.USE_PROPERTY if found else texts.USE_NO_ITEM if it is None and
                                 self.sides[i].account and key in self.sides[i].lists else "")
                if not any(uses):
                    continue
                state = State.NEUTRAL
                if all(s.account and key in s.lists for s in self.sides) and uses[0] != uses[1]:
                    state = State.ONE_SIDE
                out.append(((where(row), *cells, state), row))
        return out

    def lists_missing(self, side: int) -> list[str]:
        """The lists with properties the usage needs that have not been read (nor failed)."""
        s = self.sides[side]
        return [k for k in PROPERTY_LISTS if s.account and k not in s.lists and k not in s.errors]

    def usage_summary(self, row: Row, rows: list[tuple[str, str, str, State]]) -> list[str]:
        lines = []
        for i, s in enumerate(self.sides):
            if not s.account:
                continue
            read = self.plans_read(i)
            used = [r for r in rows if r[1 + i] and r[1 + i] not in (texts.USE_NOT_READ, texts.USE_NO_PLAN,
                                                                         texts.USE_NO_APPLET)]
            plans = {r[0].split(PATH)[1] for r in used if r[0].startswith(texts.CONTAINERS[PLANS] + PATH)}
            lines.append(texts.USAGE_COUNT.format(s.account, len(used), len(plans)))
            if missing := self.lists_missing(i):
                lines.append(texts.USAGE_NO_LISTS.format(s.account, ", ".join(texts.CONTAINERS[k] for k in missing)))
            if read is None:
                lines.append(texts.USAGE_NO_PLANS.format(s.account))
            elif read[0] < read[1]:
                lines.append(texts.USAGE_PART.format(s.account, *read))
        if not rows:
            lines.append(texts.USAGE_NONE)
        one = sum(r[3] == State.ONE_SIDE for r in rows)
        other = sum(r[3] == State.DIFFERENT for r in rows)
        if one:
            lines.append(texts.USAGE_ONE_SIDE.format(one))
        if other:
            lines.append(texts.USAGE_OTHER.format(other))
        return lines

    def usage_complete(self) -> bool:
        return all(not s.account or (r := self.plans_read(i)) and r[0] == r[1] and not self.lists_missing(i)
                   for i, s in enumerate(self.sides))

    # --- details ---

    def details(self, row: Row, targets: list[Row | None] | None = None) -> list[tuple[str, str, str, State]]:
        """(setting, left, right, state) for the panel under the tree; only DIFFERENT and ONE_SIDE are marked.
        targets gets, per row, the row of the tree it names: a Set Data Source's data source (user, 2026-12-23)."""
        if row.kind == APPLET:
            entries = [self.entry(row, i) for i in (0, 1)]
            mark = row.state == State.DIFFERENT and all(entries)
            out = [(k, x, y, State(found) if mark and found else State.NEUTRAL)
                   for k, x, y, found in settings.applet_rows(*entries)]
            if targets is not None:
                targets += [self.data_source(k[len(settings.SOURCE):]) if k.startswith(settings.SOURCE) else None
                            for k, *_ in out]
            return out
        if row.kind not in (ITEM, PLAN):
            return []
        if targets is not None and row.container in PROPERTY_LISTS:  # a data source set by the plan, mapping...
            out = self.details(row)
            targets += [self.data_source(k[len(PROPERTY):]) if k.startswith(PROPERTY) else None for k, *_ in out]
            return out
        out = []
        for part in ("data", "info"):
            a, b = (getattr(i, part) if i else {} for i in row.items)
            for k in _keys(a, b):
                x, y = settings.shown(a.get(k)), settings.shown(b.get(k))
                if x or y:
                    state = State.NEUTRAL
                    if part == "data" and k in row.differences:
                        entry = k.startswith(settings.ENTRIES) and (k in a) != (k in b)
                        state = State.ONE_SIDE if entry else State.DIFFERENT
                    out.append((k, x, y, state))
        return sorted(out, key=lambda r: settings.alphabetical(r[0]))
