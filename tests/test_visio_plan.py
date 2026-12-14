"""From a Visio design page to a vccflow plan (visio_plan.convert), and the plan/mapping API (plan_admin)."""

from unittest.mock import MagicMock

import pytest

from vccflow import importer, visio, visio_plan
from vccflow.config import Account
from vccflow.plan_admin import PlanAdmin, PlanAdminError, merge_properties, plan_mappings
from vccflow.visio import Page, Shape

COLOUR = {t: c for c, t in visio.VIESSMANN_COLOURS.items()}


class Drawing:
    """A page built shape by shape: applets by type, boxes, connectors."""

    def __init__(self):
        self.shapes, self.connectors, self.n = {}, [], 0

    def add(self, text, x, y, fill=None, w=2.0, h=1.0):
        self.n += 1
        self.shapes[str(self.n)] = Shape(str(self.n), text, fill, x, y, w, h)
        return str(self.n)

    def applet(self, kind, name, x, y, *boxes):
        sid = self.add(name, x, y, COLOUR.get(kind, kind))
        for i, text in enumerate(boxes):  # boxes side by side just below the applet
            self.add(text, x + i * 2.05, y - 1.05, None, 2.0, 1.0)
        return sid

    def link(self, a, b, label=""):
        self.connectors.append((a, b, label))

    def design(self):
        page = Page("FR Hotline Voice", self.shapes, self.connectors)
        applets, notes = visio.page_applets(page)
        return visio_plan.convert(page, applets, notes)


def by_name(design):
    return {a["name"]: a for a in design.doc["applets"]}


HEADER = ("FRANCE Hotline Voice\n+33387291980\nDataSource in Interaction Plan:\n"
          "InputChannel (in Salesforce) = FR_ServicePartnerhotline (for Service and SpareParts), FR_Dispatching (for "
          "Dispatching)\nRoutingCountry = FR\nInteraction Plan = FR Hotline Voice\nOutbound CLID = +33969326326\n"
          "Interaction Plan OB CLID: Customer CLID\nEmergency Routing")


def test_the_header_names_the_plan_and_gives_its_data_sources():
    d = Drawing()
    d.add(HEADER, 100, 100, None, 6, 6)
    d.applet("SetDataSource", "Set Audio Path", 0, 0, "Data Source | Value\nzANN Path | $(RoutingCountry)/FR/")
    design = d.design()
    assert design.plan_name == "FR Hotline Voice" and design.properties == {"RoutingCountry": "FR"}
    assert any("InputChannel has a value per team" in n and "information only" in n for n in design.notes)
    assert any("outbound CLID of the plan: the design says 'Customer CLID'" in t for t in design.todo)
    assert design.doc["plan"] == {"name": "FR Hotline Voice", "initialApplet": "Set Audio Path",
                                  "reportingGroupName": "FR Hotline Voice"}


def test_phone_numbers_take_their_account_from_the_column_they_are_in():
    d = Drawing()
    d.add("TEST Vonage Acccount Numbers Service", 10, 50, None, 3, 0.3)
    d.add("PROD Vonage Acccount Numbers Service", 20, 50, None, 3, 0.3)
    d.add("+33387291981 (Hotline)\nData Source | Value\nTeam | FR Service", 10, 48, None, 3, 1)
    d.add("+33387291980 (Hotline)\nData Source | Value\nTeam | FR Service", 20, 48, None, 3, 1)
    d.applet("SetDataSource", "Set A", 0, 0, "Data Source | Value\nA | 1")
    numbers = d.design().numbers
    assert numbers == [{"address": "33387291980", "label": "Hotline", "account": "prod", "properties": {"Team": "FR Service"}},
                       {"address": "33387291981", "label": "Hotline", "account": "test", "properties": {"Team": "FR Service"}}]


def test_set_data_source_rows_and_the_failure_convention():
    d = Drawing()
    a = d.applet("SetDataSource", "Set Audio Files", 0, 0, "Data Source | Value\nzANN A | $(zANN Path)A.wav\n"
                 "{ Callback announcements }\nzANN B| <empty>")
    b = d.applet("SetDataSource", "Set Failure Update VC", 10, 0)
    d.link(a, b)
    s = by_name(d.design())
    assert s["Set Audio Files"]["settings"]["DataSources"] == [{"Key": "zANN A", "Value": "$(zANN Path)A.wav"},
                                                               {"Key": "zANN B", "Value": ""}]
    assert s["Set Audio Files"]["next"] == {"NextApplet": "Set Failure Update VC"}
    # No box: "Failure <rest of the name>" = True, as the live plans set it.
    assert s["Set Failure Update VC"]["settings"]["DataSources"] == [{"Key": "Failure Update VC", "Value": "True"}]


def test_announcer_and_menu_announce_from_their_data_source():
    d = Drawing()
    m = d.applet("Menu", "Menu IVR", 0, 0, "Announcement in French:\nAnnouncement Type: Dynamic\n"
                 "Announce From: $(zANN MenuIVR)\nNumber of Replays: 2")
    one = d.applet("SetDataSource", "Set One", 10, 0, "Data Source | Value\nX | 1")
    none = d.applet("SetDataSource", "Set None", 20, 0, "Data Source | Value\nX | 0")
    ann = d.applet("DataAnnouncer", "Announcer Busy", 30, 0, "Announcement Type: Dynamic\nAnnounce From: $(zANN Busy)")
    d.link(m, one, "1")
    d.link(m, none, "No Input")
    d.link(one, ann)
    design = d.design()
    s = by_name(design)
    assert s["Menu IVR"]["settings"]["AnnouncementDataSource"] == "zANN MenuIVR"
    assert s["Menu IVR"]["settings"]["TimeoutCount"] == 2
    assert s["Menu IVR"]["next"] == {"Choices.1": "Set One", "TimeoutApplet": "Set None",
                                     "FailureApplet": "Set Failure Menu IVR"}
    # No failure connector: "Set Failure Menu IVR" is added; "Set None" sets no "Option Selected": on to it.
    assert s["Menu IVR"]["next"]["FailureApplet"] == "Set Failure Menu IVR"
    assert s["Set Failure Menu IVR"]["settings"] == {"DataSources": [{"Key": "Failure Menu IVR", "Value": "True"}]}
    assert s["Set Failure Menu IVR"]["next"] == {"NextApplet": "Set None"}
    assert s["Announcer Busy"]["settings"]["DataSource"] == "zANN Busy"
    assert s["Announcer Busy"]["settings"]["AnnouncementType"] == "ExternalFile"


def test_a_router_without_box_compares_the_data_source_set_to_its_values():
    d = Drawing()
    sds = d.applet("SetDataSource", "Set IVR 1", 0, 0, "Data Source | Value\nQueueNameForOmni | Queue $(RoutingCountry) Gas")
    sds2 = d.applet("SetDataSource", "Set IVR 2", 0, 20, "Data Source | Value\nQueueNameForOmni | Queue $(RoutingCountry) Oil")
    d.add(HEADER, 100, 100, None, 6, 6)
    r = d.applet("DataRouter", "Check QueueName", 10, 0)
    gas = d.applet("ACD", "Queue Gas", 20, 0, "Group: FR Service (3301)")
    oil = d.applet("ACD", "Queue Oil", 30, 0, "Group: FR Service (3301)")
    d.link(sds, r)
    d.link(sds2, r)
    d.link(r, gas, "Queue FR Gas Default")
    d.link(r, oil, "Queue FR Oil")
    design = d.design()
    router = by_name(design)["Check QueueName"]
    assert [x["LeftHandDataSource"] for x in router["settings"]["RoutingRules"]] == ["QueueNameForOmni"] * 2
    assert [x["RightHandFixedValue"] for x in router["settings"]["RoutingRules"]] == ["Queue FR Gas", "Queue FR Oil"]
    assert router["next"] == {"RoutingRules.0": "Queue Gas", "DefaultApplet": "Queue Gas", "RoutingRules.1": "Queue Oil"}
    assert any("no box gives its data source: 'QueueNameForOmni'" in n for n in design.notes)


def test_a_router_comparing_values_the_design_never_sets_is_flagged():
    d = Drawing()
    d.add("+33387291981 (Hotline)\nData Source | Value\nTeam | FR Service", 50, 50, None, 3, 1)
    r = d.applet("DataRouter", "Check Team", 0, 0, "Data Source:\nTeam\nequals:\nService, SpareParts")
    t = d.applet("SetDataSource", "Set T", 10, 0, "Data Source | Value\nX | 1")
    d.link(r, t, "Service")
    design = d.design()
    rule = by_name(design)["Check Team"]["settings"]["RoutingRules"][0]
    assert (rule["LeftHandDataSource"], rule["OperatorType"], rule["RightHandFixedValue"]) == ("Team", "equals", "Service")
    assert ("'Check Team': compares Team equals 'Service', but the design sets Team only to 'FR Service': maybe "
            "'contains' is meant ('FR Service')") in design.todo


def test_a_schedule_from_the_opening_times_and_the_bank_holidays():
    d = Drawing()
    d.add(HEADER, 100, 100, None, 6, 6)
    s = d.applet("ScheduleRouter", "Schedule FR OT + Holidays", 0, 0, "Opening Times\nMo-Fr.: 8:00-12:00\nand 13:30-17:00")
    d.add("Bank Holidays 2026\n25 Dec (Fri): Christmas Day\n24.12 (12:00 - 0:00)", 50, 50, None, 3, 1)
    targets = [d.applet("SetDataSource", f"Set {x}", 10 + 10 * i, 0, "Data Source | Value\nX | 1")
               for i, x in enumerate(("Open", "Closed", "Holidays"))]
    for status, t in zip(("Open", "Closed", "Holidays"), targets):
        d.link(s, t, status)
    design = d.design()
    router = by_name(design)["Schedule FR OT and Holidays"]
    assert router["settings"]["Schedule"] == "FR OT + Holidays"
    assert router["next"]["DefaultApplet"] == "Set Open" and router["scheduleStatuses"] == ["Open", "Closed", "Holidays"]
    body, = design.doc["requires"]["schedules"]
    assert body["timezone"] == "Europe/Paris" and body["defaultTarget"] == "Closed"
    assert body["dayOfWeek"] == {d: f"_regularDay{d.capitalize()}" for d in ("monday", "tuesday", "wednesday",
                                                                             "thursday", "friday")}
    assert body["dayDefinitions"]["_regularDayFriday"]["periods"] == [
        {"start": "08:00:00.0000000", "end": "12:00:00.0000000", "target": "Open"},
        {"start": "13:30:00.0000000", "end": "17:00:00.0000000", "target": "Open"}]
    assert {"name": "Christmas Day 2026", "date": "2026-12-25", "dayDefinition": "Christmas Day 2026",
            "enabled": True} in body["customDays"]
    half = body["dayDefinitions"]["Holiday 2026-12-24 2026"]["periods"]
    assert half == [{"start": "12:00:00.0000000", "end": "23:59:59.9999999", "target": "Holidays"}]
    # No failure connector: a "Set Failure" Set Data Source is added, as in the live plans (user).
    assert router["next"]["FailureApplet"] == "Set Failure Schedule FR OT and Holidays"
    failure = by_name(design)["Set Failure Schedule FR OT and Holidays"]
    assert failure["settings"] == {"DataSources": [{"Key": "Failure Schedule FR OT and Holidays", "Value": "True"}]}
    assert failure["next"] == {"NextApplet": "Set Open"}


def test_an_acd_takes_its_group_breakouts_and_queue_announcements_from_the_legend():
    d = Drawing()
    q = d.applet("ACD", "Queue Dispatching", 0, 0, "Group:\nFR Dispatching (3303)")
    d.add("2", -0.6, -0.4, visio.MARKER_FILL, 0.3, 0.3)  # on the ACD
    d.add("2", 40, 40, visio.MARKER_FILL, 0.3, 0.3)  # the legend
    d.add("Queue Announcements\nName: WaitingQueue2b", 43, 39, visio.MARKER_FILL, 2, 0.3)
    d.add("Queue Announcements\nName: WaitingQueue2a", 43, 40, visio.MARKER_FILL, 2, 0.3)
    busy = d.applet("DataAnnouncer", "Announcer Busy", 10, 0, "Announcement Type: Dynamic\nAnnounce From: $(zANN Busy)")
    cb = d.applet("Shim", "CORE Function: Interview for Callback", 20, 0)
    late = d.applet("DataAnnouncer", "Announcer Late", 30, 0, "Announcement Type: Dynamic\nAnnounce From: $(zANN Late)")
    d.link(q, busy, "Queue Length = 3")
    d.link(q, cb, "Voluntari Breakout, key 1")
    d.link(q, late, "Time (2 minutes) No Agent Logged In")
    design = d.design()
    s = by_name(design)["Queue Dispatching"]
    assert s["settings"]["Groups"] == [{"Slot": 0, "Name": "FR Dispatching", "DisplayId": "3303", "TimedOverflow": ""}]
    assert (s["settings"]["Announcement1Dynamic"], s["settings"]["Announcement2Dynamic"]) == ("zANN WaitingQueue2a",
                                                                                            "zANN WaitingQueue2b")
    assert s["settings"]["MaxQueueLength"] == "3" and s["settings"]["UnlimitedQueueLength"] is False
    assert s["settings"]["QueueTimeoutAsSeconds"] == "120"
    assert s["next"] == {"MaxQueueApplet": "Announcer Busy", "App1": "CORE Function Interview for Callback",
                         "QueueTimeoutApplet": "Announcer Late", "NoAgentsLoggedInApplet": "Announcer Late"}
    assert design.groups == [{"groupDisplayId": "3303", "groupName": "FR Dispatching"}]
    assert design.doc["requires"]["groups"] == design.groups
    assert importer.unsupported_reason(s) is None


def test_a_virtual_assistant_maps_its_parameters_and_a_misnamed_data_source_is_flagged():
    d = Drawing()
    sds = d.applet("SetDataSource", "Set VA Source", 0, 0, "Data Source | Value\nVCC_VirtualAssistant_Source | FR_Tech")
    va = d.applet("VirtualAssistant", "VA SerialNumber FR", 10, 0,
                  "DataSource to VA:\n$(CallGuid) = VCC_GUID\n$(VirtualAssistant_Source) = VCC_VirtualAssistans_Source",
                  "DataSource back from VA\nVA_SerialNumber = $(Vonage_CallerInputSerialNumber)")
    d.link(sds, va)
    design = d.design()
    # Saved with placeholders and its connections; the mappings are listed to add in the portal (user).
    va = by_name(design)["VA SerialNumber FR"]
    s = va["settings"]
    assert s["VirtualAgentId"] == "SET-IN-PORTAL" and s["VonageAiAgentPhoneNumber"] == "$(SET-IN-PORTAL VA Number)"
    assert s["DataSourcesToVirtualAssistantParamsMapping"] is None and "createOnly" not in va
    assert importer.unsupported_reason(va) is None
    todo = next(t for t in design.todo if t.startswith("'VA SerialNumber FR': replace the placeholders"))
    assert ("then add the mappings $(CallGuid) -> VCC_GUID, $(VirtualAssistant_Source) -> VCC_VirtualAssistans_Source, "
            "VA_SerialNumber -> $(Vonage_CallerInputSerialNumber)") in todo
    # The placeholder number is not a data source to look for.
    from vccflow import export
    assert "SET-IN-PORTAL VA Number" not in export.data_sources_used(va)
    assert ("'VA SerialNumber FR' reads data source 'VirtualAssistant_Source', which nothing in the design sets: is "
            "'VCC_VirtualAssistant_Source' meant?") in design.todo


def test_routes_keep_the_plan_name_and_typos_match_the_accounts_plan():
    d = Drawing()
    r = d.applet("Shim", "CORE Function: Set Call Recording Choice and Get Voicecall intially", 0, 0)
    y = d.add("Check which Menu Audio File", 5, 0, visio.CORE_TARGET)
    back = d.applet("SetDataSource", "Set Back", 10, 0, "Data Source | Value\nX | 1")
    d.link(r, y)
    d.link(y, back)
    design = d.design()
    route = by_name(design)["CORE Function Set Call Recording Choice and Get"]  # 50 characters at most
    assert route["settings"]["TargetPlan"] == "CORE Function: Set Call Recording Choice and Get Voicecall intially"
    assert route["settings"]["TargetApplet"] == "Check which Menu Audio File"
    assert route["next"] == {"FailureApplet": "Set Back"}
    visio_plan.match_core_plans(design, ["CORE Function: Set Call Recording Choice and Get Voicecall initially"])
    assert route["settings"]["TargetPlan"] == "CORE Function: Set Call Recording Choice and Get Voicecall initially"
    assert any("the design says" in n for n in design.notes)


def test_dial_in_config_branches_by_label_or_by_the_target_name():
    d = Drawing()
    dic = d.applet("DialInConfig", "Service Emergency", 0, 0)
    e = d.applet("DataAnnouncer", "Announcer Team Emergency", 10, 0, "Announcement Type: Dynamic\nAnnounce From: $(zANN E)")
    n = d.applet("SetDataSource", "Set CoreFlag", 20, 0, "Data Source | Value\nCoreFlag | x")
    d.link(dic, e)
    d.link(dic, n, "Normal")
    s = by_name(d.design())["Service Emergency"]
    assert s["next"] == {"NextApplet.1": "Announcer Team Emergency", "NextApplet.0": "Set CoreFlag"}
    assert s["settings"]["SelectedConfiguration"] == 0


def test_two_applets_without_connectors_leading_to_them_leave_the_initial_applet_unset():
    d = Drawing()
    d.applet("SetDataSource", "Set A", 0, 0, "Data Source | Value\nA | 1")
    d.applet("SetDataSource", "Set B", 10, 0, "Data Source | Value\nB | 1")
    design = d.design()
    assert design.doc["plan"]["initialApplet"] is None
    assert any(t.startswith("initial applet: 2 applets") for t in design.todo)


# --- the plan management API ---

class FakeApi:
    def __init__(self, plans=None):
        self.plans, self.calls = plans or [], []

    def request(self, method, url, headers=None, json=None, timeout=None, **kw):
        self.calls.append((method, url.split("newvoicemedia.com/", 1)[1], json))
        r = MagicMock(status_code=200)
        if method == "GET":
            r.json.return_value = self.plans
        else:
            r.status_code = 201 if method == "POST" else 200
            r.json.return_value = {**(json or {}), "id": "new"}
        return r


class Tokens:
    def token(self, scope):
        return scope


def admin(api, writes=True):
    account = Account(name="JPlana", region="emea", allow_portal_writes=writes, portal_account="Partner_JPlana")
    return PlanAdmin(account, session=api, providers=[Tokens()], log=lambda m: None)


def test_a_plan_is_created_as_the_page_creates_it():
    api = FakeApi()
    admin(api).create_plan("FR Hotline Voice", {"RoutingCountry": "FR"})
    method, path, body = api.calls[-1]
    assert (method, path) == ("POST", "interaction-plan/plans")
    assert body == {"name": "FR Hotline Voice", "allowTransfer": False, "enableDtmfTransfer": False,
                    "allowScvTransfer": False, "appletRestrictionLevel": "Default", "description": None,
                    "reportingGroup": None, "tags": None,
                    "interactionProperties": [{"key": "RoutingCountry", "value": "FR"}]}


def test_an_existing_name_or_disabled_writes_are_refused():
    with pytest.raises(PlanAdminError, match="already exists"):
        admin(FakeApi([{"id": "1", "name": "FR Hotline Voice"}])).create_plan("FR Hotline Voice")
    with pytest.raises(PlanAdminError, match="Writes are disabled"):
        admin(FakeApi(), writes=False).create_plan("X")


def test_a_plan_is_patched_whole_with_its_data_sources_merged():
    plan = {"id": "p1", "name": "FR Hotline Voice", "allowTransfer": True, "reportingGroup": "FR",
            "interactionProperties": [{"key": "routingcountry", "value": "BE"}, {"key": "Team", "value": "x"}]}
    props, changes = merge_properties(plan["interactionProperties"], {"RoutingCountry": "FR", "Flow": "Hotline"})
    assert props == [{"key": "routingcountry", "value": "FR"}, {"key": "Team", "value": "x"},
                     {"key": "Flow", "value": "Hotline"}]
    assert changes == ["changed routingcountry from 'BE' to 'FR'", "added Flow = Hotline"]
    api = FakeApi()
    admin(api).update_plan(plan, interactionProperties=props)
    method, path, body = api.calls[-1]
    assert (method, path) == ("PATCH", "interaction-plan/plans/p1")
    assert body["allowTransfer"] is True and body["reportingGroup"] == "FR" and body["interactionProperties"] == props
    assert set(body) == {"name", "allowTransfer", "enableDtmfTransfer", "allowScvTransfer", "appletRestrictionLevel",
                         "description", "reportingGroup", "tags", "interactionProperties"}


def test_a_mapping_is_created_as_the_page_creates_it():
    api = FakeApi()
    admin(api).create_mapping("FR Hotline", "p1", [("Pstn", "33387291981")], {"Team": "FR Service"})
    method, path, body = api.calls[-1]
    assert (method, path) == ("POST", "interaction-plan/mappings")
    assert body == {"name": "FR Hotline", "priority": 200, "description": None, "interactionPlan": "p1",
                    "rules": {"toAddress": {"type": "List", "channelAddresses": [
                        {"channelType": "Pstn", "address": "33387291981"}]}, "fromAddress": None},
                    "validFrom": None, "interactionProperties": [{"key": "Team", "value": "FR Service"}]}


def test_a_pstn_destination_is_patched_as_the_page_does():
    api = FakeApi()
    dest = {"type": "Pstn", "address": "442039919919", "telephonyServerDDIs": ["+442039919919"], "name": "Demo UK",
            "description": "Renamed UK number", "active": True, "serviceNameReporting": "InteractionPlanReportingGroup"}
    admin(api).update_destination(dest, [{"key": "Team", "value": "FR Service"}])
    method, path, body = api.calls[-1]
    assert (method, path) == ("PATCH", "address/pstn/442039919919")
    assert body == {"type": "pstn", "name": "Demo UK", "description": "Renamed UK number",
                    "serviceNameReporting": "InteractionPlanReportingGroup",
                    "interactionProperties": [{"key": "Team", "value": "FR Service"}]}


def test_settings_common_to_all_live_plans_are_set_or_warned_about():
    d = Drawing()
    tag = d.applet("SkillTagger", "Skill SkillSelection", 0, 0, "Skill Tagger Details:\nDynamic SkillSelection1 as mandatory")
    q = d.applet("ACD", "Queue A", 10, 0, "Group: FR Service (3301)")
    d.link(tag, q)
    design = d.design()
    assert by_name(design)["Skill SkillSelection"]["settings"]["ClearAllSkills"] is True  # as in all live Skill Taggers
    assert by_name(design)["Queue A"]["settings"]["PostUnexpectedPresenceState"] == "Missed Work"
    assert any(t.startswith("1 ACDs keep VCC's default ringing tone") for t in design.todo)
    assert any(t.startswith("reporting group of the plan: not in the design") for t in design.todo)


def test_a_menu_failure_also_sets_no_option_selected_and_goes_where_no_input_goes():
    d = Drawing()
    m = d.applet("Menu", "Menu IVR for Service", 0, 0, "Announcement Type: Dynamic\nAnnounce From: $(zANN M)")
    gas = d.applet("SetDataSource", "Set IVR Selection 1 Service Gas", 10, 0, "Data Source | Value\nIVR Selection | 21")
    none = d.applet("SetDataSource", "Set No Service Option Selected", 20, 0, "Data Source | Value\nOption Selected | False")
    d.link(m, gas, "1")
    d.link(m, none, "No Input")
    d.link(none, gas)
    s = by_name(d.design())
    assert s["Menu IVR for Service"]["next"]["FailureApplet"] == "Set Failure Menu IVR for Service"
    assert s["Set Failure Menu IVR for Service"]["settings"]["DataSources"] == [
        {"Key": "Failure Menu IVR for Service", "Value": "True"}, {"Key": "Option Selected", "Value": "False"}]
    assert s["Set Failure Menu IVR for Service"]["next"] == {"NextApplet": "Set IVR Selection 1 Service Gas"}


def _alaw_wav(seconds: float) -> bytes:
    # As VCC's default music: RIFF, a fmt chunk (A-law, tag 6, 8000 bytes/s), a fact chunk, then the data.
    import struct
    data = bytes(int(8000 * seconds))
    fmt = struct.pack("<HHIIHHH", 6, 1, 8000, 8000, 1, 8, 0)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"fact" + struct.pack("<II", 4, len(data))
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_the_default_music_is_uploaded_to_every_acd_with_its_duration():
    assert visio_plan.wav_seconds(_alaw_wav(73.8)) == pytest.approx(73.8)
    d = Drawing()
    d.applet("ACD", "Queue A", 0, 0, "Group: FR Service (3301)")
    design = d.design()
    assert any("no music file is uploaded offline" in t for t in design.todo)
    assert visio_plan.use_default_music(design, _alaw_wav(73.8)) == 73
    acd = by_name(design)["Queue A"]
    assert acd["settings"]["MusicDuration"] == "73"
    assert acd["media"] == [{"property": "MusicFile", "file": "media/Easylife.wav", "name": None}]
    assert not any("no music file is uploaded offline" in t for t in design.todo)


def test_acds_get_silence_without_announcements_and_the_countrys_ringing_tone(tmp_path):
    (tmp_path / "Silence.wav").write_bytes(b"RIFF-silence")
    (tmp_path / "Ringing_FR.wav").write_bytes(b"RIFF-ringing")
    d = Drawing()
    d.add(HEADER, 100, 100, None, 6, 6)
    d.applet("ACD", "Queue Music Only", 0, 0, "Group: FR Service (3301)")
    q = d.applet("ACD", "Queue Announced", 10, 0, "Group: FR Dispatching (3303)")
    d.add("2", 9.4, -0.4, visio.MARKER_FILL, 0.3, 0.3)
    d.add("2", 40, 40, visio.MARKER_FILL, 0.3, 0.3)
    d.add("Queue Announcements\nName: WaitingQueue2a", 43, 40, visio.MARKER_FILL, 2, 0.3)
    design = d.design()
    files = visio_plan.use_media_folder(design, tmp_path)
    assert sorted(f for f, _ in files) == ["media/Ringing_FR.wav", "media/Silence.wav"]
    s = by_name(design)
    assert {m["property"]: m["file"] for m in s["Queue Music Only"]["media"]} == {
        "Announcement1": "media/Silence.wav", "RingingAnnouncement": "media/Ringing_FR.wav"}
    assert {m["property"] for m in s["Queue Announced"]["media"]} == {"RingingAnnouncement"}
    assert not any("default ringing tone" in t for t in design.todo)


def test_without_the_countrys_ringing_tone_it_is_warned_about(tmp_path):
    d = Drawing()
    d.add(HEADER, 100, 100, None, 6, 6)
    d.applet("ACD", "Queue A", 0, 0, "Group: FR Service (3301)")
    design = d.design()
    visio_plan.use_media_folder(design, tmp_path)
    assert any("keep VCC's default ringing tone: no Ringing_<RoutingCountry>.wav" in t for t in design.todo)
    assert any("Silence.wav is missing" in t for t in design.todo)


def test_a_value_built_from_the_data_source_itself_is_expanded():
    # FR, 2026-12-01: the numbers set Team = "Service"; "Set Audio Files" sets Team = "$(RoutingCountry) $(Team)",
    # so the routers rightly compare "FR Service".
    d = Drawing()
    d.add(HEADER, 100, 100, None, 6, 6)
    d.add("+33387291981 (FR Service Voice)\nData Source | Value\nTeam | Service", 50, 50, None, 3, 1)
    s = d.applet("SetDataSource", "Set Team", 0, 0, "Data Source | Value\nTeam | $(RoutingCountry) $(Team)")
    r = d.applet("DataRouter", "Check Team", 10, 0, "Data Source:\nTeam\nequals:\nFR Service")
    t = d.applet("SetDataSource", "Set T", 20, 0, "Data Source | Value\nX | 1")
    d.link(s, r)
    d.link(r, t, "FR Service")
    d.link(r, t, "Default")
    design = d.design()
    assert not any("compares Team" in x for x in design.todo)
    assert design.numbers[0]["label"] == "FR Service Voice"


def test_the_reporting_group_defaults_to_the_countrys_hotline_unless_the_page_gives_one():
    d = Drawing()
    d.add(HEADER, 100, 100, None, 6, 6)
    d.applet("SetDataSource", "Set A", 0, 0, "Data Source | Value\nA | 1")
    assert d.design().reporting_group == "FR Hotline Voice"
    d.add("Reporting Group: FR Hotline", 200, 200, None, 3, 1)
    assert d.design().reporting_group == "FR Hotline"


def test_audio_files_are_resolved_from_the_data_sources_and_checked_in_the_library():
    d = Drawing()
    d.add(HEADER, 100, 100, None, 6, 6)
    d.add("+33387291982 (FR SpareParts Voice)\nData Source | Value\nTeam | SpareParts", 50, 50, None, 3, 1)
    d.add("+33387291983 (FR Dispatching Voice)\nData Source | Value\nTeam | Dispatching", 60, 50, None, 3, 1)
    a = d.applet("SetDataSource", "Set Audio Path", 0, 0, "Data Source | Value\nzANN Path | $(RoutingCountry)/FR/")
    b = d.applet("SetDataSource", "Set Audio Files", 10, 0, "Data Source | Value\n"
                 "zANN Closed | $(zANN Path)AnnouncerClosedHolidays.wav\nzANN Busy | $(zANN Path)Announcer$(Team)Busy.wav\n"
                 "Team | $(RoutingCountry) $(Team)")
    d.link(a, b)
    design = d.design()
    assert visio_plan.audio_files(design) == {
        "zANN Busy": [("FR/FR/AnnouncerDispatchingBusy.wav", "Team = Dispatching"),
                      ("FR/FR/AnnouncerSparePartsBusy.wav", "Team = SpareParts")],
        "zANN Closed": [("FR/FR/AnnouncerClosedHolidays.wav", "")]}
    warnings = visio_plan.check_audio_library(design, {"FR/FR/announcerclosedholidays.wav", "FR/FR/AnnouncerSparePartsBusy.wav"})
    assert warnings == ["data source 'zANN Busy' names audio file 'FR/FR/AnnouncerDispatchingBusy.wav' (Team = Dispatching), "
                        "which is not in the Library Manager"]
    assert warnings[0] in design.todo


def test_a_mapping_is_patched_whole_as_the_page_does():
    api = FakeApi()
    own = {"id": "m1", "name": "FR Hotline Voice", "priority": 200, "description": "d", "interactionPlan": "fr",
           "validFrom": "2026-12-01T10:00:00Z", "interactionProperties": None, "created": "x",
           "rules": {"toAddress": {"type": "List", "channelAddresses": [{"channelType": "Pstn", "address": "2"}]}}}
    to = {"type": "List", "channelAddresses": [{"channelType": "Pstn", "address": "2"}, {"channelType": "Pstn", "address": "1"}]}
    admin(api).update_mapping(own, rules={"toAddress": to, "fromAddress": None})
    method, path, body = api.calls[-1]
    assert (method, path) == ("PATCH", "interaction-plan/mappings/m1")
    assert body == {"name": "FR Hotline Voice", "priority": 200, "description": "d", "interactionPlan": "fr",
                    "rules": {"toAddress": to, "fromAddress": None}, "validFrom": "2026-12-01T10:00:00Z",
                    "interactionProperties": None}


def _mapping(name, plan, addresses, implicit=False, source=None, mid=None):
    return {"id": mid or name, "name": name, "interactionPlan": plan, "tags": ["Implicit"] if implicit else None,
            "rules": {"toAddress": {"type": "List", "channelAddresses": [
                {"channelType": "Pstn", "address": a} for a in addresses]},
                "fromAddress": {"type": "List", "values": [source]} if source else None}}


def _ops(actions):
    return [(a["op"], a.get("name") or a["mapping"]["name"], a["addresses"]) for a in actions]


def test_numbers_with_only_their_implicit_mapping_go_to_a_new_mapping():
    mappings = [_mapping("Implicit mapping for 1", "ph1", ["1"], True), _mapping("Implicit mapping for 2", "ph2", ["2"], True)]
    actions, notes = plan_mappings(["1", "2"], mappings, "fr", "FR Hotline Voice")
    assert _ops(actions) == [("create", "FR Hotline Voice", ["1", "2"])] and notes == []


def test_the_plans_mapping_gets_the_numbers_it_lacks():
    mappings = [_mapping("FR Hotline Voice", "fr", ["2"]), _mapping("Implicit mapping for 1", "ph1", ["1"], True)]
    actions, notes = plan_mappings(["1", "2"], mappings, "fr", "FR Hotline Voice")
    assert _ops(actions) == [("add", "FR Hotline Voice", ["1"])]
    assert notes == ["+2 is already mapped to the plan"]


def test_a_mapping_named_after_the_plan_but_to_another_plan_is_not_repointed():
    # User, 2026-12-01: another mapping is created (names are unique) and the numbers move to it.
    mappings = [_mapping("FR Hotline Voice", "old", ["1", "2", "9"]), _mapping("FR Hotline Voice (2)", "x", ["8"])]
    actions, notes = plan_mappings(["1", "2"], mappings, "fr", "FR Hotline Voice")
    assert _ops(actions) == [("create", "FR Hotline Voice (3)", ["1", "2"]), ("remove", "FR Hotline Voice", ["1", "2"])]
    assert "the new one is 'FR Hotline Voice (3)'" in notes[0]


def test_a_mapping_whose_numbers_all_belong_to_the_plan_is_repointed_and_testing_mappings_are_left():
    # User, 2026-12-01: all of "Old"'s numbers go to the plan, so "Old" is pointed at it (and takes the rest).
    mappings = [_mapping("Old", "old", ["1"]), _mapping("testing-abc", "test", ["1"], source="+34600000000"),
                _mapping("Other", "y", ["2", "7"])]
    actions, notes = plan_mappings(["1", "2"], mappings, "fr", "FR Hotline Voice")
    assert _ops(actions) == [("repoint", "Old", ["2"]), ("remove", "Other", ["2"])]
    assert notes == ["testing mapping 'testing-abc' also has +1: left as it is"]


def test_with_a_mapping_to_the_plan_a_whole_mapping_elsewhere_is_repointed_too():
    mappings = [_mapping("FR Hotline Voice", "fr", ["1"]), _mapping("Old", "old", ["2", "3"])]
    actions, _ = plan_mappings(["1", "2", "3"], mappings, "fr", "FR Hotline Voice")
    assert _ops(actions) == [("repoint", "Old", [])]


def test_the_repointed_mapping_named_after_the_plan_is_the_target():
    mappings = [_mapping("A", "x", ["1"]), _mapping("FR Hotline Voice", "y", ["2"]), _mapping("Mixed", "z", ["3", "9"])]
    actions, _ = plan_mappings(["1", "2", "3"], mappings, "fr", "FR Hotline Voice")
    assert _ops(actions) == [("repoint", "A", []), ("repoint", "FR Hotline Voice", ["3"]), ("remove", "Mixed", ["3"])]


def test_a_mappings_numbers_are_patched_keeping_its_other_channels():
    api = FakeApi()
    m = _mapping("Other", "y", ["2", "7"], mid="m9")
    m["rules"]["toAddress"]["channelAddresses"].append({"channelType": "Api", "address": "POC"})
    admin(api).set_mapping_numbers(m, ["7"])
    method, path, body = api.calls[-1]
    assert (method, path) == ("PATCH", "interaction-plan/mappings/m9")
    assert body["rules"]["toAddress"]["channelAddresses"] == [{"channelType": "Api", "address": "POC"},
                                                              {"channelType": "Pstn", "address": "7"}]
    admin(api).delete_mapping(m)
    assert api.calls[-1][:2] == ("DELETE", "interaction-plan/mappings/m9")



@pytest.mark.parametrize("labels, expected", [
    (["Voluntary Breakout, key 1"], "0"),
    (["Voluntary Breakout, key 1, second retry"], "2"),
    (["Voluntary Breakout, key 1, Third Retry", "Voluntary Breakout, key 2"], "3"),  # only key 1 gives one
    (["Voluntary Breakout, key 1, third retry", "Voluntary Breakout, key 2, first retry"], "1"),  # the least restrictive
])
def test_breakout_availability_comes_from_the_key_connectors(labels, expected):
    d = Drawing()
    q = d.applet("ACD", "Queue A", 0, 0, "Group: FR Service (3301)")
    for i, label in enumerate(labels):
        t = d.applet("SetDataSource", f"Set {i}", 10 + 10 * i, 0, "Data Source | Value\nX | 1")
        d.link(q, t, label)
    design = d.design()
    assert by_name(design)["Queue A"]["settings"]["BreakoutAvailable"] == expected
    conflict = [n for n in design.notes if "give different availabilities" in n]
    assert bool(conflict) == (expected == "1")



def test_a_call_connect_router_from_its_box_and_connectors():
    d = Drawing()
    c = d.applet("CallDivert", "Call Connect Router", 0, 0,
                 "Deliver To:\n$(TransferTo)\n+41444448178\nDistribution: Rotary\nNo Answer Timeout: 20 s\n"
                 "Try Agents More Than Once: Yes\nWhisper: Agent and Caller")
    ok = d.applet("SetDataSource", "Set Done", 10, 0, "Data Source | Value\nX | 1")
    ko = d.applet("DataAnnouncer", "Announcer Transfer Failure", 20, 0, "Announcement Type: Dynamic\nAnnounce From: $(zANN F)")
    d.link(c, ok, "Connected")
    d.link(c, ko, "Not Connected")
    a = by_name(d.design())["Call Connect Router"]
    s = a["settings"]
    assert s["DeliveryNumbers"] == [{"Value": "$(TransferTo)"}, {"Value": "+41444448178"}]
    assert (s["DistributionType"], s["NoAnswerTimeout"], s["GroupTimeout"], s["RetryAgents"], s["WhisperOption"]) == (
        "Rotary", 20, 30, True, "AgentAndCaller")  # Group Timeout left out: 30
    assert a["next"] == {"CallCompleteApplet": "Set Done", "UnsuccessfulCallApplet": "Announcer Transfer Failure"}
    assert importer.unsupported_reason(a) is None


def test_holidays_in_one_box_in_date_order_with_yearly_days():
    days, odd = visio_plan.holidays(["Holidays\n25 Dec 2026: Christmas Day\n1 Jan 2027: New Year (yearly)\n"
                                     "24 Dec 2026 (12:00 - 23:59): Christmas Eve"])
    assert odd == []
    assert days == [("2026-12-25", "Christmas Day", visio_plan.ALL_DAY),
                    ("01-01", "New Year", visio_plan.ALL_DAY),  # yearly: month and day only
                    ("2026-12-24", "Christmas Eve", ("12:00:00.0000000", "23:59:00.0000000"))]
    # The designs' boxes still read.
    days, _ = visio_plan.holidays(["Bank Holidays 2026\n25 Dec (Fri): Christmas Day"])
    assert days == [("2026-12-25", "Christmas Day", visio_plan.ALL_DAY)]


def test_colour_samples_in_a_legend_frame_are_not_applets():
    d = Drawing()
    d.add("LEGEND", 50, 50, None, 10, 6)
    d.add("Set Data Source", 48, 50, visio.VIESSMANN_COLOURS and "#b7dde8", 1.9, 0.5)
    d.applet("SetDataSource", "Set Real", 0, 0, "Data Source | Value\nX | 1")
    assert [a["name"] for a in d.design().doc["applets"]] == ["Set Real"]


def test_a_call_connect_router_gets_the_countrys_ringing_audio(tmp_path):
    (tmp_path / "Ringing_FR.wav").write_bytes(b"RIFF-ringing")
    d = Drawing()
    d.add(HEADER, 100, 100, None, 6, 6)
    d.applet("CallDivert", "Call Connect Router", 0, 0, "Deliver To:\n$(TransferTo)")
    design = d.design()
    files = visio_plan.use_media_folder(design, tmp_path)
    assert [f for f, _ in files] == ["media/Ringing_FR.wav"]
    ccr = by_name(design)["Call Connect Router"]
    assert ccr["media"] == [{"property": "RingingAudio", "file": "media/Ringing_FR.wav", "name": "Ringing_FR"}]
    assert ccr["settings"]["RingingAudio"]["AppletMedia"]["Id"] is None  # filled in with the upload's ID on import
    assert importer.unsupported_reason(ccr) is None
    # Without the country's file: warned about.
    d2 = Drawing()
    d2.add(HEADER, 100, 100, None, 6, 6)
    d2.applet("CallDivert", "Call Connect Router", 0, 0, "Deliver To:\n$(TransferTo)")
    design2 = d2.design()
    visio_plan.use_media_folder(design2, tmp_path / "none")
    assert "1 Call Connect Router keep VCC's default ringing audio: no Ringing_<RoutingCountry>.wav in the media folder" in design2.todo


def test_a_plan_is_deleted_as_vcc_admin_does_archived_and_renamed():
    from datetime import datetime
    api = FakeApi()
    admin(api).archive_plan({"id": "p1", "name": "Test POC 2"}, now=datetime(2026, 11, 30, 14, 43))
    assert api.calls[-1] == ("PATCH", "interaction-plan/plans/p1", {"archived": True, "name": "Test POC 22026-11-30-02-43"})


def test_unconnected_applet_shapes_are_a_stencil_and_not_part_of_the_plan():
    d = Drawing()
    a = d.applet("SetDataSource", "Set Audio Path", 0, 0, "Data Source | Value\nX | 1")
    b = d.applet("SetDataSource", "Set Team", 0, -5, "Data Source | Value\nTeam | 2")
    d.link(a, b)
    d.applet("ACD", "ACD", 30, 0)  # the stencil beside the flow
    d.applet("Menu", "Menu", 30, -3)
    design = d.design()
    assert [x["name"] for x in design.doc["applets"]] == ["Set Audio Path", "Set Team"]
    assert design.doc["plan"]["initialApplet"] == "Set Audio Path"
    assert any("stencil or legend" in n and "ACD, Menu" in n for n in design.notes)


def test_a_data_sources_box_without_the_value_header_is_read():
    d = Drawing()
    a = d.applet("SetDataSource", "Set Transfer Parameters", 0, 0,
                 "Data Sources\nRoutingCountry | FR\nQueueNameForOmni | Queue FR Service Gas Voice")
    d.link(a, d.applet("SetDataSource", "Set Next", 0, -5, "Data Source | Value\nX | 1"))
    sds = by_name(d.design())["Set Transfer Parameters"]["settings"]["DataSources"]
    assert sds == [{"Key": "RoutingCountry", "Value": "FR"},
                   {"Key": "QueueNameForOmni", "Value": "Queue FR Service Gas Voice"}]


def test_a_transfer_plan_takes_its_reporting_group_from_the_routing_country_it_sets():
    d = Drawing()
    a = d.applet("SetDataSource", "Set Transfer Parameters", 0, 0, "Data Sources\nRoutingCountry | FR\nTeam | FR Service")
    d.link(a, d.applet("SetDataSource", "Set Next", 0, -5, "Data Source | Value\nX | 1"))
    assert d.design().reporting_group == "FR Hotline Voice"


def test_with_a_second_way_in_the_start_reaching_most_applets_is_the_initial_applet():
    d = Drawing()
    a = d.applet("SetDataSource", "Set Audio Path", 0, 0, "Data Source | Value\nX | 1")
    b = d.applet("SetDataSource", "Set Team", 0, -5, "Data Source | Value\nTeam | 2")
    c = d.applet("SetDataSource", "Set Queue", 0, -10, "Data Source | Value\nQ | 3")
    t = d.applet("SetDataSource", "Check for Transfer", 10, -5, "Data Source | Value\nY | 4")
    d.link(a, b), d.link(b, c), d.link(t, c)
    design = d.design()
    assert design.doc["plan"]["initialApplet"] == "Set Audio Path"
    assert any("reaches the most applets (3)" in n for n in design.notes)


def test_a_data_source_in_brackets_in_the_header_is_read():
    d = Drawing()
    d.add("FRANCE Hotline Voice\nDataSource in Interaction Plan:\nInputChannel = FR_ServicePartnerhotline "
          "(RoutingCountry = FR)\nInteraction Plan = FR Hotline Voice", 100, 100, None, 6, 6)
    d.applet("SetDataSource", "Set Audio Path", 0, 0, "Data Source | Value\nzANN Path | $(RoutingCountry)/FR/")
    design = d.design()
    assert design.properties == {"RoutingCountry": "FR", "InputChannel": "FR_ServicePartnerhotline"}
    assert design.reporting_group == "FR Hotline Voice"


def test_odd_characters_are_found_except_line_breaks_in_data_connectors():
    from vccflow import textcheck
    doc = {"plan": {"name": "P"}, "applets": [
        {"name": "Set\u200bX", "kind": "Set Data Source", "settings": {"DataSources": [{"Key": "A\tB", "Value": "1"}]}},
        {"name": "DC", "kind": "Data Connector",
         "settings": {"ApiInteractionDefinition": "SELECT Id\n\tFROM Case", "Url": "x\xa0y"}}]}
    assert textcheck.plan_warnings(doc) == [
        ("Set\u200bX", "the applet name 'Set[ZERO-WIDTH SPACE]X' contains a zero-width space"),
        ("Set\u200bX", "DataSources[0].Key 'A[TAB]B' contains a tab"),
        ("DC", "Url contains a non-breaking space (value not shown)")]


def test_a_start_shape_marks_the_initial_applet_whatever_its_colour():
    d = Drawing()
    start = d.add("Start", -10, 0, "#9dbb61", 1.5, 0.9)  # the Data Connector colour
    other = d.add("Start (Transfer)", 10, -5, None, 1.5, 0.9)
    a = d.applet("SetDataSource", "Set Audio Path", 0, 0, "Data Source | Value\nX | 1")
    b = d.applet("SetDataSource", "Set Team", 0, -5, "Data Source | Value\nTeam | 2")
    t = d.applet("SetDataSource", "Check Queuename for Transfer", 10, -10, "Data Source | Value\nY | 3")
    d.link(start, a), d.link(other, t), d.link(a, b), d.link(t, b)
    design = d.design()
    assert [x["name"] for x in design.doc["applets"]] == ["Set Audio Path", "Set Team", "Check Queuename for Transfer"]
    assert design.doc["plan"]["initialApplet"] == "Set Audio Path"
    assert "initial applet: 'Set Audio Path', marked by the Start shape" in design.notes
    assert "other ways in, marked by Start shapes: 'Check Queuename for Transfer' (Start (Transfer))" in design.notes
    assert not any("initial applet" in x for x in design.todo)


def test_an_applet_only_a_start_shape_leads_to_is_not_a_stencil():
    d = Drawing()
    d.link(d.add("Start", -10, 0, None, 1.5, 0.9), d.applet("SetDataSource", "Only", 0, 0, "Data Source | Value\nX | 1"))
    d.applet("ACD", "ACD", 30, 0)
    design = d.design()
    assert [x["name"] for x in design.doc["applets"]] == ["Only"]
    assert design.doc["plan"]["initialApplet"] == "Only"


def test_spaces_at_the_start_or_end_of_names_and_values_are_found():
    from vccflow import textcheck
    doc = {"plan": {"name": "P"}, "applets": [
        {"name": "Set X", "kind": "Set Data Source",
         "settings": {"DataSources": [{"Key": "CallbackAnnouncement ", "Value": "$( zANN Path)x.wav"}]}},
        {"name": "DC", "kind": "Data Connector", "settings": {"ApiInteractionDefinition": "  var x = 1;\n"}}]}
    assert textcheck.plan_warnings(doc) == [
        ("Set X", "DataSources[0].Key 'CallbackAnnouncement ' contains a space at the end"),
        ("Set X", "DataSources[0].Value '$( zANN Path)x.wav' contains a space inside '$( zANN Path)'")]


def test_a_router_box_with_several_data_sources_gives_a_line_of_values_each_and_the_rules_order():
    d = Drawing()
    r = d.applet("DataRouter", "Check FlowType and Team", 0, 0,
                 "Data Source:\nFlowType,\nTeam\nEquals:\nTransfer,\nFR Dispatching")
    skill = d.applet("SetDataSource", "Set Skill", 10, 0, "Data Source | Value\nX | 1")
    case = d.applet("SetDataSource", "Set Case", 20, 0, "Data Source | Value\nX | 2")
    d.link(r, case, "Default")
    d.link(r, skill, "Team = FR Dispatching\nFlowType = Transfer")  # one connector, a rule per line
    router = by_name(d.design())["Check FlowType and Team"]
    assert [(x["LeftHandDataSource"], x["OperatorType"], x["RightHandFixedValue"])
            for x in router["settings"]["RoutingRules"]] == [("FlowType", "equals", "Transfer"),
                                                              ("Team", "equals", "FR Dispatching")]
    assert router["next"] == {"DefaultApplet": "Set Case", "RoutingRules.0": "Set Skill", "RoutingRules.1": "Set Skill"}


def test_a_router_takes_the_order_of_the_values_in_its_box_not_of_its_connectors():
    d = Drawing()
    r = d.applet("DataRouter", "Check Queue", 0, 0,
                 "Data Source:\nQueueNameForOmni\nEquals:\nQueue Gas\nQueue HeatPumpVoice\nQueue Oil")
    targets = {n: d.applet("SetDataSource", f"Set {n}", 10 * i + 10, 0, f"Data Source | Value\nX | {i}")
               for i, n in enumerate(("Oil", "HeatPump", "Gas", "Solar"))}
    d.link(r, targets["Oil"], "Queue Oil")
    d.link(r, targets["Solar"], "Queue Solar")
    d.link(r, targets["HeatPump"], "Queue HeatPump Voice")
    d.link(r, targets["Gas"], "Queue Gas\nDefault")
    design = d.design()
    router = by_name(design)["Check Queue"]
    assert [x["RightHandFixedValue"] for x in router["settings"]["RoutingRules"]] == [
        "Queue Gas", "Queue HeatPump Voice", "Queue Oil", "Queue Solar"]
    assert router["next"] == {"RoutingRules.0": "Set Gas", "RoutingRules.1": "Set HeatPump", "RoutingRules.2": "Set Oil",
                              "RoutingRules.3": "Set Solar", "DefaultApplet": "Set Gas"}
    assert ("'Check Queue': the box lists 'Queue HeatPumpVoice', the connector 'Queue HeatPump Voice': the connector's "
            "value is used") in design.notes
    assert "'Check Queue': connector values the box does not list, ruled after its values: 'Queue Solar'" in design.notes


def test_empty_variable_sets_an_empty_value():
    assert visio_plan.table_rows("Data Source | Value\nA | empty variable\nB | <empty>\nC | x")[0] == [
        ("A", ""), ("B", ""), ("C", "x")]


def _connector(box):
    d = Drawing()
    dc = d.applet("DataRetriever", "DC", 0, 0, box)
    ok = d.applet("SetDataSource", "Set OK", 10, 0, "Data Source | Value\nX | 1")
    bad = d.applet("SetDataSource", "Set Bad", 20, 0, "Data Source | Value\nX | 2")
    d.link(dc, ok, "Success")
    d.link(dc, bad, "Failure")
    design = d.design()
    return by_name(design)["DC"], design


def test_a_salesforce_get_box_by_api_names_or_by_labels():
    api, _ = _connector("Data Connector: Salesforce GET\nObject: Case\nRetrieve multiple records: No\n"
                        "Match: Id = $(ExternalId)\nFields to Retrieve:\nOwnerId\nCaseNumber\nLastAgent__c")
    s = api["settings"]
    assert (s["Action"], s["MatchObjectName"], s["ResponseItems"]) == (
        "GetSalesforceData", "Case", ["Case|CaseNumber", "Case|LastAgent__c", "Case|OwnerId"])
    assert s["CrmRetrievalViewModel"] == {"MatchBy": "Data Source", "MatchDataSource": "ExternalId",
                                          "FieldToMatch": "Case|Id", "MaxRecords": None, "UseRawSoql": False, "Soql": None}
    assert api["next"] == {"NextApplet": "Set OK", "NextAppletInterfaceFailure": "Set Bad"}
    labels, design = _connector("Data Connector: Salesforce GetSalesforceData\nRetrieve multiple records: No\n"
                                "Object: Group\nMatch: Group ID = Case|Owner ID\nFields to Retrieve:\nDeveloper Name\n"
                                "Last Agent")
    s = labels["settings"]
    assert s["ResponseItems"] == ["Group|DeveloperName", "Group|LastAgent__c"]
    assert (s["CrmRetrievalViewModel"]["FieldToMatch"], s["CrmRetrievalViewModel"]["MatchDataSource"]) == (
        "Group|Id", "Case|OwnerId")
    assert any("Salesforce API names from the design's labels" in n and "'Developer Name' -> Group|DeveloperName" in n
               for n in design.notes)


def test_a_salesforce_create_or_update_box_pairs_fields_with_data_sources_with_or_without_brackets():
    dc, _ = _connector("Data Connector: Salesforce CREATE\nObject: Case\nFields:\nSubject | $(CaseDetails_Subject)\n"
                       "Origin | InputChannel")
    s = dc["settings"]
    assert (s["Action"], s["ResponseItems"]) == ("CreateSalesforceObject", ["Case|Id"])
    assert s["CrmCreationViewModel"]["CrmObjectParameters"] == [
        {"DataSourceType": 0, "CrmField": "Case|Origin", "Value": "InputChannel"},
        {"DataSourceType": 0, "CrmField": "Case|Subject", "Value": "CaseDetails_Subject"}]
    dc, _ = _connector("Data Connector: Salesforce UPDATE\nObject: Case\nMatch: Id = $(Case|Id)\nFields:\n"
                       "PersonalQueueVonageAgentId__c | Empty String")
    assert dc["settings"]["Action"] == "UpdateSalesforceObject"
    assert dc["settings"]["CrmCreationViewModel"]["CrmObjectParameters"] == [
        {"DataSourceType": 0, "CrmField": "Case|Id", "Value": "Case|Id"},
        {"DataSourceType": 0, "CrmField": "Case|PersonalQueueVonageAgentId__c", "Value": "Empty String"}]


def test_vccs_friendly_data_source_names_become_key_names():
    dc, design = _connector("Data Connector: Salesforce GetSalesforceData\nObject: Case\nMatch: Case ID = External ID\n"
                            "Fields to Retrieve:\nCase Number")
    assert dc["settings"]["CrmRetrievalViewModel"]["MatchDataSource"] == "ExternalId"
    assert any("'External ID' -> ExternalId" in n for n in design.notes)
    assert visio_plan.key_name("Call Guid") == "CallGuid" and visio_plan.key_name("Team") == "Team"


def test_an_accounts_data_source_names_resolve_friendly_names_and_salesforce_labels():
    d = Drawing()
    dc = d.applet("DataRetriever", "DC", 0, 0, "Data Connector: Salesforce GetSalesforceData\nObject: Case\n"
                  "Match: Case ID = Ext Key\nFields to Retrieve:\nCase Number\nLast Agent\nService Type")
    ok = d.applet("SetDataSource", "Set OK", 10, 0, "Data Source | Value\nX | 1")
    d.link(dc, ok, "Success")
    page = Page("FR Hotline Voice", d.shapes, d.connectors)
    applets, notes = visio.page_applets(page)
    names = {"MyExternalKey": "Ext Key", "Case|CaseNumber": "Case Number", "Case|Last_Agent_Name__c": "Case|Last Agent",
             "Case|Id": "Case ID"}
    design = visio_plan.convert(page, applets, notes, names)
    s = by_name(design)["DC"]["settings"]
    # The account's names first; a label it does not know by the built-in rules (noted).
    assert s["ResponseItems"] == ["Case|CaseNumber", "Case|Last_Agent_Name__c", "Case|ServiceType__c"]
    assert s["CrmRetrievalViewModel"]["MatchDataSource"] == "MyExternalKey"
    assert any("'Service Type' -> Case|ServiceType__c" in n and "Last Agent" not in n for n in design.notes)
    assert visio_plan.key_name("Ext Key") == "Ext Key"  # only while converting for that account


# --- user, 2026-12-14: boxes of any colour, legend colours, Collect Input wording, "Is null", long names ---

PINK = "#f2dcda"


def test_a_box_of_another_colour_without_connectors_is_a_settings_box():
    d = Drawing()
    a = d.applet("DataAnnouncer", "Announcer Enter Case Number", 0, 0)
    d.add("Announcement in French:\nEnable Barge-In: yes\nAnnouncement Type: Dynamic\n"
          "Announce From: $(zANN EnterCaseNumber)\nPlease, enter your Case Number", 2.1, 0, PINK, 2.0, 1.2)
    m = d.applet("Menu", "Menu IVR for Dispatching", 0, -5)
    d.add("Announcement Type: Dynamic\nAnnounce From: $(zANN MenuDispatching)\nNumber of Replays: 2\n"
          "Enable Barge-In: no", 2.1, -5, PINK, 2.0, 1.2)
    n = d.applet("SetDataSource", "Set No Option", 0, -10, "Data Source | Value\nOption Selected | False")
    d.link(a, m), d.link(m, n, "No Input")
    design = d.design()
    got = by_name(design)
    assert got["Announcer Enter Case Number"]["settings"]["DataSource"] == "zANN EnterCaseNumber"
    assert got["Announcer Enter Case Number"]["settings"]["BargeIn"] is True
    menu = got["Menu IVR for Dispatching"]
    assert menu["settings"]["AnnouncementDataSource"] == "zANN MenuDispatching" and "createOnly" not in menu
    assert menu["settings"]["TimeoutCount"] == 2 and menu["settings"]["BargeIn"] is False
    assert any(f"has colour {PINK}" in n and "read as a settings box" in n for n in design.notes)


def test_the_legend_gives_applet_colours_and_loop_counter_connectors():
    d = Drawing()
    d.add("Loop Counter", 100, 100, "#abcdef", 1.5, 1.2)  # a legend sample: no connector
    a = d.applet("DataAnnouncer", "Announcer Enter Case Number", 0, 0, "Announcement Type: Dynamic\nAnnounce From: $(X)")
    loop = d.add("Loop Case Number", 0, -5, "#abcdef", 1.5, 1.2)
    d.add("Maximum Runs: 2", 1.6, -5, None, 1.5, 0.5)
    b = d.applet("SetDataSource", "Set Done", 0, -10, "Data Source | Value\nDone | 1")
    d.link(a, loop), d.link(loop, a, "Next applet"), d.link(loop, b, "Max Runs")
    page = Page("FR Hotline Voice", d.shapes, d.connectors)
    page.legend = visio.legend_colours([page])
    assert page.legend == {"#abcdef": "LoopCounter"}
    applets, notes = visio.page_applets(page)
    loop = by_name(visio_plan.convert(page, applets, notes))["Loop Case Number"]
    assert loop["type"] == "LoopCounter" and loop["settings"] == {"MaximumLoopCount": 2}
    assert loop["next"] == {"NextApplet": "Announcer Enter Case Number", "NextAppletOnMaximumReached": "Set Done"}


@pytest.mark.parametrize("labels, expected", [
    (["Next applet after digits collected\nNext applet after maximum input prompts"], {"NextApplet": "B", "TimeoutApplet": "B"}),
    (["digits", "No input"], {"NextApplet": "B", "TimeoutApplet": "C"}),
    (["", "Max prompts"], {"NextApplet": "B", "TimeoutApplet": "C"}),
    (["after collecting", "Timeout"], {"NextApplet": "B", "TimeoutApplet": "C"}),
    (["collected", "Maximum prompts"], {"NextApplet": "B", "TimeoutApplet": "C"}),
])
def test_collect_input_wording_and_connectors(labels, expected):
    d = Drawing()
    a = d.applet("DigitStringCollection", "Collect Case Number", 0, 0,
                 "Maximum number of digits: 16\nCollect to Data Source: CaseNumber\nMaximum input prompts: 1")
    b = d.applet("SetDataSource", "B", -5, -5, "Data Source | Value\nX | 1")
    c = d.applet("SetDataSource", "C", 5, -5, "Data Source | Value\nY | 1")
    for label, target in zip(labels, (b, c)):
        d.link(a, target, label)
    got = by_name(d.design())["Collect Case Number"]
    assert {k: got["settings"][k] for k in ("MaxDigitCount", "DataSource", "TimeoutCount")} == \
        {"MaxDigitCount": "16", "DataSource": "CaseNumber", "TimeoutCount": "1"}
    assert got["next"] == expected


def test_a_router_with_is_null_and_an_empty_value():
    d = Drawing()
    r = d.add("Check Case Number", 0, 0, COLOUR["DataRouter"], 1.6, 1.6)
    d.add("Data Source:\nCaseNumber\nIs null\nEquals:\n<empty>", 2.2, 0, None, 2.4, 1.1)
    loop = d.applet("SetDataSource", "Set Retry", -5, -5, "Data Source | Value\nRetry | 1")
    other = d.applet("SetDataSource", "Set Go", 5, -5, "Data Source | Value\nGo | 1")
    d.link(r, loop, "CaseNumber Is null\nCaseNumber = <blank>"), d.link(r, other, "Default")
    design = d.design()
    got = by_name(design)["Check Case Number"]
    assert [(x["LeftHandDataSource"], x["OperatorType"], x["RightHandFixedValue"]) for x in got["settings"]["RoutingRules"]] \
        == [("CaseNumber", "is null", ""), ("CaseNumber", "equals", "")]
    assert got["next"] == {"RoutingRules.0": "Set Retry", "RoutingRules.1": "Set Retry", "DefaultApplet": "Set Go"}
    assert not [t for t in design.todo if "Check Case Number" in t]


def test_a_set_failure_applet_with_a_long_name_sets_the_whole_name():
    d = Drawing()
    a = d.applet("SetDataSource", "Set A", 0, 0, "Data Source | Value\nA | 1")
    b = d.applet("SetDataSource", "Set Failure Menu IVR for Dispatching Closed Callback", 0, -5)
    d.link(a, b)
    got = by_name(d.design())["Set Failure Menu IVR for Dispatching Closed"]
    assert got["settings"]["DataSources"] == [{"Key": "Failure Menu IVR for Dispatching Closed Callback", "Value": "True"}]
