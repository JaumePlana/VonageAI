"""Draw an Interaction Plan (an export, vccflow.plan/1) as a Visio page, in the conventions visio.py and
visio_plan.py read (user, 2026-12-01): the reverse of visio-import.

Each applet is a rectangle in its legend colour, named by the applet; its settings go in one white box
just below it ("Data Source | Value", "Announcement Type: Dynamic / Announce From: $(...)", "Data Source: X
equals: ...", "Group: Name (ID)", "Opening Times"...); each connection is a connector glued to both shapes and
labelled as the reader expects (a menu key, No Input, a router value, Default, a schedule status, "Queue
Length = 15", "Voluntary Breakout, key 1, first retry", Normal / Emergency, Success / Failure). A route to
a CORE plan is drawn with its box "Interaction Plan: <plan>", the yellow shape of the applet it jumps to,
and the yellow shape's connector back. Above the flow: the header box (the plan's data sources, reporting
group, outbound CLID), the phone number boxes, the lists of groups and skills and the queue announcement
legends.

The layout is automatic and meant to be tidied by hand: layers from the initial applet, top-down.

What a drawing in these conventions cannot hold (audio files, settings other than the conventions'
defaults, ...) is returned as "gaps", so nothing is lost silently. The page is written into a copy of a
template .vsdx (its stencils, styles and legend kept, its pages removed) or added to an existing file.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from vccflow import visio, visio_plan

V_NS = visio.NS["v"]
R_NS = visio.NS["r"]
PAGE_TYPE = "http://schemas.microsoft.com/visio/2010/relationships/page"
MASTER_TYPE = "http://schemas.microsoft.com/visio/2010/relationships/master"
PAGE_CONTENT = "application/vnd.ms-visio.page+xml"
RECTANGLE, CONNECTOR = "Rectangle", "Dynamic connector"  # masters (NameU) used from the template

COLOUR_OF = {t: c for c, t in visio.VIESSMANN_COLOURS.items()}
UNKNOWN_FILL = "#bfbfbf"  # a type the legend has no colour for
DARK = {"#000000", "#002060", "#7030a0", "#0070c0", "#31859b", "#a21ceb", "#c05046", "#d68c1c", "#9dbb61"}
OB_CLID = {"CustomerClid": "Customer CLID", "InteractionPlanClid": "Interaction Plan CLID",
           "DefaultAccountClid": "Default account CLID"}
DAY_ABBR = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

APPLET_W, APPLET_H = 2.6, 0.8
GAP_X, GAP_Y, BOX_GAP = 0.9, 1.4, 0.05
CHAR_W, LINE_H = 0.075, 0.17  # inches per character and per line at the boxes' font size


@dataclass
class Box:
    text: str
    fill: str | None = "#ffffff"
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    id: int = 0

    def size(self, min_w: float = 0.0) -> "Box":
        lines = self.text.split("\n")
        self.w = max(min_w, min(7.0, max(len(line) for line in lines) * CHAR_W + 0.3))
        self.h = len(lines) * LINE_H + 0.2
        return self


@dataclass
class Drawing:
    page: str
    boxes: list[Box] = field(default_factory=list)
    links: list[tuple[int, int, str]] = field(default_factory=list)  # (from box id, to box id, label)
    gaps: list[str] = field(default_factory=list)  # what the drawing does not hold
    width: float = 0.0
    height: float = 0.0

    def add(self, box: Box) -> Box:
        box.id = len(self.boxes) + 1
        self.boxes.append(box)
        return box


# --- what each applet type draws: (box text, [(next key, label)]) ---

def _sds(a: dict, gaps: list[str]) -> str:
    rows = a["settings"].get("DataSources") or []
    return "Data Source | Value\n" + "\n".join(f"{d['Key']} | {d['Value'] if d['Value'] != '' else '<empty>'}"
                                                for d in rows) if rows else ""


def _announcement(s: dict, source_key: str, a: dict, gaps: list[str]) -> list[str]:
    if s.get("AnnouncementType") == "ExternalFile" and s.get(source_key):
        return ["Announcement Type: Dynamic", f"Announce From: $({s[source_key]})"]
    files = ", ".join(m.get("name") or m["property"] for m in a.get("media", []))
    gaps.append(f"'{a['name']}': announcement {s.get('AnnouncementType')} ({files or 'no file'}) is not drawn as a "
                "dynamic announcement: upload or set it in the portal after importing")
    return [f"Announcement Type: {'Uploaded' if s.get('AnnouncementType') == 'InternalFile' else s.get('AnnouncementType')}"]


def _menu_box(a: dict, gaps: list[str]) -> str:
    s = a["settings"]
    lines = _announcement(s, "AnnouncementDataSource", a, gaps)
    lines.append(f"Number of Replays: {s.get('TimeoutCount')}")
    for k, default in (("Timeout", 5), ("BargeIn", True)):
        if s.get(k) != default:
            gaps.append(f"'{a['name']}': menu setting {k} = {s.get(k)!r} is not drawn (the conventions give {default!r})")
    return "\n".join(lines)


def _router_box(a: dict, gaps: list[str]) -> tuple[str, dict[str, str]]:
    rules = a["settings"].get("RoutingRules") or []
    labels: dict[str, str] = {}
    sources = {(r.get("LeftHandDataSource"), r.get("OperatorType")) for r in rules}
    simple = len(sources) == 1 and all(r.get("DataType") in (0, 3) for r in rules)
    for i, r in enumerate(rules):
        value = (str(r.get("RightHandFixedBooleanValue")).capitalize() if r.get("DataType") == 3
                 else r.get("RightHandFixedValue") or "")
        labels[f"RoutingRules.{i}"] = value if simple else f"{r.get('LeftHandDataSource')} {r.get('OperatorType')} {value}"
    if not rules:
        return "", labels
    if not simple:
        gaps.append(f"'{a['name']}': its rules compare several data sources, operators or data types: drawn as full "
                    "conditions on the connectors, which the importer does not read")
        return "", labels
    source, operator = sources.pop()
    values = ", ".join(dict.fromkeys(labels.values()))
    return f"Data Source:\n{source}\n{operator}:\n{values}", labels


def _opening_times(schedule: dict, open_status: str, gaps: list[str], name: str) -> str:
    """"Mo-Fr: 08:00-12:00 13:30-17:00"; another status's periods with it in brackets, "Sa: 08:00-16:30
    (WeekEnd)". Periods of the default status are left out: the schedule gives it anyway."""
    rows, by_day = [], {}
    for day, key in (schedule.get("dayOfWeek") or {}).items():
        periods = (schedule.get("dayDefinitions") or {}).get(key, {}).get("periods") or []
        parts = []
        for status in dict.fromkeys(p.get("target") for p in periods):
            if status == schedule.get("defaultTarget") and status != open_status:
                continue
            times = " ".join(f"{p['start'][:5]}-{p['end'][:5]}" for p in periods if p.get("target") == status)
            parts.append(times if status == open_status else f"{times} ({status})")
        by_day[visio_plan.DAYS.index(day)] = " | ".join(parts)
    days = sorted(by_day)
    i = 0
    while i < len(days):
        j = i
        while j + 1 < len(days) and days[j + 1] == days[j] + 1 and by_day[days[j + 1]] == by_day[days[i]]:
            j += 1
        span = DAY_ABBR[days[i]] + (f"-{DAY_ABBR[days[j]]}" if j > i else "")
        for part in by_day[days[i]].split(" | ") if by_day[days[i]] else []:
            rows.append(f"{span}: {part}")
        i = j + 1
    return "Opening Times\n" + "\n".join(rows) if rows else ""


def _holidays(schedule: dict, holiday_status: str | None, gaps: list[str], name: str) -> str:
    years: dict[str, list[str]] = {}
    for d in schedule.get("customDays") or []:
        if not d.get("enabled", True):
            continue
        periods = (schedule.get("dayDefinitions") or {}).get(d.get("dayDefinition"), {}).get("periods") or []
        targets = {p.get("target") for p in periods}
        if holiday_status is None or targets != {holiday_status}:
            gaps.append(f"'{name}': special day '{d.get('name')}' of schedule '{schedule['name']}' is not drawn (only "
                        "whole days of the holiday status are)")
            continue
        date = d.get("date") or ""
        if len(date) == 5:  # yearly ("MM-DD"): drawn in this year's box
            gaps.append(f"'{name}': special day '{d.get('name')}' repeats every year; drawn once")
            from datetime import date as _d
            date = f"{_d.today().year}-{date}"
        y, m, day = date.split("-")
        span = ""
        p = periods[0]
        if (p["start"][:8], p["end"][:8]) != ("00:00:00", "23:59:59"):
            span = f" ({p['start'][:5]} - {p['end'][:5]})"
        years.setdefault(y, []).append(f"{int(day)} {MONTH_ABBR[int(m) - 1]}{span}: {d.get('name')}")
    return "\n\n".join(f"Bank Holidays {y}\n" + "\n".join(rows) for y, rows in sorted(years.items()))


def _schedule(a: dict, doc: dict, gaps: list[str]) -> tuple[str, str]:
    s, nxt = a["settings"], a.get("next", {})
    name = s.get("Schedule")
    schedule = next((x for x in (doc.get("requires") or {}).get("schedules") or [] if x.get("name") == name), None)
    statuses = [k.split(".", 1)[1] for k in nxt if k.startswith("ScheduleMappings.")]
    open_status = next((x for x in statuses if x.lower() == "open"), statuses[0] if statuses else "Open")
    if nxt.get("DefaultApplet") and nxt.get("DefaultApplet") != nxt.get(f"ScheduleMappings.{open_status}"):
        gaps.append(f"'{a['name']}': its default applet '{nxt['DefaultApplet']}' is not the {open_status} applet: the "
                    "importer would take the latter")
    lines = [f"Schedule: {name}"]
    holidays = ""
    if schedule is None:
        gaps.append(f"'{a['name']}': the export has no definition of schedule '{name}' (no Schedules API access): its "
                    "opening times are not drawn")
    else:
        times = _opening_times(schedule, open_status, gaps, a["name"])
        if times:
            lines.append(times)
        holiday = next((x for x in statuses if "holiday" in x.lower()), None)
        holidays = _holidays(schedule, holiday, gaps, a["name"])
    return "\n".join(lines), holidays


def _sf_label(field_name: str) -> str:
    obj, _, name = field_name.partition("|")
    if name == "Id":
        return f"{obj}|{obj} ID"
    return f"{obj}|{name[:-3] if name.endswith('__c') else name}"


def _data_connector(a: dict, gaps: list[str]) -> str:
    s = a["settings"]
    if s.get("DataProvider") == "Salesforce" and s.get("Action") == "UpdateSalesforceObject":
        params = (s.get("CrmCreationViewModel") or {}).get("CrmObjectParameters") or []
        params = sorted(params, key=lambda p: p.get("CrmField") != f"{s.get('MatchObjectName')}|Id")  # the ID first
        fields = [_sf_label(p["CrmField"]) for p in params]
        sources = [_sf_label(p["Value"]) if "|" in str(p.get("Value")) else str(p.get("Value")) for p in params]
        return "UPDATE\n" + "\n".join(fields) + "\nSource\n" + "\n".join(sources)
    gaps.append(f"'{a['name']}': Data Connector {s.get('DataProvider')} {s.get('Action')} is drawn without its settings "
                "(only Salesforce updates are drawn): configure it in the portal after importing")
    return f"Data Connector: {s.get('DataProvider')} {s.get('Action')}"


def _skill_tagger(a: dict, gaps: list[str]) -> str:
    s = a["settings"]
    lines = ["Skill Tagger Details:"]
    for kind, key in (("Dynamic", "DynamicSkills"), ("Static", "Skills")):
        for sk in s.get(key) or []:
            if sk.get("Necessity") not in (1, 2):
                gaps.append(f"'{a['name']}': skill {sk['Name']} is mandatory for a time: drawn as mandatory")
            lines.append(f"{kind} {sk['Name']} as {'optional' if sk.get('Necessity') == 1 else 'mandatory'}")
    if not s.get("ClearAllSkills"):
        gaps.append(f"'{a['name']}': \"Remove all existing skills\" is off: the importer turns it on")
    for k in ("AgentIdDataSource", "LoggedInTimeoutDataSource", "LoggedOutTimeoutDataSource"):
        if s.get(k):
            gaps.append(f"'{a['name']}': {k} {s[k]} is not drawn")
    return "\n".join(lines)


def _acd(a: dict, gaps: list[str], legends: dict[tuple, str]) -> tuple[str, str | None, dict[str, str]]:
    s, nxt = a["settings"], a.get("next", {})
    groups = s.get("Groups") or []
    items = [f"{g['Name']} ({g['DisplayId']})" + (f", overflow after {g['TimedOverflow']} s" if g.get("TimedOverflow") else "")
             for g in groups]
    text = ("Group: " + items[0] if len(items) == 1 else "Groups:\n" + "\n".join(items)) if items else ""
    names = tuple(str(s.get(k) or "") for k in visio_plan.ACD_ANNOUNCEMENTS)
    marker = None
    if any(names):
        if not all(n.startswith("zANN ") for n in names if n):
            gaps.append(f"'{a['name']}': queue announcement data sources {', '.join(n for n in names if n)} do not start "
                        "with 'zANN ': drawn as they are, read back with 'zANN ' added")
        marker = legends.setdefault(names, str(len(legends) + 1))
    labels: dict[str, str] = {}
    timeout = nxt.get("QueueTimeoutApplet")
    seconds = str(s.get("QueueTimeoutAsSeconds") or "")
    when = "Time (" + (f"{int(seconds) // 60} minutes" if seconds.isdigit() and int(seconds) % 60 == 0
                       else f"{seconds} s") + ")"
    for k, target in nxt.items():
        if k == "MaxQueueApplet":
            labels[k] = f"Queue Length = {s.get('MaxQueueLength')}"
        elif re.fullmatch(r"App\d", k):
            availability = visio_plan.BREAKOUT_WORDING.get(str(s.get("BreakoutAvailable")), "Always").lower()
            labels[k] = f"Voluntary Breakout, key {k[3:]}" + ("" if availability == "always" else f", {availability}")
        elif k == "QueueTimeoutApplet":
            labels[k] = when + (" No Agent Logged In" if nxt.get("NoAgentsLoggedInApplet") == target else "")
        elif k == "NoAgentsLoggedInApplet":
            labels[k] = "No Agent Logged In"
        else:
            gaps.append(f"'{a['name']}': breakout {k} to '{target}' has no drawing convention")
    if nxt.get("NoAgentsLoggedInApplet") and nxt.get("NoAgentsLoggedInApplet") == timeout:
        labels.pop("NoAgentsLoggedInApplet", None)  # one connector carries both
    drawn = {"Groups", "MaxQueueLength", "UnlimitedQueueLength", "QueueTimeoutAsSeconds", "BreakoutAvailable",
             "MusicDuration", *visio_plan.ACD_ANNOUNCEMENTS}
    other = [f"{k} = {s.get(k)!r}" for k, v in visio_plan.ACD_DEFAULTS.items()
             if k not in drawn and str(s.get(k, v)) != str(v)]
    if other:
        gaps.append(f"'{a['name']}': ACD settings not drawn (they differ from the conventions' defaults): {', '.join(other)}")
    media = [m["property"] for m in a.get("media", [])]
    if media:
        gaps.append(f"'{a['name']}': audio files not drawn: {', '.join(media)}")
    return text, marker, labels


def _call_connect_router(a: dict, gaps: list[str]) -> str:
    s, d = a["settings"], visio_plan.CCR_DEFAULTS
    whisper = {v: k for k, v in visio_plan.CCR_WHISPER.items()}
    lines = ["Deliver To:"] + [str(n.get("Value")) for n in s.get("DeliveryNumbers") or []]
    lines += [f"Distribution: {s.get('DistributionType')}", f"No Answer Timeout: {s.get('NoAnswerTimeout')} s",
              f"Group Timeout: {s.get('GroupTimeout')} s",
              f"Try Agents More Than Once: {'Yes' if s.get('RetryAgents') else 'No'}",
              f"Whisper: {whisper.get(s.get('WhisperOption'), s.get('WhisperOption')).title().replace('And', 'and')}"]
    if s.get("SendToAllAgents"):
        gaps.append(f"'{a['name']}': SendToAllAgents is on: not drawn")
    if a.get("media"):
        gaps.append(f"'{a['name']}': audio files not drawn: {', '.join(m['property'] for m in a['media'])}")
    return "\n".join(lines)


def _virtual_assistant(a: dict, gaps: list[str]) -> str:
    s = a["settings"]
    to = s.get("DataSourcesToVirtualAssistantParamsMapping") or []
    back = s.get("VirtualAssistantParamsToDataSourcesMapping") or []
    gaps.append(f"'{a['name']}': Virtual Assistant ID {s.get('VirtualAgentId')}, number {s.get('VonageAiAgentPhoneNumber')} "
                "and API key are not drawn (designs do not hold them)")
    parts = []
    if to:
        parts.append("DataSource to VA:\n" + "\n".join(f"{m['Source']} = {m['Destination']}" for m in to))
    if back:
        parts.append("DataSource back from VA\n" + "\n".join(f"{m['Source']} = {m['Destination']}" for m in back))
    return "\n".join(parts)


FIXED_LABELS = {
    "Menu": {"TimeoutApplet": "No Input", "FailureApplet": "Failure"},
    "DialInConfig": {"NextApplet.0": "Normal", "NextApplet.1": "Emergency"},
    "ScheduleRouter": {"FailureApplet": "Failure"},
    "DataRetriever": {"NextApplet": "Success", "NextAppletInterfaceFailure": "Failure"},
    "VirtualAssistant": {"NextApplet": "", "FailureApplet": "Failure"},
    "SetDataSource": {"NextApplet": ""},
    "SkillTagger": {"NextApplet": ""},
    "CallDivert": {"CallCompleteApplet": "Connected", "UnsuccessfulCallApplet": "Not Connected"},
}


def _labels(a: dict) -> tuple[dict[str, str], set[str]]:
    """Connector labels by connection key, for the types without their own function; and the keys drawn
    another way (so not missing)."""
    t, nxt = a["type"], a.get("next", {})
    out, covered = {}, set()
    for k in nxt:
        if t == "Menu" and k.startswith("Choices."):
            out[k] = k.split(".", 1)[1]
        elif t == "ScheduleRouter" and k.startswith("ScheduleMappings."):
            out[k] = k.split(".", 1)[1]
        elif t == "ScheduleRouter" and k == "DefaultApplet":
            covered.add(k)  # the importer takes the Open applet (see _schedule)
        elif t == "DataAnnouncer" and k in ("NextAppletSuccess", "NextAppletFail"):
            same = nxt.get("NextAppletSuccess") == nxt.get("NextAppletFail")
            if same and k == "NextAppletFail":
                covered.add(k)
            else:
                out[k] = "" if same else {"NextAppletSuccess": "Success", "NextAppletFail": "Failure"}[k]
        elif k in FIXED_LABELS.get(t, {}):
            out[k] = FIXED_LABELS[t][k]
    return out, covered


# --- drawing ---

def draw(doc: dict, plan_meta: dict | None = None, numbers: list[dict] | None = None,
         account_kind: str | None = None, page: str | None = None) -> Drawing:
    """The page for an export. plan_meta: the plan as the Interaction Plan Management API lists it
    (interactionProperties, reportingGroup, outboundClidBehaviour, outboundClid); numbers: [{"address", "name",
    "properties"}] of its PSTN mappings; account_kind: "TEST" or "PROD", the numbers' column heading."""
    plan = doc["plan"]
    d = Drawing(page or plan["name"])
    by_name = {a["name"]: a for a in doc["applets"]}
    legends: dict[tuple, str] = {}
    blocks: dict[str, dict] = {}
    for a in doc["applets"]:
        t, gaps = a["type"], d.gaps
        labels, covered = _labels(a)
        if visio.applet_name(a["name"]) != a["name"]:
            gaps.append(f"'{a['name']}': the name is read back as '{visio.applet_name(a['name'])}' (letters, digits and "
                        "single spaces; 50 characters at most)")
        text, side, marker, extra = "", "", None, []
        if a.get("unsupported"):
            gaps.append(f"'{a['name']}': not exported ({a['unsupported']}): drawn without settings")
        if t == "SetDataSource":
            text = _sds(a, gaps)
        elif t == "DataAnnouncer":
            text = "\n".join(_announcement(a["settings"], "DataSource", a, gaps))
        elif t == "Menu":
            text = _menu_box(a, gaps)
        elif t == "DataRouter":
            text, rule_labels = _router_box(a, gaps)
            labels = {**rule_labels, **({"DefaultApplet": "Default"} if a.get("next", {}).get("DefaultApplet") else {})}
        elif t == "ScheduleRouter":
            text, side = _schedule(a, doc, gaps)
        elif t == "DialInConfig":
            extra = [k for k in a.get("next", {}) if k not in ("NextApplet.0", "NextApplet.1")]
            for k in extra:
                gaps.append(f"'{a['name']}': configuration {k.split('.')[1]} is not drawn (only 0 Normal and 1 Emergency)")
        elif t == "Shim":
            s = a["settings"]
            if s.get("RouteType") != "Interaction plan":
                gaps.append(f"'{a['name']}': a route to a data source ({s.get('DataSourceName')}) is not drawn")
            text = f"Interaction Plan: {s.get('TargetPlan')}" if s.get("TargetPlan") else ""
            labels, covered = {}, set(a.get("next", {}))  # drawn through the yellow shape
        elif t == "SkillTagger":
            text = _skill_tagger(a, gaps)
        elif t == "DataRetriever":
            text = _data_connector(a, gaps)
        elif t == "ACD":
            text, marker, labels = _acd(a, gaps, legends)
            if "QueueTimeoutApplet" in labels and "No Agent Logged In" in labels["QueueTimeoutApplet"]:
                covered.add("NoAgentsLoggedInApplet")
        elif t == "VirtualAssistant":
            text = _virtual_assistant(a, gaps)
        elif t == "CallDivert":
            text = _call_connect_router(a, gaps)
        else:
            gaps.append(f"'{a['name']}': {a.get('kind') or t} applets have no drawing convention: drawn without settings; "
                        "their connections are drawn labelled by their key, which the importer does not read")
            labels = {k: k for k in a.get("next", {})}
        if t not in COLOUR_OF:
            gaps.append(f"'{a['name']}': {a.get('kind') or t} has no colour in the legend: drawn grey, which the "
                        "importer ignores")
        for k, target in a.get("next", {}).items():
            if k not in labels and k not in covered and not (t == "DialInConfig" and k in extra) and t != "ACD":
                gaps.append(f"'{a['name']}': connection {k} to '{target}' has no drawing convention: not drawn")
        fill = COLOUR_OF.get(t, UNKNOWN_FILL)
        blocks[a["name"]] = {"applet": a, "fill": fill, "text": text, "side": side, "marker": marker,
                             "labels": labels, "extra": extra}
    d.gaps = _grouped(d.gaps)
    _layout(d, doc, blocks, by_name)
    _header(d, doc, plan, plan_meta, numbers, account_kind, legends, blocks)
    return d


def _grouped(gaps: list[str]) -> list[str]:
    """One line for the same gap of many applets (the ACDs' audio, a schedule's yearly days)."""
    audio: dict[str, list[str]] = {}
    yearly: dict[str, list[str]] = {}
    out = []
    for g in gaps:
        m = re.match(r"^'(.+)': audio files not drawn: (.+)$", g)
        y = re.match(r"^'(.+)': special day '(.+)' repeats every year; drawn once$", g)
        if m:
            audio.setdefault(m.group(2), []).append(m.group(1))
        elif y:
            yearly.setdefault(y.group(1), []).append(y.group(2))
        else:
            out.append(g)
    for files, names in audio.items():
        out.append(f"audio files not drawn ({files}) of {len(names)} applet{'s' if len(names) > 1 else ''}: "
                   + ", ".join(names))
    for name, days in yearly.items():
        out.append(f"'{name}': {len(days)} special days repeat every year, drawn once (this year): {', '.join(days)}")
    return out


def _layers(doc: dict) -> list[list[str]]:
    names = [a["name"] for a in doc["applets"]]
    edges = {a["name"]: [t for t in a.get("next", {}).values() if t in names] for a in doc["applets"]}
    targets = {t for ts in edges.values() for t in ts}
    start = [doc["plan"].get("initialApplet")] if doc["plan"].get("initialApplet") in names else []
    start += [n for n in names if n not in targets and n not in start]
    depth: dict[str, int] = {}
    queue = [(n, 0) for n in start]
    while True:
        while queue:
            n, k = queue.pop(0)
            if n in depth:
                continue
            depth[n] = k
            queue += [(t, k + 1) for t in edges[n] if t not in depth]
        rest = [n for n in names if n not in depth]
        if not rest:
            break
        queue = [(rest[0], max(depth.values(), default=-1) + 1)]
    layers: list[list[str]] = [[] for _ in range(max(depth.values(), default=-1) + 1)]
    for n in names:
        layers[depth[n]].append(n)
    # One pass of barycentres: each layer ordered by the mean position of its parents.
    position = {n: i for i, n in enumerate(layers[0])} if layers else {}
    for layer in layers[1:]:
        def bary(n: str) -> float:
            ps = [position[p] for p, ts in edges.items() if n in ts and p in position]
            return sum(ps) / len(ps) if ps else 1e9
        layer.sort(key=bary)
        position.update({n: i for i, n in enumerate(layer)})
    return layers


def _layout(d: Drawing, doc: dict, blocks: dict[str, dict], by_name: dict[str, dict]) -> None:
    layers = _layers(doc)
    y = 0.0  # top of the current layer (y grows downwards here; flipped when writing)
    shapes: dict[str, Box] = {}
    placed = []
    for layer in layers:
        x, layer_h = 0.0, 0.0
        for n in layer:
            b = blocks[n]
            a = b["applet"]
            text_box = Box(b["text"]).size(APPLET_W) if b["text"] else None
            side_box = Box(b["side"]).size() if b["side"] else None
            yellow = (Box(a["settings"].get("TargetApplet"), visio.CORE_TARGET).size(1.8)
                      if a["type"] == "Shim" and a["settings"].get("TargetApplet") else None)
            col_w = max(APPLET_W, text_box.w if text_box else 0)
            block_w = col_w + (BOX_GAP + side_box.w if side_box else 0) + (0.6 + yellow.w if yellow else 0)
            applet = d.add(Box(n, b["fill"], x + APPLET_W / 2, y + APPLET_H / 2, APPLET_W, APPLET_H))
            shapes[n] = applet
            h = APPLET_H
            if text_box:
                text_box.x, text_box.y = x + text_box.w / 2, y + APPLET_H + BOX_GAP + text_box.h / 2
                d.add(text_box)
                h += BOX_GAP + text_box.h
            if side_box:
                side_box.x, side_box.y = x + APPLET_W + BOX_GAP + side_box.w / 2, y + side_box.h / 2
                d.add(side_box)
                h = max(h, side_box.h)
            if yellow:
                yellow.x, yellow.y, yellow.h = x + APPLET_W + 0.6 + yellow.w / 2, y + APPLET_H / 2, APPLET_H
                d.add(yellow)
                b["yellow"] = yellow
            if b["marker"]:
                d.add(Box(b["marker"], visio.MARKER_FILL, x + 0.2, y + APPLET_H - 0.2, 0.3, 0.3))
            placed.append(n)
            x += block_w + GAP_X
            layer_h = max(layer_h, h)
        d.width = max(d.width, x)
        y += layer_h + GAP_Y
    d.height = y
    for n in placed:
        b = blocks[n]
        a = b["applet"]
        if a["type"] == "Shim":
            if b.get("yellow"):
                d.links.append((shapes[n].id, b["yellow"].id, ""))
                back = a.get("next", {}).get("FailureApplet")
                if back in shapes:
                    d.links.append((b["yellow"].id, shapes[back].id, ""))
            continue
        for k, target in a.get("next", {}).items():
            if target in shapes and k in b["labels"]:
                d.links.append((shapes[n].id, shapes[target].id, b["labels"][k]))


def _header(d: Drawing, doc: dict, plan: dict, meta: dict | None, numbers: list[dict] | None,
            kind: str | None, legends: dict[tuple, str], blocks: dict[str, dict]) -> None:
    """The boxes above the flow: they describe no applet, so they are placed well clear of the applets."""
    meta = meta or {}
    lines = [plan["name"], "DataSource in Interaction Plan:"]
    lines += [f"{p['key']} = {p['value']}" for p in meta.get("interactionProperties") or []]
    lines.append(f"Interaction Plan = {plan['name']}")
    if meta.get("reportingGroup"):
        lines.append(f"Reporting Group = {meta['reportingGroup']}")
    if meta.get("outboundClid"):
        lines.append(f"Outbound CLID = {meta['outboundClid']}")
    if meta.get("outboundClidBehaviour"):
        lines.append(f"Interaction Plan OB CLID: {OB_CLID.get(meta['outboundClidBehaviour'], meta['outboundClidBehaviour'])}")
    top: list[Box] = [Box("\n".join(lines)).size()]
    if numbers:
        top.append(Box(f"{kind or 'TEST'} Vonage Account Numbers").size())
        for n in numbers:
            rows = "\n".join(f"{k} | {v}" for k, v in (n.get("properties") or {}).items())
            top.append(Box(f"+{n['address']}" + (f" ({n['name']})" if n.get("name") else "")
                           + ("\nData Source | Value\n" + rows if rows else "")).size())
    groups = {(g["DisplayId"], g["Name"]) for a in doc["applets"] if a["type"] == "ACD" for g in a["settings"].get("Groups") or []}
    if groups:
        top.append(Box("List of Groups:\n" + "\n".join(f"{n} ({i})" for i, n in sorted(groups))).size())
    skills = sorted({s["Name"] for a in doc["applets"] if a["type"] == "SkillTagger" for s in a["settings"].get("Skills") or []})
    if skills:
        top.append(Box("List of Skills:\n" + "\n".join(skills)).size())
    legend_rows = []
    for names, number in sorted(legends.items(), key=lambda x: int(x[1])):
        row = [Box(number, visio.MARKER_FILL, w=0.3, h=0.3)]
        row += [Box(f"Queue Announcements ({place})\nName: {n[len('zANN '):] if n.startswith('zANN ') else n}",
                    visio.MARKER_FILL).size()
                for place, n in zip(("First", "Second", "Third", "Subsequent"), names) if n]
        legend_rows.append(row)
    # Placed in a band above the flow (negative y here), 2 inches clear of it.
    height = max([b.h for b in top] + [0.5]) + sum(0.8 for _ in legend_rows) + 1.0
    shift = height + 2.0
    for b in d.boxes:
        b.y += shift
    x = 0.0
    for b in top:
        b.x, b.y = x + b.w / 2, b.h / 2
        d.add(b)
        x += b.w + 0.8
    y = max(b.h for b in top) + 0.8
    for row in legend_rows:
        x = 0.0
        for b in row:
            b.x, b.y = x + b.w / 2, y + b.h / 2
            d.add(b)
            x += b.w + 0.3
        y += 0.8
    d.width = max(d.width, x, sum(b.w + 0.8 for b in top))
    d.height += shift


# --- the .vsdx ---

def _shape_xml(b: Box, page_h: float, rect_master: str) -> str:
    y = page_h - b.y
    cells = [("PinX", b.x), ("PinY", y), ("Width", b.w), ("Height", b.h), ("LocPinX", b.w / 2), ("LocPinY", b.h / 2)]
    xml = "".join(f"<Cell N='{n}' V='{v:.4f}'/>" for n, v in cells)
    if b.fill:
        xml += f"<Cell N='FillForegnd' V='{b.fill.upper()}'/><Cell N='FillPattern' V='1'/>"
    else:
        xml += "<Cell N='FillPattern' V='0'/>"
    colour = "#FFFFFF" if b.fill in DARK else "#000000"
    size = 0.1111 if b.fill in (None, "#ffffff", visio.MARKER_FILL) else 0.1389  # 8 pt boxes, 10 pt applets
    xml += f"<Section N='Character'><Row IX='0'><Cell N='Color' V='{colour}'/><Cell N='Size' V='{size}'/></Row></Section>"
    if b.fill in (None, "#ffffff"):
        xml += "<Section N='Paragraph'><Row IX='0'><Cell N='HorzAlign' V='0'/></Row></Section>"
    return (f"<Shape ID='{b.id}' Type='Shape' Master='{rect_master}'>{xml}"
            f"<Text>{escape(b.text)}</Text></Shape>")


def _connector_xml(cid: int, a: Box, b: Box, label: str, page_h: float, conn_master: str) -> tuple[str, str]:
    bx, by, ex, ey = a.x, page_h - a.y - a.h / 2, b.x, page_h - b.y + b.h / 2
    if b.y < a.y:  # back up the page: from the side
        by, ey = page_h - a.y, page_h - b.y
    w, h = ex - bx, ey - by
    cells = [("PinX", (bx + ex) / 2), ("PinY", (by + ey) / 2), ("Width", w), ("Height", h), ("LocPinX", w / 2),
             ("LocPinY", h / 2), ("BeginX", bx), ("BeginY", by), ("EndX", ex), ("EndY", ey)]
    xml = "".join(f"<Cell N='{n}' V='{v:.4f}'/>" for n, v in cells)
    xml += ("<Section N='Geometry' IX='0'><Row T='MoveTo' IX='1'><Cell N='X' V='0'/><Cell N='Y' V='0'/></Row>"
            f"<Row T='LineTo' IX='2'><Cell N='X' V='{w:.4f}'/><Cell N='Y' V='{h:.4f}'/></Row></Section>")
    shape = f"<Shape ID='{cid}' Type='Shape' Master='{conn_master}'>{xml}<Text>{escape(label)}</Text></Shape>"
    connects = (f"<Connect FromSheet='{cid}' FromCell='BeginX' FromPart='9' ToSheet='{a.id}' ToCell='PinX' ToPart='3'/>"
                f"<Connect FromSheet='{cid}' FromCell='EndX' FromPart='12' ToSheet='{b.id}' ToCell='PinX' ToPart='3'/>")
    return shape, connects


def page_xml(d: Drawing, rect_master: str, conn_master: str) -> str:
    page_h = d.height + 1.0
    by_id = {b.id: b for b in d.boxes}
    shapes = [_shape_xml(b, page_h, rect_master) for b in d.boxes]
    connects = []
    cid = len(d.boxes)
    for src, dst, label in d.links:
        cid += 1
        s, c = _connector_xml(cid, by_id[src], by_id[dst], label, page_h, conn_master)
        shapes.append(s)
        connects.append(c)
    return (f"<?xml version='1.0' encoding='utf-8' ?><PageContents xmlns='{V_NS}' xmlns:r='{R_NS}' xml:space='preserve'>"
            f"<Shapes>{''.join(shapes)}</Shapes><Connects>{''.join(connects)}</Connects></PageContents>")


def _masters(z: zipfile.ZipFile) -> tuple[str, str, str, str]:
    """(rectangle master ID, its part, connector master ID, its part) from the template."""
    from xml.etree import ElementTree as ET
    m = ET.fromstring(z.read("visio/masters/masters.xml"))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("visio/masters/_rels/masters.xml.rels"))}
    found = {}
    for x in m.findall("v:Master", visio.NS):
        if x.get("NameU") in (RECTANGLE, CONNECTOR):
            found[x.get("NameU")] = (x.get("ID"), rels[x.find("v:Rel", visio.NS).get(visio.REL_ID)])
    missing = {RECTANGLE, CONNECTOR} - set(found)
    if missing:
        raise ValueError(f"the template has no {' and no '.join(sorted(missing))} master")
    return found[RECTANGLE][0], found[RECTANGLE][1], found[CONNECTOR][0], found[CONNECTOR][1]


def write(d: Drawing, base: Path, out: Path, add_page: bool = False) -> None:
    """Write the drawing into out: a copy of base with its pages replaced by this one (add_page False), or
    with this page added (add_page True; refused if base already has a page of that name)."""
    from xml.etree import ElementTree as ET
    with zipfile.ZipFile(base) as z:
        parts = {n: z.read(n) for n in z.namelist()}
        rect_id, rect_part, conn_id, conn_part = _masters(z)
    pages = ET.fromstring(parts["visio/pages/pages.xml"])
    names = [p.get("NameU") or p.get("Name") for p in pages.findall("v:Page", visio.NS)]
    if add_page and d.page in names:
        raise ValueError(f"{base} already has a page named '{d.page}'")
    pages_xml = parts["visio/pages/pages.xml"].decode("utf-8")
    rels_xml = parts["visio/pages/_rels/pages.xml.rels"].decode("utf-8")
    types_xml = parts["[Content_Types].xml"].decode("utf-8")
    first = re.search(r"<Page\b.*?</Page>", pages_xml, re.S).group(0)
    page_ids = [int(i) for i in re.findall(r"<Page\b[^>]*\bID='(\d+)'", pages_xml)]
    if not add_page:  # drop the template's pages and what only they use
        for p in re.findall(r'Target="(page\d+\.xml)"', rels_xml):
            parts.pop(f"visio/pages/{p}", None)
            parts.pop(f"visio/pages/_rels/{p}.rels", None)
            types_xml = re.sub(rf'<Override PartName="/visio/pages/{p}"[^>]*/>', "", types_xml)
        rels_xml = re.sub(r"<Relationship [^>]*/>", "", rels_xml)
        pages_xml = re.sub(r"<Page\b.*?</Page>", "", pages_xml, flags=re.S)
        page_id = page_ids[0] if page_ids else 0
    else:
        page_id = max(page_ids, default=0) + 1
    n = 1
    while f"visio/pages/page{n}.xml" in parts:
        n += 1
    part = f"page{n}.xml"
    rid = 1
    while f'Id="rId{rid}"' in rels_xml:
        rid += 1
    # The new page's sheet: the template's first page's, with this page's ID, name and size.
    sheet = re.search(r"<PageSheet\b.*?</PageSheet>", first, re.S).group(0)
    sheet = re.sub(r"<RefBy T='Page' ID='\d+'/>", f"<RefBy T='Page' ID='{page_id}'/>", sheet)
    sheet = re.sub(r"<Cell N='PageWidth' V='[^']*'", f"<Cell N='PageWidth' V='{d.width + 2:.4f}'", sheet)
    sheet = re.sub(r"<Cell N='PageHeight' V='[^']*'", f"<Cell N='PageHeight' V='{d.height + 2:.4f}'", sheet)
    sheet = re.sub(r"<Cell N='PageScale' V='[^']*'[^>]*?(/>|>)", lambda m: m.group(0), sheet)
    name = escape(d.page, {"'": "&apos;"})
    page = (f"<Page ID='{page_id}' NameU='{name}' IsCustomNameU='1' Name='{name}' IsCustomName='1' ViewScale='-1' "
            f"ViewCenterX='0' ViewCenterY='0'>{sheet}<Rel r:id='rId{rid}'/></Page>")
    pages_xml = pages_xml.replace("</Pages>", page + "</Pages>")
    rels_xml = rels_xml.replace("</Relationships>",
                                f'<Relationship Id="rId{rid}" Type="{PAGE_TYPE}" Target="{part}"/></Relationships>')
    types_xml = types_xml.replace("</Types>", f'<Override PartName="/visio/pages/{part}" ContentType="{PAGE_CONTENT}"/></Types>')
    parts[f"visio/pages/{part}"] = page_xml(d, rect_id, conn_id).encode("utf-8")
    parts[f"visio/pages/_rels/{part}.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{MASTER_TYPE}" Target="../masters/{rect_part}"/>'
        f'<Relationship Id="rId2" Type="{MASTER_TYPE}" Target="../masters/{conn_part}"/></Relationships>').encode("utf-8")
    parts["visio/pages/pages.xml"] = pages_xml.encode("utf-8")
    parts["visio/pages/_rels/pages.xml.rels"] = rels_xml.encode("utf-8")
    parts["[Content_Types].xml"] = types_xml.encode("utf-8")
    if "docProps/app.xml" in parts:
        parts["docProps/app.xml"] = _app_xml(parts["docProps/app.xml"].decode("utf-8"), d.page, add_page).encode("utf-8")
    if not add_page and "visio/windows.xml" in parts:  # the windows of the removed pages
        w = parts["visio/windows.xml"].decode("utf-8")
        parts["visio/windows.xml"] = re.sub(r"\bPage='\d+'", f"Page='{page_id}'", w).encode("utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in parts.items():
            z.writestr(k, v)
    tmp.replace(out)


def _app_xml(xml: str, page: str, add_page: bool) -> str:
    """docProps/app.xml lists the page names before the master names: keep it in step."""
    m = re.search(r"<vt:lpstr>Pages</vt:lpstr></vt:variant><vt:variant><vt:i4>(\d+)</vt:i4>", xml)
    titles = re.search(r'(<TitlesOfParts><vt:vector size=")(\d+)(" baseType="lpstr">)(.*?)(</vt:vector>)', xml, re.S)
    if not m or not titles:
        return xml
    n_pages = int(m.group(1))
    items = re.findall(r"<vt:lpstr>.*?</vt:lpstr>", titles.group(4), re.S)
    pages, rest = items[:n_pages], items[n_pages:]
    new = f"<vt:lpstr>{escape(page)}</vt:lpstr>"
    pages = pages + [new] if add_page else [new]
    xml = xml.replace(m.group(0), m.group(0).replace(f"<vt:i4>{n_pages}</vt:i4>", f"<vt:i4>{len(pages)}</vt:i4>"))
    body = "".join(pages + rest)
    return xml.replace(titles.group(0), f"{titles.group(1)}{len(pages) + len(rest)}{titles.group(3)}{body}{titles.group(5)}")


# --- the round trip: the page read back as visio-import would ---

COMPARED = {"SetDataSource": ["DataSources"], "Menu": ["AnnouncementDataSource", "TimeoutCount"],
            "DataAnnouncer": ["DataSource"], "Shim": ["TargetPlan", "TargetApplet"],
            "ACD": ["Groups", "MaxQueueLength", "QueueTimeoutAsSeconds", "BreakoutAvailable", *visio_plan.ACD_ANNOUNCEMENTS],
            "SkillTagger": ["Skills", "DynamicSkills"], "ScheduleRouter": ["Schedule"],
            "DataRetriever": ["CrmCreationViewModel"], "DataRouter": ["RoutingRules"],
            "CallDivert": ["DeliveryNumbers", "DistributionType", "NoAnswerTimeout", "GroupTimeout", "RetryAgents",
                           "WhisperOption"]}


def round_trip(doc: dict, path: Path, page: str) -> list[str]:
    """Read the page back as visio-import would, and list what differs from the export: applets, types,
    connections and the settings the conventions carry. What the drawing cannot hold is in the gaps."""
    import json
    found = [p for p in visio.read_pages(path) if p.name == page]
    if not found:
        return [f"page '{page}' not found in {path}"]
    applets, notes = visio.page_applets(found[0])
    converted = visio_plan.convert(found[0], applets, notes).doc
    back = {a["name"]: a for a in converted["applets"]}
    diffs = []
    # The schedules: each weekday's periods and statuses (the special days are compared by date and status).
    drawn = {s["name"]: s for s in converted.get("requires", {}).get("schedules") or []}
    for s in (doc.get("requires") or {}).get("schedules") or []:
        b = drawn.get(s["name"])
        if b is None:
            continue
        for day in visio_plan.DAYS:
            def periods(x: dict) -> list:
                key = (x.get("dayOfWeek") or {}).get(day)
                return [(p["start"][:5], p["end"][:5], p["target"])
                        for p in ((x.get("dayDefinitions") or {}).get(key) or {}).get("periods") or []
                        if p["target"] != x.get("defaultTarget")]
            if periods(s) != periods(b):
                diffs.append(f"schedule '{s['name']}' {day}: {periods(s)} is read back as {periods(b)}")
    for a in doc["applets"]:
        b = back.get(visio.applet_name(a["name"]))
        if b is None:
            diffs.append(f"'{a['name']}' is not read back")
            continue
        if a["type"] != b["type"]:
            diffs.append(f"'{a['name']}' is read back as a {b['type']}, not a {a['type']}")
        renamed = {k: visio.applet_name(v) for k, v in a.get("next", {}).items()}
        for k in sorted(set(renamed) | set(b.get("next", {}))):
            if renamed.get(k) != b.get("next", {}).get(k):
                diffs.append(f"'{a['name']}' connection {k}: '{a.get('next', {}).get(k)}' is read back as "
                             f"'{b.get('next', {}).get(k)}'")
        for k in COMPARED.get(a["type"], []):
            x, y = a["settings"].get(k), b["settings"].get(k)
            if json.dumps(x, sort_keys=True) != json.dumps(y, sort_keys=True):
                diffs.append(f"'{a['name']}' setting {k}: {json.dumps(x, ensure_ascii=False)[:120]} is read back as "
                             f"{json.dumps(y, ensure_ascii=False)[:120]}")
    names = {visio.applet_name(a["name"]) for a in doc["applets"]}
    diffs += [f"'{n}' is read back but is not in the plan" for n in back if n not in names]
    return diffs
