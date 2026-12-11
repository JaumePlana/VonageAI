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
    # The Start shape marks the initial applet.
    assert design.doc["plan"]["initialApplet"] == PLAN["plan"]["initialApplet"]
    assert f"initial applet: '{PLAN['plan']['initialApplet']}', marked by the Start shape" in design.notes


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
        {"name": "Voice  Mail", "kind": "Voicemail", "type": "VoiceMail", "next": {"NextApplet": "Announcer Closed"},
         "settings": {}}]}
    gaps = visio_write.draw(plan, META).gaps
    assert "'Voice  Mail': the name is read back as 'Voice Mail' (letters, digits and single spaces; 50 characters at most)" in gaps
    assert any(g.startswith("'Voice  Mail': Voicemail applets have no drawing convention") for g in gaps)
    assert any(g.startswith("'Voice  Mail': Voicemail has no colour in the legend") for g in gaps)


ALL_TYPES = {
    "format": "vccflow.plan/1", "plan": {"name": "All Types", "initialApplet": "Set Start"},
    "applets": [
        {"name": "Set Start", "type": "SetDataSource", "next": {"NextApplet": "Priority High"},
         "settings": {"DataSources": [{"Key": "A", "Value": ""}]}},
        {"name": "Priority High", "type": "Priority", "next": {"NextApplet": "Record Pause"}, "settings": {"Priority": 0.75}},
        {"name": "Record Pause", "type": "CallRecording", "next": {"NextApplet": "Loop Twice"},
         "settings": {"Function": "Pause", "DelayTransfer": "Manual"}},
        {"name": "Loop Twice", "type": "LoopCounter", "next": {"NextApplet": "CI Input", "NextAppletOnMaximumReached": "CB Back"},
         "settings": {"MaximumLoopCount": 2}},
        {"name": "CI Input", "type": "DigitStringCollection", "next": {"NextApplet": "DR Rules", "TimeoutApplet": "CB Back"},
         "settings": {"InitialTextToSpeak": "Type it", "MaxDigitCount": "11", "CollectToDataSource": True, "DataSource": "Digits",
                      "TimeoutCount": "0", "ConfirmInput": True, "PlaybackTextToSpeak": "You typed",
                      "ConfirmationTextToSpeak": "Press 1"}},
        {"name": "DR Rules", "type": "DataRouter", "next": {"RoutingRules.1": "DIC Many", "DefaultApplet": "Bot Agent"},
         "settings": {"RoutingRules": [
             {"LeftHandDataSource": "calltype", "RightHandFixedValue": "1", "RightHandFixedBooleanValue": None, "DataType": 2,
              "OperatorType": "is less than"},
             {"LeftHandDataSource": "VoiceCall|Id", "RightHandFixedValue": "", "RightHandFixedBooleanValue": None,
              "DataType": 0, "OperatorType": "is null"},
             {"LeftHandDataSource": "Flag", "RightHandFixedValue": None, "RightHandFixedBooleanValue": "True", "DataType": 3,
              "OperatorType": "equals"}]}},
        {"name": "DIC Many", "type": "DialInConfig", "next": {"NextApplet.0": "Bot Agent", "NextApplet.3": "CB Back"},
         "settings": {"SelectedConfiguration": 3, "AltText.0": "Normal", "AltText.3": "Strike"}},
        {"name": "Bot Agent", "type": "BotConnector",
         "next": {"AgentForce_AgentEscalationApplet": "CB Back", "AgentForce_FailureApplet": "Route DS"},
         "settings": {"InteractionType": "Call", "Provider": "Agentforce", "AgentForce_PstnNumber": "+3412", "AgentForce_BotName": "",
                      "AgentForce_SipSupport": True, "AgentForce_AgentIdDataSourceName": "def",
                      "AgentForce_InteractionPlanDataSourceName": "abc", "AgentForce_DigitalFallbackQueue": None,
                      "BotProperties": None}},
        {"name": "Route DS", "type": "Shim", "next": {"FailureApplet": "CB Back"},
         "settings": {"RouteType": "Data source", "TargetPlan": "", "TargetApplet": "", "DataSourceName": "$(Account_ID)",
                      "TransferIvrData": False, "TransferDdi": False, "TransferAgentId": False}},
        {"name": "CB Back", "type": "Callback", "next": {"NextApplet": "DC Create", "DuplicateCallbackApplet": "ANN TTS"},
         "settings": {"CallbackNumberProperty": "$(CLID)", "PresentedNumberProperty": "+34564",
                      "CallbackInitialPlan": "Transfer Call", "CallbackInitialApplet": "LOG Get"}},
        {"name": "DC Create", "type": "DataRetriever", "next": {"NextApplet": "DC SOQL", "NextAppletInterfaceFailure": "ANN TTS"},
         "settings": {"DataProvider": "Salesforce", "Action": "CreateSalesforceObject", "ResponseItems": ["Account|Id"],
                      "MatchObjectName": "Account", "CrmCreationViewModel": {"CrmObjectParameters": [
                          {"DataSourceType": 0, "CrmField": "Account|Name", "Value": "Lead"},
                          {"DataSourceType": 0, "CrmField": "Account|Region__c", "Value": "Zone"}]},
                      "CrmRetrievalViewModel": {"MatchBy": "", "MatchDataSource": None, "FieldToMatch": None,
                                                "MaxRecords": None, "UseRawSoql": False, "Soql": None}}},
        {"name": "DC SOQL", "type": "DataRetriever",
         "next": {"NextApplet": "DC Get", "NextAppletFailure": "DC Web", "NextAppletInterfaceFailure": "ANN TTS"},
         "settings": {"DataProvider": "Salesforce", "Action": "GetSalesforceData", "ResponseItems": [],
                      "CrmCreationViewModel": {"CrmObjectParameters": []},
                      "CrmRetrievalViewModel": {"MatchBy": "", "MatchDataSource": None, "FieldToMatch": None, "MaxRecords": None,
                                                "UseRawSoql": True, "Soql": "SELECT Status FROM Case WHERE ID = '$(Case)'"}}},
        {"name": "DC Get", "type": "DataRetriever",
         "next": {"NextApplet": "ANN TTS", "NextAppletFailure": "DC Web", "NextAppletInterfaceFailure": "ANN TTS"},
         "settings": {"DataProvider": "Salesforce", "Action": "GetSalesforceData", "MatchObjectName": "Case",
                      "ResponseItems": ["Case|CaseNumber", "Case|LastAgent__c"],
                      "CrmCreationViewModel": {"CrmObjectParameters": []},
                      "CrmRetrievalViewModel": {"MatchBy": "Data Source", "MatchDataSource": "ExternalId", "FieldToMatch": "Case|Id",
                                                "MaxRecords": None, "UseRawSoql": False, "Soql": None}}},
        {"name": "DC Web", "type": "DataRetriever", "next": {"NextApplet": "ANN TTS"},
         "settings": {"DataProvider": "WebService", "Action": "CallWebService", "ApiInteractionDefinition": "<secret/>"}},
        {"name": "ANN TTS", "type": "DataAnnouncer", "next": {},
         "settings": {"AnnouncementType": "Text", "Text": "Hello world", "Voice": "Amy"}},
    ],
}


def test_every_applet_type_vccflow_copies_reads_back_the_same(tmp_path):
    d = visio_write.draw(ALL_TYPES, {})
    out = tmp_path / "all.vsdx"
    visio_write.write(d, template(tmp_path / "t.vsdx"), out)
    assert visio_write.round_trip(ALL_TYPES, out, "All Types") == []
    # A Web Service definition (it may hold credentials) is never drawn.
    assert "<secret/>" not in zipfile.ZipFile(out).read("visio/pages/page1.xml").decode()
    assert any("WebService Data Connector drawn without its definition" in g for g in d.gaps)
    # Data Routers are diamonds.
    page = zipfile.ZipFile(out).read("visio/pages/page1.xml").decode()
    router = page[page.index(">DR Rules<") - 3000:page.index(">DR Rules<")]
    assert "F='Width*0.5'/><Cell N='Y' V='0.0000' F='Height*0'/></Row>" in router  # its first corner: bottom middle


def test_the_skills_needed_are_the_static_ones_and_the_values_the_dynamic_ones_can_have():
    def sds(name, nxt, rows):
        return {"name": name, "type": "SetDataSource", "next": {"NextApplet": nxt} if nxt else {},
                "settings": {"DataSources": [{"Key": k, "Value": v} for k, v in rows]}}
    doc = {"plan": {"name": "P", "initialApplet": "Set Gas"}, "applets": [
        sds("Set Gas", "Tagger", [("SkillSelection1", "$(RoutingCountry) Service Gas Voice")]),
        sds("Set Oil", "Tagger", [("SkillSelection1", "$(RoutingCountry) Service Oil Voice")]),
        sds("Set Elsewhere", None, [("SkillSelection1", "Not On The Way")]),  # does not lead to the tagger
        sds("Set Language", "Set Gas", [("SkillLanguage", "$(RoutingCountry) $(Language)"), ("Language", "FR")]),
        {"name": "Tagger", "type": "SkillTagger", "next": {}, "settings": {
            "Skills": [{"Name": "Chat", "Necessity": 2}],
            "DynamicSkills": [{"Name": "SkillSelection1"}, {"Name": "SkillLanguage"}, {"Name": "FromCore"}]}}]}
    skills, warnings = visio_write.needed_skills(doc, {"interactionProperties": [{"key": "RoutingCountry", "value": "FR"}]})
    assert skills == ["Chat", "FR FR", "FR Service Gas Voice", "FR Service Oil Voice"]
    assert warnings == ["'Tagger': dynamic skill FromCore is set by nothing on the way to it in this plan (a CORE plan or "
                        "a Data Connector may set it): its skills are not listed"]


def test_every_applet_is_below_all_that_lead_to_it_and_only_loops_point_up():
    def sds(name, *targets):
        return {"name": name, "type": "SetDataSource", "next": dict(zip(("NextApplet",), targets)),
                "settings": {"DataSources": []}}
    menu = {"name": "Menu", "type": "Menu", "next": {"Choices.1": "Short", "Choices.2": "Long 1", "TimeoutApplet": "Menu"},
            "settings": {"AnnouncementType": "ExternalFile", "AnnouncementDataSource": "M", "TimeoutCount": 3,
                         "Timeout": 5, "BargeIn": True}}
    doc = {"plan": {"name": "P", "initialApplet": "Start"}, "applets": [
        sds("Start", "Menu"), menu, sds("Short", "End"), sds("Long 1", "Long 2"), sds("Long 2", "End"), sds("End", "Start")]}
    rows = visio_write._layers(doc)
    row = {n: i for i, layer in enumerate(rows) for n in layer}
    assert row["End"] > row["Long 2"] > row["Long 1"] > row["Menu"] > row["Start"]  # "End" below the long way
    assert row["End"] > row["Short"]


def test_a_router_with_several_data_sources_is_drawn_with_a_line_of_values_each_and_reads_back(tmp_path):
    rule = lambda s, v: {"LeftHandDataSource": s, "RightHandFixedValue": v, "RightHandFixedBooleanValue": None,
                         "DataType": 0, "OperatorType": "equals"}
    doc = {"format": "vccflow.plan/1", "plan": {"name": "Two Sources", "initialApplet": "DR Check"}, "applets": [
        {"name": "DR Check", "type": "DataRouter",
         "next": {"RoutingRules.0": "Set A", "RoutingRules.1": "Set A", "RoutingRules.2": "Set B", "DefaultApplet": "Set B"},
         "settings": {"RoutingRules": [rule("FlowType", "Transfer"), rule("Team", "FR Dispatching"),
                                       rule("Team", "FR Service")]}},
        {"name": "Set A", "type": "SetDataSource", "next": {}, "settings": {"DataSources": [{"Key": "X", "Value": "1"}]}},
        {"name": "Set B", "type": "SetDataSource", "next": {}, "settings": {"DataSources": [{"Key": "X", "Value": "2"}]}},
    ]}
    d = visio_write.draw(doc, {})
    assert d.gaps == [] or all("DR Check" not in g for g in d.gaps)
    labels = [label for _, _, label in d.links if "=" in label]
    assert labels == ["FlowType = Transfer\nTeam = FR Dispatching", "Team = FR Service"]
    out = tmp_path / "two.vsdx"
    visio_write.write(d, template(tmp_path / "t.vsdx"), out)
    assert visio_write.round_trip(doc, out, "Two Sources") == []


def test_connectors_leave_at_the_bottom_arrive_at_the_top_and_keep_clear_of_shapes():
    def sds(name, *targets):
        return {"name": name, "type": "SetDataSource", "next": dict(zip(("NextApplet",), targets)),
                "settings": {"DataSources": [{"Key": "X", "Value": "1"}]}}
    menu = {"name": "Menu", "type": "Menu", "next": {"Choices.1": "Short", "Choices.2": "Long 1", "TimeoutApplet": "Menu"},
            "settings": {"AnnouncementType": "ExternalFile", "AnnouncementDataSource": "M", "TimeoutCount": 3,
                         "Timeout": 5, "BargeIn": True}}
    doc = {"plan": {"name": "P", "initialApplet": "Start"}, "applets": [
        sds("Start", "Menu"), menu, sds("Short", "End"), sds("Long 1", "Long 2"), sds("Long 2", "End"), sds("End", "Start")]}
    d = visio_write.draw(doc)
    applets = [b for b in d.boxes if b.role == "applet"]
    assert {(round(b.w * 2.54, 2), round(b.h * 2.54, 2)) for b in applets} == {(4.0, 3.0)}
    by_id = {b.id: b for b in d.boxes}
    routes = visio_write.route(d)
    solid = [b for b in d.boxes if b.role in ("applet", "box", "start")]
    for (src, dst, _), (path, begin, end) in zip(d.links, routes):
        a, b = by_id[src], by_id[dst]
        assert (begin, end) == (visio_write.BOTTOM, visio_write.TOP)
        assert path[0] == pytest.approx((a.x, a.y + a.h / 2)) and path[-1] == pytest.approx((b.x, b.y - b.h / 2))
        for (x0, y0), (x1, y1) in zip(path, path[1:]):
            assert x0 == pytest.approx(x1) or y0 == pytest.approx(y1)  # right angles only
            for s in solid:  # no segment through a shape (sampled)
                for t in (i / 20 for i in range(1, 20)):
                    x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
                    assert not (abs(x - s.x) < s.w / 2 - 0.01 and abs(y - s.y) < s.h / 2 - 0.01), (s.text, x, y)
    xml = visio_write._shape_xml(next(b for b in d.boxes if b.role == "box" and "Data Source" in b.text), 50)
    assert "<Cell N='FillPattern' V='0'/>" in xml and "Calibri" in xml
    assert "<Cell N='Style' V='0'/>" in xml and "<cp " not in xml  # all regular (user, 2026-12-11)


def test_the_yellow_shape_names_the_core_plan_and_applet_or_only_the_applet():
    assert visio.core_names("CORE Function: Get Case\n\nGet Token") == ("CORE Function: Get Case", "Get Token")
    assert visio.core_names("Get Token") == (None, "Get Token")
    assert visio.core_names("Get\nToken") == (None, "Get Token")  # a name over two lines is one name
    # Drawn as the designs' "Subprocess" (4 x 3 cm, a line inside each side), the text broken to fit the shape.
    text = visio_write.wrapped("CORE Function Set Call Recording Choice and Get Voicecall\n\n"
                               "Check which Menu Audio File to play", 1.2)
    assert all(visio_write.text_width(line) <= 1.2 for line in text.split("\n"))
    assert visio.core_names(text) == ("CORE Function Set Call Recording Choice and Get Voicecall",
                                      "Check which Menu Audio File to play")
    box = visio_write.Box(text, visio.CORE_TARGET, 2, 2, visio_write.APPLET_W, visio_write.APPLET_H, 1,
                          role="applet", subprocess=True)
    xml = visio_write._shape_xml(box, 10)
    assert xml.count("<Section N='Geometry'") == 3 and "F='Width-0.125'" in xml


def test_an_applet_nothing_leads_to_goes_just_above_the_applets_it_leads_to():
    def sds(name, *targets):
        return {"name": name, "type": "SetDataSource", "next": dict(zip(("NextApplet",), targets)),
                "settings": {"DataSources": []}}
    doc = {"plan": {"name": "P", "initialApplet": "A"}, "applets": [
        sds("A", "B"), sds("B", "C"), sds("C", "D"), sds("D"), sds("Side entry", "D")]}
    row = {n: i for i, layer in enumerate(visio_write._layers(doc)) for n in layer}
    assert row["Side entry"] == row["D"] - 1 == row["C"]
    assert row["A"] == 0


def test_a_drawn_page_is_previewed_as_an_image(tmp_path):
    from PIL import Image
    from vccflow import visio_preview
    d = visio_write.draw(PLAN, META, [], "TEST")
    out = tmp_path / "out.vsdx"
    visio_write.write(d, template(tmp_path / "t.vsdx"), out)
    name, size = visio_preview.render(out, tmp_path / "p.png", "XX Hotline Voice", dpi=20)
    assert name == "XX Hotline Voice" and size == (int((d.width + 2) * 20), int((d.height + 2) * 20))  # the page: the drawing and 1 in round it
    colours = {c for _, c in Image.open(tmp_path / "p.png").getcolors(1 << 20)}
    applet = next(b for b in d.boxes if b.role == "applet" and b.fill and b.fill not in ("#ffffff", "#000000"))
    assert tuple(int(applet.fill[i:i + 2], 16) for i in (1, 3, 5)) in colours  # the applets in their colours
    _, size = visio_preview.render(out, tmp_path / "c.png", dpi=10, crop=(1, 1, 5, 3))
    assert size == (40, 20)
    with pytest.raises(ValueError, match="No page 'Other'"):
        visio_preview.render(out, tmp_path / "x.png", "Other")
