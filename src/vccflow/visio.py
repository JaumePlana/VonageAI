"""Read Interaction Plan designs from Visio files (.vsdx).

A .vsdx file is a ZIP of XML (Open Packaging Conventions): visio/pages/pages.xml names the pages, each
visio/pages/pageN.xml holds its shapes (text, cells such as FillForegnd, PinX, PinY) and its connections
(<Connect FromSheet=connector ToSheet=shape FromCell=BeginX|EndX>). No Visio is needed.

Viessmann's designs (user, 2026-11-30): each page is an Interaction Plan; a shape's fill colour gives the
applet type (the legend "LEGENDE UND SHAPE TEMPLATES"); its text is the applet name, 1 to 1; boxes next to
an applet (white, green, pale green) describe its settings; connector labels give the branch (a menu key,
a router value, a schedule status, Success / Failure, an ACD breakout).
"""

from __future__ import annotations

import math
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from vccflow import names

NS = {"v": "http://schemas.microsoft.com/office/visio/2012/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
REL_ID = "{%s}id" % NS["r"]

# Fill colour -> applet type (appletType for AppletCreate/Create), from the designs' legend.
VIESSMANN_COLOURS = {
    "#b7dde8": "SetDataSource",
    "#d68c1c": "DataRouter",
    "#7030a0": "DataAnnouncer",
    "#0070c0": "Menu",
    "#31859b": "ScheduleRouter",
    "#a21ceb": "DialInConfig",
    "#c05046": "SkillTagger",
    "#9dbb61": "DataRetriever",
    "#000000": "ACD",
    "#d8d8d8": "CallDivert",
    "#b418cc": "DigitStringCollection",
    "#f9c499": "VirtualAssistant",
    "#002060": "Shim",  # Route to Interaction Plan, "CORE Function: <plan>"
    "#fff2cc": "LoopCounter",  # light yellow: in the FR design's legend since 2026-12-14
    # Not in the designs' legend: proposed by vccflow (2026-12-01) for the other types it copies; to confirm.
    "#ff99cc": "Priority",  # Queue - Set Priority
    "#ffc000": "CallRecording",
    "#996633": "Callback",
    "#b1a0c7": "BotConnector",
}
CORE_TARGET = "#ffff00"  # the applet jumped to in the CORE plan: not created, it names the route's target
# Shapes that describe the applet next to them, not applets.
DETAIL_FILLS = {None, "#ffffff", "#00b050", "#ebf1df", "#f2f2f2", "#ff0000"}
# A small red box with a number on an ACD names its queue announcements; the same number elsewhere on the
# page heads the boxes that give them ("Queue Announcements Name: WaitingQueue2a", "Music only").
MARKER_FILL = "#ff0000"
MARKER = re.compile(r"^[0-9]+$")
# VCC accepts only letters, digits and spaces in applet names ("Applet name contains non alpha-numeric
# characters", JPlana 2026-11-30, for "Schedule FR OT + Holidays"; the user: ':'). Others become spaces:
# "CORE Function: X" is named "CORE Function X", as the live plans are; "+" becomes "and" (user,
# 2026-11-30: "Schedule OT + Holidays" -> "Schedule OT and Holidays"); spaces in a row become one.
# At most 50 characters (JPlana 2026-11-30: 50 created, 51 refused with the same message).
NAME_MAX = names.NAME_MAX


def _valid_char(ch: str) -> str:
    return ch if ch.isalnum() or ch == " " else " "


@dataclass
class Shape:
    id: str
    text: str
    fill: str | None
    x: float
    y: float
    w: float
    h: float
    raw: str = ""  # the text as typed, empty lines kept (a yellow shape's "<plan>\n\n<applet>")


@dataclass
class Applet:
    name: str  # as VCC will name it
    type: str
    shape: Shape
    next: list[tuple[str, str]] = field(default_factory=list)  # (connector label, target applet name)
    details: list[str] = field(default_factory=list)  # texts of the boxes next to it, lines kept
    boxes: list[Shape] = field(default_factory=list, repr=False)  # those boxes
    core_target: str | None = None  # Route to Interaction Plan: the applet in the CORE plan (yellow shape)
    core_plan: str | None = None  # and the CORE plan, when the yellow shape names it ("<plan>\n\n<applet>")
    starts: list[str] = field(default_factory=list)  # texts of the Start shapes connected to it ("Start", "Start (x)")


@dataclass
class Page:
    name: str  # as the tab shows it (Name; NameU keeps the name the page was created with)
    shapes: dict[str, Shape]
    connectors: list[tuple[str | None, str | None, str]]  # (from shape id, to shape id, label)
    connector_ends: list[tuple[float, float] | None] = field(default_factory=list)  # where each one ends
    crossed_out: list[str] = field(default_factory=list)  # texts of the shapes crossed out with an X, left out
    legend: dict[str, str] = field(default_factory=dict)  # fill -> applet type, from the file's legends


# The applet types a legend sample may name (its whole text), as the designs' legends word them.
LEGEND_TYPES = {
    "set data source": "SetDataSource", "data router": "DataRouter", "announcer": "DataAnnouncer",
    "data announcer": "DataAnnouncer", "menu": "Menu", "schedule router": "ScheduleRouter",
    "dial in config": "DialInConfig", "dial-in config": "DialInConfig", "skill tagger": "SkillTagger",
    "data connector": "DataRetriever", "acd": "ACD", "acd (queue)": "ACD", "call connect router": "CallDivert",
    "collect input": "DigitStringCollection", "virtual assistant": "VirtualAssistant",
    "virtual agent": "VirtualAssistant", "route to interaction plan": "Shim", "priority": "Priority",
    "queue - set priority": "Priority", "queue set priority": "Priority", "call recording": "CallRecording",
    "loop counter": "LoopCounter", "callback": "Callback", "bot connector": "BotConnector",
}
# A settings box holds "<name>: <value>", "<name> = <value>" or "<name> | <value>" lines (or a "<name>:" header);
# an applet's text is a name (user, 2026-12-14).
SETTINGS_LINE = re.compile(r"^[^:=|]*\S[^:=|]*\s*(:|=|\|)")


def looks_like_settings(text: str) -> bool:
    """Whether a shape's text reads as settings rather than as a name."""
    return any(SETTINGS_LINE.match(line.strip()) for line in text.splitlines() if line.strip())


def connected_ids(page: Page) -> set[str]:
    return {i for a, b, _ in page.connectors for i in (a, b) if i}


def legend_colours(pages: list[Page]) -> dict[str, str]:
    """Fill -> applet type from the legends of a file's pages: a shape no connector touches whose whole text
    names an applet type ("Loop Counter", "Collect Input", "ACD (queue)"), whatever its colour (user,
    2026-12-14: the FR design's light yellow Loop Counter, added to its legend)."""
    found: dict[str, str] = {}
    for page in pages:
        touched = connected_ids(page)
        for s in page.shapes.values():
            kind = LEGEND_TYPES.get(re.sub(r"\s+", " ", s.text).strip().lower())
            if kind and s.fill and s.id not in touched:
                found.setdefault(s.fill, kind)
    return found


def _text(shape: ET.Element) -> str:
    """The shape's text, its lines kept (tables "Data Source | Value" need them), spaces collapsed."""
    t = shape.find("v:Text", NS)
    if t is None:
        return ""
    lines = (re.sub(r"\s+", " ", line).strip() for line in "".join(t.itertext()).splitlines())
    return "\n".join(line for line in lines if line)


def _cell(shape: ET.Element, name: str) -> str | None:
    c = shape.find(f"v:Cell[@N='{name}']", NS)
    return c.get("V") if c is not None else None


def _num(shape: ET.Element, name: str, default: float = 0.0) -> float:
    try:
        return float(_cell(shape, name))
    except (TypeError, ValueError):
        return default


def _masters(z: zipfile.ZipFile) -> dict[str, tuple[str | None, float, float]]:
    """Master ID -> (fill, width, height) of its first shape: a shape without its own cells takes its
    master's (the designs' ACD shapes have no size of their own)."""
    if "visio/masters/masters.xml" not in z.namelist():
        return {}
    masters = ET.fromstring(z.read("visio/masters/masters.xml"))
    rels = {r.get("Id"): r.get("Target")
            for r in ET.fromstring(z.read("visio/masters/_rels/masters.xml.rels"))}
    fills = {}
    for m in masters.findall("v:Master", NS):
        rel = m.find("v:Rel", NS)
        try:
            xml = ET.fromstring(z.read("visio/masters/" + rels[rel.get(REL_ID)]))
            first = xml.find(".//v:Shape", NS)
            fills[m.get("ID")] = ((_cell(first, "FillForegnd"), _num(first, "Width"), _num(first, "Height"))
                                  if first is not None else (None, 0.0, 0.0))
        except (KeyError, AttributeError):
            fills[m.get("ID")] = (None, 0.0, 0.0)
    return fills


def _shapes(parent: ET.Element, masters: dict, dx: float = 0.0, dy: float = 0.0):
    """Every shape, groups' members included, with page coordinates (members are placed relative to their
    group's bottom-left corner; rotation is not handled)."""
    for s in parent.findall("v:Shapes/v:Shape", NS):
        x, y = dx + _num(s, "PinX"), dy + _num(s, "PinY")
        m_fill, m_w, m_h = masters.get(s.get("Master"), (None, 0.0, 0.0))
        w, h = _num(s, "Width") or m_w, _num(s, "Height") or m_h
        fill = _cell(s, "FillForegnd") or m_fill
        t = s.find("v:Text", NS)
        yield Shape(s.get("ID"), _text(s), fill.lower() if fill else None, x, y, w, h,
                    "".join(t.itertext()) if t is not None else ""), s
        yield from _shapes(s, masters, x - _num(s, "LocPinX"), y - _num(s, "LocPinY"))


def _line(el: ET.Element) -> tuple[float, float, float, float] | None:
    """A drawn line (1-D shape without text): its begin and end points."""
    pts = [_cell(el, c) for c in ("BeginX", "BeginY", "EndX", "EndY")]
    if None in pts or _text(el):
        return None
    return tuple(float(v) for v in pts)  # type: ignore[return-value]


def _crosses(a: tuple, b: tuple) -> bool:
    """Whether two segments cross."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    p1, p2, q1, q2 = a[:2], a[2:], b[:2], b[2:]
    return side(p1, p2, q1) * side(p1, p2, q2) < 0 and side(q1, q2, p1) * side(q1, q2, p2) < 0


def _crossed_out(shapes: dict[str, Shape], cells: dict[str, ET.Element]) -> list[str]:
    """The shapes with text crossed out by two lines forming an X over them (user, 2026-12-09: the FR design's
    "Queue Announcements / Name: WaitingQueue2b" is crossed out: not needed), and the two lines: a shape is
    crossed out when its centre lies inside the X's frame."""
    lines = {i: seg for i, el in cells.items() if i in shapes and (seg := _line(el)) is not None}
    out: list[str] = []
    ids = list(lines)
    for n, i in enumerate(ids):
        for j in ids[n + 1:]:
            a, b = lines[i], lines[j]
            if not _crosses(a, b):
                continue
            xs, ys = (a[0], a[2], b[0], b[2]), (a[1], a[3], b[1], b[3])
            for sid, s in shapes.items():
                if (sid not in lines and s.text and sid not in out
                        and min(xs) <= s.x <= max(xs) and min(ys) <= s.y <= max(ys)):
                    out.append(sid)
            out += [x for x in (i, j) if x not in out]
    return out


def read_pages(path: Path) -> list[Page]:
    """Every page of a .vsdx: its shapes and its connectors with their labels."""
    with zipfile.ZipFile(path) as z:
        pages = ET.fromstring(z.read("visio/pages/pages.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("visio/pages/_rels/pages.xml.rels"))}
        masters = _masters(z)
        out = []
        for pg in pages.findall("v:Page", NS):
            xml = ET.fromstring(z.read("visio/pages/" + rels[pg.find("v:Rel", NS).get(REL_ID)]))
            found = list(_shapes(xml, masters))
            shapes = {s.id: s for s, _ in found}
            cells = {s.id: el for s, el in found}
            ends: dict[str, dict[str, str]] = {}
            for c in xml.findall("v:Connects/v:Connect", NS):
                end = "from" if (c.get("FromCell") or "").startswith("Begin") else "to"
                ends.setdefault(c.get("FromSheet"), {})[end] = c.get("ToSheet")
            connectors = [(e.get("from"), e.get("to"), shapes[cid].text if cid in shapes else "")
                          for cid, e in ends.items()]
            end_points = []
            for cid in ends:
                el = cells.get(cid)
                x, y = (_cell(el, "EndX"), _cell(el, "EndY")) if el is not None else (None, None)
                end_points.append((float(x), float(y)) if x is not None and y is not None else None)
            for cid in ends:  # a connector is not a shape of the design
                shapes.pop(cid, None)
            crossed = _crossed_out(shapes, cells)
            out.append(Page(pg.get("Name") or pg.get("NameU"), shapes, connectors, end_points,
                            [shapes.pop(i).text for i in crossed]))
    legend = legend_colours(out)
    for page in out:
        page.legend = legend
    return out


@dataclass
class Picture:
    title: str  # the short text just above it ("" when none)
    data: bytes
    name: str  # file name in the .vsdx, e.g. image1.png
    x: float
    top: float
    w: float
    h: float


def page_pictures(path: Path, page_name: str, reach: float = 2.0) -> list[Picture]:
    """The pictures (images pasted on the page) of one page, top to bottom, each with the title above it: the
    nearest short, one-line text without fill whose bottom is at most `reach` above the picture's top and
    which lies over it (Viessmann's designs: "Service and SpareParts" and "Dispatching" over the IVR flows)."""
    with zipfile.ZipFile(path) as z:
        pages = ET.fromstring(z.read("visio/pages/pages.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("visio/pages/_rels/pages.xml.rels"))}
        page = next((pg for pg in pages.findall("v:Page", NS) if page_name in (pg.get("NameU"), pg.get("Name"))), None)
        if page is None:
            return []
        part = rels[page.find("v:Rel", NS).get(REL_ID)]
        xml = ET.fromstring(z.read("visio/pages/" + part))
        rel_file = "visio/pages/_rels/" + part.rsplit("/", 1)[-1] + ".rels"
        targets = ({r.get("Id"): r.get("Target") for r in ET.fromstring(z.read(rel_file))}
                   if rel_file in z.namelist() else {})
        texts, found = [], []
        for s, el in _shapes(xml, _masters(z)):
            data = el.find("v:ForeignData", NS)
            rel = data.find("v:Rel", NS) if data is not None else None
            if rel is not None and rel.get(REL_ID) in targets:
                media = "visio/" + targets[rel.get(REL_ID)].replace("../", "")
                if media in z.namelist():
                    top = s.y - _num(el, "LocPinY", s.h / 2) + s.h
                    found.append((s, top, media))
            elif s.text and "\n" not in s.text and len(s.text) <= 60 and s.fill in (None, "#ffffff"):
                texts.append(s)
        out = []
        for s, top, media in found:
            left = s.x - s.w / 2
            over = [t for t in texts if left - 0.5 <= t.x <= left + s.w + 0.5 and 0 <= (t.y - t.h / 2) - top <= reach]
            title = min(over, key=lambda t: (t.y - t.h / 2) - top).text if over else ""
            out.append(Picture(title, z.read(media), media.rsplit("/", 1)[-1], s.x, top, s.w, s.h))
    # A picture beside a titled one, at about the same height, shares its title (one title over two images).
    for p in out:
        if not p.title:
            near = [q for q in out if q.title and abs(q.top - p.top) <= 1.5
                    and abs(q.x - p.x) - (q.w + p.w) / 2 <= reach]
            if near:
                p.title = min(near, key=lambda q: abs(q.x - p.x)).title
    return sorted(out, key=lambda p: (-round(p.top, 1), p.x))


def applet_name(text: str, cut: bool = True) -> str:
    """The applet name VCC takes for a shape's text: letters, digits and spaces only, at most NAME_MAX
    characters (a longer name is cut at the last whole word that fits; not with cut=False: the whole name,
    for data sources named after the applet)."""
    name = re.sub(r"\s*\+\s*", " and ", text)
    name = re.sub(r"\s+", " ", "".join(map(_valid_char, name))).strip()
    if cut and len(name) > NAME_MAX:
        cut = name[:NAME_MAX + 1].rsplit(" ", 1)[0]
        name = cut if cut and len(cut) <= NAME_MAX else name[:NAME_MAX]
    return name.strip()


def _distance(a: Shape, b: Shape) -> float:
    """Gap between two shapes' boxes (0 when they overlap)."""
    gx = max(0.0, abs(a.x - b.x) - (a.w + b.w) / 2)
    gy = max(0.0, abs(a.y - b.y) - (a.h + b.h) / 2)
    return math.hypot(gx, gy)


def core_names(text: str) -> tuple[str | None, str]:
    """A yellow shape's (plan, applet): "<plan>", an empty line, "<applet>" (user, 2026-12-11), or only the
    applet's name (the older designs)."""
    parts = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    if len(parts) >= 2:
        return re.sub(r"\s+", " ", " ".join(parts[:-1])).strip(), applet_name(parts[-1])
    return None, applet_name(text)


def is_marker(s: Shape) -> bool:
    return s.fill == MARKER_FILL and bool(MARKER.match(s.text))


def loose_boxes(page: Page, applets: list[Applet]) -> list[Shape]:
    """The page's text boxes that describe no applet: the plan's header, phone numbers, lists of groups
    and skills, queue announcement legends, notes."""
    taken = {b.id for a in applets for b in a.boxes} | {a.shape.id for a in applets}
    boxes = box_ids(page, page_colours(page))
    return [s for s in page.shapes.values() if s.text and s.id in boxes and s.id not in taken]


def _lines_of(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def page_colours(page: Page, colours: dict[str, str] = VIESSMANN_COLOURS,
                 notes: list[str] | None = None) -> dict[str, str]:
    """The applet colours of a page: the designs' ones, with the file's legend on top."""
    out = dict(colours)
    for fill, kind in page.legend.items():
        if notes is not None and out.get(fill) not in (None, kind):
            notes.append(f"the legend gives colour {fill} to {kind} (not {out[fill]})")
        out[fill] = kind
    return out


def box_ids(page: Page, colours: dict[str, str]) -> set[str]:
    """The shapes that describe settings, not applets (user, 2026-12-14): white, transparent or another box
    colour; or, in any colour (pink marks changed wording), no connector and settings for text ("X: y",
    "X = y", "X | y"). A white shape with connectors is an applet only when the legend makes white one."""
    touched = connected_ids(page)
    out = set()
    for s in page.shapes.values():
        if not s.text or s.fill == CORE_TARGET:
            continue
        if s.fill in colours and (s.id in touched or not looks_like_settings(s.text)):
            continue
        if s.fill in DETAIL_FILLS or (s.id not in touched and looks_like_settings(s.text)):
            out.add(s.id)
    return out


def _overlapping_labels(page: Page, by_shape: dict[str, Applet], notes: list[str],
                        close: float = 0.05) -> list[str]:
    """Connector labels, an unlabelled one taking the label of the connector it is drawn over: connectors
    from applets of the same type ending at the same point of the same applet, one of them labelled (the
    designs label only one of overlapping connectors, user 2026-11-30: three ACDs' "Queue Length = 15")."""
    labels = [label for _, _, label in page.connectors]
    ends = page.connector_ends or [None] * len(labels)
    for i, (src, dst, label) in enumerate(page.connectors):
        a, b = by_shape.get(src), by_shape.get(dst)
        if label or not a or not b or ends[i] is None:
            continue
        found = [(math.dist((a.shape.x, a.shape.y), (by_shape[s2].shape.x, by_shape[s2].shape.y)), lab,
                  by_shape[s2].name)
                 for j, (s2, d2, lab) in enumerate(page.connectors)
                 if lab and d2 == dst and s2 != src and ends[j] is not None and by_shape.get(s2) is not None
                 and by_shape[s2].type == a.type and math.dist(ends[i], ends[j]) <= close]
        if not found:
            continue
        _, labels[i], source = min(found)
        if len({lab for _, lab, _ in found}) == 1:
            notes.append(f"the connector from '{a.name}' to '{b.name}' has no label: it is drawn over one labelled "
                         f"'{labels[i]}', which it takes")
        else:  # FR, 2026-12-01: "Queue Length = 3" (Dispatching) and "= 15" (SpareParts) end at the same point
            notes.append(f"the connector from '{a.name}' to '{b.name}' has no label: it is drawn over several "
                         f"({', '.join(sorted({repr(lab) for _, lab, _ in found}))}); it takes '{labels[i]}', the "
                         f"label of the nearest applet's, '{source}'")
    return labels


# A shape reading "Start" marks the initial applet with its connector; "Start (Transfer)" and the like mark other
# ways in, for the reader (user, 2026-12-05).
START_TEXT = re.compile(r"^start(\s*\(.*\))?$", re.I | re.S)


def page_applets(page: Page, colours: dict[str, str] = VIESSMANN_COLOURS,
                 near: float = 1.0) -> tuple[list[Applet], list[str]]:
    """The applets a page designs, with their connections by name and their detail boxes; and the notes
    about what could not be read (unknown colours, connectors to nothing, duplicate names)."""
    notes: list[str] = []
    colours = page_colours(page, colours, notes)
    boxes = box_ids(page, colours)
    for text in page.crossed_out:
        if text:
            notes.append(f"crossed out, left out: '{' / '.join(text.splitlines())[:80]}'")
    applets: dict[str, Applet] = {}
    by_shape: dict[str, Applet] = {}
    targets: dict[str, Shape] = {}
    # Colour samples inside a frame titled "LEGEND" ("LEGENDE UND SHAPE TEMPLATES") are not applets.
    frames = [s for s in page.shapes.values() if re.match(r"^LEGEND", s.text.strip(), re.I) and s.w > 1 and s.h > 1]

    def in_legend(s: Shape) -> bool:
        return any(abs(s.x - f.x) <= f.w / 2 and abs(s.y - f.y) <= f.h / 2 for f in frames if f is not s)

    start_shapes: dict[str, Shape] = {}
    for s in page.shapes.values():
        if not s.text:
            continue
        if s.fill in colours and in_legend(s):
            continue
        if START_TEXT.match(s.text.strip()) and not in_legend(s):
            start_shapes[s.id] = s  # any colour: the shape marking where calls come in
            continue
        if s.id in boxes:
            if s.fill not in DETAIL_FILLS and s.fill not in colours:
                notes.append(f"shape '{' / '.join(_lines_of(s.text))[:60]}' has colour {s.fill}, which is not an applet "
                             "colour, and no connector: read as a settings box")
            continue
        if s.fill in colours:
            name = applet_name(s.text)
            if name in applets:
                notes.append(f"two shapes are named '{name}': the second is ignored")
                continue
            a = Applet(name, colours[s.fill], s)
            applets[name] = by_shape[s.id] = a
            drawn = re.sub(r"\s+", " ", s.text).strip()
            if re.sub(r"\s*:\s*", " ", drawn) != name:
                spelled = re.sub(r"\s+", " ", drawn.replace(":", " ").replace("+", " and ")).strip()
                why = [w for w, hit in (
                    ("'+' becomes 'and'", "+" in drawn),
                    ("VCC accepts only letters, digits and spaces", any(not (c.isalnum() or c in " +:") for c in drawn)),
                    (f"VCC accepts {NAME_MAX} characters at most", len(spelled) > NAME_MAX)) if hit]
                notes.append(f"shape '{drawn}' is named '{name}'" + (f": {'; '.join(why)}" if why else ""))
        elif s.fill == CORE_TARGET:
            targets[s.id] = s
        elif s.fill not in DETAIL_FILLS:
            notes.append(f"shape '{applet_name(s.text)[:60]}' has colour {s.fill}, which is not in the legend: ignored")
    # A route's connector to a yellow shape names the applet it jumps to in the CORE plan; the yellow
    # shape's own connector is where the call returns, which is also the route's failure applet.
    route_of: dict[str, Applet] = {}
    for src, dst, _ in page.connectors:
        a = by_shape.get(src)
        if a and a.type == "Shim" and dst in targets:
            a.core_plan, a.core_target = core_names(targets[dst].raw or targets[dst].text)
            route_of[dst] = a
    labels = _overlapping_labels(page, by_shape, notes)
    for (src, dst, _), label in zip(page.connectors, labels):
        a, b = by_shape.get(src), by_shape.get(dst)
        if a and b:
            if (label, b.name) not in a.next:
                a.next.append((label, b.name))
        elif src in route_of and b:
            route_of[src].next.append(("return", b.name))
        elif src in start_shapes and b:
            b.starts.append(re.sub(r"\s+", " ", start_shapes[src].text).strip())
        elif (a and dst is None) or (b and src is None):
            notes.append(f"a connector from '{a.name if a else '?'}' to '{b.name if b else '?'}' is not "
                         "attached at both ends")
    # Each detail box goes to the nearest applet; a numbered marker only to the applet it sits on.
    for s in page.shapes.values():
        if s.text and s.id in boxes and applets and s.id not in start_shapes:
            best = min(applets.values(), key=lambda a: _distance(a.shape, s))
            reach = 0.0 if is_marker(s) else near
            if _distance(best.shape, s) <= reach:
                best.details.append(s.text)
                best.boxes.append(s)
    return list(applets.values()), notes
