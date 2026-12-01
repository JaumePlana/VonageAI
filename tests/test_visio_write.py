"""Drawing an Interaction Plan as a Visio page (visio_write), read back as visio-import reads designs."""

import zipfile

import pytest

from vccflow import visio, visio_write

V = "http://schemas.microsoft.com/office/visio/2012/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def template(path, pages=("Old page",)):
    """A minimal .vsdx as Visio saves one: masters Rectangle and Dynamic connector, and some pages."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   + "".join(f'<Override PartName="/visio/pages/page{i}.xml" ContentType="x"/>'
                             for i in range(1, len(pages) + 1)) + "</Types>")
        z.writestr("visio/masters/masters.xml", f"<Masters xmlns='{V}' xmlns:r='{R}'>"
                   "<Master ID='2' NameU='Rectangle'><Rel r:id='rId1'/></Master>"
                   "<Master ID='4' NameU='Dynamic connector'><Rel r:id='rId2'/></Master></Masters>")
        z.writestr("visio/masters/_rels/masters.xml.rels", f'<Relationships xmlns="{PKG}">'
                   '<Relationship Id="rId1" Target="master1.xml"/><Relationship Id="rId2" Target="master2.xml"/>'
                   "</Relationships>")
        z.writestr("visio/masters/master1.xml", f"<MasterContents xmlns='{V}'/>")
        z.writestr("visio/masters/master2.xml", f"<MasterContents xmlns='{V}'/>")
        z.writestr("visio/pages/pages.xml", f"<Pages xmlns='{V}' xmlns:r='{R}'>" + "".join(
            f"<Page ID='{i + 10}' NameU='{p}' Name='{p}'><PageSheet><Cell N='PageWidth' V='10'/>"
            f"<Cell N='PageHeight' V='10'/></PageSheet><Rel r:id='rId{i}'/></Page>"
            for i, p in enumerate(pages, 1)) + "</Pages>")
        z.writestr("visio/pages/_rels/pages.xml.rels", f'<Relationships xmlns="{PKG}">' + "".join(
            f'<Relationship Id="rId{i}" Type="{visio_write.PAGE_TYPE}" Target="page{i}.xml"/>'
            for i in range(1, len(pages) + 1)) + "</Relationships>")
        for i in range(1, len(pages) + 1):
            z.writestr(f"visio/pages/page{i}.xml", f"<PageContents xmlns='{V}'><Shapes/></PageContents>")
        z.writestr("docProps/app.xml", '<Properties xmlns:vt="v"><HeadingPairs><vt:vector size="4" baseType="variant">'
                   f'<vt:variant><vt:lpstr>Pages</vt:lpstr></vt:variant><vt:variant><vt:i4>{len(pages)}</vt:i4></vt:variant>'
                   '<vt:variant><vt:lpstr>Masters</vt:lpstr></vt:variant><vt:variant><vt:i4>2</vt:i4></vt:variant>'
                   f'</vt:vector></HeadingPairs><TitlesOfParts><vt:vector size="{len(pages) + 2}" baseType="lpstr">'
                   + "".join(f"<vt:lpstr>{p}</vt:lpstr>" for p in pages)
                   + "<vt:lpstr>Rectangle</vt:lpstr><vt:lpstr>Dynamic connector</vt:lpstr></vt:vector></TitlesOfParts>"
                   "</Properties>")
    return path


def acd(name, groups, nxt, **settings):
    from vccflow.visio_plan import ACD_DEFAULTS
    return {"name": name, "kind": "ACD", "type": "ACD", "next": nxt,
            "settings": {**ACD_DEFAULTS, "Groups": groups, **settings}}


PLAN = {
    "format": "vccflow.plan/1", "plan": {"name": "XX Hotline Voice", "initialApplet": "Set Audio Path"},
    "applets": [
        {"name": "Set Audio Path", "type": "SetDataSource", "next": {"NextApplet": "Menu Main"},
         "settings": {"DataSources": [{"Key": "zANN Path", "Value": "$(RoutingCountry)/"}, {"Key": "Empty", "Value": ""}]}},
        {"name": "Menu Main", "type": "Menu",
         "next": {"Choices.1": "Check Team", "Choices.2": "Schedule XX OT", "TimeoutApplet": "Call Connect Router",
                  "FailureApplet": "Set Audio Path"},
         "settings": {"AnnouncementType": "ExternalFile", "AnnouncementDataSource": "zANN Menu", "TimeoutCount": 2,
                      "Timeout": 5, "BargeIn": True}},
        {"name": "Check Team", "type": "DataRouter",
         "next": {"RoutingRules.0": "Queue XX Service Voice", "RoutingRules.1": "CORE Function Get Case",
                  "DefaultApplet": "Queue XX Service Voice"},
         "settings": {"RoutingRules": [
             {"LeftHandDataSource": "Team", "RightHandFixedValue": "Service", "RightHandFixedBooleanValue": None,
              "DataType": 0, "OperatorType": "equals"},
             {"LeftHandDataSource": "Team", "RightHandFixedValue": "Sales", "RightHandFixedBooleanValue": None,
              "DataType": 0, "OperatorType": "equals"}]}},
        {"name": "CORE Function Get Case", "type": "Shim", "next": {"FailureApplet": "Queue XX Service Voice"},
         "settings": {"RouteType": "Interaction plan", "TargetPlan": "CORE Function: Get Existing Case and More",
                      "TargetApplet": "Get Token"}},
        {"name": "Schedule XX OT", "type": "ScheduleRouter",
         "next": {"ScheduleMappings.Open": "Queue XX Service Voice", "ScheduleMappings.WeekEnd": "Announcer Closed",
                  "ScheduleMappings.Closed": "Announcer Closed", "DefaultApplet": "Queue XX Service Voice",
                  "FailureApplet": "Announcer Closed"},
         "settings": {"Schedule": "XX OT"}},
        acd("Queue XX Service Voice",
            [{"Slot": 0, "Name": "XX Service1", "DisplayId": "1", "TimedOverflow": ""},
             {"Slot": 1, "Name": "XX Service2", "DisplayId": "2", "TimedOverflow": "420"}],
            {"App1": "Announcer Closed", "MaxQueueApplet": "Announcer Closed", "QueueTimeoutApplet": "Announcer Closed",
             "NoAgentsLoggedInApplet": "Announcer Closed"},
            BreakoutAvailable="2", MaxQueueLength="5", UnlimitedQueueLength=False, QueueTimeoutAsSeconds="120",
            Announcement1Dynamic="zANN Wait1b", Announcement2Dynamic="zANN Wait1a"),
        {"name": "Call Connect Router", "kind": "Call Connect Router", "type": "CallDivert",
         "next": {"UnsuccessfulCallApplet": "Announcer Closed"},
         "settings": {"DeliveryNumbers": [{"Value": "$(TransferTo)"}], "DistributionType": "Sequential",
                      "NoAnswerTimeout": 15, "RetryAgents": False, "GroupTimeout": 30, "WhisperOption": "Off"}},
        {"name": "Announcer Closed", "type": "DataAnnouncer", "next": {},
         "settings": {"AnnouncementType": "ExternalFile", "DataSource": "zANN Closed"}},
    ],
    "requires": {"schedules": [{
        "name": "XX OT", "timezone": "Europe/Paris", "defaultTarget": "Closed", "targets": ["Open", "WeekEnd", "Closed"],
        "dayDefinitions": {"_regularDayMonday": {"periods": [{"start": "08:00:00.0000000", "end": "12:00:00.0000000",
                                                              "target": "Open"}]},
                           "_regularDayTuesday": {"periods": [{"start": "08:00:00.0000000", "end": "12:00:00.0000000",
                                                               "target": "Open"}]},
                           "_regularDaySaturday": {"periods": [{"start": "09:00:00.0000000", "end": "11:00:00.0000000",
                                                                "target": "WeekEnd"}]}},
        "dayOfWeek": {"monday": "_regularDayMonday", "tuesday": "_regularDayTuesday", "saturday": "_regularDaySaturday"},
        "customDays": []}]},
}
META = {"interactionProperties": [{"key": "RoutingCountry", "value": "XX"}], "reportingGroup": "XX Hotline Voice",
        "outboundClidBehaviour": "CustomerClid"}


def test_a_plan_drawn_reads_back_the_same(tmp_path):
    d = visio_write.draw(PLAN, META, [{"address": "33387291981", "name": "XX Service Voice", "properties": {"Team": "Service"}}],
                         "TEST")
    out = tmp_path / "out.vsdx"
    visio_write.write(d, template(tmp_path / "t.vsdx"), out)
    assert [p.name for p in visio.read_pages(out)] == ["XX Hotline Voice"]  # the template's pages are left out
    assert visio_write.round_trip(PLAN, out, "XX Hotline Voice") == []
    # The overflow, the announcements' places, the breakout availability and the weekend made it back.
    from vccflow import visio_plan
    page = visio.read_pages(out)[0]
    design = visio_plan.convert(page, *visio.page_applets(page))
    assert design.properties == {"RoutingCountry": "XX"} and design.reporting_group == "XX Hotline Voice"
    assert design.numbers == [{"address": "33387291981", "label": "XX Service Voice", "account": "test",
                               "properties": {"Team": "Service"}}]
    assert any("outbound CLID of the plan: the design says 'Customer CLID'" in t for t in design.todo)


def test_a_page_is_added_to_an_existing_file_and_a_taken_name_refused(tmp_path):
    base = template(tmp_path / "t.vsdx", pages=("Design A", "Design B"))
    d = visio_write.draw(PLAN, META)
    visio_write.write(d, base, base, add_page=True)
    assert [p.name for p in visio.read_pages(base)] == ["Design A", "Design B", "XX Hotline Voice"]
    app = zipfile.ZipFile(base).read("docProps/app.xml").decode()
    assert "<vt:i4>3</vt:i4>" in app and "<vt:lpstr>XX Hotline Voice</vt:lpstr><vt:lpstr>Rectangle</vt:lpstr>" in app
    with pytest.raises(ValueError, match="already has a page named"):
        visio_write.write(d, base, base, add_page=True)


def test_what_the_conventions_do_not_hold_is_listed():
    plan = {**PLAN, "applets": PLAN["applets"] + [
        {"name": "Loop  Twice", "kind": "Loop Counter", "type": "LoopCounter", "next": {"NextApplet": "Announcer Closed"},
         "settings": {"MaximumLoops": 2}}]}
    gaps = visio_write.draw(plan, META).gaps
    assert "'Loop  Twice': the name is read back as 'Loop Twice' (letters, digits and single spaces; 50 characters at most)" in gaps
    assert any(g.startswith("'Loop  Twice': Loop Counter applets have no drawing convention") for g in gaps)
    assert any(g.startswith("'Loop  Twice': Loop Counter has no colour in the legend") for g in gaps)
