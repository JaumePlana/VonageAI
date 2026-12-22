"""The UI without Qt: hiding secrets, laying settings out, pairing and comparing two accounts."""

import json

import pytest

from vccflow import export
from vccflow.ui import inventory, settings, texts
from vccflow.ui.inventory import CONTAINERS, Item, PlanData
from vccflow.ui.rows import State, Workspace, pair

KEY = b"k" * 32
DEFS = {c.key: c for c in CONTAINERS}


def names(pairs):
    return [tuple(i.name if i else None for i in p) for p in pairs]


def group(name, display_id):
    return Item(name, f"id-{name}", raw={"groupDisplayId": display_id},
                data={texts.F_NAME: name, texts.F_DISPLAY_ID: display_id})


def destination(name, address, channel="pstn"):
    return Item(name, f"{channel}/{address}", raw={"channel": channel, "address": address}, data={texts.F_ADDRESS: address})


def workspace(**lists):
    """Both accounts connected, with the given lists: key=([left items], [right items])."""
    ws = Workspace()
    for i, side in enumerate(ws.sides):
        side.account = f"acme-{i}"
        side.lists = {k.replace("_", "-"): v[i] for k, v in lists.items()}
    return ws


def show(ws, key):
    row = ws.container(key)
    row.adopt(ws.item_rows(key))
    ws.settle(row)
    return row


# --- secrets ---

def test_secrets_are_replaced_and_still_compare():
    applet = {"name": "Get Access Token", "kind": "Data Connector", "next": {"NextApplet": "Set Token"}, "settings": {
        "ApiInteractionDefinition": "<x>very private</x>",
        "DataSources": [{"Key": "ApiKey", "Value": "abc123"}, {"Key": "Team", "Value": "DE"},
                        {"Key": "Token", "Value": "$(AccessToken)"}],
        "Nested": {"Password": {"Text": "hunter2", "Length": 7}}, "Url": "https://x/?token=zzz"}}
    out = settings.scrub_applet(applet, KEY)
    text = json.dumps(out)
    for secret in ("very private", "abc123", "hunter2", "zzz"):
        assert secret not in text
    assert out["name"] == "Get Access Token" and out["next"] == {"NextApplet": "Set Token"}
    assert out["settings"]["DataSources"][1] == {"Key": "Team", "Value": "DE"}
    assert out["settings"]["DataSources"][2]["Value"] == "$(AccessToken)"  # a reference, not a secret
    assert settings.hidden("a", KEY) == settings.hidden("a", KEY) != settings.hidden("b", KEY)
    assert settings.SENSITIVE.search(settings.hidden("a", KEY))  # compare.py hides it too


def test_hash_key_is_made_once(isolated_sessions):
    assert settings.hash_key() == settings.hash_key()
    assert len((isolated_sessions / settings.KEY_FILE).read_bytes()) == 32


# --- pairing ---

def test_groups_pair_by_id_and_name_then_name_then_id():
    pairs = pair(DEFS["groups"],
                 [group("Sales", "1"), group("Service", "2"), group("Old", "9"), group("Twice", "3")],
                 [group("Vente", "1"), group("Service", "7"), group("Sales", "5"), group("New", "9"),
                  group("Twice", "8"), group("Twice", "3")])
    ids = {tuple((i.name, i.raw["groupDisplayId"]) if i else None for i in p) for p in pairs}
    assert ids == {(("Sales", "1"), ("Sales", "5")), (("Service", "2"), ("Service", "7")), (("Old", "9"), ("New", "9")),
                   (("Twice", "3"), ("Twice", "3")), (None, ("Vente", "1")), (None, ("Twice", "8"))}


def test_destinations_pair_by_name_and_channel_the_same_number_first():
    pairs = pair(DEFS["destinations"], [destination("FR", "33100"), destination("FR", "33200"), destination("", "1")],
                 [destination("FR", "33200"), destination("FR", "49100"), destination("FR", "33100", "sms"),
                  destination("", "2")])
    got = {tuple(i.id if i else None for i in p) for p in pairs}
    assert got == {("pstn/33200", "pstn/33200"), ("pstn/33100", "pstn/49100"), (None, "sms/33100"),
                   ("pstn/1", None), (None, "pstn/2")}  # no names: not the same thing


def test_letter_case_pairs_skills_but_not_schedules():
    a, b = [Item("Sales")], [Item("sales")]
    assert names(pair(DEFS["skills"], a, b)) == [("Sales", "sales")]
    assert len(pair(DEFS["schedules"], a, b)) == 2


# --- states ---

def test_states_of_a_list():
    ws = workspace(skills=([Item("A"), Item("B", data={"x": "1"}), Item("C")], [Item("A"), Item("B", data={"x": "2"})]))
    row = show(ws, "skills")
    assert [r.state for r in row.children] == [State.EQUAL, State.DIFFERENT, State.ONE_SIDE]
    assert row.state == State.DIFFERENT and row.children[1].differences == ["x"]


@pytest.mark.parametrize("why", ["not connected", "not read yet", "could not be read"])
def test_nothing_is_called_missing_while_the_other_list_is_unknown(why):
    ws = workspace(skills=([Item("A")], []))
    del ws.sides[1].lists["skills"]
    if why == "not connected":
        ws.sides[1].account = None
    if why == "could not be read":
        ws.sides[1].errors["skills"] = "refused"
    row = show(ws, "skills")
    assert row.children[0].state == State.NEUTRAL
    assert row.state == (State.UNKNOWN if why == "not read yet" else State.NEUTRAL)


def applet(name, kind="Set Data Source", **values):
    listed = {"name": name, "guid": f"g-{name}", "appletType": kind}
    entry = {"name": name, "kind": kind, "type": "SetDataSource", "settings": values, "next": {}}
    return listed, {"readAt": "2026-12-21T10:00:00", "entry": entry, "uses": inventory.uses(entry)}


def plan_data(*applets, read=True):
    return PlanData([a for a, _ in applets], {a["guid"]: e for a, e in applets} if read else {})


def plans(left, right):
    ws = workspace(plans=([Item("FR", "p0")], [Item("FR", "p1")]))
    ws.sides[0].plans["p0"], ws.sides[1].plans["p1"] = left, right
    return ws, show(ws, "plans")


def test_a_plan_is_unknown_until_its_settings_are_read_then_equal():
    ws, row = plans(plan_data(applet("A", x="1"), read=False), plan_data(applet("A", x="1")))
    assert row.state == row.children[0].state == row.children[0].children[0].state == State.UNKNOWN
    ws, row = plans(plan_data(applet("A", x="1")), plan_data(applet("A", x="1")))
    assert row.state == row.children[0].state == State.EQUAL


def test_a_different_applet_makes_its_plan_different():
    ws, row = plans(plan_data(applet("A", x="1"), applet("B")), plan_data(applet("A", x="2"), applet("B")))
    a, b = row.children[0].children
    assert (a.state, b.state, row.children[0].state) == (State.DIFFERENT, State.EQUAL, State.DIFFERENT)
    assert a.differences == ["setting x: source 1 | target 2"]
    assert ws.details(a) == [("x", "1", "2", State.DIFFERENT)]


def test_an_applet_named_with_plus_or_and_is_the_same_and_so_are_connections_to_it():
    left = [applet("Open and Closed"), applet("Start")]
    right = [applet("Open + Closed"), applet("Start")]
    left[1][1]["entry"]["next"] = {"NextApplet": "Open and Closed"}
    right[1][1]["entry"]["next"] = {"NextApplet": "Open + Closed"}
    ws, row = plans(plan_data(*left), plan_data(*right))
    assert [r.state for r in row.children[0].children] == [State.EQUAL, State.EQUAL]
    assert row.children[0].children[0].notes


def test_a_plan_only_in_one_account_has_applets_only_there():
    ws = workspace(plans=([Item("FR", "p0")], []))
    ws.sides[0].plans["p0"] = plan_data(applet("A"))
    plan = show(ws, "plans").children[0]
    assert plan.state == plan.children[0].state == State.ONE_SIDE


def router(*rules):
    return {"type": export.DATA_ROUTER, "settings": {"RoutingRules": [
        {"LeftHandDataSource": "Team", "OperatorType": "equals", "RightHandFixedValue": v} for v, _ in rules]},
        "next": {"DefaultApplet": "End", **{f"RoutingRules.{i}": to for i, (_, to) in enumerate(rules)}}}


def test_rules_keep_the_left_order_and_show_their_number():
    left, right = router(("FR", "Y"), ("DE", "X")), router(("AT", "Z"), ("DE", "X"), ("FR", "Y"))
    assert settings.applet_rows(left, right) == [
        ("Rule: Team equals AT", "", "→ Z (rule 1 here)", "one side"),
        ("Rule 1: Team equals FR", "→ Y", "→ Y (rule 3 here)", ""),
        ("Rule 2: Team equals DE", "→ X", "→ X", ""),
        ("→ DefaultApplet", "End", "End", "")]
    assert settings.applet_rows(None, right)[0][0] == "Rule 1: Team equals AT"  # only there: its own numbers


def test_settings_are_sorted_alphabetically():
    keys = ["Group 10", "beta", "Group 2", "Alpha", "Tuesday", "Monday"]
    assert sorted(keys, key=settings.alphabetical) == ["Alpha", "beta", "Group 2", "Group 10", "Monday", "Tuesday"]
    rows = settings.applet_rows({"settings": {"b": 1, "C": 2}}, {"settings": {"a": 3}})
    assert [r[0] for r in rows] == ["a", "b", "C"]


def test_the_first_level_is_sorted():
    titles = [texts.CONTAINERS[r.container] for r in Workspace().root.children]
    assert titles == sorted(titles, key=str.lower) and len(titles) == len(CONTAINERS)


def test_uploaded_audio_is_compared_by_content_not_by_its_label():
    def announcer(label, content):
        listed, read = applet("A", kind="Announcer")
        read["entry"]["media"] = [{"property": "AnnouncementMedia", "name": label, "sha256": content * 64}]
        return plan_data((listed, read))

    ws, row = plans(announcer("SSML30", "a"), announcer("output3 (1)", "a"))
    a = row.children[0].children[0]
    assert a.state == State.EQUAL and "the same audio" in a.notes[0] and ws.details(a)[0][3] == State.NEUTRAL
    ws, row = plans(announcer("SSML30", "a"), announcer("SSML30", "b"))
    a = row.children[0].children[0]
    assert a.state == State.DIFFERENT and ws.details(a)[0][3] == State.DIFFERENT


def test_audio_files_in_their_folders():
    def f(path, size=1):
        return Item(path, label=path.split("/")[-1], data={texts.F_SIZE: size})

    ws = workspace(audio=([f("BE/FR/Menu.wav"), f("Top.wav"), f("BE/A.wav")],
                          [f("be/FR/Menu.wav", 2), f("Top.wav"), f("BE/A.wav"), f("NL/B.wav")]))
    audio = show(ws, "audio")
    assert [(r.kind, (r.items[0] or r.items[1]).name) for r in audio.children] == [
        ("folder", "BE"), ("folder", "NL"), ("item", "Top.wav")]
    be, nl, top = audio.children
    assert [(r.items[0].label or r.items[0].name, r.state) for r in be.children] == [
        ("FR", State.DIFFERENT), ("A.wav", State.EQUAL)]
    assert (be.state, nl.state, top.state) == (State.DIFFERENT, State.ONE_SIDE, State.EQUAL)
    be.children[0].expanded = True  # stays open when the list is read again
    assert [r.expanded for r in ws.item_rows("audio")[0].children] == [True, False]


def test_entries_only_one_account_has_are_not_marked_as_different():
    def sds(*keys):
        listed, read = applet("S")
        read["entry"]["settings"] = {"DataSources": [{"Key": k, "Value": v} for k, v in keys]}
        return plan_data((listed, read))

    ws, row = plans(sds(("Team", "DE"), ("Lang", "de")), sds(("Team", "FR"), ("Lang", "de"), ("Area", "1")))
    s = row.children[0].children[0]
    assert ws.details(s) == [("Data source: Area", "", "1", State.ONE_SIDE), ("Data source: Lang", "de", "de", State.NEUTRAL),
                             ("Data source: Team", "DE", "FR", State.DIFFERENT)]
    assert s.state == State.DIFFERENT and s.differences == [
        "setting data source Team: source DE | target FR", "data source 'Area' is only in the target: 1"]
    # A setting without a value is another matter: both applets have it.
    assert settings.applet_rows({"settings": {"Voice": "Amy"}}, {"settings": {}}) == [("Voice", "Amy", "", "different")]


# --- reading an account ---

def test_what_an_applet_uses_is_kept_before_its_secrets_are_hidden():
    entry = {"name": "DC", "kind": "Data Connector", "type": "DataConnector", "settings": {
        "ApiInteractionDefinition": "<Url>https://#(MyDomain)/x?id=$(Case)</Url><Body>client_secret=#(Secret)</Body>"
                                    "<Destination>Token</Destination>"}}
    assert inventory.uses(entry) == {"set": ["Token"], "read": ["Case"], "config": ["MyDomain", "Secret"]}
    assert "#(MyDomain)" not in str(settings.scrub_applet(entry, b"k"))  # why: the definition is hidden


def test_usage_of_a_data_source_in_both_accounts():
    def sds(name, **values):
        listed, read = applet(name)
        read["entry"]["settings"] = {"DataSources": [{"Key": k, "Value": v} for k, v in values.items()]}
        read["uses"] = inventory.uses(read["entry"])
        return listed, read

    left = plan_data(sds("A", Team="1"), sds("B", Lang="$(Team)"), sds("C", Other="1"))
    right = plan_data(sds("A", TEAM="2"), sds("B", Lang="de"), sds("C", Other="$(team)"), sds("D", Team="x"))
    ws, _ = plans(left, right)
    ws.sides[0].lists["data-sources"] = [Item("Team")]
    ws.sides[1].lists["data-sources"] = [Item("TEAM")]
    for side in ws.sides:
        side.lists.update(mappings=[], destinations=[])
    row = show(ws, "data-sources").children[0]
    assert ws.usage(row) == [("Interaction Plans / FR / A (Set Data Source)", "set", "set", State.NEUTRAL),
                             ("Interaction Plans / FR / B (Set Data Source)", "read", "", State.ONE_SIDE),
                             ("Interaction Plans / FR / C (Set Data Source)", "", "read", State.ONE_SIDE),
                             ("Interaction Plans / FR / D (Set Data Source)", "(no such applet)", "set", State.ONE_SIDE)]
    assert ws.plans_read(0) == (1, 1) and ws.usage_complete()
    summary = ws.usage_summary(row, ws.usage(row))
    assert summary[:2] == ["acme-0: used in 2 places, 1 of them plans", "acme-1: used in 3 places, 1 of them plans"]
    ws.sides[1].plans["p1"].entries.pop("g-A")
    assert ws.usage(row)[0][2:] == ("not read yet", State.NEUTRAL) and not ws.usage_complete()
    assert "only 0 of 1 plans read" in " ".join(ws.usage_summary(row, ws.usage(row)))


def test_a_property_of_a_plan_mapping_or_destination_sets_a_data_source():
    ws, _ = plans(plan_data(), plan_data())
    ws.sides[0].lists["mappings"] = [Item("M", "m0", data={"Property team": "$(other)"}), Item("N", "n0")]
    ws.sides[1].lists["mappings"] = [Item("M", "m1")]
    for side in ws.sides:
        side.lists["destinations"] = []
        side.lists["data-sources"] = [Item("Team"), Item("other")]
    for key in ("mappings", "destinations"):
        show(ws, key)
    other, team = show(ws, "data-sources").children
    assert ws.usage(team) == [("Mappings / M", "set (property)", "", State.ONE_SIDE)]
    assert ws.usage(other) == []  # $(other) in a property's value is the text itself: it reads nothing
    assert ws.usage_complete()
    ws.sides[1].lists.pop("destinations")
    assert not ws.usage_complete() and "not read yet: Destinations" in " ".join(ws.usage_summary(team, []))


def test_saved_settings_are_used_only_for_the_same_applet(tmp_path, monkeypatch):
    monkeypatch.setattr(inventory, "EXPORTS", tmp_path)
    data = plan_data(applet("A", x="1"), applet("B"))
    inventory.save_cache("acme", "p/0", data)
    listing = [data.listing[0], {**data.listing[1], "appletType": "Announcer"}]
    assert list(inventory.load_cache("acme", "p/0", listing)) == ["g-A"]
    inventory.forget_cache("acme", "p/0")
    assert inventory.load_cache("acme", "p/0", listing) == {}


def test_items_of_an_account(monkeypatch):
    c = object.__new__(inventory.Connection)
    c.key, c._plan_names = KEY, None

    class Manager:
        def list_plans(self, include_archived):
            return [{"id": "p0", "name": "FR", "initialApplet": "Start", "outboundClid": "33"},
                    {"id": "p9", "name": "Old", "archived": True}]

        def list_mappings(self):
            return [{"id": "m", "name": "to FR", "interactionPlan": "p0", "tags": ["Implicit"], "priority": 100,
                     "rules": {"toAddress": {"channelAddresses": [{"address": "33100"}]}},
                     "interactionProperties": [{"key": "ApiKey", "value": "abc123"}]}]

        def list_destinations(self):
            return {"pstn": [{"address": "33100", "name": "FR", "active": True}], "sms": None}

    monkeypatch.setattr(c, "_manager", lambda call: call(Manager()))
    assert [i.name for i in c.load("plans")] == ["FR"]
    [m] = c.load("mappings")
    assert m.hint == "→ FR (implicit)" and m.data[texts.F_TO] == "33100"
    assert "abc123" not in str(m.data)
    assert [d.hint for d in c.load("destinations")] == ["33100 · pstn"]


def test_a_schedule_as_rows():
    raw = {"name": "S", "timezone": "Europe/Paris", "defaultTarget": "Closed", "targets": ["Open", "Closed"],
           "is24HourFormat": True, "dayOfWeek": {"monday": "d"},
           "dayDefinitions": {"d": {"periods": [{"start": "09:00:00.0000000", "end": "17:00:00", "target": "Open"}]}},
           "customDays": [{"name": "Xmas", "date": "12-25", "dayDefinition": "d", "enabled": False}]}
    got = inventory._schedule(raw)
    assert got["Monday"] == "09:00-17:00 Open" and got["Tuesday"] == "inactive"
    assert got["Special day Xmas"] == "12-25 (disabled): 09:00-17:00 Open"
