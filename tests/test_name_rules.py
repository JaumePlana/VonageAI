"""Names written differently that are the same name (user, 2026-12-14): '+' is 'and'; an applet name cut at
VCC's 50 characters, by VCC (hard) or at a whole word, is the full name. In comparisons, imports and copies."""

import pytest

from vccflow import compare, importer, names

LONG = "Set Failure Menu IVR for Dispatching Closed Callback"  # 52 characters, as a design names it
HARD = LONG[:50]  # "... Closed Callba": typed into the portal, which stops at 50
WORD = "Set Failure Menu IVR for Dispatching Closed"  # vccflow's converter: the last whole word that fits


@pytest.mark.parametrize("a, b, same", [
    ("FR Dispatching OT + Holidays", "FR Dispatching OT and Holidays", True),
    ("A+B", "A and B", True),
    (HARD, WORD, True),
    (LONG, HARD, True),
    (LONG, WORD, True),
    ("Set Failure Menu IVR for Dispatching", WORD, False),  # the longer one is not at the limit: another name
    ("Set Failure Menu IVR for Dispatching Cl", HARD, False),  # not cut at a word
    ("Set", HARD, False),  # too short to be a cut
    ("FR OT + Holidays", "FR OT or Holidays", False),
])
def test_same_name(a, b, same):
    assert names.same_name(a, b) is same
    assert names.same_name(b, a) is same


def test_find_takes_the_only_equivalent_name():
    assert names.find("FR OT and Holidays", ["FR OT + Holidays", "Other"]) == "FR OT + Holidays"
    assert names.find("FR OT and Holidays", ["FR OT + Holidays", "FR OT  +  Holidays"]) is None  # ambiguous
    assert names.find(WORD, [HARD], cut=False) is None
    assert names.find(WORD, [HARD]) == HARD


def _doc(*applets, initial=None):
    return {"plan": {"name": "P", "initialApplet": initial}, "applets": list(applets)}


def _sds(name, key, nxt=None):
    return {"name": name, "kind": "Set Data Source", "type": "SetDataSource",
            "settings": {"DataSources": [{"Key": key, "Value": "True"}]}, "next": {"NextApplet": nxt} if nxt else {}}


def test_a_comparison_pairs_applets_named_differently_and_follows_their_connections():
    menu = {"name": "Menu", "kind": "Menu", "type": "Menu", "settings": {}, "next": {"FailureApplet": WORD}}
    source = _doc(menu, _sds(WORD, "Failure X"))
    target = _doc({**menu, "next": {"FailureApplet": HARD}}, _sds(HARD, "Failure X"))
    report = compare.compare_docs(source, target)
    assert report["differences"] == []
    assert any(f"is named '{HARD}' in the target" in n and "cut to 50 characters" in n for n in report["notes"])


def test_a_comparison_notes_a_setting_written_with_plus_instead_of_and():
    router = {"name": "Schedule", "kind": "Schedule Router", "type": "ScheduleRouter", "next": {}}
    report = compare.compare_docs(_doc({**router, "settings": {"Schedule": "FR OT and Holidays"}}),
                                  _doc({**router, "settings": {"Schedule": "FR OT + Holidays"}}))
    assert report["differences"] == []
    assert any("Schedule is the same name written differently ('+' is 'and')" in n for n in report["notes"])


def test_an_import_uses_the_target_schedule_written_with_plus():
    router = {"name": "Schedule FR OT and Holidays", "type": "ScheduleRouter",
              "settings": {"Schedule": "FR OT and Holidays"}, "next": {"ScheduleMappings.Open": "A"}}
    picked, warnings, create = importer.plan_schedules(
        [router], [{"name": "FR OT and Holidays", "targets": ["Open"]}],
        [{"name": "FR OT + Holidays", "targets": ["Open", "Closed"]}])
    assert picked == {"FR OT and Holidays": "FR OT + Holidays"} and create == []
    assert any("is 'FR OT + Holidays' in the target account ('+' is 'and')" in w for w in warnings)


def test_a_route_takes_the_target_names_written_differently():
    route = {"name": "R", "type": "Shim", "next": {},
             "settings": {"RouteType": "Interaction plan", "TargetPlan": "CORE A and B", "TargetApplet": WORD,
                          "DataSourceName": ""}}
    notes = []
    unsaved = importer.unsaved_routes([route], [{"interactionPlanId": "p1", "interactionPlanName": "CORE A + B"}],
                                      lambda pid: [HARD], "p0", notes)
    assert unsaved == {}
    assert route["settings"]["TargetPlan"] == "CORE A + B" and route["settings"]["TargetApplet"] == HARD
    assert len(notes) == 2


def test_why_same_names_the_spaces():
    from vccflow.names import why_same
    assert why_same("Route to X  Y", "Route to X Y") == "only the spaces differ"
    assert why_same("A + B", "A and B") == "'+' is 'and'"
