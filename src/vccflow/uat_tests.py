"""UAT test sheets (Excel) from a Visio design page and its Interaction Plan: the command uat-tests.

The plan (a live export, or the design's own conversion) gives the paths a call can take. Every phone number
of the design is followed from the initial applet: Set Data Source values are applied in order, Data Routers
whose data is known are decided, and the other decisions are branched: Dial In Config configurations,
schedule statuses, menu keys and no input, data the plan does not set itself, Collect Input. Technical
failures are added one at a time. Queues get the tests their settings call for: skills and groups, queue
length, queue timeout, no agent, voluntary breakouts and when they are accepted, announcements, overflow
between groups, no answer.

What the caller hears comes from the design: the boxes next to each applet ("Announcement in French: ...",
per language when there are several) and the queue announcement legends. What the design does not hold
(announcements played by CORE plans, the answers to open questions, the test system's access) comes from
settings files (TOML):

    title = "Vonage/SCV UAT France: FR Hotline Voice"
    language = "French"                # the announcements' language where a box does not say
    environment = "Viessmann-test"     # the test system, named in the instructions
    access = ["Testsystem Access for Vonage/SCV UAT", "https://test.salesforce.com", "..."]  # 1st: heading
    queue_length_real = 1              # queues per settings tested with their real Queue Length (others: 1)

    [[announcement]]                   # what an applet plays that the design does not show (or corrects it)
    applet = "CORE Function Set Call Recording Choice and Get"
    text = "Your call might be recorded for quality and monitoring purposes"
    when = "Team = FR Dispatching"     # optional: only when the data source has this value
    otherwise = "No call recording announcement."   # optional: the step when it is not played
    note = "..."                       # optional: added to the expected result

    [[question]]                       # open questions, with their answers once given
    topic = "Menu replays"
    design = "..."
    remark = "..."
    answer = "..."
    status = "Answered"                # or "Open"
    tests = "Service_Menu"
    applet = "VA SerialNumber FR"      # optional: replaces the question found about this applet

    [[lookup]]                         # a CORE plan that looks up what the caller entered and fills the Voice Call
    applet = "CORE Function Get Order Data"
    input = "CSOrderNumber"            # the Collect Input's data source it looks up
    thing = "order"
    fields = ["Work Order ID", "Equipment ID", "Product ID"]   # shown to the agent in the Voice Call

Several settings files may be given: later ones add to (lists) or replace (values) earlier ones.

Every test case keeps the path its call takes; the sheet "Design Coverage" lists every connection of the plan
(and each queue's outcomes) with the test cases that take it, or why none needs to.
"""

from __future__ import annotations

import io
import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from vccflow import export, visio, visio_plan
from vccflow.names import find as find_name

# ------------------------------------------------------------------ reading what the caller hears

LANGUAGES = {"de": "German", "fr": "French", "it": "Italian", "nl": "Dutch", "en": "English", "lb": "Luxembourgish",
             "lu": "Luxembourgish", "es": "Spanish", "pt": "Portuguese", "pl": "Polish", "cs": "Czech"}
COUNTRY_LANGUAGE = {"FR": "French", "UK": "English", "GB": "English", "DE": "German", "AT": "German",
                    "IT": "Italian", "ES": "Spanish", "NL": "Dutch", "PL": "Polish"}
LANG_HEADER = re.compile(r"^(one\s+)?announcement\s+in\s+([^:(]+?)\s*(\((?:based on|depending)[^)]*\))?\s*:?\s*$", re.I)
TECHNICAL_LINE = re.compile(r"^(announcement type|announce from|number of replays|or\s+\$\(|if\s|value of\b|"
                            r"data ?source|queue announcements|(enable\s+)?barge[- ]?in\s*:)", re.I)
PLACEHOLDER = re.compile(r"^<\s*text in (\w+)\s*>$", re.I)


def _language(word: str) -> str | None:
    w = re.sub(r"^in\s+", "", word.strip(), flags=re.I).strip().rstrip(":").strip().lower()
    if w in LANGUAGES:
        return LANGUAGES[w]
    return next((n for n in LANGUAGES.values() if n.lower() == w), None)


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


@dataclass
class Spoken:
    languages: list[str] = field(default_factory=list)  # from the box's heading
    mode: str = "single"  # single; choice (the caller's language); all (one after the other)
    parts: list[tuple[str | None, str | None]] = field(default_factory=list)  # (language, text; None: not given)
    files: list[str] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)


def spoken(texts: list[str]) -> Spoken | None:
    """What a design box says the caller hears: "Announcement in French: / Announcement Type: ... / <text>";
    "Announcement in German, French or Italian (based on Comm Language): / DE: <text> / FR / <text>";
    "One announcement in Dutch and French: <text> / <text>". Technical lines are left out; lines before the
    heading are comments; "###" ends the spoken part."""
    sp, buffered, header, current = Spoken(), [], False, None

    def add(lang: str | None, text: str | None) -> None:
        if sp.parts and sp.parts[-1][0] == lang and sp.parts[-1][1] and text:
            sp.parts[-1] = (lang, sp.parts[-1][1] + " " + text)
        else:
            sp.parts.append((lang, text))

    for text in texts:
        for line in (x.strip() for x in text.split("\n")):
            if not line:
                continue
            if line.startswith("###"):
                break
            h = LANG_HEADER.match(line)
            if h:
                sp.languages = [x for x in (_language(w) for w in re.split(r",|\band\b|\bor\b", h.group(2))) if x]
                both = bool(h.group(1)) or (" and " in h.group(2) and not h.group(3))
                sp.mode = "all" if both and len(sp.languages) > 1 else "choice" if len(sp.languages) > 1 else "single"
                sp.comments += buffered
                buffered, header = [], True
                current = sp.languages[0] if len(sp.languages) == 1 else None
                continue
            if TECHNICAL_LINE.match(line):
                continue
            if re.search(r"\.wav$", line, re.I):
                sp.files.append(re.split(r"[\\/]", line)[-1])
                continue
            p = PLACEHOLDER.match(line)
            if p:
                add(_language(p.group(1)), None)
                continue
            m = re.match(r"^((?:in\s+)?[A-Za-z]+)\s*:\s*(.*)$", line)
            if m and _language(m.group(1)):
                current = _language(m.group(1))
                if m.group(2):
                    add(current, m.group(2))
                continue
            if _language(line):
                current = _language(line)
                continue
            if header:
                add(current, line)
            else:
                buffered.append(line)
    for line in buffered:
        add(current, line)
    return sp if sp.parts or sp.files else None


def render(sp: Spoken | None, default_language: str) -> str:
    if sp is None or not sp.parts:
        return ""
    langs = [lang for lang, _ in sp.parts if lang]
    if len(sp.languages) <= 1 and len(set(langs)) <= 1:
        lang = (langs or sp.languages or [default_language])[0]
        body = " ".join(t for _, t in sp.parts if t)
        return f'Listened in {lang}: "{body}"' if body else f"Listened in {lang}: (the text is not in the design yet)"
    head = ("Listened in the caller's language" if sp.mode == "choice"
            else f"Listened in {_join(sp.languages or list(dict.fromkeys(langs)))}, one after the other")
    lines = [head + ":"]
    for lang, text in sp.parts:
        if lang and text:
            lines.append(f'- {lang}: "{text}"')
        elif lang:
            lines.append(f"- {lang}: (the text is not in the design yet)")
        else:
            lines.append(f'- "{text}"')
    return "\n".join(lines)


# ------------------------------------------------------------------ inputs

@dataclass
class Source:
    vsdx: Path
    page: str
    design: visio_plan.Design
    applets: dict[str, visio.Applet]  # the design's, by name
    loose: list[visio.Shape]  # boxes describing no applet
    plan: dict  # vccflow.plan/1: the live export or the design's own
    live: str | None  # where the plan comes from: "Viessmann-test (exported ...)"; None: the design
    settings: dict
    pictures: list[visio.Picture]
    transfers: list[dict] = field(default_factory=list)  # transfer_plans(): the other pages' transfer plans


def transfer_plans(pages: list, skip: str) -> list[dict]:
    """The transfer plans the other pages of the file design: plans that set data sources (their first applet)
    and route to a CORE plan whose name says "Transfer" (an agent transfers a call to them; the CORE plan brings
    it back into the hotline plan, which routes it by those data sources). [{"page", "plan", "params"}]"""
    out = []
    for page in pages:
        if page.name == skip:
            continue
        applets, notes = visio.page_applets(page)
        if not applets:
            continue
        doc = visio_plan.convert(page, applets, notes).doc
        by_name = {a["name"]: a for a in doc["applets"]}
        if not any(a["type"] == "Shim" and "transfer" in ((a.get("settings") or {}).get("TargetPlan") or "").lower()
                   for a in doc["applets"]):
            continue
        first = by_name.get(doc["plan"].get("initialApplet") or "")
        if first is None or first["type"] != "SetDataSource":
            continue
        params = {d["Key"]: d.get("Value") or "" for d in first["settings"].get("DataSources") or []}
        out.append({"page": page.name, "plan": doc["plan"]["name"], "params": params})
    return out


def load_settings(paths: list[Path]) -> dict:
    out: dict = {}
    for p in paths:
        with open(p, "rb") as f:
            data = tomllib.load(f)
        for k, v in data.items():
            if isinstance(v, list) and isinstance(out.get(k), list) and k not in ("access",):
                out[k] = out[k] + v
            else:
                out[k] = v
    return out


def load(vsdx: Path, page_name: str, plan: dict | None, settings: dict,
         names: dict[str, str] | None = None) -> Source:
    every = visio.read_pages(vsdx)
    pages = [p for p in every if p.name == page_name]
    if not pages:
        raise ValueError(f"No page '{page_name}' in {vsdx}")
    applets, notes = visio.page_applets(pages[0])
    design = visio_plan.convert(pages[0], applets, notes, names)
    # The IVR flow pictures: those above the first applet of the flow (not the stencil shapes, which may sit
    # higher), under a title that is not the legend's ("LEGENDE UND SHAPE TEMPLATES"; user, 2026-12-05).
    flow, _ = visio_plan.drop_stencil(applets)
    top = max((a.shape.y + a.shape.h / 2 for a in flow), default=0.0)
    pictures = [p for p in visio.page_pictures(vsdx, page_name)
                if p.top > top and p.title and not re.match(r"^LEGEND", p.title.strip(), re.I)]
    live = None
    if plan is not None:
        src = plan.get("source") or {}
        live = f"{src.get('account', '?')}, exported {str(src.get('exportedAt', ''))[:10]}"
    return Source(vsdx, page_name, design, {a.name: a for a in applets}, visio.loose_boxes(pages[0], applets),
                  plan if plan is not None else design.doc, live, settings, pictures, transfer_plans(every, page_name))


# ------------------------------------------------------------------ following a call

ACD_OUTCOMES = ("answered", "noanswer", "waiting")
# Connections taken only when something fails: one test each, which the tester usually cannot provoke.
TECHNICAL_KEYS = {"FailureApplet", "NextAppletInterfaceFailure", "NextAppletFail", "AgentForce_FailureApplet",
                  "UnsuccessfulCallApplet", "DuplicateCallbackApplet"}
ENDINGS = set(ACD_OUTCOMES) | {"end", "loop", "missing"}
ANNOUNCEMENT_SLOTS = ("Announcement1Dynamic", "Announcement2Dynamic", "Announcement3Dynamic")
RETRY = {1: "first", 2: "second", 3: "third"}


def substitute(value: str, state: dict) -> str:
    return re.sub(r"\$\(([^()]+)\)", lambda m: state.get(m.group(1), m.group(0)), value or "")


def known(value: str | None) -> bool:
    return value is not None and "$(" not in value


@dataclass
class Hop:
    applet: str
    type: str
    key: str  # the connection taken, or an ending (end, answered, noanswer, waiting, loop)
    state: dict  # data sources after the applet
    visit: int
    forked: bool = False  # the decision depended on something the plan does not decide


@dataclass
class Call:
    number: dict
    hops: list[Hop]
    picks: dict  # (applet, visit) -> key: the choices that made it
    forks: list  # [(applet, visit, options)] decisions met

    @property
    def end(self) -> Hop:
        return self.hops[-1]

    def passes(self, applet: str) -> bool:
        return any(h.applet == applet for h in self.hops)

    def hop(self, applet: str) -> Hop | None:
        return next((h for h in self.hops if h.applet == applet), None)

    def acd(self) -> Hop | None:
        return next((h for h in self.hops if h.type == "ACD"), None)


def _operator(op: str) -> str:
    return re.sub(r"[\s_]", "", (op or "").lower())


def rule_text(rule: dict) -> str:
    value = (rule.get("RightHandFixedBooleanValue") if rule.get("DataType") == 3 else rule.get("RightHandFixedValue"))
    op = re.sub(r"(?<!^)([A-Z])", r" \1", rule.get("OperatorType") or "equals").lower()
    return f"{rule.get('LeftHandDataSource')} {op} {value}".strip()


def evaluate(rule: dict, state: dict) -> bool | None:
    """A Data Router rule against the data sources known; None when the plan does not decide it."""
    left = state.get(rule.get("LeftHandDataSource") or "")
    op = _operator(rule.get("OperatorType"))
    if op in ("isnull", "isnotnull"):  # no value: an empty one counts too (CaseNumber after no digits)
        if left is None or not known(left):
            return None
        return (not left.strip()) == (op == "isnull")
    if op in ("isempty", "isnotempty", "hasvalue", "hasnovalue"):
        if left is None or not known(left):
            return None
        empty = not left.strip()
        return empty if op in ("isempty", "hasnovalue") else not empty
    if left is None or not known(left):
        return None
    if rule.get("DataType") == 3:
        want = str(rule.get("RightHandFixedBooleanValue")).lower() == "true"
        result = (left.strip().lower() == "true") == want
        return result if op in ("equals", "istrue", "isfalse", "") else not result
    right = substitute(rule.get("RightHandFixedValue") or "", state)
    if not known(right):
        return None
    a, b = left.strip().lower(), right.strip().lower()
    if op in ("equals", "equal", "=", ""):
        return a == b
    if op in ("notequals", "notequal", "doesnotequal"):
        return a != b
    if op == "contains":
        return b in a
    if op in ("notcontains", "doesnotcontain"):
        return b not in a
    if op == "startswith":
        return a.startswith(b)
    if op == "endswith":
        return a.endswith(b)
    try:
        x, y = float(a), float(b)
    except ValueError:
        return None
    return {"greaterthan": x > y, "lessthan": x < y, "greaterthanorequal": x >= y,
            "lessthanorequal": x <= y}.get(op)


def _choice_keys(nxt: dict) -> list[str]:
    order = "1234567890*#"
    return sorted((k for k in nxt if k.startswith("Choices.")),
                  key=lambda k: order.index(k[8:]) if k[8:] in order else 99)


class Schedules(dict):
    """Schedule definitions by name; a name written differently ('+' / 'and') finds its schedule too (user,
    2026-12-14: the design's "FR Dispatching OT and Holidays" is the account's "FR Dispatching OT + Holidays")."""

    def __init__(self, schedules: list[dict]):
        super().__init__((s["name"], s) for s in schedules)

    def get(self, name, default=None):
        found = find_name(name or "", list(self), cut=False)
        return self[found] if found else default


# What a Collect Input stores when the caller enters digits (a known, non-empty value).
DIGITS = "the digits entered"


class Plan:
    def __init__(self, doc: dict):
        self.doc = doc
        self.applets = {a["name"]: a for a in doc["applets"]}
        self.initial = (doc.get("plan") or {}).get("initialApplet")
        self.schedules = Schedules((doc.get("requires") or {}).get("schedules") or [])
        self.guessed_initial = False
        if not self.initial and self.applets:
            # No initial applet (a design whose start the conversion cannot tell): the applet no connection
            # leads to from which the most applets are reached.
            targets = {t for a in doc["applets"] for t in (a.get("next") or {}).values()}
            starts = [n for n in self.applets if n not in targets] or list(self.applets)
            self.initial = max(starts, key=lambda n: (len(self.reach(n)), -starts.index(n)))
            self.guessed_initial = True

    def reach(self, start: str) -> set[str]:
        seen, todo = set(), [start]
        while todo:
            n = todo.pop()
            if n in seen or n not in self.applets:
                continue
            seen.add(n)
            todo += list((self.applets[n].get("next") or {}).values())
        return seen

    def options(self, a: dict, state: dict, visit: int) -> tuple[list[str], str | None]:
        """(the choices to branch on, the default connection) at an applet."""
        nxt, s, t = a.get("next") or {}, a.get("settings") or {}, a["type"]
        if t == "ACD":
            return [], "answered"
        if not nxt:
            return [], "end"
        if t == "DataRouter":
            options = []
            for i, rule in enumerate(s.get("RoutingRules") or []):
                key = f"RoutingRules.{i}"
                result = evaluate(rule, state)
                if result is True and not options:
                    return [], key if key in nxt else "end"
                if result is None and key in nxt:
                    options.append(key)
            if not options:
                return [], "DefaultApplet" if "DefaultApplet" in nxt else "end"
            if "DefaultApplet" in nxt:
                options.append("DefaultApplet")
            return options, options[0]
        if t == "DialInConfig":
            options = sorted(k for k in nxt if k.startswith("NextApplet."))
            default = f"NextApplet.{s.get('SelectedConfiguration') or 0}"
            return options, default if default in nxt else options[0]
        if t == "ScheduleRouter":
            options = [k for k in nxt if k.startswith("ScheduleMappings.")]
            schedule = self.schedules.get(s.get("Schedule") or "")
            if schedule and set(schedule.get("targets") or []) - {k.split(".", 1)[1] for k in options}:
                options.append("DefaultApplet")
            default = next((k for k in options if k.lower().endswith(".open")), None) or                 next((k for k in options if "open" in k.lower()), options[0] if options else None)
            return options, default or ("DefaultApplet" if "DefaultApplet" in nxt else "end")
        if t == "Menu":
            options = _choice_keys(nxt) + (["TimeoutApplet"] if "TimeoutApplet" in nxt else [])
            return options, options[0] if options else "end"
        if t == "DigitStringCollection":
            options = [k for k in ("NextApplet", "TimeoutApplet") if k in nxt]
            return options, options[0] if options else "end"
        if t == "DataRetriever":
            options = [k for k in ("NextApplet", "NextAppletFailure") if k in nxt]
            return options, options[0] if options else next(iter(nxt))
        if t == "BotConnector":
            options = [k for k in nxt if "Escalation" in k]
            return options, options[0] if options else next(iter(nxt))
        if t == "CallDivert":
            return [], "CallCompleteApplet" if "CallCompleteApplet" in nxt else "end"
        if t == "LoopCounter":
            limit = int(s.get("MaximumLoopCount") or 1)
            if visit > limit and export.LC_MAXIMUM in nxt:
                return [], export.LC_MAXIMUM
            return [], "NextApplet" if "NextApplet" in nxt else next(iter(nxt))
        if t == "Shim":
            return [], "FailureApplet" if "FailureApplet" in nxt else "end"
        if t == "DataAnnouncer":
            return [], "NextAppletSuccess" if "NextAppletSuccess" in nxt else next(iter(nxt))
        for key in ("NextApplet", "NextAppletSuccess"):
            if key in nxt:
                return [], key
        return [], next(iter(nxt))

    def walk(self, number: dict, start: dict, picks: dict, max_visits: int = 3, entry: str | None = None) -> Call:
        """A call from the initial applet (or entry: another way in, e.g. a transfer back into the plan)."""
        state, hops, forks, visits = dict(start), [], [], {}
        name = entry or self.initial
        while name:
            a = self.applets.get(name)
            if a is None:
                hops.append(Hop(name, "?", "missing", dict(state), 1))
                break
            v = visits[name] = visits.get(name, 0) + 1
            if v > max_visits:
                hops.append(Hop(name, a["type"], "loop", dict(state), v))
                break
            if a["type"] == "SetDataSource":
                for d in (a.get("settings") or {}).get("DataSources") or []:
                    state[d["Key"]] = substitute(d.get("Value") or "", state)
            options, default = self.options(a, state, v)
            key = picks.get((name, v))
            if len(options) > 1:
                forks.append((name, v, options))
            if key is None:
                key = default
            if a["type"] == "DigitStringCollection" and (a.get("settings") or {}).get("DataSource"):
                state[a["settings"]["DataSource"]] = DIGITS if key == "NextApplet" else ""
            hops.append(Hop(name, a["type"], key, dict(state), v, len(options) > 1))
            if key in ENDINGS:
                break
            name = (a.get("next") or {}).get(key)
            if name is None:
                hops[-1].key = key  # a connection to nothing: the call ends
                break
        return Call(number, hops, dict(picks), forks)

    def explore(self, number: dict, start: dict, limit: int = 600, entry: str | None = None) -> list[Call]:
        """Every combination of the decisions the plan does not take itself."""
        calls, stack = [], [{}]
        while stack and len(calls) < limit:
            picks = stack.pop()
            call = self.walk(number, start, picks, entry=entry)
            free = [(n, v, o) for n, v, o in call.forks if (n, v) not in picks]
            if free:
                n, v, opts = free[0]
                for o in reversed(opts):
                    stack.append({**picks, (n, v): o})
            else:
                calls.append(call)
        return calls

    def edges(self) -> list[tuple[str, str, str, str]]:
        """(applet, type, connection or outcome, target) for the coverage."""
        out = []
        for a in self.doc["applets"]:
            nxt = a.get("next") or {}
            keys = (list(ACD_OUTCOMES) + list(nxt)) if a["type"] == "ACD" else (list(nxt) or ["end"])
            for k in keys:
                out.append((a["name"], a["type"], k, nxt.get(k, "")))
        return out


# ------------------------------------------------------------------ schedules

DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DAY_SHORT = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")


def _minutes(t: str) -> int:
    h, m = t.split(":")[:2]
    v = int(h) * 60 + int(m)
    return 1440 if t.startswith("23:59:59") else v


def _hm(m: int) -> str:
    return "24:00" if m >= 1440 else f"{m // 60:02d}:{m % 60:02d}"


def _days(days: list[int]) -> str:
    runs, out = [], []
    for d in days:
        if runs and d == runs[-1][-1] + 1:
            runs[-1].append(d)
        else:
            runs.append([d])
    for r in runs:
        out.append(DAY_SHORT[r[0]] if len(r) == 1 else f"{DAY_SHORT[r[0]]}-{DAY_SHORT[r[-1]]}")
    return ", ".join(out)


@dataclass
class Window:
    status: str
    when: str  # "Mo-Fr between 08:00 and 12:00"
    example: str  # "e.g. 08:05 or 11:55"
    kind: str  # open | gap | outside | day


def schedule_windows(s: dict) -> list[Window]:
    """The times of a schedule, as windows to call in: each period, the gaps between, before and after, the
    days without any period. Weekdays with the same periods are one window."""
    per_day = {}
    for i, d in enumerate(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")):
        key = (s.get("dayOfWeek") or {}).get(d)
        periods = ((s.get("dayDefinitions") or {}).get(key) or {}).get("periods") or [] if key else []
        per_day[i] = tuple(sorted((_minutes(p["start"]), _minutes(p["end"]), p["target"]) for p in periods))
    groups: dict[tuple, list[int]] = {}
    for i in range(7):
        groups.setdefault(per_day[i], []).append(i)
    default = s.get("defaultTarget") or "Closed"
    out = []
    for periods, days in groups.items():
        dn = _days(days)
        if not periods:
            names = " or ".join(DAY_NAMES[d] for d in days) if len(days) <= 2 else dn
            out.append(Window(default, f"{names}, any time", f"e.g. {DAY_NAMES[days[0]]} 10:00", "day"))
            continue
        cursor = 0
        for start, end, target in periods:
            if start > cursor and cursor > 0:
                out.append(Window(default, f"{dn} between {_hm(cursor)} and {_hm(start)}",
                                  f"e.g. {_hm(cursor + 5)} or {_hm(start - 5)}", "gap"))
            out.append(Window(target, f"{dn} between {_hm(start)} and {_hm(end)}",
                              f"e.g. {_hm(start + 5)} or {_hm(end - 5)}", "open"))
            cursor = end
        first, last = periods[0][0], periods[-1][1]
        if first > 0 or last < 1440:
            parts = ([f"before {_hm(first)}"] if first > 0 else []) + ([f"from {_hm(last)}"] if last < 1440 else [])
            ex = ([_hm(first - 5)] if first > 0 else []) + ([_hm(last + 5)] if last < 1440 else [])
            out.append(Window(default, f"{dn} {' or '.join(parts)}", f"e.g. {' or '.join(ex)}", "outside"))
    return out


def schedule_summary(s: dict) -> str:
    opens = [w.when for w in schedule_windows(s) if w.kind == "open"]
    return "; ".join(opens) + (f" ({s.get('timezone')})" if s.get("timezone") else "")


# ------------------------------------------------------------------ CORE functions (Route to Interaction Plan)

def core_kind(a: dict) -> str | None:
    """What a CORE Function route does, from its target plan or its name."""
    text = f"{(a.get('settings') or {}).get('TargetPlan') or ''} {a['name']}".lower()
    for kind, pattern in (("recording", r"call recording"), ("category", r"routing category"),
                          ("case", r"existing case"), ("equipment", r"equipment"), ("priority", r"priority"),
                          ("callback", r"callback|call back")):
        if re.search(pattern, text):
            return kind
    return None


def _field_label(field_: str) -> str:
    name = field_.split("|")[-1].removesuffix("__c")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).replace("_", " ")


# ------------------------------------------------------------------ test cases

Step = tuple  # (description, number, conditions/testdata, expected, environment)


@dataclass
class TestCase:
    sheet: str
    title: str
    steps: list[Step]
    calls: list[Call]  # the paths it takes (coverage)
    priority: str = "High"
    note: str = ""


def _sheet_name(name: str) -> str:
    return re.sub(r"[\[\]:*?/\\]", " ", name).strip()[:31]


class Builder:
    def __init__(self, src: Source):
        self.src = src
        self.plan = Plan(src.plan)
        self.cfg = src.settings
        props = dict(src.design.properties)
        for v in list(props.values()):  # "FR_ServicePartnerhotline (RoutingCountry = FR)": FR is RoutingCountry's
            for k, x in re.findall(r"\(\s*([\w|]+)\s*=\s*([^)]+?)\s*\)", v):
                props.setdefault(k, x)
        country = props.get("RoutingCountry", "")
        self.language = self.cfg.get("language") or COUNTRY_LANGUAGE.get(country.upper(), "the plan's language")
        self.announcements = {a["applet"]: a for a in self.cfg.get("announcement") or []}
        self.lookups = {a["applet"]: a for a in self.cfg.get("lookup") or []}
        numbers = [dict(n, address=n["address"] if n["address"].startswith("+") else f"+{n['address']}")
                   for n in src.design.numbers]
        src.design.numbers = numbers
        numbers = [n for n in numbers if n.get("account") == "test"] or numbers
        self.numbers = numbers
        self.prod_numbers = [n for n in src.design.numbers if n.get("account") == "prod"]
        self.start = {n["address"]: {**props, **n["properties"]} for n in numbers}
        # Transfers (the other pages' transfer plans): data only they set (FlowType = Transfer) is empty on a
        # direct call, so a router on it is decided, not a branch of the direct calls.
        self.transfers = src.transfers
        plan_sets = {d["Key"] for a in self.plan.applets.values() if a["type"] == "SetDataSource"
                     for d in (a.get("settings") or {}).get("DataSources") or []}
        only_transfer = {k for t in self.transfers for k in t["params"]} - plan_sets - set(props)
        for start in self.start.values():
            for k in only_transfer:
                start.setdefault(k, "")
        self.transfer_entry = self._transfer_entry()
        self.transfer_calls = [(t, self.plan.walk({"address": "", "label": t["plan"], "properties": {}},
                                                  {**props, **t["params"]}, {}, entry=self.transfer_entry))
                               for t in self.transfers] if self.transfer_entry else []
        self.leaves = {n["address"]: self.plan.explore(n, self.start[n["address"]]) for n in numbers}
        self.cases: list[TestCase] = []
        self.order: list[str] = []
        self.untestable: dict[tuple[str, str], str] = {}
        self.questions: list[dict] = []
        self.representative: dict[str, str] = {}  # ACD -> the ACD with the same settings tested in full

    def _transfer_entry(self) -> str | None:
        """Where a transferred call comes back into the plan: an applet no connection leads to, other than the
        initial one; of several, a Data Router on a data source the transfer plans set."""
        if not self.transfers:
            return None
        targets = {t for a in self.plan.applets.values() for t in (a.get("next") or {}).values()}
        entries = [n for n in self.plan.applets if n not in targets and n != self.plan.initial]
        keys = {k for t in self.transfers for k in t["params"]}
        return next((n for n in entries if any(r.get("LeftHandDataSource") in keys for r in
                                               (self.applet(n).get("settings") or {}).get("RoutingRules") or [])),
                    entries[0] if entries else None)

    # ----- small helpers
    def label(self, number: dict) -> str:
        return number.get("label") or number["address"]

    def tc(self, sheet: str, title: str, steps: list[Step], calls: list[Call], priority: str = "High",
           note: str = "") -> None:
        sheet = _sheet_name(sheet)
        if sheet not in self.order:
            self.order.append(sheet)
        self.cases.append(TestCase(sheet, title, steps, calls, priority, note))

    def applet(self, name: str) -> dict:
        return self.plan.applets[name]

    def walk(self, number: dict, picks: dict) -> Call:
        return self.plan.walk(number, self.start[number["address"]], picks)

    def is_main(self, call: Call) -> bool:
        """A call that takes every decision as the plan normally runs (any menu key, any data)."""
        for (name, _), key in call.picks.items():
            t = self.applet(name)["type"]
            if t == "DialInConfig":
                _, default = self.plan.options(self.applet(name), {}, 1)
                if key != default:
                    return False
            elif t == "ScheduleRouter" and key != self.plan.options(self.applet(name), {}, 1)[1]:
                return False
            elif t in ("Menu", "DigitStringCollection") and key == "TimeoutApplet":
                return False
            elif t == "DataRetriever" and key != "NextApplet":
                return False
        return True

    def mains(self, number: dict | None = None) -> list[Call]:
        nums = [number] if number else self.numbers
        return [c for n in nums for c in self.leaves[n["address"]] if self.is_main(c)]

    def first_main(self, applet: str, number: dict | None = None) -> Call | None:
        return next((c for c in self.mains(number) if c.passes(applet)), None)

    # ----- what is heard
    def heard(self, applet: str, state: dict) -> str:
        """Expected result of an applet that plays something: its file, then its text."""
        a = self.applet(applet)
        s = a.get("settings") or {}
        cfg = self.announcements.get(applet)
        source = s.get("DataSource") or s.get("AnnouncementDataSource")
        file = state.get(source) if source else None
        head = f"{applet}" + (f" ({file})" if file and known(file) else f" (data source {source})" if source else "")
        if cfg and cfg.get("text"):
            text = f'Listened in {cfg.get("language") or self.language}: "{cfg["text"]}"'
        elif applet in self.src.applets:
            text = render(spoken(self.spoken_boxes(applet)), self.language)
            if not text and s.get("Text"):
                text = f'Text to speech: "{s["Text"]}"'
        else:
            text = f'Text to speech: "{s["Text"]}"' if s.get("Text") else ""
        if not text:
            text = "(the design does not give its text)"
        note = f"\n{cfg['note']}" if cfg and cfg.get("note") else ""
        return f"{head}\n{text}{note}"

    def spoken_boxes(self, applet: str) -> list[str]:
        """The boxes of an applet that say what is heard: the green ones (the designs' convention), else those
        with an "Announcement in ..." heading."""
        boxes = [b for b in self.src.applets[applet].boxes if not visio.is_marker(b)]
        green = [b.text for b in boxes if b.fill == "#00b050"]
        return green or [b.text for b in boxes if any(LANG_HEADER.match(x.strip()) for x in b.text.split("\n"))]

    def queue_text(self, data_source: str, state: dict) -> str:
        name = re.sub(r"^zANN\s+", "", data_source)
        file = state.get(data_source)
        boxes = [b.text for b in self.src.loose if re.search(re.escape(name) + r"\.wav", b.text, re.I)
                 and not b.text.lower().startswith("queue announcements")]
        text = render(spoken(boxes), self.language) if boxes else ""
        cfg = self.announcements.get(name) or self.announcements.get(data_source)
        if cfg and cfg.get("text"):
            text = f'Listened in {cfg.get("language") or self.language}: "{cfg["text"]}"'
        head = f"Queue announcement {name}" + (f" ({file})" if file and known(file) else "")
        return head + ("\n" + text if text else "")

    def menu_labels(self, applet: str) -> dict[str, str]:
        """Key -> option name, from the menu's text ("For Gas, Press 1.")."""
        if applet not in self.src.applets:
            return {}
        text = " ".join(t or "" for _, t in (spoken(self.spoken_boxes(applet)) or Spoken()).parts)
        found = {k: v.strip() for v, k in re.findall(r"For ([^,.]+?),?\s+press\s+([0-9*#])", text, re.I)}
        return found or self.target_labels(applet)

    def target_labels(self, applet: str) -> dict[str, str]:
        """Key -> option name from the applets the keys lead to, without the words they all share and the key
        ("Set IVR Selection 1 Service Gas" -> "Gas"): for a menu whose text does not say "For X, press N" (a
        French text, FR 2026-12-09)."""
        nxt = (self.plan.applets.get(applet) or {}).get("next") or {}
        keys = {k[8:]: t for k, t in nxt.items() if k.startswith("Choices.")}
        if len(set(keys.values())) < 2:
            return {}
        words = {k: [w for w in t.split() if w != k] for k, t in keys.items()}
        common = set.intersection(*(set(w) for w in words.values()))
        out = {k: " ".join(x for x in w if x not in common) for k, w in words.items()}
        return {k: v for k, v in out.items() if v}

    # ----- steps
    def call_step(self, number: dict, call: Call | None, data: str = "", who: str = "Caller") -> Step:
        conditions = [data] if data else []
        if call is not None:
            conditions += [c for c in self.conditions(call) if not (data and c.startswith("In opening hours"))]
        return (f"{who} calls the test number ({self.label(number)})", number["address"],
                "\n".join(c for c in conditions if c), "", "VCC")

    def conditions(self, call: Call) -> list[str]:
        out = []
        for h in call.hops:
            a = self.applet(h.applet)
            if h.type == "ScheduleRouter" and h.key == self.plan.options(a, {}, 1)[1] and not any("hours" in c for c in out):
                s = self.plan.schedules.get((a.get("settings") or {}).get("Schedule") or "")
                out.append("In opening hours" + (f": {schedule_summary(s)}" if s else ""))
            if h.type == "DataRouter" and h.forked:
                rules = (a.get("settings") or {}).get("RoutingRules") or []
                if h.key.startswith("RoutingRules."):
                    rule = rules[int(h.key.split(".")[1])]
                    out.append(f"Prepare the data such that {rule_text(rule)}")
                else:
                    unknown = [rule_text(r) for r in rules if evaluate(r, h.state) is None]
                    out.append(f"Prepare the data such that none of these holds: {'; '.join(unknown)}")
            if h.type == "DataRetriever" and h.key == "NextAppletFailure":
                out.append(f"Prepare the data such that '{h.applet}' finds no record")
        return out

    def ivr_steps(self, call: Call, how: dict | None = None, stop_at_acd: bool = True) -> list[Step]:
        """The caller's steps from the start to the queue (or the end): what is played, what to press."""
        how = how or {}
        steps = []
        for i, h in enumerate(call.hops):
            a = self.applet(h.applet)
            s = a.get("settings") or {}
            last = i == len(call.hops) - 1
            if h.type == "ACD" and stop_at_acd:
                break
            if h.type == "DataAnnouncer":
                steps.append((f"Announcement: {h.applet}", "", "", self.heard(h.applet, h.state)
                              + ("\nThe call ends after the announcement." if last else ""), "VCC"))
            elif h.type == "Menu":
                steps.append(self.menu_step(h, how.get(h.applet, "key")))
            elif h.type == "VirtualAssistant":
                steps += self.va_steps(call, h, how.get(h.applet, "none"))
            elif h.type == "DigitStringCollection":
                variant = "noinput" if h.key == "TimeoutApplet" else how.get(h.applet, "entered")
                lookup = self.lookup_of(s.get("DataSource"))
                prompt = s.get("InitialTextToSpeak") or ""
                text = self.heard(h.applet, h.state) if h.applet in self.src.applets else f'"{prompt}"'
                before = call.hops[i - 1] if i else None
                if not prompt and not self.spoken_boxes(h.applet) and before is not None and before.type == "DataAnnouncer":
                    text = (f"No prompt of its own: '{before.applet}' has just asked for it. The caller types the digits "
                            "and ends with #.")
                data = f"A value for {s.get('DataSource')}"
                if lookup:
                    thing = lookup.get("thing") or "record"
                    data = (f"{'An' if thing[:1] in 'aeiou' else 'A'} {thing} number that no {thing} in Salesforce has "
                            "(e.g. 1234567890)"
                            if how.get("_lookup") == "unknown" else f"The number of {'an' if thing[:1] in 'aeiou' else 'a'} {thing} in Salesforce")
                steps.append((f"{h.applet}: " + ("do not enter anything" if variant == "noinput" else "enter a value"),
                              "", "" if variant == "noinput" else data,
                              text + ("\nAfter the prompts without input the call continues." if variant == "noinput"
                                      else ""), "VCC"))
            elif h.type == "Shim":
                steps += self.shim_steps(h, last, how)
            elif h.type == "CallDivert":
                numbers = ", ".join(d.get("Value", "") for d in s.get("DeliveryNumbers") or [])
                steps.append((f"Transfer: {h.applet}", "", "", f"The call is transferred to {numbers or 'the number set'}.",
                              "VCC"))
            elif h.type == "Callback":
                steps.append((f"Callback: {h.applet}", "", "", "A callback is requested for the caller.", "VCC"))
            elif h.type == "BotConnector":
                steps.append((f"Bot: {h.applet}", "", "", f"The caller talks to the bot; it ends with "
                              f"{h.key.replace('AgentForce_', '').replace('Applet', '')}.", "VCC"))
            elif h.type == "LoopCounter":
                runs = int(s.get("MaximumLoopCount") or 1)
                # the counter counts its own passes: after the prompt they are retries (prompt played runs + 1
                # times, do-while), before it they are all the times the prompt is played (while)
                first = next(k for k, x in enumerate(call.hops) if x.applet == h.applet)
                body = (a.get("next") or {}).get("NextApplet")
                retry = any(x.applet == body for x in call.hops[:first])
                if h.key == export.LC_MAXIMUM:
                    after = (a.get("next") or {}).get(export.LC_MAXIMUM)
                    word = ("retry" if runs == 1 else "retries") if retry else ("time" if runs == 1 else "times")
                    steps.append((f"{h.applet}: maximum reached", "", "", f"After {runs} {word} the caller is not asked "
                                  f"again: the call goes on ('{after}').", "VCC"))
                else:
                    steps.append((f"{h.applet}: {'retry' if retry else 'time'} {h.visit} of {runs}", "", "",
                                  "The caller is asked again." if retry or h.visit > 1 else "The caller is asked.",
                                  "VCC"))
            elif h.key == "loop":
                steps.append(("Repeat", "", "", f"'{h.applet}' is reached again: the call loops.", "VCC"))
        return steps

    def lookup_of(self, source: str | None) -> dict | None:
        """The lookup (settings) of what a Collect Input collects into this data source."""
        return next((x for x in getattr(self, "lookups", {}).values() if source and x.get("input") == source), None)

    def shim_steps(self, h: Hop, last: bool, how: dict | None = None) -> list[Step]:
        a = self.applet(h.applet)
        target = (a.get("settings") or {}).get("TargetPlan")
        cfg = self.announcements.get(h.applet)
        out = []
        if cfg:
            when = cfg.get("when")
            ok = True
            if when:
                k, _, v = when.partition("=")
                ok = h.state.get(k.strip(), "").strip().lower() == v.strip().lower()
            if ok and cfg.get("text"):
                out.append((h.applet.replace("CORE Function ", "CORE Function: "), "", "",
                            f'Listened in {cfg.get("language") or self.language}: "{cfg["text"]}"'
                            + (f"\n{cfg['note']}" if cfg.get("note") else ""), "VCC"))
            elif not ok and cfg.get("otherwise"):
                out.append((h.applet.replace("CORE Function ", "CORE Function: "), "", "", cfg["otherwise"], "VCC"))
        lookup = self.lookups.get(h.applet)
        if lookup and not last:
            thing = lookup.get("thing") or "record"
            back = (a.get("next") or {}).get("FailureApplet")
            fields = ", ".join(lookup.get("fields") or [])
            result = {"unknown": f"No {thing} has the number entered: nothing is filled in.",
                      "fail": f"The {thing} cannot be read (technical error): nothing is filled in; the caller hears no error."
                      }.get((how or {}).get("_lookup"), f"The {thing} is found; its {fields or 'data'} are written to the "
                                                         "Voice Call.")
            out.append((h.applet.replace("CORE Function ", "CORE Function: "), "", "",
                        f"The {thing} of the number entered is looked up in Salesforce (Interaction Plan '{target}'). "
                        + result + (f" The call comes back and goes on with '{back}'." if back else ""), "VCC"))
            return out
        if last and target and core_kind(a) == "callback":
            return out + self.callback_steps(h, (how or {}).get("_callback") == "fail")
        if last:
            what = f"The call is routed to the Interaction Plan '{target}'." if target else (
                f"The call is routed to '{h.applet}': the route has no target plan yet (see Open Questions).")
            if core_kind(a) == "callback":
                what += " The caller is offered a callback."
            out.append((h.applet.replace("CORE Function ", "CORE Function: "), "", "", what, "VCC"))
        return out

    # ----- callback request (a CORE plan creating a Case)
    def case_fields(self, state: dict) -> list[str]:
        """The new Case's fields from the CaseDetails_ data sources set on the way (subject, priority...)."""
        out = []
        for k, v in state.items():
            if not k.startswith("CaseDetails_"):
                continue
            label = re.sub(r"Vonage|ManuallySelected", "", k[len("CaseDetails_"):]) or k
            if not known(v):
                v = ("the priority of the call (CORE Function: Set Priority Voice)" if "priority" in v.lower()
                     else f"the value of {v}")
            out.append(f"- {_field_label(label)} empty" if v == "" else f"- {_field_label(label)} = {v}")
        return out

    def core_announcement(self, shim: str) -> str:
        """What the CORE plan plays at its end: from the settings, else the design's green box next to a box that
        names the CORE plan and an announcement ("Announcement exists in CORE Create Callback Case")."""
        cfg = self.announcements.get(shim) or {}
        if cfg.get("text"):
            return f'Listened in {cfg.get("language") or self.language}: "{cfg["text"]}"'
        target = ((self.applet(shim).get("settings") or {}).get("TargetPlan") or "").replace("Function:", "").strip()
        words = re.sub(r"\s+", " ", target).lower()
        label = next((b for b in self.src.loose if "announcement" in b.text.lower()
                      and words and words in re.sub(r"\s+", " ", b.text.replace("Function:", "")).lower()), None)
        if label is None:
            return ""
        green = [b for b in self.src.loose if b.fill == "#00b050"]
        if not green:
            return ""
        box = min(green, key=lambda b: (b.x - label.x) ** 2 + (b.y - label.y) ** 2)
        return render(spoken([box.text]), self.language)

    def callback_steps(self, h: Hop, fail: bool) -> list[Step]:
        a = self.applet(h.applet)
        s = a.get("settings") or {}
        name = h.applet.replace("CORE Function ", "CORE Function: ")
        route = (name, "", "", f"The call is routed to the Interaction Plan '{s.get('TargetPlan')}'"
                 + (f" (applet '{s['TargetApplet']}')" if s.get("TargetApplet") else "") + ".", "VCC")
        fields = self.case_fields(h.state)
        if fail:
            cfg = self.announcements.get(h.applet) or {}
            return [route, ("The Case is not created (technical error)", "", "",
                            "A failure announcement is played: " + (f'"{cfg["failure"]}"' if cfg.get("failure")
                                                                    else "(the design does not give its text)")
                            + "\nNo new Case in Salesforce.", "VCC")]
        played = self.core_announcement(h.applet)
        return [route, ("The Case is created", "", "", "A new Case is created in Salesforce.\n"
                        + (f"Announcement: {played}" if played else "Announcement: (the design does not give its text)"),
                        "VCC"),
                ("Check the new Case in Salesforce", "", "", "The caller's new Case:\n" + "\n".join(fields or ["- (no Case "
                 "details set by the IVR)"]), "Salesforce")]

    def menu_step(self, h: Hop, how: str) -> Step:
        s = self.applet(h.applet).get("settings") or {}
        text = self.heard(h.applet, h.state)
        plays, wait = int(s.get("TimeoutCount") or 1), s.get("Timeout") or 5
        labels = self.menu_labels(h.applet)
        if h.key.startswith("Choices."):
            k = h.key[8:]
            opt = f"{k}" + (f" ({labels[k]})" if k in labels else "")
            if how == "late":
                return (f"{h.applet}\nDo not press any key the first time; press {opt} when the menu is played again",
                        "", "", text + f"\nPlayed again after {wait} seconds without input; the key is accepted.", "VCC")
            if how == "bargein":
                return (f"{h.applet}\nPress {opt} while the menu is still playing", "", "",
                        text + f"\nThe menu stops when the key is pressed (barge-in) and the call continues as option {k}."
                        if s.get("BargeIn") else text + "\nBarge-in is off: the menu plays to its end, then the key is taken.",
                        "VCC")
            return (f"{h.applet}\nSelect option {opt}", "", "", text, "VCC")
        if h.key == "TimeoutApplet":
            after = self.applet(h.applet)["next"].get("TimeoutApplet")
            played = f"Played {plays} time{'s' if plays != 1 else ''} in total (Number of Replays: {plays}), {wait} seconds wait after each."
            if how == "invalid":
                keys = [k[8:] for k in _choice_keys(self.applet(h.applet)["next"])]
                other = [k for k in "1234567890*#" if k not in keys][:4]
                return (f"{h.applet}\nPress a key that is not an option ({', '.join(other)}), then nothing else", "", "",
                        text + f"\nThe key is ignored: nothing happens. {played} Then the call continues as without "
                        f"input ('{after}').", "VCC")
            return (f"{h.applet}\nDo not press any key", "", "", text + f"\n{played} Then the call continues as without "
                    f"input ('{after}').", "VCC")
        return (f"{h.applet}", "", "", text, "VCC")

    def serial_va(self, call: Call, h: Hop) -> bool:
        idx = call.hops.index(h)
        return any(self.applet(x.applet)["type"] == "Shim" and core_kind(self.applet(x.applet)) == "equipment"
                   for x in call.hops[idx:])

    def va_steps(self, call: Call, h: Hop, how: str) -> list[Step]:
        """The Virtual Assistant's prompt, then what the tester does (user, 2026-12-05: the action as a step of
        its own): give no serial number, an invalid one or a valid one."""
        nxt = self.applet(h.applet)["next"]
        if h.key != "NextApplet":
            return [(f"{h.applet}: not available (technical)", "", "", "The Virtual Assistant fails: no prompt, nothing "
                     f"is asked; the call continues with '{nxt.get(h.key)}'.", "VCC")]
        serial = self.serial_va(call, h)
        thing = "serial number" if serial else "answer"
        prompt = (h.applet, "", "", self.heard(h.applet, h.state), "VCC")
        go_on = f"The Virtual Assistant ends; the call continues with '{nxt.get('NextApplet')}'."
        if how == "valid":
            return [prompt, (f"Enter a valid {thing}" + (" (of an Equipment in Salesforce)" if serial else "")
                             + ", then confirm as the prompt explains", "",
                             "Serial number of an Equipment in Salesforce" if serial else "A valid answer",
                             ("The serial number is taken. " if serial else "") + go_on, "VCC")]
        if how == "unknown":
            return [prompt, (f"Enter an invalid {thing}" + (" (no Equipment in Salesforce has it)" if serial else "")
                             + ", then confirm as the prompt explains", "",
                             "e.g. 1234567890" if serial else "An answer the Virtual Assistant cannot use",
                             ("The number is taken as entered. " if serial else "") + go_on, "VCC")]
        return [prompt, (f"Give no {thing} (as the prompt explains)", "", "",
                         ("No serial number is taken. " if serial else "") + go_on, "VCC")]

    # ----- agents, queues, Voice Call
    def skills(self, call: Call) -> list[str]:
        out = []
        for h in call.hops:
            if h.type == "SkillTagger":
                s = self.applet(h.applet).get("settings") or {}
                out += [x["Name"] for x in s.get("Skills") or []]
                out += [h.state.get(x["Name"], f"the value of {x['Name']}") for x in s.get("DynamicSkills") or []]
        return out

    def groups(self, acd: str) -> list[dict]:
        return (self.applet(acd).get("settings") or {}).get("Groups") or []

    def group_text(self, acd: str) -> str:
        return ", ".join(f"{g['Name']} ({g['DisplayId']})" for g in self.groups(acd)) or "(no group)"

    def agent_ready(self, call: Call) -> Step:
        acd = call.acd().applet
        skills = self.skills(call)
        return ("Login agent and change status to Available", "", "",
                f"Agent online and Available, in Group {self.group_text(acd)}" +
                (f" and with skill {', '.join(skills)}." if skills else "."), "VCC")

    def agents_away(self, call: Call) -> Step:
        acd = call.acd().applet
        return (f"Make sure no agent can take the call: agents of Group {self.group_text(acd)} logged off or not Available",
                "", "", "No agent Available.", "VCC")

    def vc_lines(self, call: Call, how: dict) -> list[str]:
        lines = []
        va = next((h for h in call.hops if h.type == "VirtualAssistant"), None)
        va_how = how.get(va.applet, "none") if va else None
        kinds = {core_kind(a) for a in self.plan.applets.values() if a["type"] == "Shim"}
        seen = set()
        # Voice Call fields the Virtual Assistant's answers fill (empty when it is not asked or fails)
        from_va = {d.get("Destination", "").strip("$()") for a in self.plan.applets.values()
                   if a["type"] == "VirtualAssistant"
                   for d in (a.get("settings") or {}).get("VirtualAssistantParamsToDataSourcesMapping") or []}
        from_va.add("Vonage_CallerInputSerialNumber")  # the designs' VA mapping, when the plan has none yet
        va_fields = {_field_label(p.get("CrmField") or "") for a in self.plan.applets.values()
                     if a["type"] == "DataRetriever"
                     for p in ((a.get("settings") or {}).get("CrmCreationViewModel") or {}).get("CrmObjectParameters") or []
                     if (p.get("Value") or "").strip("$()") in from_va} if va or any(
            a["type"] == "VirtualAssistant" for a in self.plan.applets.values()) else set()
        va_ok = va is not None and va.key == "NextApplet"
        written = set()
        looked, asked = set(), []
        for h in call.hops:
            a = self.applet(h.applet)
            s = a.get("settings") or {}
            if h.type == "ACD":
                break
            if h.type == "DataRetriever" and s.get("MatchObjectName") == "VoiceCall" and "Update" in (s.get("Action") or "") \
                    and h.key == "NextApplet":
                for p in (s.get("CrmCreationViewModel") or {}).get("CrmObjectParameters") or []:
                    f = p.get("CrmField") or ""
                    if f.endswith("|Id"):
                        continue
                    value = h.state.get(p.get("Value") or "")
                    if not known(value):
                        value = ("the number entered" if va_how in ("valid", "unknown") and va_ok else "empty") \
                            if va else f"the value of {p.get('Value')}"
                    written.add(_field_label(f))
                    lines.append(f"- {_field_label(f)} = {value}")
            if h.type == "Shim" and h.applet in self.lookups:
                lk = self.lookups[h.applet]
                thing = lk.get("thing") or "record"
                looked.add(h.applet)
                for f in lk.get("fields") or []:
                    lines.append({"unknown": f"- {f} = empty (no {thing} has the number entered)",
                                  "fail": f"- {f} = empty (the {thing} could not be read)"}.get(
                        how.get("_lookup"), f"- {f} = the {thing}'s {f}"))
                continue
            if h.type == "DigitStringCollection" and self.lookup_of(s.get("DataSource")):
                asked.append(self.lookup_of(s.get("DataSource")))
            if h.type == "Shim":
                kind = core_kind(a)
                seen.add(kind)
                if kind == "category":
                    lines.append(f"- Routing Country = {h.state.get('RoutingCountry', '?')}, Routing Category = "
                                 f"{h.state.get('Vonage_RoutingCategory', '?')}")
                elif kind == "case":
                    lines.append({"with": "- The caller's existing Case is linked to the call",
                                  "without": "- No Case linked (the caller has no Case)"}.get(
                        how.get("_case"), "- The caller's existing Case is linked, if the caller has one (see Existing_Case)"))
                elif kind == "equipment":
                    lines.append({"valid": "- Equipment = the Equipment of the serial number is shown",
                                  "unknown": "- Equipment = empty (no Equipment has the number entered)"}.get(
                        va_how if va_ok else None, "- Equipment = empty (no serial number given)"))
                elif kind == "priority":
                    lines.append("- Voice Call Priority set (CORE Function: Set Priority Voice)")
        for lk in {id(x): x for x in asked}.values():
            if lk["applet"] not in looked:
                thing = lk.get("thing") or "record"
                lines += [f"- {f} = empty (no {thing} looked up)" for f in lk.get("fields") or []]
        if "case" in kinds and "case" not in seen:
            lines.append("- No Case linked (the existing Case is not searched for this call)")
        why = " (the Virtual Assistant failed)" if va and not va_ok else "" if va else " (no serial number asked)"
        for label in sorted(va_fields - written):
            lines.append(f"- {label} = empty{why}")
        # the order's Equipment ID fills the same Voice Call field as the serial number's Equipment
        by_lookup = any(x.startswith("- Equipment") for x in lines)
        if "equipment" in kinds and "equipment" not in seen and not by_lookup:
            lines.append(f"- Equipment = empty{why or ' (no serial number given)'}")
        return lines

    def queue_entry_text(self, acd: str, state: dict, waiting: bool) -> str:
        s = self.applet(acd).get("settings") or {}
        first = s.get("Announcement1Dynamic")
        if waiting:
            return self.timeline(acd, state)
        if first:
            return ("The call is offered to the agent: ringing tone. If it is not offered at once: "
                    + self.queue_text(first, state))
        return "Ringing tone: the call is offered to the agent."

    def timeline(self, acd: str, state: dict) -> str:
        s = self.applet(acd).get("settings") or {}
        music = s.get("MusicDuration") or "0"
        anns = [s.get(k) for k in ANNOUNCEMENT_SLOTS if s.get(k)]
        sub = s.get("SubsequentAnnouncementDynamic")
        if not anns and not sub:
            return "Music on hold only (no queue announcements)."
        lines = []
        for i, d in enumerate(anns):
            lines.append(("On entering the queue: " if i == 0 else f"After {music} seconds of music: ") + self.queue_text(d, state))
        last = sub or anns[-1]
        name = re.sub(r"^zANN\s+", "", last)
        lines.append(f"Then music on hold; every {music} seconds {name} is played again"
                     + (" (subsequent announcement)." if sub else " (the last announcement repeats after the Music Duration)."))
        return "\n".join(lines)

    def answer_steps(self, call: Call, how: dict) -> list[Step]:
        acd = call.acd()
        vc = self.vc_lines(call, how)
        return [("Waiting in the queue", "", "", self.queue_entry_text(acd.applet, acd.state, False), "VCC"),
                ("Agent answers the call", "", "", "The agent can answer the call; the Voice Call record opens (screen pop).", "VCC"),
                ("Voice Call record shows the info from the IVR", "", "",
                 "Information in the Voice Call record:\n" + ("\n".join(vc) if vc else "- (nothing set by the IVR)"),
                 "Salesforce"),
                ("Hang up the call", "", "", "Call ended, agent in Wrap Up.", "VCC")]

    def full(self, call: Call, how: dict | None = None, data: str = "", pre: list[Step] = (),
             post: list[Step] = ()) -> list[Step]:
        """The steps of a call: agent ready if it reaches a queue, the call, the IVR, the queue and the agent."""
        how = how or {}
        steps = list(pre)
        acd = call.acd()
        if acd is not None and acd.key == "answered":
            steps.append(self.agent_ready(call))
        steps.append(self.call_step(call.number, call, data))
        steps += self.ivr_steps(call, how)
        if acd is not None and acd.key == "answered":
            steps += self.answer_steps(call, how)
        elif acd is not None:
            steps += self.ivr_steps(Call(call.number, call.hops[call.hops.index(acd) + 1:], {}, []), how)
        return steps + list(post)

    # ------------------------------------------------------------------ the sheets
    def build(self) -> None:
        self.dial_in_tests()
        self.schedule_tests()
        self.menu_tests()
        self.router_tests()
        self.va_tests()
        self.collect_tests()
        self.case_tests()
        self.callback_tests()
        self.transfer_tests()
        self.queue_tests()
        self.priority_tests()
        self.end_tests()
        self.failure_tests()
        self.remaining_tests()
        self.coverage_notes()
        self.auto_questions()

    def by_path(self, kind: str) -> list[str]:
        """The applets of a type, in the order the calls reach them."""
        names = [n for n, a in self.plan.applets.items() if a["type"] == kind]
        first = {}
        for c in self.mains():
            for i, h in enumerate(c.hops):
                first.setdefault(h.applet, (i, len(first)))
        return sorted(names, key=lambda n: first.get(n, (999, 999)))

    def dial_in_tests(self) -> None:
        for name in self.by_path("DialInConfig"):
            a = self.applet(name)
            s = a.get("settings") or {}
            options, default = self.plan.options(a, {}, 1)
            alt = {k: s.get(f"AltText.{k.split('.')[1]}", k) for k in options}
            for key in options:
                if key == default:
                    continue
                sheet = "Emergency_Mode" if re.search("emergenc", alt[key] + name, re.I) else "Dial_In_Config"
                n = key.split(".")[1]
                for number in self.numbers:
                    base = self.first_main(name, number)
                    if base is None:
                        continue
                    hop = base.hop(name)
                    call = self.walk(number, {**{k: v for k, v in base.picks.items() if k[0] != name},
                                              (name, hop.visit): key})
                    others = [m for m in self.numbers if self.first_main(name, m) is None]
                    post = []
                    if others:
                        post.append((f"Call the other test numbers ({', '.join(self.label(m) for m in others)})",
                                     "\n".join(m["address"] for m in others), "",
                                     f"Not affected: normal routing ('{name}' is not on their path).", "VCC"))
                    restore = (f"Set '{name}' back to configuration {default.split('.')[1]} "
                               f"\"{s.get('AltText.' + default.split('.')[1], 'Normal')}\"", "", "",
                               f"Applet '{name}' on configuration {default.split('.')[1]} again: normal routing.", "VCC Admin")
                    enable = (f"Set '{name}' to configuration {n} \"{alt[key]}\"", "", "",
                              f"In VCC Admin, Interaction Plan '{self.plan.doc['plan'].get('name')}', applet '{name}': "
                              f"configuration {n} selected instead of {default.split('.')[1]}.", "VCC Admin")
                    self.tc(sheet, f"Call to {self.label(number)} with '{name}' on configuration {n} ({alt[key]})",
                            self.full(call, pre=[enable], post=post + [restore]), [call])

    def schedule_tests(self) -> None:
        routers = [n for n, a in self.plan.applets.items() if a["type"] == "ScheduleRouter"]
        for name in routers:
            a = self.applet(name)
            sched = self.plan.schedules.get((a.get("settings") or {}).get("Schedule") or "")
            sheet = "Schedule" if len(routers) == 1 else name if name.lower().startswith("schedule") else f"Schedule {name}"
            numbers = [n for n in self.numbers if self.first_main(name, n)]
            if not numbers:
                continue
            windows = sorted(schedule_windows(sched), key=lambda w: ("open", "gap", "outside", "day").index(w.kind)) \
                if sched else []
            holidays = sorted({p["target"] for c in (sched or {}).get("customDays") or []
                               for p in ((sched.get("dayDefinitions") or {}).get(c["dayDefinition"]) or {}).get("periods") or []})
            for i, number in enumerate(numbers):
                base = self.first_main(name, number)
                hop = base.hop(name)
                rest = {k: v for k, v in base.picks.items() if k[0] != name}

                def call_for(status: str) -> Call:
                    key = f"ScheduleMappings.{status}"
                    return self.walk(number, {**rest, (name, hop.visit): key if key in self.applet(name)["next"]
                                              else "DefaultApplet"})
                if not windows:
                    for key in [k for k in self.applet(name)["next"] if k.startswith("ScheduleMappings.")]:
                        status = key.split(".", 1)[1]
                        c = call_for(status)
                        self.tc(sheet, f"Call to {self.label(number)}: schedule status {status}", self.full(c), [c])
                    continue
                done = set()
                for w in windows:
                    if i > 0 and w.status in done:  # the other numbers: one test per status
                        continue
                    done.add(w.status)
                    c = call_for(w.status)
                    title = (f"Call to {self.label(number)} in the opening hours ({w.when})" if w.kind == "open"
                             else f"Call to {self.label(number)}: {w.when} ({w.status})")
                    self.tc(sheet, title, self.full(c, data=f"{w.when}, {w.example} ({sched.get('timezone')})"), [c],
                            "High" if w.kind in ("open", "outside", "day") else "Medium")
                tested = done | set(holidays)
                for key in [k for k in self.applet(name)["next"] if k.startswith("ScheduleMappings.")]:
                    status = key.split(".", 1)[1]
                    if status in tested or (i > 0 and status in done):
                        continue
                    c = call_for(status)
                    self.tc(sheet, f"Call to {self.label(number)}: schedule status {status}",
                            self.full(c, data=f"A time with status {status} in schedule '{sched['name']}'"), [c], "Medium")
                for status in holidays:
                    c = call_for(status)
                    days = [f"{d['name']} ({d['date']})" for d in sched.get("customDays") or [] if d.get("enabled", True)]
                    add = (f"Make today a day with status {status}", "", "",
                           f"Only if today is not one of the days with status {status} of schedule '{sched['name']}' "
                           f"({', '.join(days[:4])}{'...' if len(days) > 4 else ''}): a VCC administrator adds today to "
                           f"the schedule as a custom day with status {status}.", "VCC Admin")
                    remove = (f"Remove today's custom day from schedule '{sched['name']}'", "", "",
                              f"If a custom day with status {status} for today has been added (first step), it has to be removed now: "
                              f"the schedule is as before the test.", "VCC Admin")
                    self.tc(sheet, f"Call to {self.label(number)} on a day with status {status}",
                            self.full(c, data=f"A day with status {status} (or today, added as in the first step)",
                                      pre=[add], post=[remove]), [c])
            others = [n for n in self.numbers if n not in numbers]
            for number in others:
                c = self.mains(number)[0]
                where = sched.get("name") if sched else name
                out_of = next((w for w in windows if w.kind in ("outside", "day")), None)
                steps = [self.call_step(number, None, f"Out of the opening hours of '{where}'"
                                        + (f", {out_of.when}, {out_of.example}" if out_of else ""))]
                steps += self.ivr_steps(c)[:2]
                steps.append(("Not closed", "", "", f"{self.label(number)} does not go through the schedule: it is "
                              "served at any time (no closed or holiday announcement).", "VCC"))
                self.tc(sheet, f"Call to {self.label(number)} out of the opening hours of '{where}'", steps, [c], "Medium")

    def menu_tests(self) -> None:
        for name, a in self.plan.applets.items():
            if a["type"] != "Menu":
                continue
            base = self.first_main(name)
            if base is None:
                continue
            number = base.number
            hop = base.hop(name)
            rest = {k: v for k, v in base.picks.items() if k[0] != name}
            sheet = name.replace("Menu IVR for ", "") + "_Menu" if name.startswith("Menu IVR for ") else name
            s = a.get("settings") or {}
            keys = _choice_keys(a.get("next") or {})
            labels = self.menu_labels(name)
            if "TimeoutApplet" in a["next"]:
                c = self.walk(number, {**rest, (name, hop.visit): "TimeoutApplet"})
                self.tc(sheet, f"{name}: no option selected (no input)", self.full(c), [c])
            if keys and int(s.get("TimeoutCount") or 1) > 1:
                k = keys[1] if len(keys) > 1 else keys[0]
                c = self.walk(number, {**rest, (name, hop.visit): k})
                self.tc(sheet, f"{name}: option selected when the menu is played again", self.full(c, {name: "late"}),
                        [c], "Medium")
            if keys:
                k = keys[2] if len(keys) > 2 else keys[0]
                c = self.walk(number, {**rest, (name, hop.visit): k})
                self.tc(sheet, f"{name}: option selected while the menu is playing (barge-in)",
                        self.full(c, {name: "bargein"}), [c], "Medium")
            if "TimeoutApplet" in a["next"]:
                c = self.walk(number, {**rest, (name, hop.visit): "TimeoutApplet"})
                self.tc(sheet, f"{name}: a key that is not an option", self.full(c, {name: "invalid"}), [c], "Medium")
            # keys that do not lead to a queue are tested here (the others in the queue sheets)
            for k in keys:
                c = self.walk(number, {**rest, (name, hop.visit): k})
                if c.acd() is None:
                    opt = k[8:] + (f" ({labels[k[8:]]})" if k[8:] in labels else "")
                    self.tc(sheet, f"{name}: option {opt}", self.full(c), [c])

    def router_tests(self) -> None:
        """Data Routers on data the plan does not set (from Salesforce, CORE plans): one test per rule."""
        for name, a in self.plan.applets.items():
            if a["type"] != "DataRouter":
                continue
            for number in self.numbers:
                calls = [c for c in self.mains(number) if c.hop(name) is not None and c.hop(name).forked]
                done = set()
                for c in calls:
                    key = c.hop(name).key
                    if key in done:
                        continue
                    done.add(key)
                    self.tc(name, f"Call to {self.label(number)}: {name}, " + (
                        rule_text(a["settings"]["RoutingRules"][int(key.split('.')[1])]) if key.startswith("RoutingRules.")
                        else "none of the rules (default)"), self.full(c), [c])

    def va_tests(self) -> None:
        for name, a in self.plan.applets.items():
            if a["type"] != "VirtualAssistant":
                continue
            sheet = name
            base = self.first_main(name)
            if base is None:
                continue
            s = a.get("settings") or {}
            pre = []
            if "SET-IN-PORTAL" in str(s.get("VirtualAgentId")) + str(s.get("VonageAiAgentPhoneNumber")):
                pre = [("Check the Virtual Assistant is configured", "", "",
                        f"Applet '{name}' has its Virtual Agent ID and phone number (today: placeholders, see Open "
                        "Questions).", "VCC Admin")]
            # The caller's three answers (user, 2026-12-05); the failure is the technical test below.
            for i, (how, title) in enumerate((("none", "gives no {t}"), ("unknown", "enters an invalid {t}"),
                                              ("valid", "enters a valid {t}"))):
                t = "serial number" if self.serial_va(base, base.hop(name)) else "answer"
                self.tc(sheet, f"{self.label(base.number)} caller {title.format(t=t)}",
                        self.full(base, {name: how}, pre=pre if i == 0 else []), [base])
            # one valid call per path of the other numbers that reaches it; the menu options that do not ask
            done = set()
            for c in self.mains():
                if not c.passes(name) or c.number is base.number:
                    continue
                before = [h for h in c.hops[:c.hops.index(c.hop(name))] if h.type == "Menu"]
                menu = before[-1] if before else None
                key = (c.number["address"], (menu.applet, menu.key) if menu else None)
                if key in done:
                    continue
                done.add(key)
                what = f" ({self.option_name(menu)})" if menu else ""
                thing = "serial number" if self.serial_va(c, c.hop(name)) else "answer"
                self.tc(sheet, f"{self.label(c.number)} caller{what} enters a valid {thing}", self.full(c, {name: "valid"}), [c])
            for c in self.mains():
                menu = next((h for h in c.hops if h.type == "Menu"), None)
                if menu is None or c.passes(name):
                    continue
                if not any(x.passes(name) and x.passes(menu.applet) for x in self.mains()):
                    continue
                key = (c.number["address"], menu.applet, menu.key, "not asked")
                if key in done:
                    continue
                done.add(key)
                self.tc(sheet, f"{self.label(c.number)} caller ({self.option_name(menu)}) is not asked by '{name}'",
                        self.full(c), [c])
            if "FailureApplet" in a.get("next", {}):
                c = self.walk(base.number, {**base.picks, (name, base.hop(name).visit): "FailureApplet"})
                self.tc(sheet, f"{name} fails (technical)", self.full(c, pre=[(
                    "Only if the Virtual Assistant is not reachable (technical error; e.g. not configured)", "", "", "",
                    "VCC Admin")]), [c], "Medium", "Difficult to provoke: needs the Virtual Assistant to be unreachable.")

    def option_name(self, menu: Hop) -> str:
        k = menu.key[8:] if menu.key.startswith("Choices.") else ""
        labels = self.menu_labels(menu.applet)
        return labels.get(k, f"option {k}" if k else "no input")

    def collect_tests(self) -> None:
        for name, a in self.plan.applets.items():
            if a["type"] != "DigitStringCollection":
                continue
            base = self.first_main(name)
            if base is None:
                continue
            self.tc(name, f"{name}: the caller enters a value", self.full(base, {name: "entered"}), [base])
            lookup = self.lookup_of((a.get("settings") or {}).get("DataSource"))
            if lookup and lookup["applet"] in {h.applet for h in base.hops}:
                thing = lookup.get("thing") or "record"
                self.tc(name, f"{name}: the caller enters a number that no {thing} has",
                        self.full(base, {name: "entered", "_lookup": "unknown"}), [base])
                self.tc(name, f"{name}: the {thing} cannot be read (technical)",
                        self.full(base, {name: "entered", "_lookup": "fail"}, pre=[(
                            f"Only if '{lookup['applet']}' cannot read the {thing} (technical error, e.g. Salesforce "
                            "not reachable)", "", "", "", "VCC Admin")]), [base], "Low",
                        "Difficult to provoke: needs Salesforce to be unreachable.")
            if "TimeoutApplet" not in a["next"]:
                continue
            first = base.hop(name).visit
            c = self.walk(base.number, {**base.picks, (name, first): "TimeoutApplet"})
            again = [h for h in c.hops if h.applet == name]
            if len(again) > 1:  # asked again (a Loop Counter): a value the second time, then never a value
                self.tc(name, f"{name}: the caller enters nothing, then a value when asked again", self.full(c), [c])
                picks = dict(base.picks)
                for v in range(first, first + 10):
                    picks[(name, v)] = "TimeoutApplet"
                    c = self.walk(base.number, picks)
                    if sum(h.applet == name for h in c.hops) <= v:
                        break
                self.tc(name, f"{name}: the caller enters nothing each time it is asked", self.full(c), [c], "Medium")
            else:
                self.tc(name, f"{name}: the caller enters nothing", self.full(c), [c])

    def callback_tests(self) -> None:
        """Callback requests: a CORE plan creating a Case (user, 2026-12-05). The applets that lead only to it (a
        priority, a menu for the subject, the subjects) are the request; the connections into them are where it
        is offered (closed hours, a queue's voluntary breakout). Every menu option is tested from the first way
        in; one request from each other way in; and the Case not created (technical)."""
        shims = {n for n, a in self.plan.applets.items() if a["type"] == "Shim" and core_kind(a) == "callback"
                 and (a.get("settings") or {}).get("TargetPlan")}
        if not shims:
            return
        chain = set(shims)
        changed = True
        while changed:
            changed = False
            for n, a in self.plan.applets.items():
                # a failure connection does not make an applet less part of the request (FR 2026-12-14: the
                # closed-hours menu's failure applet ends the call)
                nxt = {t for k, t in (a.get("next") or {}).items() if k not in TECHNICAL_KEYS}
                if n not in chain and a["type"] not in ("ACD", "ScheduleRouter") and nxt and nxt <= chain:
                    chain.add(n)
                    changed = True
        entries = [(n, k) for n, a in self.plan.applets.items() if n not in chain
                   for k, t in (a.get("next") or {}).items() if t in chain]
        entries.sort(key=lambda e: self.applet(e[0])["type"] != "ScheduleRouter")  # the simplest way in first
        # the menus that choose (the subject); a one-option menu offering the callback is a way in, not a choice
        menus = sorted(n for n in chain if self.applet(n)["type"] == "Menu"
                       and len(self.plan.options(self.applet(n), {}, 1)[0]) > 1)
        sheet = "Callback_Request"
        for i, (name, key) in enumerate(entries):
            base = next((c for c in self.mains() if c.passes(name)), None)
            if base is None:
                continue
            hop = base.hop(name)
            picks = {**{k: v for k, v in base.picks.items() if k[0] != name}, (name, hop.visit): key}
            t = self.applet(name)["type"]
            options = ([(m, k) for m in menus for k in self.plan.options(self.applet(m), {}, 1)[0]] if i == 0
                       else [(m, self.plan.options(self.applet(m), {}, 1)[0][0]) for m in menus[:1]]) or [(None, None)]
            for menu, mkey in options:
                c = self.walk(base.number, {**picks, (menu, 1): mkey} if menu else picks)
                end = c.end
                subject = end.state.get("CaseDetails_Subject")
                choice = ("no option (no input)" if mkey == "TimeoutApplet" else f"option {mkey[8:]}") if mkey else ""
                where = self.callback_where(name, key)
                title = f"{where}: {choice}" + (f", Case '{subject}'" if known(subject) else "")
                self.tc(sheet, title, self.callback_call(c, name, key, t), [c], "High" if mkey != "TimeoutApplet" else "Medium")
            if i == 0:
                menu, mkey = options[0]
                c = self.walk(base.number, {**picks, (menu, 1): mkey} if menu else picks)
                self.tc(sheet, f"{self.callback_where(name, key)}: the Case is not created (technical)",
                        self.callback_call(c, name, key, t, {"_callback": "fail"}), [c], "Low",
                        "Cannot be provoked by the tester: the CORE plan fails to create the Case.")

    def callback_where(self, name: str, key: str) -> str:
        if key.startswith("ScheduleMappings."):
            return f"Callback request in the {key.split('.', 1)[1].lower()} hours"
        if key.startswith("App"):
            return f"Callback request from '{name}', voluntary breakout key {key[3:]}"
        return f"Callback request from '{name}' ({key})"

    def callback_call(self, c: Call, name: str, key: str, t: str, how: dict | None = None) -> list[Step]:
        how = how or {}
        if t == "ACD":
            s = self.applet(name).get("settings") or {}
            n = int(s.get("BreakoutAvailable") or 0)
            music = s.get("MusicDuration") or "0"
            wait = ([(f"Wait for the {RETRY[n]} retry (after {n} x {music} seconds of music)", "", "",
                      self.timeline(name, c.acd().state), "VCC")] if n else [])
            return (self.waiting(c)[:-1] + wait + [(f"Press {key[3:]}", "", "", "The call leaves the queue: the caller is "
                                                    "asked for the callback request.", "VCC")]
                    + self.ivr_steps(Call(c.number, c.hops[c.hops.index(c.acd()) + 1:], {}, []), how, stop_at_acd=False))
        data = ""
        if t == "ScheduleRouter":
            status = key.split(".", 1)[1]
            sched = self.plan.schedules.get((self.applet(name).get("settings") or {}).get("Schedule") or "")
            w = next((w for w in schedule_windows(sched) if w.status == status and w.kind in ("outside", "day", "gap")),
                     None) if sched else None
            data = (f"{w.when}, {w.example} ({sched.get('timezone')}); not a holiday" if w
                    else f"A time with status {status}; not a holiday")
        return self.full(c, how, data=data)

    def transfer_tests(self) -> None:
        """An agent transfers an answered call to a transfer plan (another page of the design): the call comes back
        into this plan at its transfer entry and goes to the transfer's queue (user, 2026-12-05; the CH Sales sheets'
        TransferTo_ tests): the second agent available, online but not available, offline."""
        for t, tc in self.transfer_calls:
            target = tc.acd()
            if target is None:
                continue
            groups = {g["DisplayId"] for g in self.groups(target.applet)}
            calls = [c for c in self.mains() if c.acd() is not None and c.acd().key == "answered"
                     and c.acd().applet != target.applet]
            first = next((c for c in calls if not groups & {g["DisplayId"] for g in self.groups(c.acd().applet)}),
                         calls[0] if calls else None)
            if first is None:
                continue
            short = t["plan"].removeprefix(t["params"].get("RoutingCountry", "") + " ").removeprefix("Transfer ")
            sheet = f"TransferTo_{short}"
            skills1, skills2 = self.skills(first), self.skills(tc)
            a1, a2 = first.acd().applet, target.applet

            def agent(who: str, acd: str, skills: list[str], status: str) -> Step:
                verb = {"available": "Login {w} and change status to Available", "busy": "Login {w} and change status to "
                        "not Available (e.g. Manual Cases)", "offline": "Logoff {w}"}[status].format(w=who)
                state = {"available": "online and Available", "busy": "online but NOT Available",
                         "offline": "offline"}[status]
                return (verb, "", "", f"{who.capitalize()} in Group {self.group_text(acd)}"
                        + (f" with skill {', '.join(skills)}" if skills else "") + f"; {state}.", "Salesforce")
            before = [self.call_step(first.number, first)] + self.ivr_steps(first) + [
                ("Agent1 answers the call", "", "", f"Ringing tone for the caller ({a1}); agent1 can answer the call.",
                 "Salesforce"),
                ("Voice Call record shows the info from the IVR", "", "",
                 "Information in the Voice Call record:\n" + "\n".join(self.vc_lines(first, {}) or ["- (nothing)"]),
                 "Salesforce"),
                (f"Agent1 transfers the call to Interaction Plan \"{t['plan']}\"", "", t["plan"],
                 f"The call comes back to '{self.plan.doc['plan'].get('name')}' at '{self.transfer_entry}' and is routed "
                 f"to {a2}.", "Salesforce")]
            route = self.ivr_steps(tc)
            # what the first call's IVR asked (the serial number) is not asked again
            lines2 = [x.split(" = ")[0] + " = as after the first call (not asked again)" if "asked)" in x else x
                      for x in self.vc_lines(tc, {})]
            vc2 = ("Voice Call record shows the info from the IVR", "", "",
                   "Information in the Voice Call record:\n" + "\n".join(lines2 or ["- (nothing)"]), "Salesforce")
            end = ("Hang up the call", "", "", "Call ended, agent2 in Wrap Up.", "Salesforce")
            answer = ("Agent2 answers the call", "", "", "Ringing tone for the caller; agent2 can answer the call.",
                      "Salesforce")
            nxt = self.applet(a2).get("next") or {}
            what = "The call stays in the queue until the caller hangs up."
            if "NoAgentsLoggedInApplet" in nxt:
                what = f"No agent logged in: the call leaves the queue and continues with '{nxt['NoAgentsLoggedInApplet']}'."
            elif "QueueTimeoutApplet" in nxt:
                what = (f"After {(self.applet(a2).get('settings') or {}).get('QueueTimeoutAsSeconds')} seconds the call "
                        f"leaves the queue and continues with '{nxt['QueueTimeoutApplet']}'.")
            title = f"Transferred call to {a2}"
            self.tc(sheet, f"{title}: agent of Group {self.group_text(a2)} available",
                    [agent("agent1", a1, skills1, "available"), agent("agent2", a2, skills2, "available")] + before + route
                    + [answer, vc2, end], [first, tc])
            self.tc(sheet, f"{title}: agent of Group {self.group_text(a2)} online but not available",
                    [agent("agent1", a1, skills1, "available"), agent("agent2", a2, skills2, "busy")] + before + route
                    + [("Waiting in the queue", "", "", self.timeline(a2, target.state), "VCC"),
                       ("Change agent2's status to Available", "", "", "The waiting music changes to the ringing tone.",
                        "Salesforce"), answer, vc2, end], [first, tc])
            self.tc(sheet, f"{title}: agent of Group {self.group_text(a2)} offline",
                    [agent("agent1", a1, skills1, "available"), agent("agent2", a2, skills2, "offline")] + before + route
                    + [("Waiting in the queue", "", "", self.timeline(a2, target.state), "VCC"),
                       ("Wait", "", "", what, "VCC")], [first, tc], "Medium")

    def case_tests(self) -> None:
        shims = [n for n, a in self.plan.applets.items() if a["type"] == "Shim" and core_kind(a) == "case"]
        if not shims:
            return
        prep = ("Prepare the Case", "", "Prepare data in Salesforce such that the caller (calling phone number) will have "
                "an existing Case", "A Case exists for the caller's contact in Salesforce.", "Salesforce")
        for number in self.numbers:
            mains = self.mains(number)
            via = next((c for c in mains if any(c.passes(s) for s in shims)), None)
            if via is not None:
                self.tc("Existing_Case", f"{self.label(number)} caller with an existing Case",
                        self.full(via, {"_case": "with"}, pre=[prep]), [via])
                if number is self.numbers[0] or not any(t.sheet == "Existing_Case" for t in self.cases[:-1]):
                    nocase = ("Prepare the caller", "", "Calling phone number without any Case in Salesforce", "",
                              "Salesforce")
                    self.tc("Existing_Case", f"{self.label(number)} caller without a Case",
                            self.full(via, {"_case": "without"}, pre=[nocase]), [via])
            elif mains:
                self.tc("Existing_Case", f"{self.label(number)} caller with an existing Case: the Case is not searched",
                        self.full(mains[0], {"_case": "with"}, pre=[prep]), [mains[0]], "Medium")
        # other paths of a number that skip the search (e.g. a menu option)
        for c in self.mains():
            if any(c.passes(s) for s in shims) or not any(x.number is c.number and any(x.passes(s) for s in shims)
                                                          for x in self.mains()):
                continue
            menu = next((h for h in c.hops if h.type == "Menu"), None)
            self.tc("Existing_Case", f"{self.label(c.number)} caller ({self.option_name(menu) if menu else 'this path'}) "
                    "with an existing Case: the Case is not searched", self.full(c, {"_case": "with"}, pre=[prep]), [c], "Medium")

    # ----- queues
    def signature(self, acd: str) -> tuple:
        s = self.applet(acd).get("settings") or {}
        keep = ("MaxQueueLength", "UnlimitedQueueLength", "BreakoutAvailable", "MusicDuration", "NoAnswerTimeoutAsSeconds",
                "QueueTimeoutAsSeconds", "MaxEstimatedWaitPeriod", "PostUnexpectedPresenceState",
                *ANNOUNCEMENT_SLOTS, "SubsequentAnnouncementDynamic")
        groups = tuple((g.get("DisplayId"), g.get("TimedOverflow")) for g in s.get("Groups") or [])
        return tuple(str(s.get(k)) for k in keep) + (groups, tuple(sorted((self.applet(acd).get("next") or {}).items())))

    def queue_sheet(self, acd: str) -> str:
        g = self.groups(acd)
        return f"Queues {g[0]['Name']}" if g else "Queues"

    def queue_tests(self) -> None:
        acds = [n for n, a in self.plan.applets.items() if a["type"] == "ACD"]
        reached = {}
        for c in self.mains():
            h = c.acd()
            if h is not None and h.key == "answered":
                reached.setdefault(h.applet, []).append(c)
        # the sheets follow the order the calls reach the queues
        ordered = sorted(acds, key=lambda x: next((i for i, c in enumerate(self.mains()) if c.acd() and c.acd().applet == x),
                                                   999))
        reps: dict[tuple, str] = {}
        full_length: dict[tuple, int] = {}
        real = int(self.cfg.get("queue_length_real", 1))
        for acd in ordered:
            calls = reached.get(acd) or []
            if not calls:
                continue
            sheet = self.queue_sheet(acd)
            s = self.applet(acd).get("settings") or {}
            nxt = self.applet(acd).get("next") or {}
            sig = self.signature(acd)
            seen_numbers = set()
            for c in calls:
                if c.number["address"] in seen_numbers:
                    continue
                seen_numbers.add(c.number["address"])
                skills = self.skills(c)
                self.tc(sheet, f"{acd}: agent with skill {', '.join(skills) or '(none)'} available", self.full(c), [c])
            c = calls[0]
            first = sig not in reps
            if first:
                reps[sig] = acd
            else:
                self.representative[acd] = reps[sig]
            picks = {k: v for k, v in c.picks.items()}
            visit = c.acd().visit
            if first:
                self.queue_behaviour(acd, c, sheet)
            # breakouts: every ACD's own connections
            for key, target in nxt.items():
                cb = self.walk(c.number, {**picks, (acd, visit): key})
                if key == "MaxQueueApplet":
                    length = int(s.get("MaxQueueLength") or 0)
                    n_real = full_length.get(sig, 0)
                    if n_real < real or length <= 3:
                        full_length[sig] = n_real + 1
                        self.queue_full(acd, cb, sheet, length, length)
                    else:
                        self.queue_full(acd, cb, sheet, length, 1)
                elif key.startswith("App") and key[3:].isdigit():
                    if first:
                        self.breakout_tests(acd, cb, sheet, key[3:])
                    else:
                        self.tc(sheet, f"{acd}: voluntary breakout key {key[3:]}",
                                self.waiting(cb) + [(f"Press {key[3:]} when it is accepted "
                                                     f"({self.breakout_when(acd)})", "", "", "The call leaves the queue.", "VCC")]
                                + self.after(cb, acd), [cb])
                elif key == "QueueTimeoutApplet":
                    secs = s.get("QueueTimeoutAsSeconds")
                    self.tc(sheet, f"{acd}: queue timeout ({secs} seconds)",
                            self.waiting(cb) + [(f"Wait {secs} seconds in the queue", "", "",
                                                 f"After {secs} seconds the call leaves the queue.", "VCC")]
                            + self.after(cb, acd), [cb])
                elif key == "NoAgentsLoggedInApplet":
                    skills = self.skills(c)
                    self.tc(sheet, f"{acd}: no agent logged in",
                            [(f"Log off every agent of Group {self.group_text(acd)}"
                              + (f" with skill {', '.join(skills)}" if skills else ""), "", "",
                              "No agent of the group with the skill is logged in (Available or not).", "VCC")]
                            + [self.call_step(cb.number, cb)] + self.ivr_steps(cb)
                            + [("Queue: no agent logged in", "", "", "The call leaves the queue at once.", "VCC")]
                            + self.after(cb, acd), [cb])
                elif key == "MaxEstimatedWaitApplication":
                    self.tc(sheet, f"{acd}: estimated wait time over {s.get('MaxEstimatedWaitPeriod')}",
                            self.waiting(cb) + [("The estimated wait time is reached", "", "",
                                                 "The call leaves the queue.", "VCC")] + self.after(cb, acd), [cb], "Medium")
                elif key in ("AgentRejectApplet", "AgentHangupApplet"):
                    what = "rejects" if "Reject" in key else "hangs up"
                    self.tc(sheet, f"{acd}: the agent {what} the call",
                            self.full(Call(cb.number, cb.hops[:cb.hops.index(cb.acd()) + 1], cb.picks, []))[:-3]
                            + [(f"The agent {what} the call", "", "", "The call continues:", "VCC")] + self.after(cb, acd),
                            [cb], "Medium")

    def waiting(self, c: Call) -> list[Step]:
        acd = c.acd()
        return [self.agents_away(c), self.call_step(c.number, c)] + self.ivr_steps(c) + [
            ("Waiting in the queue", "", "", self.timeline(acd.applet, acd.state), "VCC")]

    def after(self, c: Call, acd: str) -> list[Step]:
        i = next(i for i, h in enumerate(c.hops) if h.applet == acd)
        rest = Call(c.number, c.hops[i + 1:], {}, [])
        steps = self.ivr_steps(rest, stop_at_acd=False)
        if not rest.hops:
            steps = [("End", "", "", "The call ends.", "VCC")]
        if rest.acd() is not None:
            steps.append(("Next queue", "", "", f"The call goes to '{rest.acd().applet}'.", "VCC"))
        return steps

    def breakout_when(self, acd: str) -> str:
        n = int((self.applet(acd).get("settings") or {}).get("BreakoutAvailable") or 0)
        return "at any moment" if n == 0 else f"after the {RETRY[n]} retry"

    def queue_behaviour(self, acd: str, c: Call, sheet: str) -> None:
        s = self.applet(acd).get("settings") or {}
        skills = self.skills(c)
        visit = c.acd().visit
        others = sorted({x for o in self.mains() if o.acd() and o.acd().applet != acd
                         and {g['DisplayId'] for g in self.groups(o.acd().applet)} & {g['DisplayId'] for g in self.groups(acd)}
                         for x in self.skills(o)} - set(skills))
        wait = self.walk(c.number, {**c.picks, (acd, visit): "waiting"})
        noans = self.walk(c.number, {**c.picks, (acd, visit): "noanswer"})
        music = "music on hold" if not any(s.get(k) for k in ANNOUNCEMENT_SLOTS) else "the queue announcements and music"
        if skills:
            self.tc(sheet, f"Skill routing: an agent without skill {', '.join(skills)} does not get the call",
                    [(f"Login agent A of Group {self.group_text(acd)} without skill {', '.join(skills)}"
                      + (f" (e.g. with skill {others[0]} only)" if others else "") + ", status Available", "", "",
                      f"Agent A Available, without skill {', '.join(skills)}.", "VCC"),
                     self.call_step(c.number, c)] + self.ivr_steps(c) +
                    [("Waiting in the queue", "", "", f"The caller hears {music}: the call is NOT offered to agent A.", "VCC"),
                     (f"Login agent B with skill {', '.join(skills)}, status Available", "", "",
                      f"Agent B in Group {self.group_text(acd)} with skill {', '.join(skills)}.", "VCC"),
                     ("Call offered to agent B", "", "", "Ringing tone; agent B can answer.", "VCC"),
                     ("Hang up the call", "", "", "Call ended.", "VCC")], [c, wait])
        if self.groups(acd):
            self.tc(sheet, f"Group routing: an agent with the skill but not in Group {self.group_text(acd)} does not get the call",
                    [(f"Login an agent with skill {', '.join(skills) or '(any)'} who is NOT in Group {self.group_text(acd)}, "
                      "status Available", "", "", "", "VCC"), self.call_step(c.number, c)] + self.ivr_steps(c) +
                    [("Waiting in the queue", "", "", f"The caller hears {music}: the call is NOT offered to that agent.", "VCC"),
                     ("Hang up", "", "", "Call ended.", "VCC")], [wait], "Medium")
        breakouts = [k for k in (self.applet(acd).get("next") or {}) if k in ("NoAgentsLoggedInApplet", "QueueTimeoutApplet")]
        self.tc(sheet, f"{acd}: no agent available, the caller waits",
                self.waiting(wait) + [("Wait more than 5 minutes", "", "",
                                       "The call stays in the queue" + (" (no breakout while waiting)" if not breakouts
                                                                        else "") + ".", "VCC"),
                                      ("Change an agent with the skill to Available", "", "",
                                       "Ringing tone: the call is offered to the agent.", "VCC"),
                                      ("Hang up", "", "", "Call ended.", "VCC")], [wait, c])
        secs = s.get("NoAnswerTimeoutAsSeconds") or "?"
        state = s.get("PostUnexpectedPresenceState") or "the unavailable state"
        self.tc(sheet, f"{acd}: the agent does not answer",
                [self.agent_ready(c), self.call_step(c.number, c)] + self.ivr_steps(c) +
                [(f"Call offered to the agent; the agent does not answer for {secs} seconds", "", "",
                  f"After {secs} seconds the agent goes to {state} and the call goes back to the queue; it is offered to "
                  "the next available agent.", "VCC"), ("Hang up", "", "", "Call ended.", "VCC")], [noans], "Medium")
        for i, g in enumerate(self.groups(acd)[:-1]):
            if g.get("TimedOverflow"):
                g2 = self.groups(acd)[i + 1]
                self.tc(sheet, f"{acd}: overflow from Group {g['Name']} to {g2['Name']} after {g['TimedOverflow']} seconds",
                        [(f"No agent of Group {g['Name']} Available; an agent of Group {g2['Name']} with the skill Available",
                          "", "", "", "VCC"), self.call_step(c.number, c)] + self.ivr_steps(c) +
                        [("Waiting in the queue", "", "", self.timeline(acd, c.acd().state), "VCC"),
                         (f"Wait {g['TimedOverflow']} seconds", "", "",
                          f"The call is offered to the agent of Group {g2['Name']} after {g['TimedOverflow']} seconds.", "VCC"),
                         ("Agent answers, hang up", "", "", "Call ended.", "VCC")], [c])

    def queue_full(self, acd: str, cb: Call, sheet: str, length: int, used: int) -> None:
        number = cb.number
        if used == length:
            steps = [self.agents_away(cb),
                     (f"{length} caller{'s' if length > 1 else ''} call{'' if length > 1 else 's'} the test number and "
                      f"take the same path", number["address"], f"{length} phones" + (", same choices as below" if length > 1 else ""),
                      f"The {length} call{'s' if length > 1 else ''} wait in the queue.", "VCC"),
                     self.call_step(number, cb, who=f"Caller {length + 1}")] + self.ivr_steps(cb) + self.after(cb, acd)
            title = f"{acd}: queue full (Queue Length {length}, real configuration)"
            prio = "High"
        else:
            steps = [(f"Lower the Queue Length of '{acd}' to 1", "", "",
                      f"ACD '{acd}': Queue Length 1 instead of {length}.", "VCC Admin"),
                     self.agents_away(cb),
                     ("1 caller calls the test number and takes the same path", number["address"], "",
                      "The call waits in the queue.", "VCC"),
                     self.call_step(number, cb, who="Caller 2")] + self.ivr_steps(cb) + self.after(cb, acd) + [
                (f"Set the Queue Length of '{acd}' back to {length}", "", "",
                 f"ACD '{acd}': Queue Length {length} again.", "VCC Admin")]
            title = f"{acd}: queue full (Queue Length lowered to 1 for the test)"
            prio = "Medium"
        self.tc(sheet, title, steps, [cb], prio)

    def breakout_tests(self, acd: str, cb: Call, sheet: str, key: str) -> None:
        s = self.applet(acd).get("settings") or {}
        n = int(s.get("BreakoutAvailable") or 0)
        music = s.get("MusicDuration") or "0"
        anns = [re.sub(r"^zANN\s+", "", s[k]) for k in ANNOUNCEMENT_SLOTS if s.get(k)]
        stay = self.walk(cb.number, {**{k: v for k, v in cb.picks.items() if k[0] != acd}, (acd, cb.acd().visit): "waiting"})
        if n == 0:
            self.tc(sheet, f"Voluntary breakout key {key} (always available): pressed during the first announcement",
                    self.waiting(cb)[:-1] + [(f"Press {key} as soon as the call is in the queue", "", "",
                                              "The call leaves the queue at once:", "VCC")] + self.after(cb, acd), [cb])
        else:
            retry = anns[n] if n < len(anns) else (anns[-1] if anns else "the announcement")
            self.tc(sheet, f"Voluntary breakout key {key}: not accepted before the {RETRY[n]} retry",
                    self.waiting(stay)[:-1] + [(f"Press {key} during "
                                                + (anns[0] if anns else "the first music") + " or the music after it", "", "",
                                                f"Nothing happens: the call stays in the queue (the breakout is available "
                                                f"{self.breakout_when(acd)}).", "VCC"), ("Hang up", "", "", "Call ended.", "VCC")], [stay])
            self.tc(sheet, f"Voluntary breakout key {key}: accepted after the {RETRY[n]} retry",
                    self.waiting(cb)[:-1] + [(f"Wait for {retry} (the {RETRY[n]} retry, after {n} x {music} seconds of music)", "", "",
                                              self.timeline(acd, cb.acd().state), "VCC"),
                                             (f"Press {key}", "", "", "The call leaves the queue:", "VCC")]
                    + self.after(cb, acd), [cb])
        keys = [k[3:] for k in self.applet(acd)["next"] if k.startswith("App")]
        if key == keys[0]:
            other = [k for k in "1234567890*#" if k not in keys][:3]
            self.tc(sheet, f"Voluntary breakout: other keys are ignored",
                    self.waiting(stay)[:-1] + [(f"When the breakout is available press {', '.join(other)}", "", "",
                                                "Nothing happens: the call stays in the queue.", "VCC"),
                                               ("Hang up", "", "", "Call ended.", "VCC")], [stay], "Medium")
        if anns and key == keys[0]:
            self.tc(sheet, f"{acd}: queue announcements while waiting",
                    self.waiting(stay) + [("Wait for 3 more announcements", "", "", "The last announcement is repeated "
                                           f"after each {music} seconds of music.", "VCC"),
                                          ("Hang up", "", "", "Call ended.", "VCC")], [stay])

    def priority_tests(self) -> None:
        shims = [n for n, a in self.plan.applets.items() if a["type"] == "Shim" and core_kind(a) == "priority"]
        if not shims:
            return
        c = next((x for x in self.mains() if any(x.passes(s) for s in shims) and x.acd() is not None), None)
        if c is None:
            return
        acd = c.acd().applet
        skills = self.skills(c)
        ivr = self.ivr_steps(c)
        steps = [("Login agent and change status to not Available", "", "",
                  f"Agent online but NOT Available, in Group {self.group_text(acd)}"
                  + (f" with skill {', '.join(skills)}." if skills else "."), "VCC"),
                 self.call_step(c.number, c, "Prepare data in Salesforce such that caller A will have a lower priority "
                                "(CORE Function: Set Priority Voice)", who="Identified caller A")] + ivr + [
            ("Waiting in the queue", "", "", self.timeline(acd, c.acd().state), "VCC"),
            self.call_step(c.number, c, "Prepare data in Salesforce such that caller B will have a higher priority",
                           who="Identified caller B")] + ivr + [
            ("Waiting in the queue", "", "", self.timeline(acd, c.acd().state), "VCC"),
            ("Change the agent status to Available", "", "", "The waiting music changes to the ringing tone for caller B.",
             "VCC"),
            ("The call with the higher priority is offered first (caller B)", "", "", "Caller B's call is offered, although "
             "caller A called first.", "VCC"),
            ("Answer the call", "", "", "Ringing tone for the caller; the agent can answer.", "Salesforce"),
            ("Voice Call record shows the info from the IVR", "", "", "Information in the Voice Call record:\n- Priority = "
             "the higher priority", "Salesforce"),
            ("Hang up and complete the wrap up", "", "", "Agent Available again.", "Salesforce"),
            ("The call with the lower priority is offered (caller A)", "", "", "Caller A's call is offered.", "VCC"),
            ("Answer the call", "", "", "Ringing tone for the caller; the agent can answer.", "Salesforce"),
            ("Voice Call record shows the info from the IVR", "", "", "Information in the Voice Call record:\n- Priority = "
             "the lower priority", "Salesforce"),
            ("Hang up the call", "", "", "Call ended, agent in Wrap Up.", "Salesforce")]
        self.tc("Priority", "Caller with a lower priority calls before a caller with a higher priority; the agent is online "
                "but not available", steps, [c])

    def end_tests(self) -> None:
        """Main calls that end without a queue and are in no test yet (an announcement, a transfer)."""
        edges = set(self.covered())
        for c in self.mains():
            new = {(h.applet, h.key) for h in c.hops} - edges
            if c.hops and c.acd() is None and new:
                self.tc("Other_Calls", f"Call to {self.label(c.number)}: ends at '{c.end.applet}'", self.full(c), [c])
                edges |= new

    def has_path(self, call: Call) -> bool:
        path = [(h.applet, h.key) for h in call.hops]
        return any([(h.applet, h.key) for h in c.hops] == path for t in self.cases for c in t.calls)

    def covered(self) -> dict[tuple[str, str], list[str]]:
        out: dict[tuple[str, str], list[str]] = {}
        counter: dict[str, int] = {}
        for t in self.cases:
            counter[t.sheet] = counter.get(t.sheet, 0) + 1
            for c in t.calls:
                for h in c.hops:
                    out.setdefault((h.applet, h.key), [])
                    ref = f"{t.sheet} TC {counter[t.sheet]}"
                    if ref not in out[(h.applet, h.key)]:
                        out[(h.applet, h.key)].append(ref)
        return out

    def failure_tests(self) -> None:
        """Every connection still not taken: one call that takes it (a technical failure the tester cannot provoke)."""
        for _ in range(3):
            covered = self.covered()
            added = False
            for name, typ, key, target in self.plan.edges():
                if (name, key) in covered or typ == "ACD" or key not in TECHNICAL_KEYS or not target:
                    continue
                if key == self.plan.options(self.applet(name), {}, 1)[1]:  # a route's return
                    continue
                base = next((c for c in self.mains() if c.passes(name)), None) or next(
                    (c for n in self.numbers for c in self.leaves[n["address"]] if c.passes(name)), None)
                if base is None:
                    continue
                c = self.walk(base.number, {**base.picks, (name, base.hop(name).visit): key})
                if c.hop(name) is None or c.hop(name).key != key:
                    continue
                t = self.applet(target)
                sets = ", ".join(f"{d['Key']} = {d['Value']}" for d in (t.get("settings") or {}).get("DataSources") or []) \
                    if t["type"] == "SetDataSource" else ""
                what = {"FailureApplet": "fails", "NextAppletInterfaceFailure": "fails",
                        "NextAppletFail": "fails", "DefaultApplet": "takes its default"}.get(key, f"takes '{key}'")
                sheet = {"Menu": name.replace("Menu IVR for ", "") + "_Menu" if name.startswith("Menu IVR for ") else name,
                         "ScheduleRouter": "Schedule"}.get(self.applet(name)["type"], "Technical_Failures")
                if _sheet_name(sheet) not in self.order:
                    sheet = "Technical_Failures"
                self.tc(sheet, f"{name} {what} (technical)",
                        [(f"Only if '{name}' {what} (technical error)", "", "",
                          f"The call continues with '{target}'" + (f", which sets {sets}" if sets else "") +
                          f". The caller hears no error; the call goes on as without the failure.", "VCC")],
                        [c], "Low", "Cannot be provoked by the tester.")
                added = True
                covered = self.covered()
            if not added:
                break

    def remaining_tests(self) -> None:
        """A connection no test takes yet, of an applet the calls reach: one call that takes it."""
        for name, typ, key, target in self.plan.edges():
            if (name, key) in self.covered() or typ == "ACD" or key == "end":
                continue
            # only where the plan leaves the choice open (a decision the data takes is not forced)
            base = next((c for n in self.numbers for c in self.leaves[n["address"]]
                         if c.hop(name) is not None and c.hop(name).forked
                         and key in next(o for a, v, o in c.forks if a == name)), None)
            if base is None:
                continue
            c = self.walk(base.number, {**base.picks, (name, base.hop(name).visit): key})
            if c.hop(name) is None or c.hop(name).key != key:
                continue
            what = key.split(".", 1)[-1] if "." in key else key
            self.tc("Other_Calls", f"Call to {self.label(c.number)}: '{name}' takes {what}", self.full(c), [c], "Medium")

    def coverage_notes(self) -> None:
        covered = self.covered()
        reached = {h.applet for n in self.numbers for c in self.leaves[n["address"]] for h in c.hops} | {
            h.applet for _, c in self.transfer_calls for h in c.hops}
        for name, typ, key, target in self.plan.edges():
            if (name, key) in covered:
                continue
            a = self.applet(name)
            if name not in reached:
                self.untestable[(name, key)] = "Not reached from any phone number of the design."
            elif typ == "DataRouter" and key == "DefaultApplet":
                ds = sorted({r.get("LeftHandDataSource") for r in (a.get("settings") or {}).get("RoutingRules") or []})
                self.untestable[(name, key)] = f"Every call gives {', '.join(ds)} a value with a rule: the default is never used."
            elif typ == "DataRouter":
                self.untestable[(name, key)] = "No call gives the data this rule needs (see the values the plan sets)."
            elif typ == "ScheduleRouter" and key == "DefaultApplet":
                self.untestable[(name, key)] = "Every status of the schedule is connected: the default is never used."
            elif typ == "ACD" and name in self.representative:
                self.untestable[(name, key)] = (f"Same queue settings as '{self.representative[name]}': tested there "
                                                f"({self.queue_sheet(self.representative[name])}).")
            elif typ == "ACD" and key == "answered":
                self.untestable[(name, key)] = "No call reaches this queue."

    def auto_questions(self) -> None:
        q = self.questions
        if self.plan.guessed_initial:
            q.append({"applet": "", "topic": "Initial applet", "design": "No single applet starts the plan.",
                      "remark": f"The tests start at '{self.plan.initial}', the start from which most applets are "
                                "reached. Applets not reached from it are listed as not reached.",
                      "status": "Open", "tests": "all"})
        for name, a in self.plan.applets.items():
            s = a.get("settings") or {}
            if a["type"] == "Shim" and not s.get("TargetPlan"):
                q.append({"applet": name, "topic": f"{name}: no target plan", "design": f"Route to '{name}'.",
                          "remark": "The route has no target plan: calls that reach it cannot go on.",
                          "status": "Open", "tests": ", ".join(sorted({t.sheet for t in self.cases if any(c.passes(name) for c in t.calls)}))})
            if a["type"] == "VirtualAssistant" and "SET-IN-PORTAL" in str(s.get("VirtualAgentId")) + str(s.get("VonageAiAgentPhoneNumber")):
                q.append({"applet": name, "topic": f"{name}: not configured", "design": "Virtual Assistant.",
                          "remark": "Virtual Agent ID and phone number are placeholders: the Virtual Assistant fails.",
                          "status": "Open", "tests": ", ".join(sorted({t.sheet for t in self.cases if any(c.passes(name) for c in t.calls)}))})
        for (name, key), why in self.untestable.items():
            if why.startswith("Not reached") and key in ("NextApplet", "end", "answered", "NextAppletSuccess"):
                q.append({"applet": name, "topic": f"{name}: not reached", "design": f"Applet '{name}'.",
                          "remark": why, "status": "Open", "tests": ""})
        if self.src.live:
            q += design_differences(self.src.design.doc, self.plan.doc, self.src.live)
        given = {x.get("applet") for x in self.cfg.get("question") or [] if x.get("applet")}
        self.questions = [x for x in q if x.get("applet") not in given or not x.get("applet")] + \
                         [dict(x) for x in self.cfg.get("question") or []]


def design_differences(design: dict, live: dict, where: str) -> list[dict]:
    """Settings where the design and the live plan differ (the ones a test depends on)."""
    out = []
    d_applets = {a["name"]: a for a in design["applets"]}
    l_applets = {a["name"]: a for a in live["applets"]}
    keys = {"Menu": ("TimeoutCount", "Timeout"),
            "ACD": ("MaxQueueLength", "BreakoutAvailable", "QueueTimeoutAsSeconds", "NoAnswerTimeoutAsSeconds",
                    *ANNOUNCEMENT_SLOTS, "SubsequentAnnouncementDynamic")}
    for name, d in d_applets.items():
        l_ = l_applets.get(find_name(name, list(l_applets)) or name)  # '+' / 'and', names cut at 50 characters
        if l_ is None:
            out.append({"applet": name, "topic": f"{name}: not in the live plan", "design": f"Applet '{name}'.",
                        "remark": f"{where}: no applet of that name.", "status": "Open", "tests": ""})
            continue
        for k in keys.get(d["type"], ()):
            a, b = (d.get("settings") or {}).get(k), (l_.get("settings") or {}).get(k)
            if str(a or "") != str(b or "") and not (k == "MaxQueueLength" and not a):
                out.append({"applet": name, "topic": f"{name}: {k}", "design": str(a), "remark": f"{where}: {b}",
                            "status": "Open", "tests": ""})
        if d["type"] == "DataRouter":
            # rules compared by what they test and where they lead: their order does not matter when no two of
            # them can hold for the same call (the designs' "equals" rules)
            def routes(x: dict) -> dict[str, str | None]:
                rules = (x.get("settings") or {}).get("RoutingRules") or []
                return {rule_text(r): (x.get("next") or {}).get(f"RoutingRules.{i}") for i, r in enumerate(rules)}
            ra, rb = routes(d), routes(l_)
            for r in sorted(set(ra) | set(rb)):
                if ra.get(r) != rb.get(r):
                    out.append({"applet": name, "topic": f"{name}: rule {r}", "design": str(ra.get(r) or "(none)"),
                                "remark": f"{where}: {rb.get(r) or '(none)'}", "status": "Open", "tests": ""})
        for k in sorted(set(d.get("next") or {}) | set(l_.get("next") or {})):
            if d["type"] == "DataRouter" and k.startswith("RoutingRules."):
                continue
            a, b = (d.get("next") or {}).get(k), (l_.get("next") or {}).get(k)
            if a != b and not (a and b and find_name(a, [b])):
                out.append({"applet": name, "topic": f"{name}: connection {k}", "design": str(a or "(none)"),
                            "remark": f"{where}: {b or '(none)'}", "status": "Open", "tests": ""})
    for s in design.get("requires", {}).get("schedules") or []:
        ls = Schedules(live.get("requires", {}).get("schedules") or []).get(s["name"])
        if ls is None:
            continue
        a = [w.when for w in schedule_windows(s) if w.kind == "open"]
        b = [w.when for w in schedule_windows(ls) if w.kind == "open"]
        if a != b:
            out.append({"applet": "", "topic": f"Schedule {s['name']}: opening hours", "design": "; ".join(a),
                        "remark": f"{where}: {'; '.join(b)}", "status": "Open", "tests": "Schedule"})
    return out


# ------------------------------------------------------------------ the workbook

HEAD = ["Test-ID", "Sub-Test-ID", "Environment", "Test description", "Hotline Number", "Conditions on the path / Testdata",
        "Expected result (what the caller hears / what is shown)", "Priority", "Actual result", "Status (Pass/Fail/Blocked)",
        "Notes / Error description", "Tested by", "Date", "Defect ID/Link (Jira/Asana)", "Defect", "Defect Severtity",
        "Defect Status", "Defect Owner (IT/Business)", "Retest Result", "Acceptance Status", "TCS"]
WIDTH = [8, 10, 13, 60, 16, 34, 90, 10, 30, 18, 30, 16, 12, 18, 12, 16, 14, 18, 14, 16, 8]
FONT = "Calibri"
TC_FILL = "FFED7D31"  # orange: to test; green when passed (conditional formatting)
PASSED_FILL = "FF92D050"
HEAD_FILL = "FF1F4E78"
STATUSES = '"Passed,Failed,Blocked,In Progress,Retest planned"'
SEVERITIES = '"Critical (Severity 1),High (Severity 2),Medium (Severity 3),Low (Severity 4)"'

PURPOSE = ["This document supports the execution of User Acceptance Testing (UAT) for the Contact Center solution.", "",
           "The objective of UAT is to validate that:", "The system works according to the agreed design",
           "End-to-end business processes are functioning correctly", "The solution is ready for productive use"]
STATUS_DEFINITION = ["Pass → Test executed successfully, expected result achieved",
                     "Fail → Test executed, but expected result not achieved",
                     "Blocked → Test cannot be executed due to an issue or dependency"]
GUIDELINES = ["Focus on realistic end-to-end scenarios", "Use defined test data where provided",
              "Do not skip steps in the test flow", "Repeat tests after defect fixes (retest)",
              "Prioritize high-impact scenarios"]
IMPORTANT = ["UAT is a business validation phase, not a technical test", "The goal is to validate real operational usage",
             "Feedback should be clear, structured, and actionable"]


def write(b: Builder, out: Path) -> dict:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.drawing.image import Image
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    thin = Side(style="thin", color="FFBFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")
    src, cfg = b.src, b.cfg
    plan_name = b.plan.doc["plan"].get("name") or src.design.plan_name

    def header(ws, cols, widths, fill=HEAD_FILL, color="FFFFFFFF"):
        for c, (h, w) in enumerate(zip(cols, widths), 1):
            cell = ws.cell(1, c, h)
            cell.font = Font(name=FONT, size=12, bold=True, color=color)
            cell.fill = PatternFill("solid", fgColor=fill)
            cell.alignment = Alignment(wrap_text=True, vertical="center")
            cell.border = border
            ws.column_dimensions[get_column_letter(c)].width = w
        ws.row_dimensions[1].height = 32
        ws.freeze_panes = "A2"

    def table(ws, rows, start=2):
        for r, row in enumerate(rows, start):
            for c, v in enumerate(row, 1):
                cell = ws.cell(r, c, v)
                cell.font = Font(name=FONT, size=11)
                cell.alignment = wrap
                cell.border = border

    wb = Workbook()
    # --- UAT Instructions
    ws = wb.active
    ws.title = "UAT Instructions"
    ws.column_dimensions["A"].width = 145
    lines: list[tuple[str, int]] = []  # (text, size; 18 heading, 12 bold, 11 text)
    title = cfg.get("title") or f"Vonage/SCV UAT: {plan_name}"
    lines += [(title, 18), ("", 11)]
    access = cfg.get("access") or []
    if access:
        lines += [(access[0], 18)] + [(x, 11) for x in access[1:]] + [("", 11)]
    numbers = ", ".join(f"{b.label(n)} {n['address']}" for n in b.numbers)
    lines += [(f"Phone No. for UAT: {numbers}", 12)]
    if b.prod_numbers:
        lines += [("PROD numbers (not for UAT): " + ", ".join(f"{b.label(n)} {n['address']}" for n in b.prod_numbers), 11)]
    lines += [(f"Design: {src.vsdx.name}, page \"{src.page}\". Interaction Plan: {plan_name}"
               + (f" ({src.live})." if src.live else " (as designed)."), 11), ("", 11),
              ("Purpose of this Document (READ All SECTIONS CAREFULLY)", 18), ("", 11)]
    lines += [(x, 11) for x in PURPOSE] + [("", 11)]
    lines += [("How to Use This File", 18),
              ("Each \"TC n:\" row (orange) is one test case; the numbered rows below it are its steps, done in order.", 11),
              ("\"Conditions on the path / Testdata\" says what must be prepared or done (time of the call, Salesforce "
               "data, keys).", 11),
              ("\"Expected result\" says what the caller hears (announcements, menus, queue music and announcements) "
               "and what the agent sees. \"Listened in <language>\" gives the text the caller hears.", 11),
              ("Before each queue test, prepare the agents as written in the first step: Group and skill decide who gets "
               "the call (see the sheet \"Agents & Skills\").", 11),
              ("Record the outcome in \"Actual result\" and set the Status on the TC row; the row turns green when Passed.", 11),
              ("Steps for the VCC Admin (environment \"VCC Admin\") change a setting for the test; the last step of the "
               "test sets it back: do not skip it.", 11),
              ("Test cases with Priority Low are technical failures the tester cannot provoke: set them to Blocked if "
               "they cannot be run.", 11),
              ("Write each failed test in the sheet \"Issue List\" (tab in yellow), and new requirements found while "
               "testing in \"Change Request\".", 11), ("", 11),
              ("Test Status Definition", 18)] + [(x, 11) for x in STATUS_DEFINITION] + [("", 11)]
    lines += [("Defect Handling", 18), ("If a test fails:", 11),
              ("Describe the issue clearly in the \"Notes / Error Description\" column", 11),
              ("Add screenshots if possible", 11), ("Do not change the expected result", 11),
              ("Add it to the \"Issue List\" to follow up its resolution", 11), ("", 11)]
    lines += [("Testing Guidelines", 18)] + [(x, 11) for x in GUIDELINES] + [("", 11)]
    lines += [("Acceptance Criteria", 18), ("The solution can be accepted if:", 11), ("All critical test cases are passed", 11),
              ("No open critical defects remain", 11), ("Known risks are documented and accepted", 11), ("", 11)]
    lines += [("Important Notes", 18)] + [(x, 11) for x in IMPORTANT] + [("", 11)]
    lines += [("See also: \"IVR Flow\" (the overview from the design), \"Open Questions\" (differences between the design "
               "and the test system, with their answers) and \"Design Coverage\" (every connection of the call plan and "
               "the test cases that use it).", 11)]
    for i, (t, size) in enumerate(lines, 1):
        c = ws.cell(i, 1, t or None)
        c.font = Font(name=FONT, size=size, bold=size > 11)
        c.alignment = Alignment(wrap_text=True)
    prog = wb.create_sheet("UAT % Progress")

    # --- Issue List and Change Request
    il = wb.create_sheet("Issue List")
    il.sheet_properties.tabColor = "FFFFFF00"
    cols = ["#", "Reported by", "Date", "Sheet / Test case", "Issue", "Status", "System", "Object", "Issue type", "Impact",
            "Answer", "JIRA ticket", "Next Action", "Assignee"]
    header(il, cols, [5, 16, 12, 24, 60, 14, 13, 18, 14, 10, 40, 14, 24, 16], fill="FF00B0F0", color="FF000000")
    help_ = {"Sheet / Test case": "e.g. Queues FR Service, TC 3", "Issue": "What failed: expected and actual result, "
             "Voice Call ID, time of the call", "Status": "Open, In Progress, Solved, To be Retested, Closed, Rejected",
             "Issue type": "Bug, Change, Question", "Impact": "High, Med, Low"}
    for c, h in enumerate(cols, 1):
        if h in help_:
            il.cell(1, c).comment = Comment(help_[h], "vccflow")
    table(il, [[i] + [None] * (len(cols) - 1) for i in range(1, 51)])
    for col, values in (("F", "Open,In Progress,Solved,To be Retested,Closed,Rejected"), ("G", "Vonage,Salesforce,Other"),
                        ("I", "Bug,Change,Question"), ("J", "High,Med,Low")):
        dv = DataValidation(type="list", formula1=f'"{values}"', allow_blank=True)
        il.add_data_validation(dv)
        dv.add(f"{col}2:{col}51")
    il.auto_filter.ref = f"A1:N51"
    cr = wb.create_sheet("Change Request")
    cols = ["No.", "Requirement / Task", "Requested by", "Date", "Task for", "Status", "Priority", "Comment"]
    header(cr, cols, [6, 80, 18, 12, 24, 16, 12, 60], fill="FF00B0F0", color="FF000000")
    cr.cell(1, 2).comment = Comment("A new requirement found while testing: what is needed and why", "vccflow")
    table(cr, [[i] + [None] * (len(cols) - 1) for i in range(1, 31)])
    for col, values in (("F", "New,Accepted,In Progress,Done,Rejected"), ("G", "High,Medium,Low")):
        dv = DataValidation(type="list", formula1=f'"{values}"', allow_blank=True)
        cr.add_data_validation(dv)
        dv.add(f"{col}2:{col}31")

    # --- IVR Flow
    fl = wb.create_sheet("IVR Flow")
    fl.column_dimensions["A"].width = 3
    row = 1
    groups: dict[str, list] = {}
    for p in sorted(src.pictures, key=lambda p: p.x):  # the page's order, left to right
        groups.setdefault(p.title, []).append(p)
    for title, pics in groups.items():
        fl.cell(row, 2, title).font = Font(name=FONT, size=16, bold=True)
        col, tallest = 2, 0
        for p in pics:
            img = Image(io.BytesIO(p.data))
            scale = min(1.0, 1400 / img.width) if img.width else 1.0
            img.width, img.height = int(img.width * scale), int(img.height * scale)
            fl.add_image(img, f"{get_column_letter(col)}{row + 1}")
            col += img.width // 64 + 2  # default columns are 64 pixels wide
            tallest = max(tallest, img.height)
        row += 2 + tallest // 20 + 1  # default rows are 20 pixels high
    if not src.pictures:
        fl.cell(1, 2, "The design page has no IVR flow pictures (pictures under a title above the applets).")

    # --- Open Questions
    oq = wb.create_sheet("Open Questions")
    header(oq, ["#", "Topic", "Design", "Test system / remark", "Answer", "Status", "Affected test cases"],
           [5, 30, 50, 55, 55, 12, 28])
    table(oq, [[i, x.get("topic"), x.get("design"), x.get("remark"), x.get("answer"), x.get("status", "Open"),
                x.get("tests")] for i, x in enumerate(b.questions, 1)])
    dv = DataValidation(type="list", formula1='"Open,Answered,Closed"', allow_blank=True)
    oq.add_data_validation(dv)
    dv.add(f"F2:F{len(b.questions) + 20}")
    oq.conditional_formatting.add(f"A2:G{len(b.questions) + 20}", FormulaRule(
        formula=['$F2="Answered"'], fill=PatternFill("solid", fgColor="FFE2EFDA", bgColor="FFE2EFDA")))

    # --- Design Coverage
    covered = b.covered()
    # Transfers are the last tests, just before the technical failures (user, 2026-12-05).
    order = [s for s in b.order if not s.startswith("TransferTo_") and s != "Technical_Failures"] + [
        s for s in b.order if s.startswith("TransferTo_")] + [s for s in b.order if s == "Technical_Failures"]
    cv = wb.create_sheet("Design Coverage")
    header(cv, ["Applet", "Type", "Connection / outcome", "Goes to", "Covered by", "Note"], [44, 16, 30, 44, 60, 60])
    labels = {"answered": "agent answers", "noanswer": "agent does not answer", "waiting": "caller waits (no agent)",
              "end": "end of the call", "MaxQueueApplet": "Queue Length reached", "TimeoutApplet": "No Input",
              "FailureApplet": "Failure", "NextAppletInterfaceFailure": "Failure", "NextAppletFail": "Failure",
              "NextAppletFailure": "No match", "NextApplet": "next", "NextAppletSuccess": "next",
              "DefaultApplet": "Default", "QueueTimeoutApplet": "Queue timeout", "NoAgentsLoggedInApplet": "No agent logged in"}
    rows, missing = [], []
    for name, typ, key, target in b.plan.edges():
        a = b.applet(name)
        s = a.get("settings") or {}
        text = labels.get(key, key)
        if typ == "Shim" and key == "FailureApplet":
            text = "return from the CORE plan"
        if key.startswith("RoutingRules."):
            text = rule_text((s.get("RoutingRules") or [])[int(key.split(".")[1])])
        elif key.startswith("Choices."):
            text = f"key {key[8:]}"
        elif key.startswith("ScheduleMappings."):
            text = key.split(".", 1)[1]
        elif key.startswith("NextApplet.") and typ == "DialInConfig":
            text = f"configuration {key.split('.')[1]}: {s.get('AltText.' + key.split('.')[1], '')}"
        elif re.fullmatch(r"App\d", key):
            text = f"voluntary breakout key {key[3:]}"
        by = covered.get((name, key), [])
        note = b.untestable.get((name, key), "")
        if not by and not note:
            missing.append((name, key))
        rows.append([name, typ, text, target, ", ".join(by) or "-", note])
    table(cv, rows)
    for r, row_ in enumerate(rows, 2):
        if row_[4] == "-" and not row_[5]:
            cv.cell(r, 5).font = Font(name=FONT, size=11, color="FFC00000")
    cv.auto_filter.ref = f"A1:F{len(rows) + 1}"

    # --- Agents & Skills
    ag = wb.create_sheet("Agents & Skills")
    header(ag, ["Test number", "Queue (ACD applet)", "Group", "Skill the agent needs", "How the caller reaches it",
                "Breakouts", "Queue announcements"], [26, 36, 26, 32, 44, 44, 50])
    arows, seen = [], set()
    for c in b.mains():
        h = c.acd()
        if h is None or (c.number["address"], h.applet) in seen:
            continue
        seen.add((c.number["address"], h.applet))
        s = b.applet(h.applet).get("settings") or {}
        nxt = b.applet(h.applet).get("next") or {}
        path = [f"{x.applet}: {b.option_name(x)}" for x in c.hops if x.type == "Menu"] + \
               [f"{x.applet}: {x.key.split('.', 1)[-1]}" for x in c.hops if x.type in ("ScheduleRouter",) or x.forked and x.type == "DataRouter"]
        brk = []
        if "MaxQueueApplet" in nxt:
            brk.append(f"Queue Length {s.get('MaxQueueLength')}: caller {int(s.get('MaxQueueLength') or 0) + 1} goes to '{nxt['MaxQueueApplet']}'")
        for k, t in nxt.items():
            if re.fullmatch(r"App\d", k):
                brk.append(f"Key {k[3:]} ({b.breakout_when(h.applet)}): '{t}'")
            elif k in ("QueueTimeoutApplet", "NoAgentsLoggedInApplet", "MaxEstimatedWaitApplication"):
                brk.append(f"{labels.get(k, k)}: '{t}'")
        arows.append([f"{b.label(c.number)} {c.number['address']}", h.applet, b.group_text(h.applet),
                      ", ".join(b.skills(c)) or "-", "; ".join(path) or "directly", "\n".join(brk) or
                      "None (waits until answered or hung up)", b.timeline(h.applet, h.state)])
    table(ag, arows)
    r = len(arows) + 3
    for t in ["Only agents of the queue's group WITH the skill get the call (the Skill Tagger tags the call).",
              "No answer within the No Answer Timeout: the agent goes to the state the ACD sets and the call goes back to "
              "the queue."]:
        ag.cell(r, 1, t).font = Font(name=FONT, size=11)
        r += 1

    # --- test sheets
    green = PatternFill("solid", fgColor=PASSED_FILL, bgColor=PASSED_FILL)
    counts = {}
    for name in order:
        ws = wb.create_sheet(name)
        header(ws, HEAD, WIDTH)
        sv = DataValidation(type="list", formula1=STATUSES, allow_blank=True)
        se = DataValidation(type="list", formula1=SEVERITIES, allow_blank=True)
        ws.add_data_validation(sv)
        ws.add_data_validation(se)
        row = 2
        cases = [t for t in b.cases if t.sheet == name]
        counts[name] = len(cases)
        for n, t in enumerate(cases, 1):
            for c in range(1, len(HEAD) + 1):
                cell = ws.cell(row, c)
                cell.fill = PatternFill("solid", fgColor=TC_FILL)
                cell.border = border
                cell.font = Font(name=FONT, size=12)
            ws.cell(row, 1, f"TC {n}: {t.title}").font = Font(name=FONT, size=12, bold=True)
            ws.cell(row, 8, t.priority).font = Font(name=FONT, size=12, bold=True)
            if t.note:
                ws.cell(row, 11, t.note)
            sv.add(f"J{row}")
            row += 1
            for m, step in enumerate(t.steps, 1):
                desc, number, data, expected, env = (list(step) + ["", "", "", "VCC"])[:5]
                vals = {1: n if m == 1 else None, 2: f"{n}.{m}", 3: env, 4: desc, 5: number or None, 6: data or None,
                        7: expected or None}
                for c in range(1, len(HEAD) + 1):
                    cell = ws.cell(row, c, vals.get(c))
                    cell.font = Font(name=FONT, size=11)
                    cell.alignment = wrap
                    cell.border = border
                se.add(f"P{row}")
                row += 1
            row += 1
        ws.auto_filter.ref = f"A1:{get_column_letter(len(HEAD))}{row}"
        ws.conditional_formatting.add(f"A2:{get_column_letter(len(HEAD))}{row}", FormulaRule(
            formula=['AND(LEFT($A2,3)="TC ",$J2="Passed")'], fill=green))

    # --- progress
    cols = ["UAT - Test Case Execution", "Total Test Cases", "Failed", "In Progress", "Passed", "Retest planned", "Blocked",
            "% Passed"]
    prog["A1"] = "Status:"
    prog["A1"].font = Font(name=FONT, size=11, bold=True)
    for c, h in enumerate(cols, 1):
        cell = prog.cell(2, c, h)
        cell.font = Font(name=FONT, size=11, bold=True, color="FFFFFFFF")
        cell.fill = PatternFill("solid", fgColor=HEAD_FILL)
        cell.border = border
        prog.column_dimensions[get_column_letter(c)].width = 30 if c == 1 else 15
    for r, name in enumerate(order, 3):
        q = f"'{name}'"
        prog.cell(r, 1, name)
        prog.cell(r, 2, f'=COUNTIF({q}!$A:$A,"TC *:*")')
        for c, st in zip(range(3, 8), ["Failed", "In Progress", "Passed", "Retest planned", "Blocked"]):
            prog.cell(r, c, f'=COUNTIFS({q}!$A:$A,"TC *:*",{q}!$J:$J,"{st}")')
        prog.cell(r, 8, f"=IF(B{r}=0,0,E{r}/B{r})").number_format = "0%"
        for c in range(1, 9):
            prog.cell(r, c).font = Font(name=FONT, size=11)
            prog.cell(r, c).border = border
    tr = len(order) + 3
    prog.cell(tr, 1, "Total").font = Font(name=FONT, size=11, bold=True)
    for c in range(2, 8):
        col = get_column_letter(c)
        prog.cell(tr, c, f"=SUM({col}3:{col}{tr - 1})").font = Font(name=FONT, size=11, bold=True)
    prog.cell(tr, 8, f"=IF(B{tr}=0,0,E{tr}/B{tr})").number_format = "0%"
    for c in range(1, 9):
        prog.cell(tr, c).border = border
    prog.cell(tr + 2, 1, "Open issues").font = Font(name=FONT, size=11, bold=True)
    prog.cell(tr + 2, 2, "=COUNTA('Issue List'!$E$2:$E$51)-COUNTIF('Issue List'!$F$2:$F$51,\"Solved\")"
                         "-COUNTIF('Issue List'!$F$2:$F$51,\"Closed\")-COUNTIF('Issue List'!$F$2:$F$51,\"Rejected\")")

    for w in wb.worksheets:
        w.sheet_view.zoomScale = 90
    wb.calculation.fullCalcOnLoad = True
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return {"sheets": counts, "cases": len(b.cases), "steps": sum(len(t.steps) for t in b.cases),
            "connections": len(rows), "uncovered": missing, "questions": len(b.questions),
            "pictures": len(src.pictures)}


def generate(vsdx: Path, page: str, plan: dict | None, settings: dict, out: Path) -> dict:
    src = load(vsdx, page, plan, settings)
    b = Builder(src)
    b.build()
    return write(b, out)
