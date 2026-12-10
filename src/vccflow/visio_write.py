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
KIND_NAMES = {"SetDataSource": "Set Data Source", "DataAnnouncer": "Announcer", "Menu": "Menu",
              "DataRouter": "Data Router", "ScheduleRouter": "Schedule Router", "DialInConfig": "Dial In Config",
              "Shim": "Route to Interaction Plan", "SkillTagger": "Skill Tagger", "DataRetriever": "Data Connector",
              "ACD": "ACD (queue)", "VirtualAssistant": "Virtual Assistant", "CallDivert": "Call Connect Router",
              "DigitStringCollection": "Collect Input"}
UNKNOWN_FILL = "#bfbfbf"  # a type the legend has no colour for
DARK = {"#000000", "#002060", "#7030a0", "#0070c0", "#31859b", "#a21ceb", "#c05046", "#d68c1c", "#9dbb61"}
OB_CLID = {"CustomerClid": "Customer CLID", "InteractionPlanClid": "Interaction Plan CLID",
           "DefaultAccountClid": "Default account CLID"}
DAY_ABBR = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

APPLET_W, APPLET_H = 1.9, 1.9  # squares, diamonds alike (user, 2026-12-01); names wrap inside
GAP_X, GAP_Y, BOX_GAP = 0.9, 1.4, 0.05
START_W, START_H, START_FILL = 1.5, 0.8, "#ffffff"  # the Start shape: a white pill (visio.START_TEXT)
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
    role: str = "box"  # applet, box, marker, frame, title, text, sample, start
    bus: float = 0.0  # an applet: the level its connectors run along, in the gap below its row
    diamond: bool = False  # drawn as a diamond (Data Routers, user 2026-12-01)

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
    if s.get("AnnouncementType") == "Text":
        return ["Announcement Type: TTS", f"Text: {s.get('Text') or ''}"] + ([f"Voice: {s['Voice']}"] if s.get("Voice") else [])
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
    routed = all(f"RoutingRules.{i}" in a.get("next", {}) for i in range(len(rules)))
    simple = (len(sources) == 1 and routed and sources.pop()[1] in ("equals", "contains", "starts with", "ends with")
              and all(r.get("DataType") == 0 for r in rules))
    sources = {(r.get("LeftHandDataSource"), r.get("OperatorType")) for r in rules}
    order = list(dict.fromkeys(r.get("LeftHandDataSource") for r in rules))
    grouped = [r.get("LeftHandDataSource") for r in rules] == [s for s in order for r in rules
                                                               if r.get("LeftHandDataSource") == s]
    several = (len(order) > 1 and grouped and routed and len({o for _, o in sources}) == 1
               and next(iter(sources))[1] in visio_plan.OPERATORS and all(r.get("DataType") == 0 for r in rules)
               and all(r.get("RightHandFixedValue") and "," not in r["RightHandFixedValue"] and "\n" not in
                       r["RightHandFixedValue"] for r in rules) and all(s and "," not in s for s in order))
    if several:  # one line of data source and one of values per data source, in the rules' order (user, 2026-12-09)
        values = [", ".join(dict.fromkeys(r["RightHandFixedValue"] for r in rules if r["LeftHandDataSource"] == s))
                  for s in order]
        for i, r in enumerate(rules):
            labels[f"RoutingRules.{i}"] = f"{r['LeftHandDataSource']} = {r['RightHandFixedValue']}"
        operator = next(iter(sources))[1]
        return "Data Source:\n" + ",\n".join(order) + f"\n{operator}:\n" + ",\n".join(values), labels
    if rules and not simple:  # one rule per line, connectors by rule number
        kinds = {v: k for k, v in visio_plan.DATA_TYPES.items()}
        lines = ["Rules:"]
        for i, r in enumerate(rules):
            value = r.get("RightHandFixedBooleanValue") if r.get("DataType") == 3 else r.get("RightHandFixedValue")
            shown = "<none>" if value is None else "<empty>" if value == "" else value
            lines.append(f"{i + 1}. {r.get('LeftHandDataSource')} | {r.get('OperatorType')} | {shown} | "
                         f"{kinds.get(r.get('DataType'), 'text')}")
            labels[f"RoutingRules.{i}"] = str(i + 1)
        return "\n".join(lines), labels
    for i, r in enumerate(rules):
        value = (str(r.get("RightHandFixedBooleanValue")).capitalize() if r.get("DataType") == 3
                 else r.get("RightHandFixedValue") or "")
        labels[f"RoutingRules.{i}"] = value if simple else f"{r.get('LeftHandDataSource')} {r.get('OperatorType')} {value}"
    if not rules:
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
    """One box "Holidays", the days in date order (user, 2026-12-01): "25 Dec 2026: Christmas"; a yearly day at
    its next date, "1 Jan 2027: New Year (yearly)"; a part of a day with its hours, "24 Dec 2026 (12:00 - 23:59)"."""
    from datetime import date as _date
    today = _date.today()
    rows = []
    for d in schedule.get("customDays") or []:
        if not d.get("enabled", True):
            continue
        periods = (schedule.get("dayDefinitions") or {}).get(d.get("dayDefinition"), {}).get("periods") or []
        targets = {p.get("target") for p in periods}
        if holiday_status is None or targets != {holiday_status} or len(periods) != 1:
            gaps.append(f"'{name}': special day '{d.get('name')}' of schedule '{schedule['name']}' is not drawn (only "
                        "days of the holiday status, one period each, are)")
            continue
        when = d.get("date") or ""
        yearly = len(when) == 5
        if yearly:  # "MM-DD": its next date
            m, day = int(when[:2]), int(when[3:])
            on = _date(today.year, m, day)
            on = on if on >= today else _date(today.year + 1, m, day)
        else:
            on = _date.fromisoformat(when)
        p = periods[0]
        span = "" if (p["start"][:8], p["end"][:8]) == ("00:00:00", "23:59:59") else f" ({p['start'][:5]} - {p['end'][:5]})"
        rows.append((on, f"{on.day} {MONTH_ABBR[on.month - 1]} {on.year}{span}: {d.get('name')}"
                         + (" (yearly)" if yearly else "")))
    return "Holidays\n" + "\n".join(r for _, r in sorted(rows)) if rows else ""


def _schedule(a: dict, doc: dict, gaps: list[str]) -> tuple[str, str]:
    s, nxt = a["settings"], a.get("next", {})
    name = s.get("Schedule")
    schedule = next((x for x in (doc.get("requires") or {}).get("schedules") or [] if x.get("name") == name), None)
    statuses = [k.split(".", 1)[1] for k in nxt if k.startswith("ScheduleMappings.")]
    open_status = next((x for x in statuses if x.lower() == "open"), statuses[0] if statuses else "Open")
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


def _data_connector(a: dict, gaps: list[str]) -> str:
    s = a["settings"]
    retrieval = s.get("CrmRetrievalViewModel") or {}
    if s.get("DataProvider") == "Salesforce" and s.get("Action") == "GetSalesforceData" and retrieval.get("UseRawSoql"):
        return "GET (SOQL)\n" + str(retrieval.get("Soql") or "")
    if s.get("DataProvider") in ("WebService", "JavaScript"):
        gaps.append(f"'{a['name']}': {s.get('DataProvider')} Data Connector drawn without its definition, which may hold "
                    "credentials: configure it in the portal after importing")
        return f"Data Connector: {s.get('DataProvider')} (definition not drawn)"
    obj = s.get("MatchObjectName") or ""

    def field(name: str) -> str:  # the object's own fields without "<Object>|"
        return name[len(obj) + 1:] if obj and str(name).startswith(f"{obj}|") else str(name)

    # API names, data sources as $(name) (user, 2026-12-11).
    if s.get("DataProvider") == "Salesforce" and s.get("Action") == "GetSalesforceData" and \
            retrieval.get("MatchBy") == "Data Source":
        many = f"Yes (maximum {retrieval['MaxRecords']})" if retrieval.get("MaxRecords") else "No"
        return "\n".join(["Data Connector: Salesforce GET", f"Object: {obj}", f"Retrieve multiple records: {many}",
                          f"Match: {field(retrieval.get('FieldToMatch') or '')} = $({retrieval.get('MatchDataSource')})",
                          "Fields to Retrieve:"] + [field(f) for f in s.get("ResponseItems") or []])
    if s.get("DataProvider") == "Salesforce" and s.get("Action") in ("UpdateSalesforceObject", "CreateSalesforceObject"):
        params = (s.get("CrmCreationViewModel") or {}).get("CrmObjectParameters") or []
        params = sorted(params, key=lambda p: p.get("CrmField") != f"{obj}|Id")  # the ID first
        verb = "UPDATE" if s.get("Action") == "UpdateSalesforceObject" else "CREATE"
        return "\n".join([f"Data Connector: Salesforce {verb}", f"Object: {obj}", "Fields:"]
                          + [f"{field(p['CrmField'])} | $({p.get('Value')})" for p in params])
    gaps.append(f"'{a['name']}': Data Connector {s.get('DataProvider')} {s.get('Action')} is drawn without its settings "
                "(only Salesforce GET by a data source or SOQL, CREATE and UPDATE are drawn): configure it in the portal "
                "after importing")
    return f"Data Connector: {s.get('DataProvider')} {s.get('Action')}"


def _skill_tagger(a: dict, gaps: list[str]) -> str:
    s = a["settings"]
    lines = ["Skill Tagger Details:"]
    for kind, key in (("Dynamic", "DynamicSkills"), ("Static", "Skills")):
        for sk in s.get(key) or []:
            span = ""
            if sk.get("Necessity") == 3:
                parts = [f"{sk.get(f'Required{u}s')} {u.lower()}{'s' if sk.get(f'Required{u}s') != 1 else ''}"
                         for u in ("Day", "Hour", "Minute", "Second") if sk.get(f"Required{u}s")]
                span = " for " + " ".join(parts or ["0 seconds"])
            lines.append(f"{kind} {sk['Name']} as {'optional' if sk.get('Necessity') == 1 else 'mandatory'}{span}")
    if not s.get("ClearAllSkills"):
        lines.append("Remove All Existing Skills: No")
    for k, label in (("AgentIdDataSource", "Agent ID Data Source"), ("LoggedInTimeoutDataSource", "Logged In Timeout Data Source"),
                     ("LoggedOutTimeoutDataSource", "Logged Out Timeout Data Source")):
        if s.get(k):
            lines.append(f"{label}: {s[k]}")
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
        marker = legends.setdefault(names, str(len(legends) + 1))
    labels: dict[str, str] = {}
    timeout = nxt.get("QueueTimeoutApplet")
    seconds = str(s.get("QueueTimeoutAsSeconds") or "")
    when = "Time (" + (f"{int(seconds) // 60} minutes" if seconds.isdigit() and int(seconds) % 60 == 0
                       else f"{seconds} s") + ")"
    for k, target in nxt.items():
        if k == "MaxQueueApplet":
            labels[k] = f"Queue Length = {s.get('MaxQueueLength')}" if s.get("MaxQueueLength") else "Queue Length"
        elif k == "MaxEstimatedWaitApplication":
            labels[k] = f"Estimated Wait Time = {s.get('MaxEstimatedWaitPeriod')}"
        elif k == "AgentRejectApplet":
            labels[k] = "Agent Reject"
        elif k == "AgentHangupApplet":
            labels[k] = "Agent Hangup"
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
             *(["MaxEstimatedWaitPeriod"] if nxt.get("MaxEstimatedWaitApplication") else []),
             "MusicDuration", *visio_plan.ACD_ANNOUNCEMENTS}
    # The settings other than the conventions' defaults, by their field names: "CallRouterAlgorithm = 2".
    other = [f"{k} = {s.get(k)}" for k, v in visio_plan.ACD_DEFAULTS.items()
             if k not in drawn and not isinstance(v, list) and str(s.get(k, v)) != str(v)]
    if other:
        text = "\n".join([text, *other]) if text else "\n".join(other)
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


PRIORITY_WORD = {0.9: "Highest", 0.75: "Higher", 0.5: "Normal", 0.25: "Lower", 0.1: "Lowest"}
CR_WHEN_WORD = {"Immediate": "Immediately", "Transferred": "When delivered to an agent", "Manual": "Manually"}


def _other_box(a: dict, gaps: list[str]) -> str | None:
    """The boxes of Queue - Set Priority, Call Recording, Loop Counter, Callback, Bot Connector, Collect Input and
    Dial In Config (see the converters of visio_plan for the format)."""
    t, s = a["type"], a["settings"]
    if t == "Priority":
        return f"Priority: {PRIORITY_WORD.get(float(s.get('Priority') or 0.5), s.get('Priority'))}"
    if t == "CallRecording":
        return f"Recording: {s.get('Function')}\nWhen: {CR_WHEN_WORD.get(s.get('DelayTransfer'), s.get('DelayTransfer'))}"
    if t == "LoopCounter":
        return f"Maximum Runs: {s.get('MaximumLoopCount')}"
    if t == "Callback":
        lines = [f"Number to Dial: {s.get('CallbackNumberProperty') or ''}",
                 f"Number to Present: {s.get('PresentedNumberProperty') or ''}"]
        if s.get("CallbackInitialPlan"):
            lines.append(f"Initial Applet: {s['CallbackInitialPlan']} / {s.get('CallbackInitialApplet')}")
        return "\n".join(lines)
    if t == "BotConnector":
        for k in ("AgentForce_DigitalFallbackQueue", "BotProperties"):
            if s.get(k):
                gaps.append(f"'{a['name']}': {k} is not drawn")
        return "\n".join([f"Provider: {s.get('Provider')}", f"Phone Number: {s.get('AgentForce_PstnNumber') or ''}",
                          f"Bot Name: {s.get('AgentForce_BotName') or ''}",
                          f"SIP: {'Yes' if s.get('AgentForce_SipSupport') else 'No'}",
                          f"Plan Data Source: {s.get('AgentForce_InteractionPlanDataSourceName') or ''}",
                          f"Agent ID Data Source: {s.get('AgentForce_AgentIdDataSourceName') or ''}"])
    if t == "DigitStringCollection":
        if a.get("media"):
            gaps.append(f"'{a['name']}': audio files not drawn: {', '.join(m['property'] for m in a['media'])}")
        if not s.get("CollectToDataSource"):
            gaps.append(f"'{a['name']}': collecting into an IVR slot is not drawn")
        lines = [f"Prompt: {s.get('InitialTextToSpeak') or ''}", f"Maximum Digits: {s.get('MaxDigitCount') or ''}",
                 f"Store In: $({s.get('DataSource')})",
                 f"Input Prompts: {'Maximum' if str(s.get('TimeoutCount')) == '0' else s.get('TimeoutCount')}",
                 f"Confirm: {'Yes' if s.get('ConfirmInput') else 'No'}"]
        if s.get("ConfirmInput"):
            lines += [f"Playback: {s.get('PlaybackTextToSpeak') or ''}",
                      f"Confirmation: {s.get('ConfirmationTextToSpeak') or ''}"]
        return "\n".join(lines)
    if t == "DialInConfig":
        if a.get("media"):
            gaps.append(f"'{a['name']}': announcements not drawn: {', '.join(m['property'] for m in a['media'])}")
        texts = sorted((int(k.split(".")[1]), v) for k, v in s.items() if k.startswith("AltText.") and v)
        return "\n".join([f"Selected: {s.get('SelectedConfiguration', 0)}"] + [f"{i}: {v}" for i, v in texts])
    return None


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
    "DataRetriever": {"NextApplet": "Success", "NextAppletInterfaceFailure": "Failure", "NextAppletFailure": "No Match"},
    "VirtualAssistant": {"NextApplet": "", "FailureApplet": "Failure"},
    "SetDataSource": {"NextApplet": ""},
    "SkillTagger": {"NextApplet": ""},
    "CallDivert": {"CallCompleteApplet": "Connected", "UnsuccessfulCallApplet": "Not Connected"},
    "Priority": {"NextApplet": ""},
    "CallRecording": {"NextApplet": ""},
    "LoopCounter": {"NextApplet": "", "NextAppletOnMaximumReached": "Maximum Reached"},
    "Callback": {"NextApplet": "", "DuplicateCallbackApplet": "Callback Already Requested", "FailureApplet": "Failure",
                 "CallbackInitialApplet": "Initial Applet"},
    "BotConnector": {"NextApplet": "", "AgentForce_AgentEscalationApplet": "Escalation to Agent",
                     "AgentForce_InteractionPlanEscalationApplet": "Escalation to Plan",
                     "AgentForce_FailureApplet": "Failure"},
    "DigitStringCollection": {"NextApplet": "", "TimeoutApplet": "No Input"},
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
            statuses = [x.split(".", 1)[1] for x in nxt if x.startswith("ScheduleMappings.")]
            open_status = next((x for x in statuses if x.lower() == "open"), statuses[0] if statuses else None)
            if open_status and nxt.get(f"ScheduleMappings.{open_status}") == nxt[k]:
                covered.add(k)  # the importer takes the Open applet
            else:
                out[k] = "Default"
        elif t == "DataAnnouncer" and k in ("NextAppletSuccess", "NextAppletFail"):
            same = nxt.get("NextAppletSuccess") == nxt.get("NextAppletFail")
            if same and k == "NextAppletFail":
                covered.add(k)
            else:
                out[k] = "" if same else {"NextAppletSuccess": "Success", "NextAppletFail": "Failure"}[k]
        elif t == "DialInConfig" and re.fullmatch(r"NextApplet\.[2-9]", k):
            out[k] = f"Configuration {k[-1]}"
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
        elif t in ("DialInConfig", "Priority", "CallRecording", "LoopCounter", "Callback", "BotConnector",
                   "DigitStringCollection"):
            text = _other_box(a, gaps) or ""
        elif t == "Shim":
            s = a["settings"]
            if s.get("RouteType") != "Interaction plan":
                text = f"Route To Data Source: {s.get('DataSourceName')}"
                labels, covered = {k: "Failure" for k in a.get("next", {})}, set()  # straight to its failure applet
            else:
                text = f"Interaction Plan: {s.get('TargetPlan') or '<none>'}"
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
    # Top to bottom (user, 2026-12-01): every applet below all the applets leading to it; only a loop's way
    # back points up. The loops' back edges are found by a depth-first walk from the start, then each applet
    # goes one row below the lowest of its predecessors (longest path).
    back: set[tuple[str, str]] = set()
    state: dict[str, int] = {}  # 1 on the walk's path, 2 done
    for root in start + names:
        if root in state:
            continue
        stack = [(root, iter(edges[root]))]
        state[root] = 1
        while stack:
            n, it = stack[-1]
            t = next(it, None)
            if t is None:
                state[n] = 2
                stack.pop()
            elif state.get(t) == 1:
                back.add((n, t))
            elif t not in state:
                state[t] = 1
                stack.append((t, iter(edges[t])))
    forward = {n: [t for t in edges[n] if (n, t) not in back] for n in names}
    preds: dict[str, list[str]] = {n: [] for n in names}
    for n, ts in forward.items():
        for t in ts:
            preds[t].append(n)
    depth: dict[str, int] = {}
    order = [n for n in names if not preds[n]]
    remaining = {n: len(preds[n]) for n in names}
    while order:
        n = order.pop(0)
        depth[n] = max((depth[p] + 1 for p in preds[n]), default=0)
        for t in forward[n]:
            remaining[t] -= 1
            if remaining[t] == 0:
                order.append(t)
    for n in names:  # (a cycle the walk did not break: should not happen)
        depth.setdefault(n, 0)
    layers: list[list[str]] = [[] for _ in range(max(depth.values(), default=-1) + 1)]
    for n in names:
        layers[depth[n]].append(n)
    # Barycentres, down then up then down: each row ordered by the mean position of its neighbours, so
    # connectors cross less.
    position = {n: i for i, n in enumerate(layers[0])} if layers else {}

    def sweep(rows: list[list[str]], neighbours) -> None:
        for layer in rows:
            def bary(n: str) -> float:
                ps = [position[p] for p in neighbours(n) if p in position]
                return sum(ps) / len(ps) if ps else position.get(n, 1e9)
            layer.sort(key=bary)
            position.update({n: i for i, n in enumerate(layer)})

    for row in layers:
        position.update({n: i for i, n in enumerate(row)})
    for _ in range(2):
        sweep(layers[1:], lambda n: preds[n])
        sweep(list(reversed(layers[:-1])), lambda n: forward[n])
    sweep(layers[1:], lambda n: preds[n])
    return layers


def _layout(d: Drawing, doc: dict, blocks: dict[str, dict], by_name: dict[str, dict]) -> None:
    layers = _layers(doc)
    initial = doc["plan"].get("initialApplet")
    initial = initial if initial in blocks else None
    # The Start shape marking the initial applet gets a row of its own above the flow (user, 2026-12-05).
    y = START_H + GAP_Y * 0.6 if initial else 0.0  # top of the current layer (y grows downwards; flipped on writing)
    shapes: dict[str, Box] = {}
    placed = []
    for layer in layers:
        x, layer_h = 0.0, 0.0
        for n in layer:
            b = blocks[n]
            a = b["applet"]
            text_box = Box(b["text"]).size(APPLET_W) if b["text"] else None
            side_box = Box(b["side"]).size() if b["side"] else None
            yellow = (Box(a["settings"].get("TargetApplet"), visio.CORE_TARGET, role="applet").size(1.8)
                      if a["type"] == "Shim" and a["settings"].get("TargetApplet") else None)
            col_w = max(APPLET_W, text_box.w if text_box else 0)
            block_w = col_w + (BOX_GAP + side_box.w if side_box else 0) + (0.6 + yellow.w if yellow else 0)
            applet = d.add(Box(n, b["fill"], x + APPLET_W / 2, y + APPLET_H / 2, APPLET_W, APPLET_H, role="applet",
                               diamond=a["type"] == "DataRouter"))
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
                d.add(Box(b["marker"], visio.MARKER_FILL, x + 0.2, y + APPLET_H - 0.2, 0.3, 0.3, role="marker"))
            placed.append(n)
            x += block_w + GAP_X
            layer_h = max(layer_h, h)
        d.width = max(d.width, x)
        for k, n in enumerate(layer):  # each source its own level, so connectors do not share one line
            shapes[n].bus = y + layer_h + 0.25 + (k % 6) * 0.15
        y += layer_h + GAP_Y
    d.height = y
    if initial:
        a = shapes[initial]
        start = d.add(Box("Start", START_FILL, a.x, START_H / 2, START_W, START_H, role="start"))
        d.links.append((start.id, a.id, ""))
    for n in placed:
        b = blocks[n]
        a = b["applet"]
        if a["type"] == "Shim" and not b["labels"]:
            if b.get("yellow"):
                d.links.append((shapes[n].id, b["yellow"].id, ""))
                back = a.get("next", {}).get("FailureApplet")
                if back in shapes:
                    d.links.append((b["yellow"].id, shapes[back].id, ""))
            continue
        joined: dict[str, int] = {}  # a Data Router's "X = v" rules to the same applet: one connector, a line each
        for k, target in a.get("next", {}).items():
            if target in shapes and k in b["labels"]:
                label = b["labels"][k]
                if a["type"] == "DataRouter" and " = " in label and target in joined:
                    i = joined[target]
                    d.links[i] = (*d.links[i][:2], d.links[i][2] + "\n" + label)
                    continue
                if a["type"] == "DataRouter" and " = " in label:
                    joined[target] = len(d.links)
                d.links.append((shapes[n].id, shapes[target].id, label))


def needed_skills(doc: dict, meta: dict | None = None, numbers: list[dict] | None = None) -> tuple[list[str], list[str]]:
    """The skills the plan's Skill Taggers need (user, 2026-12-01): their static skills, and the values their
    dynamic skills' data sources can have when the call reaches them: the values the Set Data Source applets on
    the way to the tagger set, with $(...) filled in from the same, the plan's data sources and the numbers'.
    Returns (skills, warnings for the values that cannot be resolved)."""
    names = {a["name"] for a in doc["applets"]}
    preds: dict[str, set[str]] = {n: set() for n in names}
    for a in doc["applets"]:
        for t in a.get("next", {}).values():
            if t in preds:
                preds[t].add(a["name"])
    by_name = {a["name"]: a for a in doc["applets"]}
    general: dict[str, set[str]] = {}
    for p in (meta or {}).get("interactionProperties") or []:
        general.setdefault(p["key"], set()).add(p["value"])
    for n in numbers or []:
        for k, v in (n.get("properties") or {}).items():
            general.setdefault(k, set()).add(v)
    skills: set[str] = set()
    warnings: list[str] = []
    for tagger in (a for a in doc["applets"] if a["type"] == "SkillTagger"):
        skills.update(s["Name"] for s in tagger["settings"].get("Skills") or [])
        dynamic = [s["Name"] for s in tagger["settings"].get("DynamicSkills") or []]
        if not dynamic:
            continue
        seen, todo = set(), [tagger["name"]]  # every applet the call can come through before the tagger
        while todo:
            for p in preds.get(todo.pop(), ()):
                if p not in seen:
                    seen.add(p)
                    todo.append(p)
        values = {k: set(v) for k, v in general.items()}
        for n in seen:
            if by_name[n]["type"] == "SetDataSource":
                for row in by_name[n]["settings"].get("DataSources") or []:
                    values.setdefault(row["Key"], set()).add(row["Value"])

        def expand(text: str, depth: int = 0) -> set[str]:
            m = re.search(r"\$\(([^()]+)\)", text)
            if not m or depth > 5:
                return {text}
            options = {v for v in values.get(m.group(1), ()) if f"$({m.group(1)})" not in v}
            out: set[str] = set()
            for v in options or {m.group(0)}:
                if v == m.group(0):
                    return {text}
                out |= expand(text.replace(m.group(0), v, 1), depth + 1)
            return out

        for ds in dynamic:
            found = set().union(*(expand(v) for v in values.get(ds, set()))) if values.get(ds) else set()
            plain = {v for v in found if "$(" not in v and v}
            skills.update(plain)
            odd = sorted(v for v in found if "$(" in v)
            if not values.get(ds):
                warnings.append(f"'{tagger['name']}': dynamic skill {ds} is set by nothing on the way to it in this plan "
                                "(a CORE plan or a Data Connector may set it): its skills are not listed")
            elif odd:
                warnings.append(f"'{tagger['name']}': dynamic skill {ds} can be {', '.join(odd)}, which cannot be resolved "
                                "here: not listed")
    return sorted(skills, key=str.lower), warnings


def _header(d: Drawing, doc: dict, plan: dict, meta: dict | None, numbers: list[dict] | None,
            kind: str | None, legends: dict[tuple, str], blocks: dict[str, dict]) -> None:
    """Above the flow, clear of it: the plan's title; a frame "INTERACTION PLAN DEFINITION" with the header box
    (data sources, reporting group, outbound CLID), the phone numbers and the lists of groups and skills; and a
    frame "LEGEND" with the applet colours and the queue announcement legends (the reader ignores the colour
    samples inside a LEGEND frame)."""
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
    definition: list[list[Box]] = [[Box("\n".join(lines)).size()]]
    if numbers:
        column = [Box(f"{kind or 'TEST'} Vonage Account Numbers").size()]
        for n in numbers:
            rows = "\n".join(f"{k} | {v}" for k, v in (n.get("properties") or {}).items())
            column.append(Box(f"+{n['address']}" + (f" ({n['name']})" if n.get("name") else "")
                              + ("\nData Source | Value\n" + rows if rows else "")).size())
        definition.append(column)
    groups = {(g["DisplayId"], g["Name"]) for a in doc["applets"] if a["type"] == "ACD" for g in a["settings"].get("Groups") or []}
    if groups:
        definition.append([Box("List of Groups:\n" + "\n".join(f"{n} ({i})" for i, n in sorted(groups))).size()])
    skills, unresolved = needed_skills(doc, meta, numbers)
    d.gaps += unresolved
    if skills:
        definition.append([Box("List of Skills:\n" + "\n".join(skills)).size()])
    # The legend: one sample per colour the page uses, then the queue announcement legends.
    used = []
    for a in doc["applets"]:
        if a["type"] in COLOUR_OF and a["type"] not in used:
            used.append(a["type"])
    samples = [Box(KIND_NAMES.get(t, t), COLOUR_OF[t], w=1.9, h=0.5, role="sample") for t in used]
    if any(a["type"] == "Shim" for a in doc["applets"]):
        samples.append(Box("Applet jumped to in the CORE plan", visio.CORE_TARGET, w=1.9, h=0.5, role="sample"))
    legend_rows = []
    for names, number in sorted(legends.items(), key=lambda x: int(x[1])):
        row = [Box(number, visio.MARKER_FILL, w=0.3, h=0.3, role="marker")]
        row += [Box(f"Queue Announcements ({place})\nName: {n[len('zANN '):] if n.startswith('zANN ') else f'$({n})'}",
                    visio.MARKER_FILL).size()
                for place, n in zip(("First", "Second", "Third", "Subsequent"), names) if n]
        legend_rows.append(row)

    pad, title_h = 0.4, 0.8
    # The definition frame: its columns side by side.
    x, col_h = pad, 0.0
    placed: list[Box] = []
    for column in definition:
        y = title_h + 0.6
        width = max(b.w for b in column)
        for b in column:
            b.x, b.y = x + b.w / 2, y + b.h / 2
            placed.append(b)
            y += b.h + 0.3
        col_h = max(col_h, y)
        x += width + 0.6
    def_frame = Box("INTERACTION PLAN DEFINITION", None, x / 2, title_h + (col_h - title_h) / 2 + 0.1, x,
                    col_h - title_h + 0.2, role="frame")
    # The legend frame, to its right: the colour samples in rows of 4, then the queue announcement legends.
    lx0 = x + 1.0
    y = title_h + 0.6
    for i, s in enumerate(samples):
        s.x, s.y = lx0 + pad + (i % 4) * (s.w + 0.3) + s.w / 2, y + (i // 4) * (s.h + 0.3) + s.h / 2
    y += ((len(samples) + 3) // 4) * 0.8 + 0.2
    legend_w = 4 * (1.9 + 0.3) + pad
    if legend_rows:
        heading = Box("Queue announcements (the red number on an ACD):", None, role="text").size()
        heading.x, heading.y = lx0 + pad + heading.w / 2, y + heading.h / 2
        placed.append(heading)
        y += heading.h + 0.2
    for row in legend_rows:
        rx = lx0 + pad
        for b in row:
            b.x, b.y = rx + b.w / 2, y + b.h / 2
            placed.append(b)
            rx += b.w + 0.3
        legend_w = max(legend_w, rx - lx0)
        y += max(b.h for b in row) + 0.3
    legend_frame = Box("LEGEND", None, lx0 + legend_w / 2, title_h + (y - title_h) / 2 + 0.1, legend_w,
                       y - title_h + 0.2, role="frame")
    title = Box(plan["name"], None, 0, 0, role="title")
    title.w, title.h = max(4.0, len(plan["name"]) * 0.22), title_h
    title.x, title.y = title.w / 2, title_h / 2

    height = max(def_frame.y + def_frame.h / 2, legend_frame.y + legend_frame.h / 2)
    shift = height + 2.0
    for b in d.boxes:  # the flow moves down, 2 inches clear of the header
        b.y += shift
    for b in [def_frame, legend_frame]:
        d.add(b)  # first of the header: drawn behind what they frame (see page_xml)
    for b in [title, *placed, *samples]:
        d.add(b)
    d.width = max(d.width, lx0 + legend_w)
    d.height += shift


# --- the .vsdx ---

def _cell(name: str, value: float, formula: str | None = None) -> str:
    return f"<Cell N='{name}' V='{value:.4f}'" + (f" F='{formula}'" if formula else "") + "/>"


def _shape_xml(b: Box, page_h: float) -> str:
    """A rectangle with all its cells: Visio does not recompute a shape on opening a file, so the outline, text
    block and connection points are written with their values (not left to a stencil's)."""
    w, h, y = b.w, b.h, page_h - b.y
    frame = b.role == "frame"
    xml = (_cell("PinX", b.x) + _cell("PinY", y) + _cell("Width", w) + _cell("Height", h)
           + _cell("LocPinX", w / 2, "Width*0.5") + _cell("LocPinY", h / 2, "Height*0.5")
           + _cell("TxtPinX", w / 2, "Width*0.5") + _cell("TxtPinY", h / 2, "Height*0.5")
           + _cell("TxtWidth", w, "Width*1") + _cell("TxtHeight", h, "Height*1")
           + _cell("TxtLocPinX", w / 2, "TxtWidth*0.5") + _cell("TxtLocPinY", h / 2, "TxtHeight*0.5"))
    xml += f"<Cell N='VerticalAlign' V='{0 if frame else 1}'/>"
    if b.fill:
        xml += f"<Cell N='FillForegnd' V='{b.fill.upper()}'/><Cell N='FillPattern' V='1'/>"
    else:
        xml += "<Cell N='FillPattern' V='0'/>"
    if b.role == "start":
        xml += _cell("Rounding", h / 2)  # a pill: the flowchart terminator
    if b.role in ("title", "text"):
        xml += "<Cell N='LinePattern' V='0'/>"
    else:
        weight = 0.0278 if frame else 0.0104  # 2 pt frames, 0.75 pt shapes
        xml += f"<Cell N='LinePattern' V='1'/><Cell N='LineColor' V='#000000'/>" + _cell("LineWeight", weight)
    colour = "#FFFFFF" if b.fill in DARK else "#000000"
    size = {"title": 0.3333, "frame": 0.1944, "marker": 0.1111}.get(b.role, 0.1389 if b.role in ("applet", "sample")
                                                                     else 0.1111)
    bold = 1 if b.role in ("title", "frame", "applet", "start") else 0
    xml += (f"<Section N='Character'><Row IX='0'><Cell N='Color' V='{colour}'/><Cell N='Size' V='{size}'/>"
            f"<Cell N='Style' V='{bold}'/></Row></Section>")
    centre = b.role in ("applet", "sample", "marker", "title", "start")
    xml += f"<Section N='Paragraph'><Row IX='0'><Cell N='HorzAlign' V='{1 if centre else 0}'/></Row></Section>"
    xml += ("<Section N='Connection'>" + "".join(
        f"<Row T='Connection' IX='{i}'>" + _cell("X", px * w, f"Width*{px}") + _cell("Y", py * h, f"Height*{py}") + "</Row>"
        for i, (px, py) in enumerate(((0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5)))) + "</Section>")
    if b.diamond:
        corners = ((0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5), (0.5, 0))
        xml += ("<Section N='Geometry' IX='0'><Cell N='NoFill' V='0'/><Cell N='NoLine' V='0'/><Cell N='NoShow' V='0'/>"
                + "".join(f"<Row T='{'MoveTo' if i == 0 else 'LineTo'}' IX='{i + 1}'>" + _cell("X", px * w, f"Width*{px}")
                          + _cell("Y", py * h, f"Height*{py}") + "</Row>" for i, (px, py) in enumerate(corners))
                + "</Section>")
        return (f"<Shape ID='{b.id}' Type='Shape' LineStyle='3' FillStyle='3' TextStyle='3'>"
                f"{xml.replace(_cell('TxtWidth', w, 'Width*1'), _cell('TxtWidth', w * 0.62, 'Width*0.62'))}"
                f"<Text>{escape(b.text)}</Text></Shape>")
    xml += ("<Section N='Geometry' IX='0'><Cell N='NoFill' V='0'/><Cell N='NoLine' V='0'/><Cell N='NoShow' V='0'/>"
            "<Row T='MoveTo' IX='1'>" + _cell("X", 0, "Width*0") + _cell("Y", 0, "Height*0") + "</Row>"
            "<Row T='LineTo' IX='2'>" + _cell("X", w, "Width*1") + _cell("Y", 0, "Height*0") + "</Row>"
            "<Row T='LineTo' IX='3'>" + _cell("X", w, "Width*1") + _cell("Y", h, "Height*1") + "</Row>"
            "<Row T='LineTo' IX='4'>" + _cell("X", 0, "Width*0") + _cell("Y", h, "Height*1") + "</Row>"
            "<Row T='LineTo' IX='5'>" + _cell("X", 0, "Geometry1.X1") + _cell("Y", 0, "Geometry1.Y1") + "</Row>"
            "</Section>")
    return (f"<Shape ID='{b.id}' Type='Shape' LineStyle='3' FillStyle='3' TextStyle='3'>{xml}"
            f"<Text>{escape(b.text)}</Text></Shape>")


def _connector_xml(cid: int, a: Box, b: Box, label: str, page_h: float, conn_master: str) -> tuple[str, str]:
    """A dynamic connector glued to both shapes as Visio glues them (_WALKGLUE with a trigger on each shape),
    with its path: down from the source's bottom to the target's top, or round the right when going back up."""
    same_row = abs(b.y - a.y) < 0.01
    up = b.y < a.y and not same_row
    if same_row:  # side to side
        right = b.x > a.x
        bx, by = a.x + (a.w / 2 if right else -a.w / 2), page_h - a.y
        ex, ey = b.x + (-b.w / 2 if right else b.w / 2), page_h - b.y
    elif up:  # from the source's right side round to the target's right side
        bx, by = a.x + a.w / 2, page_h - a.y
        ex, ey = b.x + b.w / 2, page_h - b.y
    else:  # down: from the source's bottom along its level to above the target
        bx, by = a.x, page_h - (a.y + a.h / 2)
        ex, ey = b.x, page_h - (b.y - b.h / 2)
    w, h = ex - bx, ey - by
    if same_row:
        points = [(0, 0), (w, h)]
        label_x, label_y = w / 2, 0.12
    elif up:
        out = max(0.0, w) + 0.4 + (a.id % 6) * 0.1
        points = [(0, 0), (out, 0), (out, h), (w, h)]
        label_x, label_y = (out + w) / 2, h + 0.12
    else:
        level = (page_h - a.bus) - by if a.bus else h / 2
        level = max(min(level, -0.1), h + 0.3)  # between the two shapes
        points = [(0, 0), (0, level), (w, level), (w, h)]
        label_x, label_y = w, h + 0.2  # just above the target it leads to
    xml = (_cell("PinX", (bx + ex) / 2) + _cell("PinY", (by + ey) / 2)
           + _cell("Width", w, "GUARD(EndX-BeginX)") + _cell("Height", h, "GUARD(EndY-BeginY)")
           + _cell("LocPinX", w / 2, "GUARD(Width*0.5)") + _cell("LocPinY", h / 2, "GUARD(Height*0.5)")
           + _cell("BeginX", bx, "_WALKGLUE(BegTrigger,EndTrigger,WalkPreference)")
           + _cell("BeginY", by, "_WALKGLUE(BegTrigger,EndTrigger,WalkPreference)")
           + _cell("EndX", ex, "_WALKGLUE(EndTrigger,BegTrigger,WalkPreference)")
           + _cell("EndY", ey, "_WALKGLUE(EndTrigger,BegTrigger,WalkPreference)")
           + f"<Cell N='BegTrigger' V='2' F='_XFTRIGGER(Sheet.{a.id}!EventXFMod)'/>"
           + f"<Cell N='EndTrigger' V='2' F='_XFTRIGGER(Sheet.{b.id}!EventXFMod)'/>"
           + "<Cell N='EndArrow' V='4'/><Cell N='ShapeRouteStyle' V='1'/>"
           + _cell("TxtPinX", label_x, "SETATREF(Controls.TextPosition)")
           + _cell("TxtPinY", label_y, "SETATREF(Controls.TextPosition.Y)")
           + "<Section N='Character'><Row IX='0'><Cell N='Size' V='0.1111'/></Row></Section>"
           + "<Section N='Control'><Row N='TextPosition'>" + _cell("X", label_x) + _cell("Y", label_y) + "</Row></Section>"
           + "<Section N='Geometry' IX='0'>" + "".join(
               f"<Row T='{'MoveTo' if i == 0 else 'LineTo'}' IX='{i + 1}'>" + _cell("X", px) + _cell("Y", py) + "</Row>"
               for i, (px, py) in enumerate(points)) + "</Section>")
    shape = f"<Shape ID='{cid}' Type='Shape' Master='{conn_master}'>{xml}<Text>{escape(label)}</Text></Shape>"
    connects = (f"<Connect FromSheet='{cid}' FromCell='BeginX' FromPart='9' ToSheet='{a.id}' ToCell='PinX' ToPart='3'/>"
                f"<Connect FromSheet='{cid}' FromCell='EndX' FromPart='12' ToSheet='{b.id}' ToCell='PinX' ToPart='3'/>")
    return shape, connects


def page_xml(d: Drawing, rect_master: str, conn_master: str) -> str:
    page_h = d.height + 1.0
    by_id = {b.id: b for b in d.boxes}
    frames = [b for b in d.boxes if b.role == "frame"]  # behind everything
    shapes = [_shape_xml(b, page_h) for b in frames + [b for b in d.boxes if b.role != "frame"]]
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
    names = [n for p in pages.findall("v:Page", visio.NS) for n in (p.get("Name"), p.get("NameU")) if n]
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
            "ACD": [k for k, v in visio_plan.ACD_DEFAULTS.items() if k != "MusicDuration"],
            "SkillTagger": ["Skills", "DynamicSkills"], "ScheduleRouter": ["Schedule"],
            "DataRetriever": ["CrmCreationViewModel", "Action", "CrmRetrievalViewModel"], "DataRouter": ["RoutingRules"],
            "CallDivert": ["DeliveryNumbers", "DistributionType", "NoAnswerTimeout", "GroupTimeout", "RetryAgents",
                           "WhisperOption"],
            "Priority": ["Priority"], "CallRecording": ["Function", "DelayTransfer"], "LoopCounter": ["MaximumLoopCount"],
            "Callback": ["CallbackNumberProperty", "PresentedNumberProperty", "CallbackInitialPlan", "CallbackInitialApplet"],
            "BotConnector": ["Provider", "AgentForce_PstnNumber", "AgentForce_BotName", "AgentForce_SipSupport",
                             "AgentForce_InteractionPlanDataSourceName", "AgentForce_AgentIdDataSourceName"],
            "DigitStringCollection": ["InitialTextToSpeak", "MaxDigitCount", "DataSource", "TimeoutCount", "ConfirmInput",
                                      "PlaybackTextToSpeak", "ConfirmationTextToSpeak"],
            "DialInConfig": ["SelectedConfiguration", *(f"AltText.{i}" for i in range(10))]}


def _comparable(v):
    """A setting as the round trip compares it: no value and an empty list alike; the fields a Data Connector
    sets in any order (VCC stores them sorted)."""
    if v is None or v == []:
        return []
    if isinstance(v, dict) and isinstance(v.get("CrmObjectParameters"), list):
        return {**v, "CrmObjectParameters": sorted(v["CrmObjectParameters"], key=lambda p: str(p.get("CrmField")))}
    return v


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
        def days(x: dict) -> list:
            return sorted((c.get("date"), tuple(p["target"] for p in ((x.get("dayDefinitions") or {}).get(
                c.get("dayDefinition")) or {}).get("periods") or [])) for c in x.get("customDays") or [] if c.get("enabled", True))
        if days(s) != days(b):
            diffs.append(f"schedule '{s['name']}' special days: {days(s)} are read back as {days(b)}")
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
        if b.get("createOnly"):
            continue  # created empty: its settings are not in the drawing (listed in the gaps)
        for k in COMPARED.get(a["type"], []):
            x, y = _comparable(a["settings"].get(k)), _comparable(b["settings"].get(k))
            if json.dumps(x, sort_keys=True) != json.dumps(y, sort_keys=True):
                diffs.append(f"'{a['name']}' setting {k}: {json.dumps(x, ensure_ascii=False)[:120]} is read back as "
                             f"{json.dumps(y, ensure_ascii=False)[:120]}")
    names = {visio.applet_name(a["name"]) for a in doc["applets"]}
    diffs += [f"'{n}' is read back but is not in the plan" for n in back if n not in names]
    return diffs
