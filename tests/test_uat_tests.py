from pathlib import Path

import openpyxl

from vccflow import uat_tests as u
from vccflow import uat_tests
from vccflow.visio_plan import Design


def test_spoken_single_language_drops_technical_lines():
    sp = u.spoken(["Announcement in French:\nAnnouncement Type: Dynamic\nAnnounce From: $(zANN Menu)\n"
                   "For Gas, Press 1. For Oil, Press 2.\nNumber of Replays: 2"])
    assert u.render(sp, "English") == 'Listened in French: "For Gas, Press 1. For Oil, Press 2."'


def test_spoken_caller_language_per_language():
    sp = u.spoken(["Always Call Recording. No choice!\nAnnouncement in German, French or Italian (based on Comm "
                   "Language):\nAnnouncement Type: Dynamic\nDE: Ihr Anruf wird aufgezeichnet.\nFR\nVotre appel est "
                   "enregistré.\nIT\n<Text in Italian>"])
    assert sp.mode == "choice"
    assert sp.comments == ["Always Call Recording. No choice!"]
    assert u.render(sp, "English").split("\n") == [
        "Listened in the caller's language:", '- German: "Ihr Anruf wird aufgezeichnet."',
        '- French: "Votre appel est enregistré."', "- Italian: (the text is not in the design yet)"]


def test_spoken_one_announcement_in_several_languages_and_no_heading():
    sp = u.spoken(["One announcement in Dutch and French:\nAnnouncerEmergency.wav\nWelkom.\nBienvenue."])
    assert sp.mode == "all" and sp.files == ["AnnouncerEmergency.wav"]
    assert u.render(sp, "x").startswith("Listened in Dutch and French, one after the other:")
    plain = u.spoken(["If VCC_VirtualAssistantSource = X\nFR_VA.wav\nIntroduisez le numéro."])
    assert u.render(plain, "French") == 'Listened in French: "Introduisez le numéro."'


def test_evaluate_rules():
    rule = {"LeftHandDataSource": "Team", "RightHandFixedValue": "FR Service", "DataType": 0, "OperatorType": "equals"}
    assert u.evaluate(rule, {"Team": "FR Service"}) is True
    assert u.evaluate(rule, {"Team": "FR SpareParts"}) is False
    assert u.evaluate(rule, {}) is None
    assert u.evaluate(rule, {"Team": "$(RoutingCountry) Service"}) is None
    assert u.evaluate({**rule, "OperatorType": "contains", "RightHandFixedValue": "Serv"}, {"Team": "FR Service"})


def test_schedule_windows():
    day = {"periods": [{"start": "08:00:00.0000000", "end": "12:00:00.0000000", "target": "Open"},
                       {"start": "13:30:00.0000000", "end": "17:00:00.0000000", "target": "Open"}]}
    s = {"defaultTarget": "Closed", "dayDefinitions": {"d": day},
         "dayOfWeek": {d: "d" for d in ("monday", "tuesday", "wednesday", "thursday", "friday")}}
    w = [(x.status, x.kind, x.when) for x in u.schedule_windows(s)]
    assert w == [("Open", "open", "Mo-Fr between 08:00 and 12:00"), ("Closed", "gap", "Mo-Fr between 12:00 and 13:30"),
                 ("Open", "open", "Mo-Fr between 13:30 and 17:00"), ("Closed", "outside", "Mo-Fr before 08:00 or from 17:00"),
                 ("Closed", "day", "Saturday or Sunday, any time")]


def applet(name, type_, nxt, **settings):
    return {"name": name, "kind": type_, "type": type_, "settings": settings, "next": nxt}


def source(settings=None) -> u.Source:
    sds = [{"Key": "zANN Busy", "Value": "Busy$(Team).wav"}, {"Key": "Team", "Value": "$(RoutingCountry) $(Team)"}]
    plan = {"format": "vccflow.plan/1", "plan": {"name": "P", "initialApplet": "Start"}, "requires": {"schedules": []},
            "applets": [
                applet("Start", "SetDataSource", {"NextApplet": "Emergency"}, DataSources=sds),
                applet("Emergency", "DialInConfig", {"NextApplet.0": "Menu", "NextApplet.1": "Announcer Emergency"},
                       **{"AltText.0": "Normal Routing", "AltText.1": "Emergency announcement"}),
                applet("Announcer Emergency", "DataAnnouncer", {}, DataSource="zANN Emergency"),
                applet("Menu", "Menu", {"Choices.1": "Set Q1", "Choices.2": "Q2", "TimeoutApplet": "Set Q1",
                                        "FailureApplet": "Set Failure Menu"}, TimeoutCount=2, Timeout=5, BargeIn=True),
                applet("Set Failure Menu", "SetDataSource", {"NextApplet": "Set Q1"},
                       DataSources=[{"Key": "Failure Menu", "Value": "True"}]),
                applet("Set Q1", "SetDataSource", {"NextApplet": "Skill"},
                       DataSources=[{"Key": "Skill1", "Value": "$(Team) Skill"}]),
                applet("Skill", "SkillTagger", {"NextApplet": "Q1"}, DynamicSkills=[{"Name": "Skill1"}]),
                applet("Q1", "ACD", {"MaxQueueApplet": "Announcer Busy"}, MaxQueueLength="15",
                       Groups=[{"Name": "G1", "DisplayId": "1"}], NoAnswerTimeoutAsSeconds="30", MusicDuration="60"),
                applet("Q2", "ACD", {"App1": "Announcer Busy"}, BreakoutAvailable="1", MusicDuration="60",
                       Announcement1Dynamic="zANN A", Announcement2Dynamic="zANN B",
                       Groups=[{"Name": "G2", "DisplayId": "2"}]),
                applet("Announcer Busy", "DataAnnouncer", {}, DataSource="zANN Busy"),
            ]}
    design = Design("Page", "P", {"InputChannel": "X (RoutingCountry = FR)"}, plan,
                    numbers=[{"address": "33100", "label": "Service", "account": "test", "properties": {"Team": "Service"}}])
    return u.Source(Path("d.vsdx"), "Page", design, {}, [], plan, "acct, exported 2026-12-03", settings or {}, [])


def test_builder_covers_every_connection(tmp_path):
    b = u.Builder(source())
    b.build()
    titles = [(t.sheet, t.title) for t in b.cases]
    assert ("Emergency_Mode", "Call to Service with 'Emergency' on configuration 1 (Emergency announcement)") in titles
    assert ("Queues G1", "Q1: queue full (Queue Length 15, real configuration)") in titles
    assert ("Queues G2", "Voluntary breakout key 1: not accepted before the first retry") in titles
    assert ("Technical_Failures", "Menu fails (technical)") in titles or ("Menu", "Menu fails (technical)") in titles
    # Team is substituted in order: the busy file was set before Team became "FR Service"
    busy = next(t for t in b.cases if "queue full" in t.title)
    assert any("BusyService.wav" in (s[3] or "") for s in busy.steps)
    skills = next(t for t in b.cases if t.title.startswith("Q1: agent with skill"))
    assert skills.title == "Q1: agent with skill FR Service Skill available"
    noinput = next(t for t in b.cases if "no input" in t.title)
    assert any("Played 2 times in total" in (s[3] or "") for s in noinput.steps)
    r = u.write(b, tmp_path / "t.xlsx")
    assert r["uncovered"] == []
    wb = openpyxl.load_workbook(tmp_path / "t.xlsx")
    assert wb["Issue List"].sheet_properties.tabColor.rgb == "FFFFFF00"
    ws = wb["Queues G1"]
    assert ws["A2"].value.startswith("TC 1:") and ws["A2"].fill.fgColor.rgb == u.TC_FILL
    assert ws.conditional_formatting


def test_announcement_settings_when_and_questions():
    cfg = {"announcement": [{"applet": "Announcer Busy", "text": "All busy."}],
           "question": [{"topic": "T", "answer": "A", "status": "Answered"}]}
    b = u.Builder(source(cfg))
    b.build()
    busy = next(t for t in b.cases if "queue full" in t.title)
    assert any('Listened in French: "All busy."' in (s[3] or "") for s in busy.steps)
    assert b.questions[-1]["topic"] == "T"


def transfer_and_callback_source() -> u.Source:
    plan = {"format": "vccflow.plan/1", "plan": {"name": "P", "initialApplet": "Start"}, "requires": {"schedules": []},
            "applets": [
                applet("Start", "SetDataSource", {"NextApplet": "Set Q1"}, DataSources=[{"Key": "Team", "Value": "One"}]),
                applet("Set Q1", "SetDataSource", {"NextApplet": "Skill1"}, DataSources=[{"Key": "S", "Value": "Skill One"}]),
                applet("Skill1", "SkillTagger", {"NextApplet": "Q1"}, DynamicSkills=[{"Name": "S"}]),
                applet("Q1", "ACD", {"App1": "Set Prio"}, BreakoutAvailable="1", MusicDuration="60",
                       Announcement1Dynamic="zANN A", Groups=[{"Name": "G1", "DisplayId": "1"}]),
                applet("Check for Transfer", "DataRouter", {"RoutingRules.0": "Set Q2", "DefaultApplet": "Set Q1"},
                       RoutingRules=[{"LeftHandDataSource": "Q", "RightHandFixedValue": "Two", "DataType": 0,
                                      "OperatorType": "equals"}]),
                applet("Set Q2", "SetDataSource", {"NextApplet": "Skill2"}, DataSources=[{"Key": "S", "Value": "Skill Two"}]),
                applet("Skill2", "SkillTagger", {"NextApplet": "Q2"}, DynamicSkills=[{"Name": "S"}]),
                applet("Q2", "ACD", {}, Groups=[{"Name": "G2", "DisplayId": "2"}]),
                applet("Set Prio", "SetDataSource", {"NextApplet": "Menu CB"},
                       DataSources=[{"Key": "CaseDetails_VonagePriorityManuallySelected", "Value": "$(VoiceCall|VonagePriority__c)"}]),
                applet("Menu CB", "Menu", {"Choices.1": "Set A", "TimeoutApplet": "Set B"}, TimeoutCount=2, Timeout=5),
                applet("Set A", "SetDataSource", {"NextApplet": "CORE Function Create Callback Case"},
                       DataSources=[{"Key": "CaseDetails_Subject", "Value": "Callback A"},
                                    {"Key": "CaseDetails_VonagePriorityManuallySelected", "Value": "Higher"}]),
                applet("Set B", "SetDataSource", {"NextApplet": "CORE Function Create Callback Case"},
                       DataSources=[{"Key": "CaseDetails_Subject", "Value": "Callback B"}]),
                applet("CORE Function Create Callback Case", "Shim", {}, TargetPlan="CORE Function: Create Callback Case"),
            ]}
    design = Design("Page", "P", {}, plan, numbers=[{"address": "33100", "label": "One", "account": "test", "properties": {}}])
    transfers = [{"page": "Transfer Two", "plan": "Transfer Two", "params": {"Q": "Two", "FlowType": "Transfer"}}]
    return u.Source(Path("d.vsdx"), "Page", design, {}, [], plan, None, {}, [], transfers)


def test_transfers_go_to_their_queue_and_callback_requests_create_a_case():
    b = u.Builder(transfer_and_callback_source())
    assert b.transfer_entry == "Check for Transfer"
    assert b.start["+33100"]["FlowType"] == ""  # only the transfers set it: empty on a direct call
    b.build()
    sheets = {t.sheet for t in b.cases}
    assert {"TransferTo_Two", "Callback_Request"} <= sheets
    tr = [t for t in b.cases if t.sheet == "TransferTo_Two"]
    assert [t.title.split(": ", 1)[1] for t in tr] == ["agent of Group G2 (2) available",
                                                       "agent of Group G2 (2) online but not available",
                                                       "agent of Group G2 (2) offline"]
    assert any('Agent1 transfers the call to Interaction Plan "Transfer Two"' in s[0] for s in tr[0].steps)
    cb = [t for t in b.cases if t.sheet == "Callback_Request"]
    assert [t.title for t in cb] == [
        "Callback request from 'Q1', voluntary breakout key 1: option 1, Case 'Callback A'",
        "Callback request from 'Q1', voluntary breakout key 1: no option (no input), Case 'Callback B'",
        "Callback request from 'Q1', voluntary breakout key 1: the Case is not created (technical)"]
    case = next(s for s in cb[1].steps if s[0] == "Check the new Case in Salesforce")[3]
    assert "- Subject = Callback B" in case and "- Priority = the priority of the call (CORE Function: Set Priority Voice)" in case
    assert any("failure announcement" in (s[3] or "") for s in cb[2].steps)


def test_router_rules_in_another_order_are_not_a_difference():
    rules = [{"LeftHandDataSource": "Q", "RightHandFixedValue": v, "DataType": 0, "OperatorType": "equals"} for v in "AB"]
    d = {"applets": [applet("R", "DataRouter", {"RoutingRules.0": "X", "RoutingRules.1": "Y"}, RoutingRules=rules)]}
    live = {"applets": [applet("R", "DataRouter", {"RoutingRules.0": "Y", "RoutingRules.1": "X"},
                               RoutingRules=list(reversed(rules)))]}
    assert u.design_differences(d, live, "live") == []
    live["applets"][0]["next"]["RoutingRules.0"] = "Z"
    assert [x["topic"] for x in u.design_differences(d, live, "live")] == ["R: rule Q equals B"]


def test_option_names_come_from_the_applets_the_keys_lead_to_and_empty_case_fields_are_said_so():
    b = u.Builder.__new__(u.Builder)
    b.plan = u.Plan({"plan": {"initialApplet": "M"}, "applets": [
        {"name": "M", "type": "Menu", "settings": {}, "next": {
            "Choices.1": "Set IVR Selection 1 SpareParts Order", "Choices.2": "Set IVR Selection 2 SpareParts Offer",
            "Choices.3": "Set IVR Selection 3 SpareParts FollowUp", "TimeoutApplet": "Set No Option"}}]})
    assert b.target_labels("M") == {"1": "Order", "2": "Offer", "3": "FollowUp"}
    assert b.case_fields({"CaseDetails_ExternalRoutingKey": "", "CaseDetails_Subject": "Callback Other"}) == [
        "- External Routing Key empty", "- Subject = Callback Other"]


# --- user, 2026-12-14: Case number entry with retries, "Is null", schedules written with '+' / 'and' ---

def _collect_plan():
    def sds(name, nxt, **kv):
        return {"name": name, "type": "SetDataSource", "next": {"NextApplet": nxt} if nxt else {},
                "settings": {"DataSources": [{"Key": k, "Value": v} for k, v in kv.items()]}}
    return {"plan": {"initialApplet": "Ask"}, "requires": {"schedules": [{"name": "OT + Holidays", "targets": ["Open"]}]},
            "applets": [
                {"name": "Ask", "type": "DataAnnouncer", "settings": {}, "next": {"NextAppletSuccess": "Collect"}},
                {"name": "Collect", "type": "DigitStringCollection", "settings": {"DataSource": "CaseNumber"},
                 "next": {"NextApplet": "Check", "TimeoutApplet": "Check"}},
                {"name": "Check", "type": "DataRouter", "next": {"RoutingRules.0": "Loop", "DefaultApplet": "Done"},
                 "settings": {"RoutingRules": [{"LeftHandDataSource": "CaseNumber", "OperatorType": "is null",
                                                "RightHandFixedValue": "", "DataType": 0}]}},
                {"name": "Loop", "type": "LoopCounter", "settings": {"MaximumLoopCount": 2},
                 "next": {"NextApplet": "Ask", "NextAppletOnMaximumReached": "Done"}},
                sds("Done", None, X="1")]}


def test_digits_entered_skip_the_retry_and_none_reach_the_loop_maximum():
    plan = uat_tests.Plan(_collect_plan())
    entered = plan.walk({}, {}, {})
    assert [h.applet for h in entered.hops] == ["Ask", "Collect", "Check", "Done"]
    assert entered.hop("Collect").state["CaseNumber"] == uat_tests.DIGITS
    never = plan.walk({}, {}, {("Collect", v): "TimeoutApplet" for v in (1, 2, 3)})
    assert [h.applet for h in never.hops] == ["Ask", "Collect", "Check", "Loop"] * 3 + ["Done"]
    assert never.hops[-2].key == "NextAppletOnMaximumReached"


def test_is_null_rules_and_schedules_written_with_plus():
    rule = {"LeftHandDataSource": "A", "OperatorType": "is null"}
    assert uat_tests.evaluate(rule, {"A": ""}) is True and uat_tests.evaluate(rule, {"A": "12"}) is False
    assert uat_tests.evaluate({**rule, "OperatorType": "is not null"}, {"A": "12"}) is True
    assert uat_tests.evaluate(rule, {}) is None
    plan = uat_tests.Plan(_collect_plan())
    assert plan.schedules.get("OT and Holidays")["name"] == "OT + Holidays"


def test_spoken_text_leaves_out_the_barge_in_line():
    sp = uat_tests.spoken(["Announcement in French:\nEnable Barge-In: yes\nAnnouncement Type: Dynamic\n"
                           "Announce From: $(zANN X)\nPlease, enter your Case Number"])
    assert sp.parts == [("French", "Please, enter your Case Number")]


def test_loop_counter_counts_its_own_passes_after_or_before_the_prompt():
    """User, 2026-12-15: max runs = repeats (do-while) or times asked (while), by where the Loop Counter is."""
    def steps(initial, ask_next, max_runs):
        collect = {"name": "Collect", "type": "DigitStringCollection", "settings": {"DataSource": "CaseNumber"},
                   "next": {"NextApplet": "Done", "TimeoutApplet": "Loop"}}
        data = {"plan": {"initialApplet": initial}, "requires": {}, "applets": [
            {"name": "Ask", "type": "DataAnnouncer", "settings": {}, "next": {"NextAppletSuccess": ask_next}}, collect,
            {"name": "Loop", "type": "LoopCounter", "settings": {"MaximumLoopCount": max_runs},
             "next": {"NextApplet": "Ask", "NextAppletOnMaximumReached": "Done"}},
            {"name": "Done", "type": "SetDataSource", "settings": {"DataSources": []}, "next": {}}]}
        plan = u.Plan(data)
        call = plan.walk({}, {}, {("Collect", v): "TimeoutApplet" for v in range(1, 9)})
        b = u.Builder.__new__(u.Builder)
        b.plan, b.applet = plan, plan.applets.get if hasattr(plan, "applets") else plan.applet
        b.heard, b.spoken_boxes, b.src = (lambda *a: "heard"), (lambda *a: []), plan
        return [h.applet for h in call.hops].count("Ask"), [
            (s[0], s[3]) for s in b.ivr_steps(call) if s[0].startswith("Loop")]

    asked, loop = steps("Ask", "Collect", 1)  # do { ask } while (i++ < 1)
    assert asked == 2
    assert loop == [("Loop: retry 1 of 1", "The caller is asked again."),
                    ("Loop: maximum reached", "After 1 retry the caller is not asked again: the call goes on ('Done').")]
    asked, loop = steps("Loop", "Collect", 2)  # while (i++ < 2) { ask }
    assert asked == 2
    assert loop == [("Loop: time 1 of 2", "The caller is asked."), ("Loop: time 2 of 2", "The caller is asked again."),
                    ("Loop: maximum reached", "After 2 times the caller is not asked again: the call goes on ('Done').")]


# --- user, 2026-12-18: an order number entered is looked up by a CORE plan; the agent sees the order's data ---

def test_a_looked_up_number_shows_the_found_fields_or_empty_ones():
    def sds(name, nxt, **kv):
        return {"name": name, "type": "SetDataSource", "next": {"NextApplet": nxt},
                "settings": {"DataSources": [{"Key": k, "Value": v} for k, v in kv.items()]}}
    vc = {"MatchObjectName": "VoiceCall", "Action": "UpdateSalesforceObject", "CrmCreationViewModel": {
        "CrmObjectParameters": [{"CrmField": "VoiceCall|Id", "Value": "$(VoiceCall|Id)"},
                                {"CrmField": "VoiceCall|CallerInputCsOrderNumber__c", "Value": "CSOrderNumber"}]}}
    plan = {"format": "vccflow.plan/1", "plan": {"name": "P", "initialApplet": "Ask"}, "requires": {"schedules": []},
            "applets": [
                applet("Ask", "DataAnnouncer", {"NextAppletSuccess": "Collect"}),
                applet("Collect", "DigitStringCollection", {"NextApplet": "Update VC", "TimeoutApplet": "Set Q"},
                       DataSource="CSOrderNumber", InitialTextToSpeak="Enter the order number"),
                applet("Update VC", "DataRetriever", {"NextApplet": "CORE Function Get Order Data",
                                                      "NextAppletInterfaceFailure": "Set Q"}, **vc),
                applet("CORE Function Get Order Data", "Shim", {"FailureApplet": "Set Q"},
                       TargetPlan="CORE Function: Get Order Data", TargetApplet="Start"),
                sds("Set Q", "Skill", S="Skill One"),
                applet("Skill", "SkillTagger", {"NextApplet": "Q"}, DynamicSkills=[{"Name": "S"}]),
                applet("Q", "ACD", {}, Groups=[{"Name": "G", "DisplayId": "1"}])]}
    design = Design("Page", "P", {}, plan, numbers=[{"address": "33100", "label": "One", "account": "test", "properties": {}}])
    cfg = {"lookup": [{"applet": "CORE Function Get Order Data", "input": "CSOrderNumber", "thing": "order",
                       "fields": ["Work Order ID", "Product ID"]}]}
    b = u.Builder(u.Source(Path("d.vsdx"), "Page", design, {}, [], plan, None, cfg, [], []))
    b.build()
    tcs = {t.title: t for t in b.cases if t.sheet == "Collect"}
    assert list(tcs) == ["Collect: the caller enters a value", "Collect: the caller enters a number that no order has",
                         "Collect: the order cannot be read (technical)", "Collect: the caller enters nothing"]

    def vc(title):
        return next(s[3] for s in tcs[title].steps if s[0] == "Voice Call record shows the info from the IVR")
    found = vc("Collect: the caller enters a value")
    assert "- Caller Input Cs Order Number = the digits entered" in found
    assert "- Work Order ID = the order's Work Order ID" in found and "- Product ID = the order's Product ID" in found
    assert any(s[2] == "The number of an order in Salesforce" for s in tcs["Collect: the caller enters a value"].steps)
    assert "- Work Order ID = empty (no order has the number entered)" in vc("Collect: the caller enters a number that no order has")
    assert "- Product ID = empty (the order could not be read)" in vc("Collect: the order cannot be read (technical)")
    assert "- Work Order ID = empty (no order looked up)" in vc("Collect: the caller enters nothing")
    step = next(s for s in tcs["Collect: the caller enters a value"].steps if s[0] == "CORE Function: Get Order Data")
    assert "looked up in Salesforce" in step[3] and "goes on with 'Set Q'" in step[3]
