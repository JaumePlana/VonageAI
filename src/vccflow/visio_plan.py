"""Turn a Visio design page (visio.page_applets) into a vccflow plan (vccflow.plan/1) that import-plan
can create, plus what the design says outside the applets: the plan's data sources, its phone numbers,
groups and skills; and the list of settings the design does not give (to complete in the portal).

The drawing conventions are Viessmann's (user, 2026-11-30; see PROGRESS.md). The settings a design does
not state take the values Viessmann's live plans use (BE Hotline Voice and CH Service B2C Voice in
Viessmann-test, read 2026-11-30): every such choice is listed in Design.notes, every missing one in
Design.todo. Nothing here talks to VCC.
"""

from __future__ import annotations

import copy
import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path
from datetime import date

from vccflow import export
from vccflow.names import find as find_name
from vccflow.visio import Applet, Page, Shape, applet_name, loose_boxes

COUNTRY_TIMEZONES = {"FR": "Europe/Paris", "BE": "Europe/Brussels", "LU": "Europe/Luxembourg",
                     "NL": "Europe/Amsterdam", "CH": "Europe/Zurich", "AT": "Europe/Vienna", "DE": "Europe/Berlin",
                     "UK": "Europe/London", "GB": "Europe/London", "IT": "Europe/Rome", "ES": "Europe/Madrid"}
# Data sources VCC sets itself on every call: never "missing".
SYSTEM_DATA_SOURCES = {"callguid"}
ALL_DAY = ("00:00:00.0000000", "23:59:59.9999999")
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DAY_ABBR = {"mo": 0, "tu": 1, "di": 1, "we": 2, "mi": 2, "th": 3, "do": 3, "fr": 4, "sa": 5, "su": 6, "so": 6}
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                      "nov", "dec"), 1)}

# What every ACD of BE Hotline Voice has (Viessmann-test): the values used where a design says nothing.
# The ACDs of LU, NL and the five CH plans have the same values (checked 2026-11-30, 70 ACDs; confirmed by
# the user), all with the same music file and, except NL, the same ringing announcement (audio a design
# cannot give: warned about).
# MusicDuration is the music file's length: 0 without one (VCC saved 0 for 73, JPlana 2026-11-30).
ACD_DEFAULTS = {
    "CallRouterAlgorithm": "1", "AgentTiebreakAlgorithm": "0", "MaxEstimatedWaitPeriod": "", "AgePerMinute": "1",
    "MaxQueueLength": "", "BreakoutAvailable": "0", "MusicDuration": "0", "NoAnswerTimeoutAsSeconds": "30",
    "QueueTimeoutAsSeconds": "", "WhisperOption": "", "WrapupTimeAsSeconds": "3600", "PreferLastHandlingAgent": False,
    "PlayTargetAnswerTime": False, "PlayRecentAnswerTime": False, "PlayTargetAnswerTimeWhenRecentUnavailable": False,
    "ShouldPlayQueuePosition": False, "UnlimitedQueueLength": True, "BreakoutReenter": False,
    "SalesforceTransfer": False, "Announcement1Dynamic": "", "Announcement2Dynamic": "", "Announcement3Dynamic": "",
    "SubsequentAnnouncementDynamic": "", "MusicFileDynamic": "", "WhisperAnnouncementDynamic": "",
    "ObjectPopDataSource": "", "PostUnexpectedPresenceState": "Missed Work", "PostWrapPresenceState": "", "Groups": [],
    "SalesForceDialledNumber": "", "FlowDevName": "", "FallBackQueue": "", "FlowInputParameters": []}
# "Breakout available" (BreakoutAvailable: "0" Always, "1" First Retry, "2" Second Retry, "3" Third Retry),
# from the voluntary breakout connectors ("Voluntary Breakout, key 1, second retry"; user, 2026-12-01).
BREAKOUT_AVAILABLE = {"always": "0", "first retry": "1", "second retry": "2", "third retry": "3"}
BREAKOUT_WORDING = {v: k.capitalize() for k, v in BREAKOUT_AVAILABLE.items()}
ACD_ANNOUNCEMENTS = ("Announcement1Dynamic", "Announcement2Dynamic", "Announcement3Dynamic",
                     "SubsequentAnnouncementDynamic")
MENU_DEFAULTS = {"MessageChoices": None, "Timeout": 5, "MessageTimeout": None, "TimeoutCount": 3,
                 "TimeoutCountDescription": "3", "AudioFileName": "", "TextToSpeak": "", "Text": None, "Voice": None,
                 "VoiceDataSource": None, "AudioFileNames": [""], "AnnouncementMedia": None,
                 "AnnouncementType": "ExternalFile", "AnnouncementDataSource": None, "BargeIn": True,
                 "IsDynamicVoice": False, "ResendMenu": False}
ANNOUNCER_DEFAULTS = {"DataSource": None, "AnnouncementType": "ExternalFile", "Voice": None, "Text": None,
                      "BargeIn": None, "RelativeDayOfWeek": False, "AnnouncementMedia": None,
                      "TemplateMessageFormat": 0, "From": None, "TemplateKey": None, "TemplateName": None}
DC_UPDATE_DEFAULTS = {
    "DataProvider": "Salesforce", "Action": "UpdateSalesforceObject", "IvrSlot": [], "IvrSlotsRequired": [],
    "CommandsWithIvrSlot": "[]",
    "CrmRetrievalViewModel": {"MatchBy": "", "MatchDataSource": None, "FieldToMatch": None, "MaxRecords": None,
                              "UseRawSoql": False, "Soql": None},
    "VgipGetDataViewModel": {"RetrievedDataPoppable": False, "SkipDelayEnabled": False, "SkipDelay": False,
                             "ExpertModeEnabled": False, "ExpertMode": False, "Protocol": None, "Query": None},
    "VgipCreateDataViewModel": {"CreatedDataPoppable": False},
    "ScvOmniFlowViewModel": {"DialedNumber": None, "FlowDevName": None, "FallBackQueue": None, "DataSource": None,
                             "AgentDataSource": None, "AdditionalInputParameters": {}}}
VA_DEFAULTS = {"VonageStudioRegion": "", "InteractionType": "Call", "VaiResultParameterName": "VIRTUAL_AGENT_RESULT"}

ROW_SEPARATOR = re.compile(r"\s+\|\s*|\s*\|\s+")  # "Key | Value"; "VoiceCall|Id" has no spaces: a name
TABLE_HEADER = re.compile(r"^data ?source(\s*\|\s*value|s)$", re.I)  # "Data Source | Value" or "Data Sources"
PROPERTY_LINE = re.compile(r"^([^=|]+?)\s+[=|]\s+(.+)$")
DATA_SOURCE = re.compile(r"^\$\(([^()]+)\)$")
GROUP_TEXT = re.compile(r"^(.+?)\s*\((\d+)\)$")
NUMBER_BOX = re.compile(r"^\+?(\d{6,})\b(?:\s*\((.*)\))?")
QUEUE_LEGEND = re.compile(r"Queue Announcements(?:\s*\((First|Second|Third|Subsequent)\))?\s+Name:\s*(\S+)", re.I)
LEGEND_SLOTS = ("first", "second", "third", "subsequent")
TIME_RANGE = re.compile(r"(\d{1,2})[:.](\d{2})\s*-\s*(\d{1,2})[:.](\d{2})")
DAY_SPEC = re.compile(r"^([A-Za-z]{2})[a-z]*\.?(?:\s*-\s*([A-Za-z]{2})[a-z]*\.?)?\s*\.?:\s*(.*)$")
HOLIDAY_HEADER = re.compile(r"^(?:Bank )?Holidays(?:\s+(\d{4}))?\s*:?$", re.I)
# "25 Dec 2026: Christmas Day", "1 Jan 2027: New Year (yearly)", "25 Dec (Fri): Christmas Day" (the header's
# year), "24.12 (12:00 - 0:00)".
HOLIDAY_DAY = re.compile(r"^(\d{1,2})[ .](?:([A-Za-z]{3})[a-z]*\.?|(\d{1,2})\.?)(?:\s*(\d{4}))?\s*(?:\(([^)]*)\))?"
                         r"\s*:?\s*(.*)$")


@dataclass
class Design:
    page: str
    plan_name: str
    properties: dict[str, str]  # the plan's data sources (interactionProperties)
    doc: dict  # vccflow.plan/1, for import-plan
    skills: list[str] = field(default_factory=list)  # "List of Skills": skills the plan needs
    groups: list[dict] = field(default_factory=list)  # [{"groupDisplayId", "groupName"}]
    numbers: list[dict] = field(default_factory=list)  # [{"address", "label", "account", "properties"}]
    todo: list[str] = field(default_factory=list)  # what the design does not give: to set in the portal
    notes: list[str] = field(default_factory=list)  # how the design was read where it is not explicit
    reporting_group: str | None = None  # the plan's; see reporting_group()


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.split("\n") if line.strip()]


def _clean(v: str) -> str:
    return re.sub(r"\s+", " ", v).strip()


# A value written as one of these is set empty ("CaseDetails_ExternalRoutingKey | empty variable", FR 2026-12-09;
# "<empty>" or "<blank>" mean a blank value, never that text: user, 2026-12-14).
EMPTY_VALUES = ("<empty>", "<blank>", "empty variable")


def _value(v: str) -> str:
    """A value as written in a design: "<empty>", "<blank>" or "empty variable" is the empty value."""
    return "" if v.strip().lower() in EMPTY_VALUES else v.strip()


def table_rows(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """The rows of a "Data Source | Value" box, and its lines that are not rows."""
    rows, other = [], []
    lines = _lines(text)
    if not lines or not TABLE_HEADER.match(lines[0]):
        return [], lines
    for line in lines[1:]:
        parts = ROW_SEPARATOR.split(line, maxsplit=1)
        if len(parts) == 2 and parts[0]:
            value = _clean(parts[1])
            rows.append((_clean(parts[0]), "" if value.lower() in EMPTY_VALUES else value))
        else:
            other.append(line)
    return rows, other


def _substitute(value: str, properties: dict[str, str]) -> str:
    return re.sub(r"\$\(([^()]+)\)", lambda m: properties.get(m.group(1), m.group(0)), value)


# --- the page's own boxes ---

def read_header(boxes: list[Shape], page_name: str) -> tuple[str, dict[str, str], list[str], list[str]]:
    """The plan's name and data sources from the box listing "DataSource in Interaction Plan:"; with the
    lines that need a person (per-team values, outbound CLID) and notes."""
    header = next((b for b in boxes if re.search(r"DataSource in Interaction Plan", b.text, re.I)), None)
    if header is None:
        return page_name, {}, [f"no box lists the plan's data sources (\"DataSource in Interaction Plan:\"): "
                               f"the plan is named after the page, '{page_name}'"], []
    name, props, todo, notes = page_name, {}, [], []
    lines = _lines(header.text)
    start = next(i for i, l in enumerate(lines) if re.search(r"DataSource in Interaction Plan", l, re.I)) + 1
    for line in lines[start:]:
        if re.match(r"^Interaction Plan OB CLID\s*:", line, re.I):
            todo.append(f"outbound CLID of the plan: the design says '{line.split(':', 1)[1].strip()}' "
                        "(setting it through the API is not recorded)")
            continue
        m = PROPERTY_LINE.match(line)
        if not m:
            break
        key, value = _clean(re.sub(r"\(.*?\)", "", m.group(1))), _clean(m.group(2))
        if key.lower() == "interaction plan":
            name = value
        elif key.lower() == "reporting group":
            continue  # read by reporting_group()
        elif key.lower().startswith("outbound clid"):
            todo.append(f"outbound CLID numbers: {value}")
        elif re.search(r"\(for [^)]*\)", value):
            # Information for the reader, set elsewhere (user, 2026-11-30: InputChannel is set by Salesforce).
            notes.append(f"data source {key} has a value per team ({value}): information only, not set")
        else:
            # "InputChannel = FR_ServicePartnerhotline (RoutingCountry = FR)": a data source given in brackets
            for k, v in re.findall(r"\(\s*([A-Za-z_][\w ]*?)\s*=\s*([^()]+?)\s*\)", value):
                props.setdefault(_clean(k), _clean(v))
            props[key] = _clean(re.sub(r"\(\s*[A-Za-z_][\w ]*?\s*=\s*[^()]+?\s*\)", "", value)) or value
    return name, props, todo, notes


def reporting_group(page: Page, design: Design, applets: list[dict] = ()) -> str | None:
    """The plan's reporting group: a line "Reporting Group: X" (or "= X") anywhere on the page; else, by default,
    "<RoutingCountry> Hotline Voice" (user, 2026-12-01; as the live BE, LU and NL plans). Without a header, the
    RoutingCountry an applet sets to a fixed value counts (the transfer plans' "Set Transfer Parameters";
    user, 2026-12-04: all French transfer plans are in "FR Hotline Voice")."""
    for s in page.shapes.values():
        for line in _lines(s.text):
            m = re.match(r"^Reporting Group\s*[:=|]\s*(.+)$", line, re.I)
            if m:
                design.notes.append(f"reporting group of the plan: '{_clean(m.group(1))}', from the design")
                return _clean(m.group(1))
    country = design.properties.get("RoutingCountry")
    if not country:
        set_to = {d.get("Value") for a in applets if a.get("type") == "SetDataSource"
                  for d in a["settings"].get("DataSources", []) if d.get("Key") == "RoutingCountry"}
        if len(set_to) == 1 and "$(" not in (only := next(iter(set_to))) and only:
            country = only
    if not country:
        design.todo.append("reporting group of the plan: not in the design, and no RoutingCountry to name it after")
        return None
    design.notes.append(f"reporting group of the plan: '{country} Hotline Voice', the default (none in the design)")
    return f"{country} Hotline Voice"


def audio_files(design: Design) -> dict[str, list[tuple[str, str]]]:
    """The audio files the plan announces from: data source -> [(file path in the Library Manager, how)].

    A Set Data Source value ending in ".wav" is a file path ("$(zANN Path)AnnouncerHolidays.wav"); its
    $(...) are filled in with the values the design sets those data sources to (the plan's and the numbers'
    included; a data source with several values gives one path each, "how" naming the value). Values that
    are themselves built from data sources ("$(RoutingCountry)/FR/") are filled in first."""
    values: dict[str, set[str]] = {}
    for a in design.doc["applets"]:
        if a["type"] == "SetDataSource":
            for d in a["settings"].get("DataSources") or []:
                values.setdefault(d["Key"], set()).add(d["Value"])
    for k, v in design.properties.items():
        values.setdefault(k, set()).add(v)
    for n in design.numbers:
        for k, v in n["properties"].items():
            values.setdefault(k, set()).add(v)

    def expand(text: str, depth: int = 0) -> list[tuple[str, str]]:
        m = re.search(r"\$\(([^()]+)\)", text)
        if not m or depth > 5:
            return [(text, "")]
        name = m.group(1)
        # A value built from the data source itself ("$(RoutingCountry) $(Team)" for Team) is left out.
        options = sorted(v for v in values.get(name, ()) if f"$({name})" not in v)
        if not options:
            return [(text, "")]
        out = []
        for v in options:
            for result, how in expand(text.replace(m.group(0), v, 1), depth + 1):
                plain = "$(" not in v
                tag = f"{name} = {v}" if plain and len(options) > 1 else ""
                out.append((result, ", ".join(x for x in (tag, how) if x)))
        return out

    files: dict[str, list[tuple[str, str]]] = {}
    for key, vs in sorted(values.items()):
        for v in sorted(vs):
            if v.lower().endswith(".wav"):
                files.setdefault(key, []).extend(expand(v))
    return files


def check_audio_library(design: Design, library: set[str]) -> list[str]:
    """Warn about each audio file the plan announces from (audio_files) that the account's Library Manager
    lacks (paths compared without letter case). Returns the warnings, also added to design.todo."""
    have = {p.lower() for p in library}
    warnings = []
    for key, paths in audio_files(design).items():
        for path, how in paths:
            if "$(" in path:
                warnings.append(f"data source '{key}' names audio file '{path}', which cannot be checked: a data source "
                                "in it has no value in the design")
            elif path.lower() not in have:
                warnings.append(f"data source '{key}' names audio file '{path}'" + (f" ({how})" if how else "")
                                + ", which is not in the Library Manager")
    design.todo.extend(warnings)
    n = sum(len(p) for p in audio_files(design).values())
    design.notes.append(f"Library Manager: {n - len(warnings)} of {n} audio files the plan names are there")
    return warnings


def read_numbers(boxes: list[Shape]) -> list[dict]:
    """Phone number boxes: "+33387291981 (Hotline)" over a "Data Source | Value" table. A number under a
    "TEST ..." or "PROD ..." column heading belongs to that account."""
    columns = [(b, "test" if b.text.upper().startswith("TEST") else "prod") for b in boxes
               if re.match(r"^(TEST|PROD)\b", b.text, re.I)]
    out = []
    for b in boxes:
        lines = _lines(b.text)
        m = NUMBER_BOX.match(lines[0])
        if not m or len(lines) < 2:
            continue
        rows, _ = table_rows("\n".join(lines[1:]))
        account = min(columns, key=lambda c: abs(c[0].x - b.x))[1] if columns else None
        out.append({"address": m.group(1), "label": m.group(2) or "", "account": account,
                    "properties": dict(rows)})
    return sorted(out, key=lambda n: (n["account"] or "", n["address"]))


def read_list(boxes: list[Shape], title: str) -> list[str]:
    box = next((b for b in boxes if _lines(b.text)[0].lower().startswith(title.lower())), None)
    return _lines(box.text)[1:] if box else []


def queue_legends(page: Page, applets: list[Applet]) -> dict[str, list[str]]:
    """Marker number -> the queue announcement names its legend gives, first to subsequent ("" for none;
    "Music only": none). A legend is the boxes nearest to a marker that sits on no applet. A name given its
    place ("Queue Announcements (Second)") takes it; the others follow by name (WaitingQueue2a, 2b...)."""
    from vccflow.visio import is_marker
    taken = {b.id for a in applets for b in a.boxes}
    markers = [s for s in page.shapes.values() if is_marker(s) and s.id not in taken]
    legends: dict[str, list[str]] = {m.text: [] for m in markers}
    if not markers:
        return legends
    found: dict[str, list[tuple[str | None, str]]] = {m.text: [] for m in markers}
    for s in page.shapes.values():
        hit = QUEUE_LEGEND.search(s.text)
        if hit and s.id not in taken:
            nearest = min(markers, key=lambda m: abs(m.x - s.x) + abs(m.y - s.y))
            found[nearest.text].append((hit.group(1), hit.group(2)))
    for k, items in found.items():
        slots = ["", "", "", ""]
        for place, name in items:
            if place:
                slots[LEGEND_SLOTS.index(place.lower())] = name
        rest = iter(sorted(name for place, name in items if not place))
        legends[k] = [s or next(rest, "") for s in slots] if items else []
        legends[k] = legends[k][:max((i + 1 for i, s in enumerate(legends[k]) if s), default=0)]
    return legends


# --- applets ---

class _Context:
    def __init__(self, design: Design, applets: list[Applet], legends: dict[str, list[str]], holidays: list[str]):
        self.design, self.applets, self.legends, self.holidays = design, applets, legends, holidays
        self.schedules: list[dict] = []
        self.create_only: dict[str, str] = {}  # applet -> why it is created empty and not saved
        self.extra: list[dict] = []
        self.va_mappings: dict[str, tuple[list, list]] = {}  # VA -> its mappings (to the VA, back), not saved  # applets the design implies but does not draw (failure Set Data Sources)

    def todo(self, applet: Applet, text: str) -> None:
        self.design.todo.append(f"'{applet.name}': {text}")

    def note(self, applet: Applet, text: str) -> None:
        self.design.notes.append(f"'{applet.name}': {text}")


def _single_next(ctx: _Context, a: Applet, key: str = "NextApplet") -> dict:
    if not a.next:
        return {}
    if len({t for _, t in a.next}) > 1:
        ctx.todo(a, f"{len(a.next)} connectors where one is expected; {key} goes to '{a.next[0][1]}'")
    return {key: a.next[0][1]}


def set_data_source(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    rows = []
    for d in a.details:
        r, other = table_rows(d)
        rows += r
        if r and other:
            ctx.note(a, f"lines of its table that are not a data source and value, ignored: {' '.join(other)}")
    if not rows and a.name.startswith("Set Failure "):
        # The whole name: data source names have no 50-character limit ("Set Failure Menu IVR for Dispatching
        # Closed Callback" sets "Failure Menu IVR for Dispatching Closed Callback", FR live 2026-12-14).
        rows = [(applet_name(a.shape.text, cut=False)[len("Set "):], "True")]
        ctx.note(a, f"no box: sets '{rows[0][0]}' to True, as the live plans' \"Set Failure\" applets do")
    elif not rows:
        ctx.todo(a, "no box gives the data sources it sets: saved without any")
    return {"DataSources": [{"Key": k, "Value": v} for k, v in rows]}, _single_next(ctx, a)


def _announcement(ctx: _Context, a: Applet) -> tuple[str | None, str | None]:
    """(announcement type as written, data source) from a box "Announcement Type: Dynamic / Announce From:"."""
    text = "\n".join(a.details)
    kind = re.search(r"Announcement Type:\s*(\w+)", text, re.I)
    kind = kind.group(1) if kind else ("Uploaded" if re.search(r"Uploaded", text, re.I) else None)
    source = None
    for line in _lines(text):
        m = re.match(r"^Announce From:\s*(.+)$", line, re.I)
        if not m:
            continue
        ds = DATA_SOURCE.match(m.group(1).strip())
        if ds:
            source = ds.group(1)
            break
        file = re.search(r"([A-Za-z0-9_]+)\.wav$", m.group(1).strip())
        if file and source is None:
            source = f"zANN {file.group(1)}"
            ctx.note(a, f"announces from a file path, '{m.group(1).strip()}': data source '{source}' is used, as "
                        "the live plans name them")
    return kind, source


def _tts(a: Applet) -> dict | None:
    """"Announcement Type: TTS" with "Text: ..." and "Voice: ...": a text to speech announcement."""
    f = _fields(_lines("\n".join(a.details)))
    if f.get("announcement type", "").lower() not in ("tts", "text to speech", "text"):
        return None
    return {"AnnouncementType": "Text", "Text": f.get("text", ""), "Voice": f.get("voice") or None}


BARGE_IN = re.compile(r"^(?:Enable\s+)?Barge[- ]?In\s*:\s*(yes|no|true|false|on|off)\b", re.I)


def _barge_in(a: Applet) -> bool | None:
    """"Enable Barge-In: yes|no" in the applet's boxes (FR design, 2026-12-14), None if not given."""
    for line in _lines("\n".join(a.details)):
        m = BARGE_IN.match(line)
        if m:
            return m.group(1).lower() in ("yes", "true", "on")
    return None


def announcer(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    kind, source = _announcement(ctx, a)
    settings = copy.deepcopy(ANNOUNCER_DEFAULTS)
    tts = _tts(a)
    if _barge_in(a) is not None:
        settings["BargeIn"] = _barge_in(a)
    if tts:
        settings.update(tts, BargeIn=True if _barge_in(a) is None else _barge_in(a))
    elif (kind or "").lower() == "dynamic" and source:
        settings["DataSource"] = source
    else:  # VCC refuses an uploaded-audio announcer without its file ("'Audio file' field is required.")
        ctx.create_only[a.name] = f"announcement type {kind or 'not given'}: its audio is not in the design; upload it"
    nxt = {}
    for label, target in a.next:
        if label.lower() in ("failure", "fail"):
            nxt["NextAppletFail"] = target
        else:
            nxt.setdefault("NextAppletSuccess", target)
    if "NextAppletSuccess" in nxt:
        nxt.setdefault("NextAppletFail", nxt["NextAppletSuccess"])
    return settings, nxt


def menu(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    kind, source = _announcement(ctx, a)
    settings = copy.deepcopy(MENU_DEFAULTS)
    tts = _tts(a)
    if tts:
        settings.update(tts)
    elif (kind or "").lower() == "dynamic" and source:
        settings["AnnouncementDataSource"] = source
    else:  # as an Announcer: VCC needs the uploaded file
        ctx.create_only[a.name] = f"announcement type {kind or 'not given'}: its audio is not in the design; upload it"
    if _barge_in(a) is not None:
        settings["BargeIn"] = _barge_in(a)
    replays = re.search(r"Number of Replays:\s*(\d+)", "\n".join(a.details), re.I)
    if replays:
        settings["TimeoutCount"] = int(replays.group(1))
        settings["TimeoutCountDescription"] = replays.group(1)
    else:
        ctx.note(a, "no number of replays: 3, as the live plans have")
    nxt = {}
    for label, target in a.next:
        key = label.strip()
        if re.fullmatch(r"[0-9*#]", key):
            nxt[f"Choices.{key}"] = target
        elif re.fullmatch(r"no input|timeout", key, re.I):
            nxt["TimeoutApplet"] = target
        elif re.fullmatch(r"failure|invalid( input)?", key, re.I):
            nxt["FailureApplet"] = target
        else:
            ctx.todo(a, f"connector '{label}' to '{target}' is not a key, No Input or Failure: not set")
    if "FailureApplet" not in nxt and "TimeoutApplet" in nxt:
        nxt["FailureApplet"] = _menu_failure(ctx, a, nxt["TimeoutApplet"])
    elif "FailureApplet" not in nxt:
        ctx.todo(a, "no failure (invalid key) applet and no No Input applet in the design")
    return settings, nxt


def _menu_failure(ctx: _Context, a: Applet, no_input: str) -> str:
    """A menu without failure connector (user, 2026-11-30): an added Set Data Source "Set Failure <menu>"
    setting "Failure <menu>" = True, then on to the No Input applet; when that applet is a Set Data Source
    setting "Option Selected" (= False), the failure applet sets it too and goes where that one goes."""
    name = applet_name(f"Set Failure {a.name}")
    if name in {x.name for x in ctx.applets} | {e["name"] for e in ctx.extra}:
        ctx.note(a, f"no failure connector in the design: its failure applet is '{name}'")
        return name
    rows = [{"Key": f"Failure {a.name}", "Value": "True"}]
    target = no_input
    sds = next((x for x in ctx.applets if x.name == no_input and x.type == "SetDataSource"), None)
    if sds is not None:
        option = [(k, v) for d in sds.details for k, v in table_rows(d)[0] if k.lower() == "option selected"]
        if option:
            rows += [{"Key": k, "Value": v} for k, v in option]
            target = sds.next[0][1] if sds.next else no_input
    ctx.extra.append({"name": name, "kind": "Set Data Source", "type": "SetDataSource",
                      "settings": {"DataSources": rows}, "next": {"NextApplet": target}})
    ctx.note(a, f"no failure applet in the design: '{name}' is added, setting "
                f"{', '.join(r['Key'] + ' = ' + r['Value'] for r in rows)}, then on to '{target}'")
    return name


def _sds_values(ctx: _Context) -> dict[str, set[str]]:
    """Data source -> the values the design sets it to (plan and number boxes included), $(...) of the plan's
    data sources filled in."""
    props = ctx.design.properties
    values: dict[str, set[str]] = {}
    for a in ctx.applets:
        if a.type == "SetDataSource":
            for d in a.details:
                for k, v in table_rows(d)[0]:
                    values.setdefault(k, set()).add(_substitute(v, props))
    for k, v in props.items():
        values.setdefault(k, set()).add(v)
    for n in ctx.design.numbers:
        for k, v in n["properties"].items():
            values.setdefault(k, set()).add(v)
    # A value built from data sources ("FR $(Team)", from "Team | $(RoutingCountry) $(Team)"): with their
    # plain values filled in ("FR Service", ...).
    plain = {k: {v for v in vs if "$(" not in v} for k, vs in values.items()}
    for k, vs in values.items():
        for v in [v for v in vs if "$(" in v]:
            names = re.findall(r"\$\(([^()]+)\)", v)
            if len(names) == 1 and plain.get(names[0]):
                vs.discard(v)
                vs.update(v.replace(f"$({names[0]})", x) for x in plain[names[0]])
    return values


DATA_TYPES = {"text": 0, "number": 1, "decimal": 2, "true/false": 3, "date": 4}


def _numbered_rules(ctx: _Context, a: Applet) -> tuple[dict, dict] | None:
    """A box "Rules:" with one rule per line, "1. <data source> | <operator> | <value> | <type>" (type: text,
    number, decimal, true/false, date; "<none>" for no value), and connectors labelled by rule number and
    "Default": for routers whose rules are not one data source compared to values."""
    lines = _lines("\n".join(a.details))
    if not lines or lines[0].lower() != "rules:":
        return None
    rules = []
    for line in lines[1:]:
        m = re.match(r"^(\d+)\.\s*(.*)$", line)
        parts = [p.strip() for p in m.group(2).split(" | ")] if m else []
        if len(parts) != 4 or parts[3].lower() not in DATA_TYPES:
            ctx.todo(a, f"rule line '{line}' is not \"N. data source | operator | value | type\": ignored")
            continue
        source, operator, value, kind = parts
        data_type = DATA_TYPES[kind.lower()]
        value = None if value == "<none>" else _value(value)
        if data_type == 3:
            rules.append({"LeftHandDataSource": source, "RightHandFixedValue": None, "RightHandFixedBooleanValue": value,
                          "DataType": 3, "OperatorType": operator})
        else:
            rules.append({"LeftHandDataSource": source, "RightHandFixedValue": value, "RightHandFixedBooleanValue": None,
                          "DataType": data_type, "OperatorType": operator})
    nxt = {}
    for label, target in a.next:
        if label.strip().lower() == "default":
            nxt["DefaultApplet"] = target
        elif label.strip().isdigit() and 1 <= int(label) <= len(rules):
            nxt[f"RoutingRules.{int(label) - 1}"] = target
        else:
            ctx.todo(a, f"connector '{label}' to '{target}' is not a rule number or Default: not set")
    return {"RoutingRules": rules}, nxt


OPERATORS = ("equals", "contains", "starts with", "ends with")
# Rules without a value (user, 2026-12-14: "Data Source: / CaseNumber / Is null / Equals: / <empty>").
UNARY = ("is null", "is not null")
UNARY_LINE = re.compile(r"^(is not null|is null)$", re.I)


def _unary_rules(text: str) -> list[tuple[str, str, bool]]:
    """(data source, operator, before the values) of a router box's "Is null" lines: each applies to the data
    source named on the line before it."""
    lines = _lines(text)
    head = next((i for i, l in enumerate(lines) if re.match(r"^Data Source:", l, re.I)), None)
    if head is None:
        return []
    out, source, seen_values = [], None, False
    for line in lines[head:]:
        bare = re.sub(r"^Data Source:\s*", "", line, flags=re.I).strip().rstrip(",")
        if UNARY_LINE.match(bare):
            if source:
                out.append((source, bare.lower(), not seen_values))
        elif re.fullmatch(rf"(?:.*?\s)?({'|'.join(OPERATORS)})\s*:\s*(.*)", bare, re.I):
            seen_values = True
        elif bare and not seen_values:
            source = key_name(bare)
    return out


def _router_box(text: str) -> tuple[list[str], str, list[list[str]]] | None:
    """(data sources, operator, values of each data source) from a box "Data Source: / X / Equals: / a, b, c".
    Several data sources, one per line, take one line of values each, in the same order (user, 2026-12-09:
    "Data Source: / FlowType, / Team / Equals: / Transfer, / FR Dispatching"); one data source takes all the
    values. The order of the values is the order of the rules."""
    lines = _lines(text)
    head = next((i for i, l in enumerate(lines) if re.match(r"^Data Source:", l, re.I)), None)
    if head is None:
        return None
    op = next((i for i in range(head, len(lines))
               if re.fullmatch(rf"(?:.*?\s)?({'|'.join(OPERATORS)})\s*:\s*(.*)", lines[i], re.I)), None)
    if op is None:
        return None
    m = re.fullmatch(rf"(.*?)\s*\b({'|'.join(OPERATORS)})\s*:\s*(.*)", lines[op], re.I)
    first = re.sub(r"^Data Source:\s*", "", lines[head], flags=re.I)
    source_lines = ([first] if first else []) + lines[head + 1:op] + ([m.group(1)] if m.group(1) and op != head else [])
    if op == head:  # all on one line: "Data Source: X equals: a, b"
        source_lines = [re.sub(r"^Data Source:\s*", "", m.group(1), flags=re.I)]
    sources = [key_name(x) for line in source_lines for x in (v.strip() for v in line.split(","))
               if x and not UNARY_LINE.match(x)]
    value_lines = [line for line in ([m.group(3)] if m.group(3) else []) + lines[op + 1:] if not UNARY_LINE.match(line)]
    split = [[_value(v) for v in line.split(",") if v.strip()] for line in value_lines]
    if len(sources) > 1 and len(split) == len(sources):
        values = split
    else:
        values = [[v for line in split for v in line]] + [[] for _ in sources[1:]]
    return sources, m.group(2).lower(), values


def _squeeze(v: str) -> str:
    return re.sub(r"\s+", "", v).casefold()


def data_router(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    numbered = _numbered_rules(ctx, a)
    if numbered is not None:
        return numbered
    box = _router_box("\n".join(a.details))
    labels = [(l.strip(), t) for l, t in a.next]
    values = _sds_values(ctx)
    box_values: list[list[str]] = []
    if box and box[0]:
        sources, operator, box_values = box
        if len(sources) > 1 and not all(box_values):
            ctx.todo(a, f"its box names {len(sources)} data sources but not one line of values for each: the "
                        "rules follow the connectors")
    else:
        wanted = {re.sub(r"\s+Default$", "", l, flags=re.I) for l, _ in labels if l.lower() != "default"}
        scored = sorted(((len(wanted & v), k) for k, v in values.items()), reverse=True)
        if scored and scored[0][0] and scored[0][0] * 2 >= len(wanted):
            sources, operator = [scored[0][1]], "equals"
            ctx.note(a, f"no box gives its data source: '{sources[0]}', the data source the plan sets to the values "
                        f"on its connectors ({scored[0][0]} of {len(wanted)})")
        else:
            sources, operator = [""], "equals"
            ctx.todo(a, "no box gives the data source it compares, and none the plan sets matches its connectors: "
                        "rules saved without a data source")
    by_name = {s.casefold(): s for s in sources}
    unary = _unary_rules("\n".join(a.details)) if box else []
    found = []  # (data source, operator, value, target), in the connectors' order
    nxt = {}
    for label, target in labels:
        if label.lower() == "default":
            nxt["DefaultApplet"] = target
            continue
        if not label:
            ctx.todo(a, f"connector to '{target}' has no value: not set")
            continue
        for part in _lines(label):  # one rule per line: "FlowType = Transfer" / "Team = FR Dispatching"
            if part.lower() == "default":  # "Queue FR Service Gas Voice / Default"
                nxt["DefaultApplet"] = target
                continue
            value = re.sub(r"\s+Default$", "", part, flags=re.I)
            if value != part:
                nxt["DefaultApplet"] = target
            no_value = re.fullmatch(r"(?:(.+?)\s+)?(is not null|is null)", value, re.I)
            if no_value:  # "CaseNumber Is null"
                named_source = (no_value.group(1) or "").strip()
                source = by_name.get(named_source.casefold(), key_name(named_source) if named_source else sources[0])
                found.append((source, no_value.group(2).lower(), "", target))
                continue
            named = re.fullmatch(r"(.+?)\s*=\s*(.+)", value)
            if named and named.group(1).strip().casefold() in by_name:
                source, value = by_name[named.group(1).strip().casefold()], _value(named.group(2))
            else:
                value = _value(value)
                source = next((s for s, vs in zip(sources, box_values)
                               if _squeeze(value) in {_squeeze(v) for v in vs}), sources[0])
            found.append((source, operator, value, target))
    # The rules in the order of the box's values (user, 2026-12-09), then those the box does not list; "Is null"
    # rules where the box lists them, before or after the values.
    listed = ([(s, op, "") for s, op, before in unary if before]
              + [(s, operator, _squeeze(v)) for s, vs in zip(sources, box_values) for v in vs]
              + [(s, op, "") for s, op, before in unary if not before])
    order = {k: i for i, k in enumerate(listed)}
    for s, op, _ in unary:
        if not any(x == s and o == op for x, o, _, _ in found):
            ctx.todo(a, f"the box lists {s} {op}, but no connector has it: no rule")
    for s, vs in zip(sources, box_values):
        given = {_squeeze(v): v for x, o, v, _ in found if x == s and o == operator}
        for v in vs:
            shown = v if v else "<empty>"
            if _squeeze(v) in given and given[_squeeze(v)] != v:
                ctx.note(a, f"the box lists '{v}', the connector '{given[_squeeze(v)]}': the connector's value is used")
            elif _squeeze(v) not in given and box_values and any(box_values):
                ctx.todo(a, f"the box lists {s} {operator} '{shown}', but no connector has that value: no rule")
    late = [f"'{v}'" for s, o, v, _ in found if (s, o, _squeeze(v)) not in order]
    if late and order:
        ctx.note(a, f"connector values the box does not list, ruled after its values: {', '.join(late)}")
    found.sort(key=lambda r: order.get((r[0], r[1], _squeeze(r[2])), len(order)))
    rules = []
    for source, operator, value, target in found:
        if operator in UNARY:
            nxt[f"RoutingRules.{len(rules)}"] = target
            rules.append({"LeftHandDataSource": source, "RightHandFixedValue": "", "RightHandFixedBooleanValue": None,
                          "DataType": 0, "OperatorType": operator})
            continue
        boolean = value.lower() in ("true", "false")
        nxt[f"RoutingRules.{len(rules)}"] = target
        rules.append({"LeftHandDataSource": source, "RightHandFixedValue": "" if boolean else value,
                      "RightHandFixedBooleanValue": (value.lower() == "true") if boolean else None,
                      "DataType": 3 if boolean else 0, "OperatorType": operator})
        known = values.get(source)
        if known and operator == "equals" and not boolean and value and value not in known:
            near = [v for v in sorted(known) if value.lower() in v.lower()]
            ctx.todo(a, f"compares {source} equals '{value}', but the design sets {source} only to "
                        f"{', '.join(repr(v) for v in sorted(known))}" + (f": maybe 'contains' is meant ({near[0]!r})"
                                                                         if near else ""))
    if "DefaultApplet" not in nxt:
        ctx.todo(a, "no default applet in the design")
    return {"RoutingRules": rules}, nxt


def _period(h1, m1, h2, m2) -> tuple[str, str]:
    end = ALL_DAY[1] if (int(h2), int(m2)) in ((0, 0), (24, 0)) else f"{int(h2):02d}:{m2}:00.0000000"
    return f"{int(h1):02d}:{m1}:00.0000000", end


def opening_times(text: str) -> dict[int, list[tuple[str, str, str | None]]]:
    """Weekday (0 Monday) -> periods (start, end, status), from "Mo-Fr.: 8:00-12:00" (continued by "and
    13:30-17:00"); a line ending in a status in brackets, "Sa: 08:00-16:30 (WeekEnd)", gives its periods that
    status (None: the open status)."""
    week: dict[int, list] = {}
    days: list[int] = []
    for line in _lines(text):
        m = DAY_SPEC.match(line)
        if m and m.group(1).lower() in DAY_ABBR:
            first = DAY_ABBR[m.group(1).lower()]
            last = DAY_ABBR.get((m.group(2) or m.group(1)).lower(), first)
            days = list(range(first, last + 1))
            rest = m.group(3)
        else:
            rest = line
        status = re.search(r"\(([^()]*[A-Za-z][^()]*)\)\s*$", rest)
        for r in TIME_RANGE.findall(rest):
            for d in days:
                week.setdefault(d, []).append((*_period(*r), status.group(1).strip() if status else None))
    return week


def holidays(texts: list[str]) -> tuple[list[tuple[str, str, tuple[str, str]]], list[str]]:
    """(date, name, period) from boxes "Holidays / 25 Dec 2026: Christmas Day / 1 Jan 2027: New Year (yearly)"
    (user, 2026-12-01; a yearly day's date is "MM-DD"), or "Bank Holidays 2026 / 25 Dec (Fri): Christmas Day" /
    "24.12 (12:00 - 0:00)"; and the lines not understood."""
    days, odd = [], []
    for text in texts:
        year, inside = None, False
        for line in _lines(text):  # a box may hold several years, each under its header
            head = HOLIDAY_HEADER.match(line)
            if head:
                year, inside = (int(head.group(1)) if head.group(1) else None), True
                continue
            if not inside:
                continue
            m = HOLIDAY_DAY.match(line)
            month = (MONTHS.get(m.group(2).lower()) if m.group(2) else int(m.group(3))) if m else None
            line_year = int(m.group(4)) if m and m.group(4) else year
            if not m or not month or line_year is None:
                odd.append(line)
                continue
            span, name = m.group(5) or "", m.group(6).strip()
            yearly = bool(re.search(r"\(yearly\)\s*$", name, re.I))
            name = re.sub(r"\s*\(yearly\)\s*$", "", name, flags=re.I)
            t = TIME_RANGE.search(span)
            period = _period(*t.groups()) if t else ALL_DAY
            when = date(line_year, month, int(m.group(1))).isoformat()
            days.append((when[5:] if yearly else when, name or f"Holiday {when}", period))
    return days, odd


def schedule_router(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    text = "\n".join(a.details)
    named = re.search(r"Schedule(?: Name)?:\s*(.+)", text)
    # Schedule names may hold what applet names may not ("FR OT + Holidays"): the shape's own text.
    name = named.group(1).strip() if named else re.sub(r"^Schedule\s+", "", _clean(a.shape.text))
    if not named:
        ctx.note(a, f"no box names its schedule: '{name}', after the shape")
    nxt, statuses = {}, []
    default = None
    for label, target in a.next:
        if label.lower() in ("failure", "fail"):
            nxt["FailureApplet"] = target
        elif label.lower() == "default":
            default = target
        elif label:
            nxt[f"ScheduleMappings.{label}"] = target
            statuses.append(label)
        else:
            ctx.todo(a, f"connector to '{target}' names no service status: not set")
    open_status = next((s for s in statuses if s.lower() == "open"), statuses[0] if statuses else None)
    if default:
        nxt["DefaultApplet"] = default
    elif open_status:
        nxt["DefaultApplet"] = nxt[f"ScheduleMappings.{open_status}"]
        ctx.note(a, f"default applet: '{nxt['DefaultApplet']}', the {open_status} applet, as the live plans have")
    if "FailureApplet" not in nxt and open_status:
        # As in the live CH, BE, NL and LU plans (user, 2026-11-30; 21 of 22 live Schedule Routers): a Set Data
        # Source "Set Failure <router>" setting "Failure <router>" = True, then on to the Open applet.
        failure = applet_name(f"Set Failure {a.name}")
        nxt["FailureApplet"] = failure
        if failure not in {x.name for x in ctx.applets} | {e["name"] for e in ctx.extra}:
            ctx.extra.append({"name": failure, "kind": "Set Data Source", "type": "SetDataSource",
                              "settings": {"DataSources": [{"Key": f"Failure {a.name}", "Value": "True"}]},
                              "next": {"NextApplet": nxt[f"ScheduleMappings.{open_status}"]}})
            ctx.note(a, f"no failure applet in the design: '{failure}' is added, setting 'Failure {a.name}' = True, "
                        f"then on to the {open_status} applet, as in the live plans")
        else:
            ctx.note(a, f"no failure connector in the design: its failure applet is '{failure}'")
    elif "FailureApplet" not in nxt:
        ctx.todo(a, "no failure applet in the design")
    country = ctx.design.properties.get("RoutingCountry", "")
    tz = COUNTRY_TIMEZONES.get(country.upper())
    if not tz:
        tz = "Europe/London"
        ctx.todo(a, f"schedule '{name}': no time zone for RoutingCountry '{country}': Europe/London is used")
    closed = next((s for s in statuses if s.lower() == "closed"), None)
    holiday = next((s for s in statuses if "holiday" in s.lower()), None)
    week = opening_times(text)
    if not week:
        ctx.todo(a, f"schedule '{name}': no opening times in the design")
    if not closed:
        ctx.todo(a, f"schedule '{name}': no Closed status: '{statuses[-1] if statuses else 'Closed'}' is the default")
    body = {"name": name, "timezone": tz, "defaultTarget": closed or (statuses[-1] if statuses else "Closed"),
            "is24HourFormat": True, "targets": statuses or ["Open", "Closed"], "dayDefinitions": {}, "dayOfWeek": {},
            "customDays": []}
    for d, periods in sorted(week.items()):
        key = f"_regularDay{DAYS[d].capitalize()}"
        for s, e, status in periods:
            if status and status not in statuses:
                ctx.todo(a, f"schedule '{name}': status '{status}' of the opening times has no connector")
        body["dayDefinitions"][key] = {"periods": [{"start": s, "end": e, "target": status or open_status or "Open"}
                                                   for s, e, status in periods]}
        body["dayOfWeek"][DAYS[d]] = key
    if holiday:
        days, odd = holidays(ctx.holidays)
        for line in odd:
            ctx.todo(a, f"schedule '{name}': holiday line '{line}' not understood")
        for when, title, period in days:
            label = title if len(when) == 5 else f"{title} {when[:4]}"  # a yearly day: its name only
            body["dayDefinitions"][label] = {"periods": [{"start": period[0], "end": period[1], "target": holiday}]}
            body["customDays"].append({"name": label, "date": when, "dayDefinition": label, "enabled": True})
        if days:
            ctx.note(a, f"schedule '{name}': {len(days)} holidays from the design's \"Holidays\" boxes, "
                        f"service status {holiday}: {', '.join(f'{t} ({w})' for w, t, _ in days)}")
        else:
            ctx.todo(a, f"schedule '{name}': status {holiday} has no days in the design")
    ctx.schedules.append(body)
    return {"Schedule": name, "ScheduleNextAppletMappings": {}}, nxt


def dial_in_config(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    """Connectors Normal (0), Emergency (1), "Configuration 2".."Configuration 9"; an optional box
    "Selected: N" with "N: <text>" per configuration (else 0, "Normal Routing", "Emergency announcement")."""
    settings = {"SelectedConfiguration": 0, "AltText.0": "Normal Routing", "AltText.1": "Emergency announcement"}
    if any(re.match(r"^Selected:", line, re.I) for line in _lines("\n".join(a.details))):
        settings = {"SelectedConfiguration": 0}  # the box gives the texts there are
    for line in _lines("\n".join(a.details)):
        sel = re.match(r"^Selected:\s*(\d)$", line, re.I)
        text = re.match(r"^(\d):\s*(.*)$", line)
        if sel:
            settings["SelectedConfiguration"] = int(sel.group(1))
        elif text:
            settings[f"AltText.{text.group(1)}"] = text.group(2).strip()
    nxt = {}
    for label, target in a.next:
        low = label.strip().lower()
        config = re.fullmatch(r"(?:configuration\s*)?([2-9])", low)
        if config:
            nxt[f"NextApplet.{config.group(1)}"] = target
            continue
        if low in ("normal", "0"):
            i = 0
        elif low in ("emergency", "1"):
            i = 1
        elif not low:
            i = 1 if "emergency" in target.lower() else 0
            ctx.note(a, f"connector to '{target}' has no label: configuration {i} "
                        f"({'emergency' if i else 'normal'}), after the applet's name")
        else:
            ctx.todo(a, f"connector '{label}' to '{target}' is neither Normal nor Emergency: not set")
            continue
        nxt[f"NextApplet.{i}"] = target
    return settings, nxt


def route(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    # The CORE plan: a box "Interaction Plan: <plan>" next to the route (as in the CH designs), else the yellow
    # shape's first line(s) ("<plan>\n\n<applet>", as plan-to-visio draws it since 2026-12-11), else the shape's text.
    by_source = next((m.group(1).strip() for d in a.details
                      if (m := re.match(r"^Route To Data Source\s*:\s*(.+)$", d.replace("\n", " "), re.I))), None)
    if by_source:  # "Route To Data Source: $(name)": the plan the data source names at run time
        return ({"RouteType": "Data source", "TargetPlan": "", "TargetApplet": "", "DataSourceName": by_source,
                 "TransferIvrData": False, "TransferDdi": False, "TransferAgentId": False},
                {"FailureApplet": a.next[0][1]} if a.next else {})
    named = next((m.group(1).strip() for d in a.details
                  if (m := re.match(r"^Interaction Plan\s*[:=]?\s*(.+)$", d.replace("\n", " "), re.I))), None)
    if named and a.core_plan and named != a.core_plan:
        ctx.note(a, f"the box names the plan '{named}', the yellow shape '{a.core_plan}': the box's is taken")
    plan = "" if named == "<none>" else named or a.core_plan or re.sub(r"\s+", " ", a.shape.text).strip()
    if not a.core_target:
        ctx.todo(a, f"no yellow shape names the applet to jump to in '{plan}'")
    if not a.next:  # on purpose (user, 2026-11-30): the call ends in the CORE plan
        ctx.note(a, "no connector back from the CORE plan: the call ends there; no failure applet")
    return ({"RouteType": "Interaction plan", "TargetPlan": plan, "TargetApplet": a.core_target or "",
             "DataSourceName": "", "TransferIvrData": False, "TransferDdi": False, "TransferAgentId": False},
            {"FailureApplet": a.next[0][1]} if a.next else {})


def skill_tagger(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    static, dynamic = [], []
    extra = {"AgentIdDataSource": "", "LoggedInTimeoutDataSource": "", "LoggedOutTimeoutDataSource": ""}
    clear = True
    for line in _lines("\n".join(a.details)):
        m = re.match(r"^(Dynamic|Static)\s+(.+?)\s+as\s+(optional|mandatory)(?:\s+for\s+(.+))?$", line, re.I)
        f = _fields([line])
        if m:
            entry = {"Name": m.group(2), "Necessity": 2 if m.group(3).lower() == "mandatory" else 1,
                     "RequiredDays": 0, "RequiredHours": 0, "RequiredMinutes": 0, "RequiredSeconds": 0}
            if m.group(4):  # "for 1 day 2 hours 8 minutes 15 seconds"
                entry["Necessity"] = 3
                for n, unit in re.findall(r"(\d+)\s*(day|hour|minute|second)s?", m.group(4), re.I):
                    entry[f"Required{unit.capitalize()}s"] = int(n)
            (dynamic if m.group(1).lower() == "dynamic" else static).append(entry)
        elif "remove all existing skills" in f:
            clear = f["remove all existing skills"].lower() != "no"
        elif any(k in f for k in ("agent id data source", "logged in timeout data source", "logged out timeout data source")):
            key = {"agent id data source": "AgentIdDataSource", "logged in timeout data source": "LoggedInTimeoutDataSource",
                   "logged out timeout data source": "LoggedOutTimeoutDataSource"}[next(iter(f))]
            extra[key] = next(iter(f.values()))
        elif not line.lower().startswith("skill tagger"):
            ctx.todo(a, f"line '{line}' is not \"Dynamic|Static <name> as optional|mandatory\": not set")
    if not static and not dynamic:
        ctx.todo(a, "no box lists its skills")
    if clear:
        ctx.note(a, "\"Remove all existing skills\" is on, as in all the live Skill Taggers")
    return ({"ClearAllSkills": clear, "Skills": static, "DynamicSkills": dynamic, **extra, "InterruptAgentWhilstAway": False},
            _single_next(ctx, a))


def _sf_field(label: str) -> tuple[str, str]:
    """("VoiceCall", "Queue__c") for "Voice Call|Queue" (the designs' custom fields); the record ID for "... ID";
    a standard field as it is, "Account|Name (standard field)"."""
    obj, _, name = label.partition("|")
    obj = re.sub(r"\s+", "", obj)
    name = name.strip()
    standard = re.match(r"^(.*?)\s*\(standard field\)$", name, re.I)
    if standard:
        return obj, re.sub(r"\s+", "", standard.group(1))
    if re.search(r"\bID$", name):
        return obj, "Id"
    return obj, re.sub(r"\s+", "", name) + ("" if name.endswith("__c") else "__c")


# Standard fields of the objects the designs use: a label naming one of these ("Case Number") is that field,
# any other label a custom field ("Last Agent" -> LastAgent__c).
STANDARD_FIELDS = {
    "Case": {"Id", "CaseNumber", "Subject", "Description", "Status", "Priority", "Origin", "Type", "Reason",
             "OwnerId", "AccountId", "ContactId", "ParentId", "RecordTypeId", "SuppliedEmail", "SuppliedPhone",
             "IsClosed", "ClosedDate", "CreatedDate"},
    "Group": {"Id", "Name", "DeveloperName", "Type", "Email", "OwnerId"},
    "VoiceCall": {"Id", "Name", "CallType", "FromPhoneNumber", "ToPhoneNumber", "VendorCallKey", "CallStartDateTime",
                  "CallEndDateTime", "CallDisposition", "RelatedRecordId", "OwnerId"},
    "Account": {"Id", "Name", "AccountNumber", "Phone", "OwnerId", "RecordTypeId", "Type"},
    "Contact": {"Id", "Name", "FirstName", "LastName", "Email", "Phone", "MobilePhone", "AccountId", "OwnerId"},
}
SF_API_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
SF_ACTIONS = {"GET": "GetSalesforceData", "GETSALESFORCEDATA": "GetSalesforceData",
              "CREATE": "CreateSalesforceObject", "CREATESALESFORCEOBJECT": "CreateSalesforceObject",
              "UPDATE": "UpdateSalesforceObject", "UPDATESALESFORCEOBJECT": "UpdateSalesforceObject"}


def sf_api_name(obj: str, name: str) -> tuple[str, bool]:
    """(API name, guessed) of a field written as its API name ("CaseNumber", "LastAgent__c") or as its label
    (user, 2026-12-11: "Case Number", "Owner ID", "Last Agent"): the object's own "<Object> ID" is Id, a standard
    field's label its API name, an "X ID" a standard lookup XId, any other label a custom field X__c."""
    name = name.strip()
    if _ACCOUNT is not None and (obj.lower(), name.lower()) in _ACCOUNT.fields:  # the account's own name
        return _ACCOUNT.fields[(obj.lower(), name.lower())], False
    if SF_API_NAME.match(name) and (name.endswith("__c") or name in STANDARD_FIELDS.get(obj, set())
                                    or " " not in name and name[:1].isupper()):
        return name, False
    squeezed = re.sub(r"\s+", "", name)
    if squeezed.lower() in (f"{obj}id".lower(), "id"):
        return "Id", True
    standard = {f.lower(): f for f in STANDARD_FIELDS.get(obj, set())}
    if squeezed.lower() in standard:
        return standard[squeezed.lower()], True
    if re.search(r"\sID$", name):
        return squeezed[:-2] + "Id", True
    return squeezed + "__c", True


# VCC's own data sources whose editors show a friendly name instead of the key name (the applet pages'
# metabaseEntries, KeyName / FriendlyName; user, 2026-12-11: "External ID" is listed for ExternalId). A design
# copied from what VCC shows may use the friendly name.
FRIENDLY_DATA_SOURCES = {
    "Call Guid": "CallGuid", "CLID - Localised": "CLID-Localised", "Dialled Number": "DialledNumber",
    "Display Name": "DisplayName", "External ID": "ExternalId", "First Agent ID": "FirstAgentId",
    "Initial Customer Message": "InitialCustomerMessage", "Initial Interaction ID": "InitialInteractionID",
    "Initiated By": "InitiatedBy", "Interaction Outcome": "InteractionOutcome",
    "Interaction Start Time": "InteractionStartTime", "Media Type": "MediaType", "Outbound Agent": "OutboundAgent",
    "Outbound Destination": "OutboundDestination", "Outbound Presented Address": "OutboundPresentedAddress",
    "Previous Handling Agent ID": "PreviousHandlingAgentId", "Webchat - Customer Email": "WebChatCustomerEmail",
    "Webchat - Customer Name": "WebChatCustomerName", "Webchat - Customer Phone": "WebChatCustomerPhone",
}
_FRIENDLY = {k.lower(): v for k, v in FRIENDLY_DATA_SOURCES.items()}


class AccountNames:
    """An account's data source names, key -> friendly (PortalClient.data_source_names): friendly names back to
    key names, and the Salesforce fields its Data Connectors retrieve by their labels ("Case|Owner ID" or
    "Case Number" for Case -> OwnerId, CaseNumber)."""

    def __init__(self, names: dict[str, str]):
        self.keys = {k.lower(): k for k in names}
        self.by_friendly: dict[str, str] = {}
        self.fields: dict[tuple[str, str], str] = {}
        for key, friendly in names.items():
            self.by_friendly.setdefault(friendly.strip().lower(), key)
            obj, sep, field = key.partition("|")
            if sep and field:
                label = friendly.split("|", 1)[1] if friendly.startswith(f"{obj}|") else friendly
                self.fields.setdefault((obj.lower(), label.strip().lower()), field)
                self.fields.setdefault((obj.lower(), field.lower()), field)


_ACCOUNT: AccountNames | None = None  # set by convert() for the account a design is read for


def key_name(name: str) -> str:
    """The key name of a data source written as VCC's friendly name ("External ID" -> ExternalId): from the
    account's names when the design is read for an account, else VCC's own data sources."""
    text = name.strip()
    if _ACCOUNT is not None and text.lower() not in _ACCOUNT.keys and text.lower() in _ACCOUNT.by_friendly:
        return _ACCOUNT.by_friendly[text.lower()]
    return _FRIENDLY.get(text.lower(), name)


def _data_source_name(text: str) -> str:
    """A Data Connector's data source: "$(Case|Id)" or the name as it is (VCC takes only data sources there,
    user 2026-12-11); a label "Case|Owner ID" becomes the API name the GET that sets it uses."""
    text = text.strip()
    m = DATA_SOURCE.match(text)
    if m:
        return key_name(m.group(1))
    if key_name(text) != text:
        return key_name(text)
    obj, sep, field = text.partition("|")
    if sep and " " in field:
        return f"{re.sub(r'\s+', '', obj)}|{sf_api_name(re.sub(r'\s+', '', obj), field)[0]}"
    return text


def _salesforce_box(ctx: _Context, a: Applet, lines: list[str], action: str) -> dict:
    """A Salesforce GET, CREATE or UPDATE box: "Data Connector: Salesforce GET / Object: Case / Retrieve multiple
    records: No / Match: Id = $(ExternalId) / Fields to Retrieve: / CaseNumber ..." (fields by API name or label);
    CREATE and UPDATE: "Object: Case / Fields: / Subject | $(CaseDetails_Subject)" (the value is a data source,
    with or without $( ))."""
    obj, match, retrieve, params, guessed, maximum = "", None, [], [], [], None
    section = None
    for line in lines[1:]:
        head = re.match(r"^(Object|Match|Retrieve multiple records|Fields to Retrieve|Fields)\s*:\s*(.*)$", line, re.I)
        if head:
            key, value = head.group(1).lower(), head.group(2).strip()
            if key == "object":
                obj = re.sub(r"\s+", "", value)
            elif key == "match":
                match = value
            elif key == "retrieve multiple records":
                many = re.match(r"^yes\b(?:.*?(\d+))?", value, re.I)
                if many:
                    maximum = many.group(1)
                    if not maximum:
                        ctx.todo(a, "\"Retrieve multiple records: Yes\" without a maximum: set it in the portal")
            else:
                section = "retrieve" if key == "fields to retrieve" else "fields"
                if value:
                    (retrieve if section == "retrieve" else params).append(value)
            continue
        if section == "retrieve":
            retrieve.append(line)
        elif section == "fields":
            params.append(line)
        else:
            ctx.todo(a, f"line '{line}' of its box is not understood: ignored")
    if not obj:
        ctx.todo(a, "no \"Object:\" line: the Salesforce object is not set")

    def field(name: str) -> str:
        o, sep, f = name.partition("|")
        o, f = (re.sub(r"\s+", "", o), f) if sep else (obj, name)
        api, guess = sf_api_name(o, f)
        if guess:
            guessed.append(f"'{name.strip()}' -> {o}|{api}")
        return f"{o}|{api}"

    settings = {**copy.deepcopy(DC_UPDATE_DEFAULTS), "Action": action, "MatchObjectName": obj}
    if action == "GetSalesforceData":
        m = re.match(r"^(.+?)\s*=\s*(.+)$", match or "")
        if not m:
            ctx.todo(a, "no \"Match: <field> = <data source>\" line: the record to get is not set")
        settings["ResponseItems"] = sorted(dict.fromkeys(field(f) for f in retrieve))  # VCC keeps them sorted
        settings["CrmCreationViewModel"] = {"CrmObjectParameters": []}
        settings["CrmRetrievalViewModel"] = {
            "MatchBy": "Data Source" if m else "", "MatchDataSource": _data_source_name(m.group(2)) if m else None,
            "FieldToMatch": field(m.group(1)) if m else None, "MaxRecords": maximum, "UseRawSoql": False, "Soql": None}
        if not retrieve:
            ctx.todo(a, "no fields to retrieve")
    else:
        rows = []
        if match:  # UPDATE: "Match: Id = $(Case|Id)" names the record
            m = re.match(r"^(.+?)\s*=\s*(.+)$", match)
            if m:
                rows.append((m.group(1), m.group(2)))
        for line in params:
            parts = re.split(r"\s+\|\s+|\s*=\s*", line, maxsplit=1)
            if len(parts) != 2:
                ctx.todo(a, f"field line '{line}' is not \"<field> | <data source>\": ignored")
                continue
            rows.append((parts[0], parts[1]))
        out = []
        for f, v in rows:
            crm = field(f)
            if crm not in {p["CrmField"] for p in out}:
                out.append({"DataSourceType": 0, "CrmField": crm, "Value": _data_source_name(v)})
        settings["ResponseItems"] = [f"{obj}|Id"]
        # VCC stores the fields sorted by name (Viessmann-test, 2026-11-30).
        settings["CrmCreationViewModel"] = {"CrmObjectParameters": sorted(out, key=lambda p: p["CrmField"])}
        if not out:
            ctx.todo(a, "no fields to set")
    if guessed:
        ctx.note(a, f"Salesforce API names from the design's labels: {', '.join(guessed)}: check them")
    raw = [m.group(2) for m in [re.match(r"^(.+?)\s*=\s*(.+)$", match or "")] if m] + \
          [re.split(r"\s+\|\s+|\s*=\s*", line, maxsplit=1)[-1] for line in params]
    friendly = [f"'{r.strip()}' -> {key_name(r.strip())}" for r in raw if key_name(r.strip()) != r.strip()]
    if friendly:
        ctx.note(a, f"data sources written as VCC shows them, by their key name: {', '.join(friendly)}")
    return settings


def data_connector(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    lines = _lines("\n".join(a.details))
    nxt = {}
    for label, target in a.next:
        key = {"failure": "NextAppletInterfaceFailure", "fail": "NextAppletInterfaceFailure",
               "no match": "NextAppletFailure"}.get(label.strip().lower(), "NextApplet")
        nxt[key] = target
    sf = re.match(r"^Data Connector:\s*Salesforce\s+(\w+)\s*$", lines[0], re.I) if lines else None
    if sf and sf.group(1).upper() in SF_ACTIONS:
        return _salesforce_box(ctx, a, lines, SF_ACTIONS[sf.group(1).upper()]), nxt
    other = re.match(r"^Data Connector:\s*(\w+)", lines[0]) if lines else None
    if other:  # drawn without its definition (it may hold credentials): created empty
        ctx.create_only[a.name] = (f"a {other.group(1)} Data Connector's definition is not in the design (it may hold "
                                   "credentials): configure it in the portal")
        return {}, nxt
    if lines and lines[0].upper() == "GET (SOQL)":
        nxt = {}
        for label, target in a.next:
            key = {"failure": "NextAppletInterfaceFailure", "no match": "NextAppletFailure"}.get(label.strip().lower(),
                                                                                              "NextApplet")
            nxt[key] = target
        soql = " ".join(lines[1:])
        return ({**copy.deepcopy(DC_UPDATE_DEFAULTS), "Action": "GetSalesforceData", "ResponseItems": [],
                 "MatchObjectName": None, "CrmCreationViewModel": {"CrmObjectParameters": []},
                 "CrmRetrievalViewModel": {"MatchBy": "", "MatchDataSource": None, "FieldToMatch": None,
                                           "MaxRecords": None, "UseRawSoql": True, "Soql": soql}}, nxt)
    create = bool(lines) and lines[0].upper() == "CREATE"
    if not lines or lines[0].upper() not in ("UPDATE", "CREATE") or "Source" not in lines:
        ctx.todo(a, "only a Salesforce UPDATE box (UPDATE / fields / Source / data sources) is understood: "
                    "configure it in the portal")
        return {**copy.deepcopy(DC_UPDATE_DEFAULTS), "ResponseItems": [], "MatchObjectName": "",
                "CrmCreationViewModel": {"CrmObjectParameters": []}}, nxt
    i = lines.index("Source")
    fields, sources = lines[1:i], lines[i + 1:]
    if len(fields) != len(sources):
        ctx.todo(a, f"{len(fields)} fields and {len(sources)} data sources: they are paired in order")
    params, objects = [], set()
    for f, s in zip(fields, sources):
        obj, name = _sf_field(f)
        objects.add(obj)
        src_obj, src = _sf_field(s) if "|" in s else (None, s)
        value = f"{src_obj}|{src}" if src_obj else s
        params.append({"DataSourceType": 0, "CrmField": f"{obj}|{name}", "Value": value})
    obj = sorted(objects)[0] if objects else ""
    if len(objects) > 1:
        ctx.todo(a, f"fields of several objects ({', '.join(sorted(objects))}): '{obj}' is updated")
    ctx.note(a, f"Salesforce field names from the design's labels: {', '.join(p['CrmField'] for p in params)} "
                "(a label 'X ID' is the record ID; others get __c): check them")
    return ({**copy.deepcopy(DC_UPDATE_DEFAULTS), "ResponseItems": [f"{obj}|Id"], "MatchObjectName": obj,
             **({"Action": "CreateSalesforceObject"} if create else {}),
             # VCC stores the fields sorted by name (Viessmann-test, 2026-11-30).
             "CrmCreationViewModel": {"CrmObjectParameters": sorted(params, key=lambda p: p["CrmField"])}}, nxt)


def acd(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    settings = copy.deepcopy(ACD_DEFAULTS)
    groups = []
    for d in a.details:  # "Group: FR Service (3301)"; "Groups: A (1), B (2), overflow after 420 s"
        head = re.match(r"^Groups?:\s*(.*)$", d.replace("\n", " "), re.I)
        for m in re.finditer(r"([^,()]+?)\s*\((\d+)\)(?:,?\s*overflow after\s*(\d+)\s*s)?",
                             head.group(1) if head else "", re.I):
            groups.append({"Slot": len(groups), "Name": m.group(1).strip(), "DisplayId": m.group(2),
                           "TimedOverflow": m.group(3) or ""})
    for line in _lines("\n".join(a.details)):  # other settings by field name, "CallRouterAlgorithm = 2"
        m = re.match(r"^(\w+)\s*=\s*(.*)$", line)
        if m and m.group(1) in ACD_DEFAULTS and not isinstance(ACD_DEFAULTS[m.group(1)], list):
            default = ACD_DEFAULTS[m.group(1)]
            settings[m.group(1)] = m.group(2).strip().lower() == "true" if isinstance(default, bool) else m.group(2).strip()
    if not groups:
        ctx.todo(a, "no box gives its group")
    settings["Groups"] = groups
    markers = [b.text for b in a.boxes if re.fullmatch(r"\d+", b.text)]
    if markers:
        names = ctx.legends.get(markers[0])
        if names is None:
            ctx.todo(a, f"queue announcements {markers[0]}: no legend with that number on the page")
        elif not names:
            ctx.note(a, f"queue announcements {markers[0]}: music only")
        else:
            for key, n in zip(ACD_ANNOUNCEMENTS, names):
                if n:
                    settings[key] = DATA_SOURCE.match(n).group(1) if DATA_SOURCE.match(n) else f"zANN {n}"
            ctx.note(a, f"queue announcements {markers[0]}: data sources " +
                     ", ".join(f"zANN {n}" for n in names[:4] if n))
    else:
        ctx.todo(a, "no queue announcement number: no announcements set")
    nxt = {}
    available: dict[str, str] = {}  # key -> BreakoutAvailable its connector gives
    for label, target in a.next:
        length = re.search(r"Queue Length(?:\s*=\s*(\d+))?", label, re.I)
        wait = re.search(r"Estimated Wait Time\s*=\s*(\d+)", label, re.I)
        key = re.search(r"Breakout.*?key\s*([0-9])", label, re.I)
        minutes = re.search(r"Time\s*\((\d+)\s*min", label, re.I)
        seconds = re.search(r"Time\s*\((\d+)\s*s", label, re.I)
        matched = False
        if length:
            if length.group(1):
                settings.update(MaxQueueLength=length.group(1), UnlimitedQueueLength=False)
            nxt["MaxQueueApplet"] = target
            matched = True
        if wait:
            settings["MaxEstimatedWaitPeriod"] = wait.group(1)
            nxt["MaxEstimatedWaitApplication"] = target
            matched = True
        for word, field_ in (("Agent Reject", "AgentRejectApplet"), ("Agent Hangup", "AgentHangupApplet")):
            if re.search(word, label, re.I):
                nxt[field_] = target
                matched = True
        if key:
            nxt[f"App{key.group(1)}"] = target
            matched = True
            when = re.search(r"(always|first retry|second retry|third retry)", label[key.end():], re.I)
            if when:
                available[key.group(1)] = BREAKOUT_AVAILABLE[when.group(1).lower()]
        if minutes or seconds:
            settings["QueueTimeoutAsSeconds"] = str(int(minutes.group(1)) * 60 if minutes else int(seconds.group(1)))
            nxt["QueueTimeoutApplet"] = target
            matched = True
        if re.search(r"No Agents? Logged In", label, re.I):
            nxt["NoAgentsLoggedInApplet"] = target
            matched = True
        if not matched:
            ctx.todo(a, f"connector {label or '(no label)'!r} to '{target}' is not a breakout vccflow knows "
                        "(Queue Length = n, Voluntary Breakout key n, Time (n minutes), No Agent Logged In): not set")
    # One setting per ACD: the least restrictive the key connectors give (user); none given: Always.
    if available:
        settings["BreakoutAvailable"] = min(available.values())
        if len(set(available.values())) > 1:
            given = ", ".join(f"key {k}: {BREAKOUT_WORDING[v]}" for k, v in sorted(available.items()))
            ctx.note(a, f"its breakout keys give different availabilities ({given}): "
                        f"{BREAKOUT_WORDING[settings['BreakoutAvailable']]}, the least restrictive (VCC has one per ACD)")
    return settings, nxt


def virtual_assistant(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    to_va, back = [], []
    section = None
    for line in _lines("\n".join(a.details)):
        if re.match(r"^DataSource to VA", line, re.I):
            section, line = to_va, re.sub(r"^DataSource to VA:?", "", line, flags=re.I).strip()
        elif re.match(r"^DataSource back from VA", line, re.I):
            section, line = back, re.sub(r"^DataSource back from VA:?", "", line, flags=re.I).strip()
        if section is None or "=" not in line:
            continue
        left, right = line.split("=", 1)
        section.append({"Source": left.strip(), "Destination": right.strip()})
    # ID, number and API key are required and not in the design: saved as placeholders, with its next and
    # failure applets (user, 2026-12-01). The parameter mappings are not saved: VCC reads the VA's
    # parameters with a real ID and key; they are listed to add in the portal.
    mappings = [f"{m['Source']} -> {m['Destination']}" for m in to_va + back]
    ctx.va_mappings[a.name] = (to_va, back)
    ctx.todo(a, f"replace the placeholders: ID '{export.VA_KEY_PLACEHOLDER}', number {export.VA_NUMBER_PLACEHOLDER} "
                f"and API key '{export.VA_KEY_PLACEHOLDER}' (the live VAs all use ID 67d2c9cb67768133b9d79ec8, number "
                "+4964522159744, region EU)" + (f"; then add the mappings {', '.join(mappings)}" if mappings else ""))
    nxt = {}
    for label, target in a.next:
        if label.lower() in ("failure", "fail"):
            nxt["FailureApplet"] = target
        else:
            nxt["NextApplet"] = target
    return ({"DataSourcesToVirtualAssistantParamsMapping": None, "VirtualAssistantParamsToDataSourcesMapping": None,
             "VirtualAgentId": export.VA_KEY_PLACEHOLDER, "VonageAiAgentPhoneNumber": export.VA_NUMBER_PLACEHOLDER,
             **VA_DEFAULTS, "VonageAiKeySet": True}, nxt)


# Call Connect Router (user, 2026-12-01): a box "Deliver To:" (one number per line: $(data source) or
# +<country><digits>), "Distribution: Sequential|Rotary", "No Answer Timeout: 15 s", "Group Timeout: 30 s",
# "Try Agents More Than Once: Yes|No", "Whisper: Off|Agent|Agent and Caller"; a line left out takes these
# values (BE Hotline Voice's). Connectors "Connected" (CallCompleteApplet), "Not Connected"
# (UnsuccessfulCallApplet). Its audio is not drawn.
CCR_DEFAULTS = {"DeliveryNumbers": [], "DistributionType": "Sequential", "NoAnswerTimeout": 15, "RetryAgents": False,
                "GroupTimeout": 30, "RingingAudio": None, "WhisperAudio": None, "WhisperOption": "Off",
                "OnHoldAnnouncement": None, "OnHoldAnnouncementPath": "", "WhisperAudioPath": "", "SendToAllAgents": False}
CCR_WHISPER = {"off": "Off", "agent": "Agent", "agent and caller": "AgentAndCaller"}
CCR_LABELS = {"connected": "CallCompleteApplet", "not connected": "UnsuccessfulCallApplet"}


def call_connect_router(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    settings = copy.deepcopy(CCR_DEFAULTS)
    numbers, in_numbers = [], False
    for line in _lines("\n".join(a.details)):
        m = re.match(r"^([A-Za-z ]+):\s*(.*)$", line)
        key = m.group(1).strip().lower() if m else None
        value = m.group(2).strip() if m else line
        if key == "deliver to":
            in_numbers = True
            if value:
                numbers.append(value)
            continue
        if key is None and in_numbers:
            numbers.append(line)
            continue
        in_numbers = False
        if key == "distribution" and value.capitalize() in ("Sequential", "Rotary"):
            settings["DistributionType"] = value.capitalize()
        elif key in ("no answer timeout", "group timeout") and re.match(r"^\d+", value):
            settings["NoAnswerTimeout" if key.startswith("no") else "GroupTimeout"] = int(re.match(r"^\d+", value).group(0))
        elif key == "try agents more than once" and value.lower() in ("yes", "no"):
            settings["RetryAgents"] = value.lower() == "yes"
        elif key == "whisper" and value.lower() in CCR_WHISPER:
            settings["WhisperOption"] = CCR_WHISPER[value.lower()]
        else:
            ctx.todo(a, f"line '{line}' is not a Call Connect Router setting: ignored")
    settings["DeliveryNumbers"] = [{"Value": n} for n in numbers]
    if not numbers:
        ctx.todo(a, "no box gives its delivery numbers (\"Deliver To:\")")
    nxt = {}
    for label, target in a.next:
        key = CCR_LABELS.get(label.strip().lower())
        if key:
            nxt[key] = target
        else:
            ctx.todo(a, f"connector '{label}' to '{target}' is neither Connected nor Not Connected: not set")
    return settings, nxt


PRIORITY_WORDS = {"highest": 0.9, "higher": 0.75, "normal": 0.5, "lower": 0.25, "lowest": 0.1}
CR_WHEN = {"immediately": "Immediate", "when delivered to an agent": "Transferred", "manually": "Manual"}
CI_FIELDS = {"prompt": "InitialTextToSpeak", "maximum digits": "MaxDigitCount", "store in": "DataSource",
             "input prompts": "TimeoutCount", "confirm": "ConfirmInput", "playback": "PlaybackTextToSpeak",
             "confirmation": "ConfirmationTextToSpeak"}
BOT_FIELDS = {"provider": "Provider", "phone number": "AgentForce_PstnNumber", "bot name": "AgentForce_BotName",
              "sip": "AgentForce_SipSupport", "plan data source": "AgentForce_InteractionPlanDataSourceName",
              "agent id data source": "AgentForce_AgentIdDataSourceName"}


def _fields(lines: list[str]) -> dict[str, str]:
    """"Key: value" lines, keys in lower case."""
    out = {}
    for line in lines:
        m = re.match(r"^([A-Za-z][A-Za-z ]*?)\s*:\s*(.*)$", line)
        if m:
            out[m.group(1).strip().lower()] = m.group(2).strip()
    return out


def _next_by_label(ctx: _Context, a: Applet, labels: dict[str, str], default: str = "NextApplet") -> dict:
    nxt = {}
    for label, target in a.next:
        word = re.sub(r"\s+", " ", label).strip().lower()
        key = labels.get(word, default if word in ("", "next", "next applet") else None)
        if key:
            nxt[key] = target
        else:
            ctx.todo(a, f"connector '{label}' to '{target}' is not one this applet has: not set")
    return nxt


def priority(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    """Queue - Set Priority: a box "Priority: Higher" (Highest, Higher, Normal, Lower, Lowest)."""
    word = _fields(_lines("\n".join(a.details))).get("priority", "").lower()
    if word not in PRIORITY_WORDS:
        ctx.todo(a, f"no box \"Priority: Highest|Higher|Normal|Lower|Lowest\" (found {word!r}): Normal")
    return {"Priority": PRIORITY_WORDS.get(word, 0.5)}, _next_by_label(ctx, a, {})


def call_recording(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    """Call Recording: "Recording: Start|Pause|Resume", "When: Immediately|When delivered to an agent|Manually"."""
    f = _fields(_lines("\n".join(a.details)))
    action = f.get("recording", "").capitalize()
    when = CR_WHEN.get(f.get("when", "").lower())
    if action not in ("Start", "Pause", "Resume") or not when:
        ctx.todo(a, "no box \"Recording: Start|Pause|Resume\" and \"When: Immediately|When delivered to an agent|"
                    "Manually\": Start, Immediately")
    return {"Function": action if action in ("Start", "Pause", "Resume") else "Start",
            "DelayTransfer": when or "Immediate"}, _next_by_label(ctx, a, {})


def loop_counter(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    """Loop Counter: "Maximum Runs: 1-10"; connectors "" (next) and "Maximum Reached"."""
    runs = _fields(_lines("\n".join(a.details))).get("maximum runs", "")
    if not runs.isdigit() or not 1 <= int(runs) <= 10:
        ctx.todo(a, f"no box \"Maximum Runs: 1-10\" (found {runs!r}): 1")
    maximum = {w: export.LC_MAXIMUM for w in ("maximum reached", "max reached", "maximum runs", "max runs",
                                             "maximum", "max", "next applet on maximum reached")}
    return ({"MaximumLoopCount": int(runs) if runs.isdigit() and 1 <= int(runs) <= 10 else 1},
            _next_by_label(ctx, a, maximum))


def callback(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    """Callback: "Number to Dial: x", "Number to Present: y", "Initial Applet: <plan>: <applet>" (another plan)
    or a connector "Initial Applet" (this plan; none: return to previous queue); connectors "" (next),
    "Callback Already Requested", "Failure"."""
    f = _fields(_lines("\n".join(a.details)))
    settings = {"CallbackNumberProperty": f.get("number to dial", ""), "PresentedNumberProperty": f.get("number to present", "")}
    m = re.match(r"^(.+?)\s*/\s*(.+)$", f.get("initial applet", ""))
    if m:
        settings.update(CallbackInitialPlan=m.group(1).strip(), CallbackInitialApplet=m.group(2).strip())
    nxt = _next_by_label(ctx, a, {"callback already requested": "DuplicateCallbackApplet", "failure": "FailureApplet",
                                  "initial applet": export.CB_INITIAL})
    return settings, nxt


def bot_connector(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    """Bot Connector: "Provider: Agentforce", "Phone Number:", "Bot Name:", "SIP: Yes|No", "Plan Data Source:",
    "Agent ID Data Source:"; connectors "Escalation to Agent", "Escalation to Plan", "Failure"."""
    f = _fields(_lines("\n".join(a.details)))
    settings = {"InteractionType": "Call", "Provider": f.get("provider") or "Agentforce",
                "AgentForce_PstnNumber": f.get("phone number", ""), "AgentForce_BotName": f.get("bot name", ""),
                "AgentForce_SipSupport": f.get("sip", "yes").lower() == "yes",
                "AgentForce_InteractionPlanDataSourceName": f.get("plan data source", ""),
                "AgentForce_AgentIdDataSourceName": f.get("agent id data source", ""),
                "AgentForce_DigitalFallbackQueue": None, "BotProperties": None}
    if not settings["AgentForce_PstnNumber"]:
        ctx.todo(a, "no \"Phone Number:\" in its box, which VCC requires")
    nxt = _next_by_label(ctx, a, {"escalation to agent": "AgentForce_AgentEscalationApplet",
                                  "escalation to plan": "AgentForce_InteractionPlanEscalationApplet",
                                  "failure": "AgentForce_FailureApplet"})
    return settings, nxt


# Collect Input box lines, as the designs word them (user, 2026-12-14): field -> its names.
CI_FIELDS = {"prompt": ("prompt",),
             "digits": ("maximum digits", "maximum number of digits", "max digits", "max number of digits"),
             "store": ("store in", "collect to data source", "collect to", "data source"),
             "prompts": ("input prompts", "maximum input prompts", "max input prompts", "max prompts")}
# Its connectors: none (next applet), digits collected, no input after the maximum input prompts (user, 2026-12-14).
CI_TIMEOUT = re.compile(r"no input|time ?out|max(imum)?\s+(input\s+)?prompts?", re.I)
CI_NEXT = re.compile(r"digits|collected|after collect", re.I)


def _collect_next(ctx: _Context, a: Applet) -> dict:
    """A Collect Input's connections: a label per line may name both ("Next applet after digits collected /
    Next applet after maximum input prompts")."""
    nxt = {}
    for label, target in a.next:
        parts = _lines(label) or [""]
        for part in parts:
            key = ("TimeoutApplet" if CI_TIMEOUT.search(part) else "NextApplet"
                   if not part or CI_NEXT.search(part) or part.lower() in ("next", "next applet") else None)
            if key:
                nxt[key] = target
            else:
                ctx.todo(a, f"connector '{part}' to '{target}' is not one this applet has (digits collected, "
                            "No Input): not set")
    return nxt


def collect_input(ctx: _Context, a: Applet) -> tuple[dict, dict]:
    """Collect Input: "Prompt:", "Maximum Digits:" (or "Maximum number of digits:"), "Store In: $(name)" (or
    "Collect to Data Source: name"), "Input Prompts: Maximum|1-10" (or "Maximum input prompts:"), "Confirm: Yes|No",
    "Playback:", "Confirmation:"; connectors "" (next), "digits collected" and "No Input" (see _collect_next)."""
    raw = _fields(_lines("\n".join(a.details)))
    f = dict(raw)
    for key, words in CI_FIELDS.items():
        f[key] = next((raw[w] for w in words if w in raw), None)
    stored = f["store"] or ""
    store = DATA_SOURCE.match(stored)
    prompts = f["prompts"] or "Maximum"
    settings = {"InitialTextToSpeak": f["prompt"] or "", "MaxDigitCount": f["digits"] or "",
                "CollectToDataSource": True, "DataSource": store.group(1) if store else stored,
                "TimeoutCount": "0" if prompts.lower() == "maximum" else prompts,
                "ConfirmInput": f.get("confirm", "no").lower() == "yes",
                "PlaybackTextToSpeak": f.get("playback", ""), "ConfirmationTextToSpeak": f.get("confirmation", "")}
    if not settings["DataSource"]:
        ctx.todo(a, "no \"Store In: $(data source)\" (or \"Collect to Data Source:\") in its box, which VCC requires")
    ctx.todo(a, "its audio files are not in the design: upload them in the portal if it plays any")
    return settings, _collect_next(ctx, a)


CONVERTERS = {"SetDataSource": set_data_source, "DataAnnouncer": announcer, "Menu": menu, "DataRouter": data_router,
              "ScheduleRouter": schedule_router, "DialInConfig": dial_in_config, "Shim": route,
              "SkillTagger": skill_tagger, "DataRetriever": data_connector, "ACD": acd,
              "VirtualAssistant": virtual_assistant, "CallDivert": call_connect_router, "Priority": priority,
              "CallRecording": call_recording, "LoopCounter": loop_counter, "Callback": callback,
              "BotConnector": bot_connector, "DigitStringCollection": collect_input}
KINDS = {"SetDataSource": "Set Data Source", "DataAnnouncer": "Announcer", "Menu": "Menu", "DataRouter": "Data Router",
         "ScheduleRouter": "Schedule Router", "DialInConfig": "Dial In Config", "Shim": "Route To Interaction Plan",
         "SkillTagger": "Skill Tagger", "DataRetriever": "Data Connector", "ACD": "ACD",
         "VirtualAssistant": "Virtual Assistant", "CallDivert": "Call Connect Router",
         "DigitStringCollection": "Collect Input", "Priority": "Queue - Set Priority", "CallRecording": "Call Recording",
         "LoopCounter": "Loop Counter", "Callback": "Callback", "BotConnector": "Bot Connector"}


def drop_stencil(applets: list[Applet]) -> tuple[list[Applet], list[str]]:
    """The applets without the stencil or legend shapes designers keep on the page: applet shapes no connector
    leaves or reaches. A page whose applets are all unconnected (a one-applet plan) keeps them."""
    reached = {t for a in applets for _, t in a.next}
    connected = [a for a in applets if a.next or a.starts or a.name in reached]
    if not connected:
        return applets, []
    return connected, [a.name for a in applets if a not in connected]


def convert(page: Page, applets: list[Applet], read_notes: list[str] | None = None,
            names: dict[str, str] | None = None) -> Design:
    """The plan a design page describes, for import-plan; see Design. names: the account's data source names
    (key -> friendly), to read friendly names and Salesforce labels as that account names them."""
    global _ACCOUNT
    previous, _ACCOUNT = _ACCOUNT, AccountNames(names) if names else None
    try:
        return _convert(page, applets, read_notes)
    finally:
        _ACCOUNT = previous


def _convert(page: Page, applets: list[Applet], read_notes: list[str] | None = None) -> Design:
    applets, stencil = drop_stencil(applets)
    boxes = loose_boxes(page, applets)
    name, props, todo, notes = read_header(boxes, page.name)
    design = Design(page.name, name, props, {}, todo=todo, notes=[*(read_notes or []), *notes])
    if stencil:
        design.notes.append(f"{len(stencil)} applet shapes without any connector are a stencil or legend and are "
                            f"not part of the plan: {', '.join(stencil)}")
    design.numbers = read_numbers(boxes)
    design.skills = read_list(boxes, "List of Skills")
    groups = {}
    for line in read_list(boxes, "List of Groups"):
        m = GROUP_TEXT.match(line)
        if m:
            groups[m.group(2)] = {"groupDisplayId": m.group(2), "groupName": m.group(1)}
    holiday_texts = [s.text for s in page.shapes.values() if any(HOLIDAY_HEADER.match(x) for x in _lines(s.text))]
    ctx = _Context(design, applets, queue_legends(page, applets), holiday_texts)
    out = []
    for a in applets:
        convert_one = CONVERTERS.get(a.type)
        if convert_one is None:
            design.todo.append(f"'{a.name}': {KINDS.get(a.type, a.type)} applets are not converted yet: "
                               "created empty")
            settings, nxt = {}, {}
        else:
            settings, nxt = convert_one(ctx, a)
        entry = {"name": a.name, "kind": KINDS.get(a.type, a.type), "type": a.type, "settings": settings, "next": nxt}
        if a.name in ctx.create_only:
            entry["createOnly"] = ctx.create_only[a.name]
            design.todo.append(f"'{a.name}': created empty and not saved: {ctx.create_only[a.name]}")
        if a.type == "ScheduleRouter":
            entry["scheduleStatuses"] = [k.split(".", 1)[1] for k in nxt if k.startswith("ScheduleMappings.")]
        if a.type == "ACD":
            for g in settings["Groups"]:
                groups.setdefault(g["DisplayId"], {"groupDisplayId": g["DisplayId"], "groupName": g["Name"]})
        out.append(entry)
    out += ctx.extra
    design.groups = sorted(groups.values(), key=lambda g: g["groupDisplayId"])
    acds = [e["name"] for e in out if e["type"] == "ACD"]
    if acds:
        design.todo.append(f"{len(acds)} ACDs: no music file is uploaded offline; visio-import uploads VCC's default "
                           "music and sets its duration")
        design.todo.append(f"{len(acds)} ACDs keep VCC's default ringing tone: no Ringing_<RoutingCountry>.wav in the "
                           "media folder; upload the country's ringing tone in the portal")
    design.reporting_group = reporting_group(page, design, out)
    # The initial applet: the one no connector leads to.
    # (the drawn connectors count: an applet type without converter keeps its connections on the page)
    targets = {t for e in out for t in e["next"].values()} | {t for x in applets for _, t in x.next}
    starts = [e["name"] for e in out if e["name"] not in targets]
    initial = starts[0] if len(starts) == 1 else None
    marked = [x.name for x in applets if any(t.lower() == "start" for t in x.starts)]
    others = [f"'{x.name}' ({', '.join(t for t in x.starts if t.lower() != 'start')})" for x in applets
              if any(t.lower() != "start" for t in x.starts)]
    if others:
        design.notes.append(f"other ways in, marked by Start shapes: {', '.join(others)}")
    if len(marked) == 1:
        initial, starts = marked[0], []
        design.notes.append(f"initial applet: '{initial}', marked by the Start shape")
    elif len(marked) > 1:
        design.todo.append(f"initial applet: several Start shapes ({', '.join(marked)}): the first is used, "
                           f"'{marked[0]}'")
        initial, starts = marked[0], []
    elif not any(x.starts for x in applets) and len(starts) > 1:
        design.todo.append("no Start shape marks the initial applet: draw a shape reading \"Start\" with a "
                           "connector to it")
    if len(starts) > 1:  # a second way in (a transfer back into the plan): the start that reaches the most applets
        graph = {e["name"]: set(e["next"].values()) for e in out}
        for x in applets:
            graph.setdefault(x.name, set()).update(t for _, t in x.next)

        def reach(name: str) -> int:
            seen, todo = set(), [name]
            while todo:
                if (n := todo.pop()) not in seen:
                    seen.add(n)
                    todo += graph.get(n, ())
            return len(seen)

        sizes = sorted(((reach(n), n) for n in starts), reverse=True)
        if sizes[0][0] > sizes[1][0]:
            initial = sizes[0][1]
            design.notes.append(f"initial applet: '{initial}', which reaches the most applets ({sizes[0][0]}); also no "
                                f"connector leads to {', '.join(repr(n) for _, n in sizes[1:])}")
    if initial is None:
        design.todo.append(f"initial applet: {len(starts)} applets have no connector leading to them "
                           f"({', '.join(starts[:5])}): set it in the portal")
    design.doc = {"format": export.FORMAT, "source": {"visio": page.name},
                  "plan": {"name": name, "initialApplet": initial, "reportingGroupName": design.reporting_group},
                  "applets": out,
                  "requires": {"schedules": ctx.schedules, "groups": design.groups}}
    _check_data_sources(design, ctx.va_mappings)
    return design


DEFAULT_MUSIC = "apps/audio/Easylife.wav"  # what a new ACD plays (acd_defaultAudio_Music.har)


def wav_seconds(data: bytes) -> float:
    """A RIFF/WAVE file's length: its data chunk over its byte rate (any encoding, e.g. VCC's A-law defaults)."""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAVE file")
    rate, pos = None, 12
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], int.from_bytes(data[pos + 4:pos + 8], "little")
        if cid == b"fmt ":
            rate = int.from_bytes(data[pos + 16:pos + 20], "little")
        elif cid == b"data" and rate:
            return size / rate
        pos += 8 + size + (size & 1)
    raise ValueError("no fmt or data chunk")


def use_default_music(design: Design, data: bytes, file: str = "media/Easylife.wav") -> int:
    """Upload VCC's default music to every ACD, with its duration (user, 2026-11-30: the live ACDs' music is the
    default file uploaded again, 73 seconds, which VCC can only record with a file). Returns the seconds."""
    seconds = int(wav_seconds(data))
    acds = [a for a in design.doc["applets"] if a["type"] == "ACD"]
    for a in acds:
        a["settings"]["MusicDuration"] = str(seconds)
        a["media"] = [m for m in a.get("media", []) if m["property"] != "MusicFile"] + [
            {"property": "MusicFile", "file": file, "name": None}]
    design.todo = [t for t in design.todo if "no music file is uploaded offline" not in t]
    design.notes.append(f"{len(acds)} ACDs: VCC's default music ({DEFAULT_MUSIC.rsplit('/', 1)[1]}) is uploaded as their "
                        f"music file, music duration {seconds} seconds, as in the live plans")
    return seconds


SILENCE = "Silence.wav"


def use_media_folder(design: Design, media: "Path") -> list[tuple[str, "Path"]]:
    """Audio from the design's media folder (user, 2026-12-01): an ACD without queue announcements (or "music
    only") gets Silence.wav as its first announcement; every ACD and Call Connect Router gets
    Ringing_<RoutingCountry>.wav as its ringing tone when the folder has it. Returns (plan file, source file)
    pairs to copy next to plan.json."""
    acds = [a for a in design.doc["applets"] if a["type"] == "ACD"]
    routers = [a for a in design.doc["applets"] if a["type"] == "CallDivert"]
    if not acds and not routers:
        return []
    country = design.properties.get("RoutingCountry", "")
    ringing = media / f"Ringing_{country}.wav" if country else None
    silence = media / SILENCE
    files: list[tuple[str, Path]] = []
    quiet = [a for a in acds if not any(a["settings"].get(k) for k in ACD_ANNOUNCEMENTS)]
    if quiet and silence.is_file():
        files.append((f"media/{SILENCE}", silence))
        for a in quiet:
            a["media"] = [m for m in a.get("media", []) if m["property"] != "Announcement1"] + [
                {"property": "Announcement1", "file": f"media/{SILENCE}", "name": None}]
        design.notes.append(f"{len(quiet)} ACDs without queue announcements get {SILENCE} as their first announcement")
    elif quiet:
        design.todo.append(f"{len(quiet)} ACDs have no queue announcements and {silence} is missing: VCC's default first "
                           "announcement stays")
    if ringing is not None and ringing.is_file():
        files.append((f"media/{ringing.name}", ringing))
        for a in acds:
            a["media"] = [m for m in a.get("media", []) if m["property"] != "RingingAnnouncement"] + [
                {"property": "RingingAnnouncement", "file": f"media/{ringing.name}", "name": None}]
        for a in routers:  # its ringing audio, as the editor saves it: the uploaded file's ID in RingingAudio
            a["settings"]["RingingAudio"] = {"AppletMedia": {"Id": None, "AccountId": 0, "Path": None, "Name": None,
                                                             "DefaultLanguage": None, "AvailableMediaMetadata": None},
                                             "TextToSpeech": "", "RuntimeUrl": None}
            # VCC names this audio after the uploaded file (JPlana, 2026-12-01), unlike an ACD's
            a["media"] = [m for m in a.get("media", []) if m["property"] != "RingingAudio"] + [
                {"property": "RingingAudio", "file": f"media/{ringing.name}", "name": ringing.stem}]
        design.todo = [t for t in design.todo if "keep VCC's default ringing tone" not in t]
        if acds:
            design.notes.append(f"{len(acds)} ACDs get {ringing.name} as their ringing tone")
        if routers:
            design.notes.append(f"{len(routers)} Call Connect Router{'s' if len(routers) > 1 else ''} get "
                                f"{ringing.name} as {'their' if len(routers) > 1 else 'its'} ringing audio")
    elif routers:
        design.todo.append(f"{len(routers)} Call Connect Router{'s' if len(routers) > 1 else ''} keep VCC's default "
                           "ringing audio: no Ringing_<RoutingCountry>.wav in the media folder")
    return files


def _check_data_sources(design: Design, va_mappings: dict[str, tuple[list, list]] | None = None) -> None:
    """Data sources the plan reads that nothing in the design sets: named like one it sets is likely a typo.
    The VAs' mappings (to add in the portal) count: as the applets would be with them."""
    applets = [a if a["name"] not in (va_mappings or {}) else
               {**a, "settings": {**a["settings"], export.VA_TO: va_mappings[a["name"]][0],
                                  export.VA_BACK: va_mappings[a["name"]][1]}}
               for a in design.doc["applets"]]
    set_by_design = {n.lower() for a in applets for n in export.data_sources_created(a)}
    set_by_design |= {k.lower() for k in design.properties}
    set_by_design |= {k.lower() for n in design.numbers for k in n["properties"]}
    names = sorted({n for a in applets for n in export.data_sources_created(a)} | set(design.properties))
    for a in applets:
        for ds in sorted(export.data_sources_used(a)):
            if ds.lower() in set_by_design or ds.lower() in SYSTEM_DATA_SOURCES or "|" in ds:
                continue
            near = difflib.get_close_matches(ds, names, n=1, cutoff=0.75)
            if near:
                design.todo.append(f"'{a['name']}' reads data source '{ds}', which nothing in the design sets: "
                                   f"is '{near[0]}' meant?")


def match_core_plans(design: Design, plan_names: list[str]) -> None:
    """Point each route at the target account's plan of that name; a near name (a typo in the design, e.g.
    "intially") is used with a note. Routes to plans the account lacks stay as drawn (import-plan creates
    them without saving, with a warning)."""
    for a in design.doc["applets"]:
        if a["type"] != "Shim" or not a["settings"].get("TargetPlan"):
            continue
        want = a["settings"]["TargetPlan"]
        if want in plan_names:
            continue
        near = [same] if (same := find_name(want, plan_names, cut=False)) else \
            difflib.get_close_matches(want, plan_names, n=1, cutoff=0.9)
        if near:
            a["settings"]["TargetPlan"] = near[0]
            design.notes.append(f"'{a['name']}': routes to '{near[0]}' (the design says '{want}')")
        else:
            design.todo.append(f"'{a['name']}': Interaction Plan '{want}' does not exist in the target account")
