"""Reading Interaction Plan designs from Visio (.vsdx): shapes, colours, connectors and detail boxes."""

import zipfile

from vccflow import visio

V = "http://schemas.microsoft.com/office/visio/2012/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def shape(i, text, x, y, fill=None, w=2.0, h=1.0, master=None):
    cells = f'<Cell N="PinX" V="{x}"/><Cell N="PinY" V="{y}"/>'
    if w is not None:
        cells += f'<Cell N="Width" V="{w}"/><Cell N="Height" V="{h}"/>'
    if fill:
        cells += f'<Cell N="FillForegnd" V="{fill}"/>'
    m = f' Master="{master}"' if master else ""
    return f'<Shape ID="{i}"{m}>{cells}<Text>{text}</Text></Shape>'


def connector(i, src, dst, label=""):
    return (shape(i, label, 0, 0, w=0, h=0),
            f'<Connect FromSheet="{i}" FromCell="BeginX" ToSheet="{src}"/>'
            f'<Connect FromSheet="{i}" FromCell="EndX" ToSheet="{dst}"/>')


def vsdx(path, shapes, connects, masters=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("visio/pages/pages.xml", f'<Pages xmlns="{V}" xmlns:r="{R}"><Page NameU="FR Hotline Voice">'
                                            '<Rel r:id="rId1"/></Page></Pages>')
        z.writestr("visio/pages/_rels/pages.xml.rels",
                   '<Relationships><Relationship Id="rId1" Target="page1.xml"/></Relationships>')
        z.writestr("visio/pages/page1.xml", f'<PageContents xmlns="{V}"><Shapes>{"".join(shapes)}</Shapes>'
                                            f'<Connects>{"".join(connects)}</Connects></PageContents>')
        if masters:
            z.writestr("visio/masters/masters.xml", f'<Masters xmlns="{V}" xmlns:r="{R}">'
                       + "".join(f'<Master ID="{m}"><Rel r:id="m{m}"/></Master>' for m in masters) + "</Masters>")
            z.writestr("visio/masters/_rels/masters.xml.rels", "<Relationships>" + "".join(
                f'<Relationship Id="m{m}" Target="master{m}.xml"/>' for m in masters) + "</Relationships>")
            for m, (fill, w, h) in masters.items():
                z.writestr(f"visio/masters/master{m}.xml", f'<MasterContents xmlns="{V}"><Shapes>'
                           + shape(1, "", 0, 0, fill, w, h) + "</Shapes></MasterContents>")
    return path


def test_applets_by_colour_named_by_their_text_and_connected_by_label(tmp_path):
    c1, k1 = connector(10, "1", "2", "1")
    c2, k2 = connector(11, "1", "3", "No Input")
    path = vsdx(tmp_path / "d.vsdx", [
        shape(1, "Menu IVR for Service", 10, 10, "#0070C0"),
        shape(2, "Set IVR Selection 1 Service Gas", 5, 5, "#B7DDE8"),
        shape(3, "Set No Service Option Selected", 15, 5, "#B7DDE8"),
        shape(4, "Announcement Type: Dynamic Announce From: $(zANN MenuIVRForService)", 12.5, 10, w=2, h=1),
        c1, c2], [k1, k2])
    page, = visio.read_pages(path)
    applets, notes = visio.page_applets(page)
    by = {a.name: a for a in applets}
    assert set(by) == {"Menu IVR for Service", "Set IVR Selection 1 Service Gas", "Set No Service Option Selected"}
    assert by["Menu IVR for Service"].type == "Menu" and by["Set No Service Option Selected"].type == "SetDataSource"
    assert by["Menu IVR for Service"].next == [("1", "Set IVR Selection 1 Service Gas"),
                                               ("No Input", "Set No Service Option Selected")]
    # The box next to the menu describes it.
    assert by["Menu IVR for Service"].details == ["Announcement Type: Dynamic Announce From: $(zANN MenuIVRForService)"]
    assert notes == []


def test_a_core_function_route_jumps_to_the_yellow_applet_and_returns_through_its_connector(tmp_path):
    c1, k1 = connector(10, "1", "2")
    c2, k2 = connector(11, "2", "3")
    path = vsdx(tmp_path / "d.vsdx", [
        shape(1, "CORE Function: Get Equipment Data", 10, 10, "#002060"),
        shape(2, "Get Salesforce Access Token", 14, 10, "#FFFF00"),
        shape(3, "Set CoreFlag FRRoutingCategory", 18, 10, "#B7DDE8"), c1, c2], [k1, k2])
    applets, _ = visio.page_applets(visio.read_pages(path)[0])
    route = next(a for a in applets if a.type == "Shim")
    # ':' is not accepted in applet names: named as the live plans name them.
    assert route.name == "CORE Function Get Equipment Data"
    assert route.core_target == "Get Salesforce Access Token"
    assert route.next == [("return", "Set CoreFlag FRRoutingCategory")]
    assert "Get Salesforce Access Token" not in {a.name for a in applets}  # in the CORE plan, not created here


def test_applet_names_keep_only_letters_digits_and_spaces(tmp_path):
    # VCC: "Applet name contains non alpha-numeric characters" for "Schedule FR OT + Holidays".
    path = vsdx(tmp_path / "d.vsdx", [shape(1, "Schedule FR OT + Holidays", 10, 10, "#31859B")], [])
    applets, notes = visio.page_applets(visio.read_pages(path)[0])
    assert [a.name for a in applets] == ["Schedule FR OT and Holidays"]  # "+" -> "and" (user)
    assert notes == ["shape 'Schedule FR OT + Holidays' is named 'Schedule FR OT and Holidays': '+' becomes 'and'"]
    assert visio.applet_name("Announcer  Welcome") == "Announcer Welcome"
    assert visio.applet_name("Check Team / Menu") == "Check Team Menu"
    # Longer than 50 (VCC refuses 51): cut at the last whole word.
    long = "CORE Function: Set Call Recording Choice and Get Voicecall intially"
    assert visio.applet_name(long) == "CORE Function Set Call Recording Choice and Get"


def test_a_shape_takes_its_size_and_colour_from_its_stencil_shape(tmp_path):
    # The designs' ACD shapes have no size of their own: without it, boxes went to the wrong applet.
    path = vsdx(tmp_path / "d.vsdx", [
        shape(1, "Queue FR Service Gas Voice", 10, 5, w=None, master="7"),
        shape(2, "Check QueueName for Routing", 10, 9, "#D68C1C"),
        shape(3, "Group: FR Service (3301)", 11.4, 5.9, w=1.9, h=0.4)], [], masters={"7": ("#000000", 3.0, 1.5)})
    applets, _ = visio.page_applets(visio.read_pages(path)[0])
    by = {a.name: a for a in applets}
    assert by["Queue FR Service Gas Voice"].type == "ACD"
    assert by["Queue FR Service Gas Voice"].details == ["Group: FR Service (3301)"]
    assert by["Check QueueName for Routing"].details == []


def test_duplicates_unknown_colours_and_loose_connectors_are_noted(tmp_path):
    c1, k1 = connector(10, "1", "1")
    loose = shape(11, "", 0, 0, w=0, h=0)
    path = vsdx(tmp_path / "d.vsdx", [
        shape(1, "Set A", 10, 10, "#B7DDE8"), shape(2, "Set A", 20, 10, "#B7DDE8"),
        shape(3, "Odd", 30, 10, "#123456"), c1, loose],
        [k1, '<Connect FromSheet="11" FromCell="BeginX" ToSheet="1"/>'])
    _, notes = visio.page_applets(visio.read_pages(path)[0])
    assert "two shapes are named 'Set A': the second is ignored" in notes
    assert "shape 'Odd' has colour #123456, which is not in the legend: ignored" in notes
    assert "a connector from 'Set A' to '?' is not attached at both ends" in notes


def test_an_unlabelled_connector_drawn_over_a_labelled_one_takes_its_label(tmp_path):
    # FR Hotline Voice: three ACDs' connectors end at the same point of "Announcer SpareParts Busy" and only
    # one is labelled, to avoid overlapping text (user, 2026-11-30).
    def link(i, src, dst, label, end):
        return (f'<Shape ID="{i}"><Cell N="EndX" V="{end[0]}"/><Cell N="EndY" V="{end[1]}"/><Text>{label}</Text></Shape>',
                f'<Connect FromSheet="{i}" FromCell="BeginX" ToSheet="{src}"/>'
                f'<Connect FromSheet="{i}" FromCell="EndX" ToSheet="{dst}"/>')
    c1, k1 = link(10, "1", "4", "Queue Length = 15", (48.64, 7.0))
    c2, k2 = link(11, "2", "4", "", (48.64, 7.0))
    c3, k3 = link(12, "3", "4", "", (49.5, 7.0))  # ends elsewhere: not drawn over it
    path = vsdx(tmp_path / "d.vsdx", [
        shape(1, "Queue FollowUp", 51, 8.8, "#000000"), shape(2, "Queue Offer", 48.6, 8.8, "#000000"),
        shape(3, "Queue Order", 45, 8.8, "#000000"), shape(4, "Announcer Busy", 48.6, 6.5, "#7030A0"),
        c1, c2, c3], [k1, k2, k3])
    applets, notes = visio.page_applets(visio.read_pages(path)[0])
    by = {a.name: a for a in applets}
    assert by["Queue Offer"].next == [("Queue Length = 15", "Announcer Busy")]
    assert by["Queue Order"].next == [("", "Announcer Busy")]
    assert notes == ["the connector from 'Queue Offer' to 'Announcer Busy' has no label: it is drawn over one labelled "
                     "'Queue Length = 15', which it takes"]



def test_an_unlabelled_connector_over_several_labels_takes_the_nearest_applets(tmp_path):
    def link(i, src, dst, label):
        return (f'<Shape ID="{i}"><Cell N="EndX" V="50.34"/><Cell N="EndY" V="4.36"/><Text>{label}</Text></Shape>',
                f'<Connect FromSheet="{i}" FromCell="BeginX" ToSheet="{src}"/>'
                f'<Connect FromSheet="{i}" FromCell="EndX" ToSheet="{dst}"/>')
    c1, k1 = link(10, "1", "4", "Queue Length = 3")
    c2, k2 = link(11, "2", "4", "Queue Length = 15")
    c3, k3 = link(12, "3", "4", "")
    path = vsdx(tmp_path / "d.vsdx", [
        shape(1, "Queue Dispatching", 55, 8.8, "#000000"), shape(2, "Queue FollowUp", 51.7, 8.8, "#000000"),
        shape(3, "Queue Offer", 48.6, 8.8, "#000000"), shape(4, "Announcer Busy", 50.3, 4, "#7030A0"),
        c1, c2, c3], [k1, k2, k3])
    applets, notes = visio.page_applets(visio.read_pages(path)[0])
    assert {a.name: a for a in applets}["Queue Offer"].next == [("Queue Length = 15", "Announcer Busy")]
    assert "the label of the nearest applet's, 'Queue FollowUp'" in notes[0]


def test_shapes_crossed_out_with_an_x_are_left_out():
    from xml.etree import ElementTree as ET
    from vccflow.visio import Shape, _crossed_out
    v = "http://schemas.microsoft.com/office/visio/2012/main"

    def line(x1, y1, x2, y2):
        return ET.fromstring(f"<Shape xmlns='{v}'>" + "".join(
            f"<Cell N='{n}' V='{val}'/>" for n, val in zip(("BeginX", "BeginY", "EndX", "EndY"), (x1, y1, x2, y2)))
            + "</Shape>")
    box = ET.fromstring(f"<Shape xmlns='{v}'><Text>Name: WaitingQueue2b</Text></Shape>")
    shapes = {"1": Shape("1", "Name: WaitingQueue2b", None, 5, 5, 2, 1), "2": Shape("2", "", None, 5, 5, 4, 0),
              "3": Shape("3", "", None, 5, 5, 4, 0), "4": Shape("4", "Name: WaitingQueue2a", None, 5, 9, 2, 1),
              "5": Shape("5", "", None, 20, 5, 4, 0)}
    cells = {"1": box, "2": line(3, 4, 7, 6), "3": line(3, 6, 7, 4), "4": box, "5": line(18, 4, 22, 6)}
    assert sorted(_crossed_out(shapes, cells)) == ["1", "2", "3"]  # a lone line crosses nothing out
