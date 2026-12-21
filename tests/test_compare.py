import copy
import json

from vccflow.compare import compare_docs, compare_exports, format_report
from vccflow.export import broken_connection_ids
from vccflow.portal import extract_form_values


def plan(**over):
    doc = {
        "plan": {"initialApplet": "ANN A", "reportingGroupName": "Sales"},
        "applets": [
            {"name": "ANN A", "kind": "Announcer", "type": "DataAnnouncer",
             "settings": {"Text": "Hello", "Timeout": 10, "Voice": None}, "next": {"NextAppletSuccess": "ST B"},
             "media": [{"property": "AnnouncementMedia", "name": "Ringing", "sha256": "aaa"}]},
            {"name": "ST B", "kind": "Skill Tagger", "unsupported": "no initialState",
             "form": {"Skills": [{"Name": "FR", "Necessity": 2}], "NextApplet": "DC C"}},
            {"name": "DC C", "kind": "Data Connector", "type": "DataRetriever",
             "settings": {"ApiInteractionDefinition": "<Value>s3cret</Value>"}, "next": {}},
        ],
    }
    doc.update(over)
    return doc


def by_name(doc, name):
    return next(a for a in doc["applets"] if a["name"] == name)


def test_identical_plans_report_nothing():
    report = compare_docs(plan(), plan())
    assert report["differences"] == [] and report["problems"] == []


def test_auxiliary_data_source_applet_is_a_note():
    b = plan()
    b["applets"].append({"name": "zz vccflow Aux Data Sources", "kind": "Set Data Source", "type": "SetDataSource",
                         "settings": {"DataSources": [{"Key": "AlwaysOpen", "Value": ""}]}, "next": {}})
    report = compare_docs(plan(), b)
    assert report["differences"] == []
    assert any("'zz vccflow Aux Data Sources' is only in the target plan" in n and "AlwaysOpen" in n for n in report["notes"])


def test_applets_missing_on_either_side():
    a, b = plan(), plan()
    a["applets"].append({"name": "Only source", "kind": "Menu"})
    b["applets"].append({"name": "Only target", "kind": "ACD"})
    text = " ".join(compare_docs(a, b)["differences"])
    assert "'Only source' (Menu) is missing in the target plan" in text
    assert "'Only target' (ACD) is only in the target plan" in text


def test_paths_missing_or_different_in_both_directions():
    a, b = plan(), plan()
    by_name(a, "ANN A")["next"]["NextAppletFail"] = "DC C"
    by_name(b, "DC C")["next"]["NextApplet"] = "ANN A"
    by_name(b, "ANN A")["next"]["NextAppletSuccess"] = "DC C"
    text = " ".join(compare_docs(a, b)["differences"])
    assert "'ANN A' path NextAppletFail is missing in the target" in text
    assert "'DC C' path NextApplet is missing in the source" in text
    assert "'ANN A' path NextAppletSuccess is different: source 'ST B' | target 'DC C'" in text


def test_skills_differ_or_go_missing():
    a, b = plan(), plan()
    by_name(b, "ST B")["form"]["Skills"] = [{"Name": "EN", "Necessity": 2}]
    text = " ".join(compare_docs(a, b)["differences"])
    assert "'ST B' field Skills" in text and "FR" in text and "EN" in text
    by_name(b, "ST B")["form"]["Skills"] = []
    assert any("(not set)" in d for d in compare_docs(a, b)["differences"])


def test_same_values_in_another_form_are_not_differences():
    a, b = plan(), plan()
    by_name(b, "ANN A")["settings"].update({"Timeout": "10", "Voice": ""})
    assert compare_docs(a, b)["differences"] == []


def test_letter_case_is_a_note_and_credentials_stay_hidden():
    a, b = plan(), plan()
    by_name(b, "ANN A")["settings"]["Text"] = "HELLO"
    by_name(b, "DC C")["settings"]["ApiInteractionDefinition"] = "<Value>0ther</Value>"
    report = compare_docs(a, b)
    assert any("letter case" in n for n in report["notes"])
    assert any("values hidden" in d for d in report["differences"])
    assert "s3cret" not in format_report(report) and "0ther" not in format_report(report)


def test_audio_initial_applet_and_reporting_group():
    a, b = plan(), plan()
    by_name(b, "ANN A")["media"][0]["sha256"] = "bbb"
    b["plan"] = {"initialApplet": "DC C", "reportingGroupName": None}
    text = " ".join(compare_docs(a, b)["differences"])
    assert "audio 'Ringing' has different content" in text
    assert "initial applet: source ANN A | target DC C" in text and "reporting group" in text
    c = copy.deepcopy(plan())
    by_name(c, "ANN A")["media"] = []
    assert any("audio AnnouncementMedia is missing in the target" in d for d in compare_docs(plan(), c)["differences"])


def test_paths_to_applets_outside_the_plan_are_problems():
    b = plan()
    by_name(b, "ANN A")["next"]["NextAppletFail"] = "Gone"
    assert any(p.startswith("target:") and "'Gone'" in p for p in compare_docs(plan(), b)["problems"])


def test_broken_connection_ids():
    applets = [{"id": 1, "guid": "g1", "name": "A"}, {"id": 2, "guid": "g2", "name": "B"}]
    good = {"AppletGuid": "other", "NextAppletSuccess": "A", "NextAppletSuccessGuid": "g1",
            "TimeoutAppletName": "B", "TimeoutAppletGuid": "g2", "FailureAppletId": "1"}
    assert broken_connection_ids("X", good, applets) == []
    bad = {"NextAppletSuccess": "A", "NextAppletSuccessGuid": "g2", "NextAppletFailGuid": "elsewhere", "FailureAppletId": 9}
    problems = " ".join(broken_connection_ids("X", bad, applets))
    assert "says 'A' but its GUID is 'B'" in problems and "not in this plan" in problems and "FailureAppletId 9" in problems


def test_form_values_include_the_page_model_without_lookups():
    html = """<form><input name="__RequestVerificationToken" value="t"><input name="dialnbr" value="1">
    <input type="checkbox" name="On" value="x" checked><input type="checkbox" name="Off" value="y">
    <select name="Q"><option value="1">a</option><option value="2" selected>b</option></select>
    <textarea name="T"> hi </textarea></form>
    <script>m.loadCrmModel(JSON.parse(htmlDecode('{&quot;Skills&quot;:[{&quot;Name&quot;:&quot;FR&quot;}],&quot;AllSkills&quot;:[1],&quot;PossibleNextApplets&quot;:[2],&quot;NextApplet&quot;:&quot;B&quot;}')));</script>"""
    assert extract_form_values(html) == {"On": "x", "Q": "2", "T": "hi", "Skills": [{"Name": "FR"}], "NextApplet": "B"}


def save(folder, doc):
    folder.mkdir()
    (folder / "plan.json").write_text(json.dumps({"format": "vccflow.plan/1", **doc}), encoding="utf-8")


def test_compare_exports_finds_differences_including_skills(tmp_path):
    a, b = plan(), plan()
    by_name(b, "ST B")["form"]["Skills"] = [{"Name": "EN"}]
    save(tmp_path / "a", a)
    save(tmp_path / "b", b)
    report = compare_exports(tmp_path / "a", tmp_path / "b")
    assert any("'ST B' field Skills" in d for d in report["differences"])
    assert any("data sources in the target account not checked" in n for n in report["notes"])


def test_older_exports_without_page_fields_or_hashes_are_noted_not_flagged(tmp_path):
    a, b = plan(), plan()
    for doc in (a, b):
        del by_name(doc, "ST B")["form"]
        del by_name(doc, "ANN A")["media"][0]["sha256"]
        by_name(doc, "ANN A")["media"][0]["file"] = "media/x.wav"
    save(tmp_path / "a", a)
    save(tmp_path / "b", b)
    (tmp_path / "a" / "media").mkdir()
    (tmp_path / "a" / "media" / "x.wav").write_bytes(b"one")
    (tmp_path / "b" / "media").mkdir()
    (tmp_path / "b" / "media" / "x.wav").write_bytes(b"two")
    report = compare_exports(tmp_path / "a", tmp_path / "b")
    assert any("settings not compared" in n for n in report["notes"])
    # Hashes come from the files, so the audio difference is still found.
    assert any("different content" in d for d in report["differences"])


def with_clid(account, behaviour, number=None):
    doc = plan()
    doc["source"] = {"account": account}
    doc["plan"].update({"outboundClidBehaviour": behaviour, "outboundClid": number})
    return doc


def test_outbound_clid_setting_difference_is_reported():
    report = compare_docs(with_clid("A", "DefaultAccountClid"), with_clid("B", "CustomerClid"))
    assert "outbound CLID setting: source DefaultAccountClid | target CustomerClid" in report["differences"]


def test_outbound_clid_same_is_silent():
    report = compare_docs(with_clid("A", "InteractionPlanClid", "1"), with_clid("B", "InteractionPlanClid", "1"))
    assert not [x for x in report["differences"] + report["notes"] if "CLID" in x]


def test_outbound_clid_number_is_a_note_across_accounts_and_a_difference_within_one():
    across = compare_docs(with_clid("A", "InteractionPlanClid", "1"), with_clid("B", "InteractionPlanClid", "2"))
    assert not across["differences"] and any("number: source 1 | target 2" in n for n in across["notes"])
    within = compare_docs(with_clid("A", "InteractionPlanClid", "1"), with_clid("A", "InteractionPlanClid", "2"))
    assert any("number: source 1 | target 2" in d for d in within["differences"])


def test_exports_without_outbound_clid_are_noted():
    report = compare_docs(plan(), with_clid("B", "CustomerClid"))
    assert report["differences"] == [] and any("outbound CLID not compared" in n for n in report["notes"])


def test_report_groups_plan_level_first_then_one_block_per_applet():
    a, b = plan(), plan()
    b["plan"]["reportingGroupName"] = "Service"
    b["applets"].append({"name": "Only target", "kind": "ACD"})
    by_name(b, "ANN A")["settings"]["Text"] = "Hi"
    by_name(b, "ANN A")["next"]["NextAppletSuccess"] = "DC C"
    by_name(b, "ST B")["form"]["Skills"] = [{"Name": "DE", "Necessity": 2}]
    lines = format_report(compare_docs(a, b)).splitlines()
    assert lines[0] == ("SUMMARY: 5 differences (1 plan-level, 1 applet in one plan only, 3 in 2 applets), "
                        "0 problems, 2 notes")
    body = lines[lines.index("DIFFERENCES (5)") + 1:lines.index("PROBLEMS (0)")]
    assert body[0] == "  Plan" and body[1].startswith("    reporting group: source Sales")
    assert body[2] == "  Applets in one plan only"
    assert body[4] == "  'ANN A' (Announcer): 2"
    # Inside an applet block the applet name is not repeated.
    assert body[5] == "    path NextAppletSuccess is different: source 'ST B' | target 'DC C'"
    assert body[6] == "    setting Text: source Hello | target Hi"
    assert body[7] == "  'ST B' (Skill Tagger): 1" and body[8] == "    field Skills[0].Name: source FR | target DE"


def test_page_field_notes_are_listed_together_by_applet_type():
    a = plan()
    a["applets"].append({"name": "ST Z", "kind": "Skill Tagger", "unsupported": "x", "form": {}})
    text = format_report(compare_docs(a, copy.deepcopy(a)))
    assert "  Compared through their editor page fields only (2 applets)\n    Skill Tagger: 'ST B', 'ST Z'" in text
    assert "compared through its editor page fields only" not in text


def test_report_findings_are_still_plain_lines():
    b = plan()
    by_name(b, "ANN A")["settings"]["Text"] = "Hi"
    assert compare_docs(plan(), b)["differences"] == ["'ANN A' setting Text: source Hello | target Hi"]


def test_form_values_keep_account_specific_options_by_their_text():
    html = """<form><select name="datagrid$ctl02$ddDialledNbr"><option value=""></option>
    <option selected="selected" value="842eb571-b2d6-4819-b7b5-f4f22c5d799f">1012 - Shipment   Validation</option>
    <option value="Partner_JPlana-5">1020 - Welcome</option></select>
    <select name="Acd.PostUnexpectedPresenceStateGuid"><option value="">Leave unchanged</option>
    <option value="83869ea1-e93a-11ef-9b45-0267ee5b37ba" selected>Away
    <option value="8546640c-e93a-11ef-9b45-0267ee5b37ba">Comfort Break</select>
    <select name="Id"><option value="1234567" selected>Queue A</option></select>
    <select name="Mode"><option value="Sequential" selected>Sequential Routing</option></select></form>"""
    assert extract_form_values(html) == {"datagrid$ctl02$ddDialledNbr": "1012 - Shipment Validation",
                                         "Acd.PostUnexpectedPresenceStateGuid": "Away", "Id": "Queue A",
                                         "Mode": "Sequential"}


def test_a_non_breaking_space_in_a_data_source_value_is_a_problem():
    target = plan()
    target["applets"].append({"name": "SDS", "kind": "Set Data Source", "type": "SetDataSource", "next": {},
                              "settings": {"DataSources": [{"Key": "Q", "Value": "Queue FR Service HeatPump\xa0Voice"}]}})
    report = compare_docs(plan(), target)
    assert report["problems"] == ["target: 'SDS' DataSources[0].Value 'Queue FR Service HeatPump[NBSP]Voice' contains "
                                  "a non-breaking space"]


def test_a_non_breaking_space_is_a_problem_not_a_difference():
    def sds(value):
        doc = plan()
        doc["applets"].append({"name": "SDS", "kind": "Set Data Source", "type": "SetDataSource", "next": {},
                               "settings": {"DataSources": [{"Key": "Q", "Value": value}]}})
        return doc
    report = compare_docs(sds("Queue FR Service HeatPump Voice"), sds("Queue FR Service HeatPump\xa0Voice"))
    assert report["differences"] == [] and len(report["problems"]) == 1


def _router(rules, targets, default="D"):
    return {"name": "R", "kind": "Data Router", "type": "DataRouter",
            "settings": {"RoutingRules": [{"LeftHandDataSource": s, "RightHandFixedValue": v, "RightHandFixedBooleanValue": None,
                                           "DataType": 0, "OperatorType": op} for s, op, v in rules]},
            "next": {**{f"RoutingRules.{i}": t for i, t in enumerate(targets)}, "DefaultApplet": default}}


def test_router_rules_in_another_order_that_routes_the_same_are_a_note():
    # Q = b before Q = a (never both), T = x before Q = b (both go to B).
    a = plan(applets=[_router([("Q", "equals", "b"), ("Q", "equals", "a"), ("T", "equals", "x")], ["B", "A", "B"])])
    b = plan(applets=[_router([("Q", "equals", "a"), ("T", "equals", "x"), ("Q", "equals", "b")], ["A", "B", "B"])])
    report = compare_docs(a, b)
    assert report["differences"] == []
    assert any("same rules in another order" in n for n in report["notes"])


def test_router_rules_in_an_order_that_changes_the_routing_are_a_difference():
    a = plan(applets=[_router([("Q", "contains", "a"), ("Q", "contains", "ab")], ["A", "B"])])
    b = plan(applets=[_router([("Q", "contains", "ab"), ("Q", "contains", "a")], ["B", "A"])])
    assert compare_docs(a, b)["differences"]
    c = plan(applets=[_router([("Q", "equals", "a"), ("T", "equals", "x")], ["A", "B"])])
    d = plan(applets=[_router([("T", "equals", "x"), ("Q", "equals", "a")], ["B", "A"])])
    assert compare_docs(c, d)["differences"]  # a call can have Q = a and T = x


def _compare_routers(a, b):
    return compare_docs(plan(applets=[_router(*a)]), plan(applets=[_router(*b)]))


def test_a_router_rule_more_is_one_difference():
    """User, 2026-12-15: rules are compared by their condition, not by their position."""
    rules = [("Team", "equals", "a"), ("Team", "equals", "b"), ("Team", "equals", "c")]
    report = _compare_routers((rules, ["A", "B", "C"]), ([("Nr", "equals", "1"), *rules], ["N", "A", "B", "C"]))
    assert [d for d in report["differences"] if d.applet == "R"] == [
        "'R' rule 'Nr equals 1' to 'N' is only in the target (rule 1 of 4)"]


def test_a_router_rule_with_another_number_to_the_same_applet():
    report = _compare_routers(([("Nr", "equals", "1"), ("T", "equals", "x")], ["N", "X"]),
                              ([("T", "equals", "x"), ("Nr", "equals", "2")], ["X", "N"]))
    text = [d for d in report["differences"] if d.applet == "R"]
    assert text[0] == "'R' rule to 'N' has another condition: source 'Nr equals 1' | target 'Nr equals 2'"
    assert len(text) == 2 and "in another order, which matters" in text[1]  # T = x and the number: both can match


def test_router_order_with_starts_with():
    same = _compare_routers(([("G", "starts with", "DE Sales"), ("G", "starts with", "DE Pro")], ["S", "P"]),
                            ([("G", "starts with", "DE Pro"), ("G", "starts with", "DE Sales")], ["P", "S"]))
    assert not [d for d in same["differences"] if d.applet == "R"]
    other = _compare_routers(([("T", "equals", "AT Tech"), ("T", "starts with", "AT")], ["T", "S"]),
                             ([("T", "starts with", "AT"), ("T", "equals", "AT Tech")], ["S", "T"]))
    assert [d for d in other["differences"] if d.applet == "R"] == [
        "'R' has the same rules in another order, which matters for a call that matches two of them: "
        "'T equals AT Tech' is before 'T starts with AT' in the source and after it in the target"]


def test_a_router_condition_in_another_letter_case_is_a_note():
    report = _compare_routers(([("Team", "equals", "FR Service")], ["A"]), ([("Team", "equals", "fr service")], ["A"]))
    assert not [d for d in report["differences"] if d.applet == "R"]
    assert any("is the same written differently" in n for n in report["notes"])


def test_router_rules_a_design_keeps_as_text():
    """Connector text kept whole ("RoutingCountry = FR", no data source): countries never both match."""
    report = _compare_routers(([("", "equals", "RoutingCountry = FR"), ("", "equals", "RoutingCountry = UK")], ["F", "U"]),
                              ([("", "equals", "RoutingCountry = UK"), ("", "equals", "RoutingCountry = FR")], ["U", "F"]))
    assert not [d for d in report["differences"] if d.applet == "R"]
    report = _compare_routers(([("", "equals", "Team = A"), ("", "equals", "Group = B")], ["F", "U"]),
                              ([("", "equals", "Group = B"), ("", "equals", "Team = A")], ["U", "F"]))
    assert [d for d in report["differences"] if d.applet == "R"] == [
        "'R' has the same rules in another order, which matters for a call that matches two of them: "
        "'Team = A' is before 'Group = B' in the source and after it in the target"]


def test_uploaded_audio_with_another_label_but_the_same_content_is_a_note():
    def doc(label, content):
        return {"plan": {}, "applets": [{"name": "A", "kind": "Announcer", "type": "DataAnnouncer", "settings": {}, "next": {},
                                         "media": [{"property": "AnnouncementMedia", "name": label, "sha256": content}]}]}

    report = compare_docs(doc("SSML30", "x"), doc("Text20", "x"))
    assert report["differences"] == [] and any("the same audio" in n for n in report["notes"])
    report = compare_docs(doc("SSML30", "x"), doc("Text20", "y"))
    assert len(report["differences"]) == 1 and "different content" in report["differences"][0]
    # Without the content of both, only the label is left to compare.
    assert len(compare_docs(doc("SSML30", "x"), doc("Text20", None))["differences"]) == 1


def test_set_data_sources_are_compared_by_data_source():
    def doc(*pairs):
        return {"plan": {}, "applets": [{"name": "S", "kind": "Set Data Source", "type": "SetDataSource", "next": {},
                                         "settings": {"DataSources": [{"Key": k, "Value": v} for k, v in pairs]}}]}

    def found(a, b, part="differences"):
        return [f.detail for f in compare_docs(doc(*a), doc(*b))[part] if getattr(f, "applet", None)]

    a, b = ("A", "1"), ("B", "2")
    assert found([a, b], [b]) == ["data source 'A' is only in the source: 1"]
    assert found([a], [("a", "1")]) == [] and "letter case" in found([a], [("a", "1")], "notes")[0]
    assert found([a, b], [b, a]) == [] and "another order" in found([a, b], [b, a], "notes")[0]
    c = ("C", "$(A)")
    assert "another order" in found([a, c], [c, a])[0]
    assert "hunter2" not in str(found([("Password", "hunter2")], [a]) + found([("Password", "hunter2")], [("Password", "x")]))
