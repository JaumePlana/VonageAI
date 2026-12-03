from pathlib import Path

import openpyxl

from vccflow import uat_tests as u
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
