import pytest

from vccflow import item_copy as ic
from vccflow.config import Account

TARGET = Account(name="B", region="emea", allow_portal_writes=True)


class Fake:
    def __init__(self, items):
        self.items, self.writes = items, []

    def list(self):
        return self.items

    def create(self, *args):
        self.writes.append(("create", *args))
        return {"groupDisplayId": "77"} if len(args) == 4 and args[0] == "" else {}

    def update(self, *args, **changes):
        self.writes.append(("update", *args, changes))


def test_a_skill_the_target_has_is_not_copied():
    p = ic.prepare(ic.SKILLS, {"skillName": "FR Sales"}, TARGET, Fake([{"skillName": "fr sales"}]))
    assert p.action == ic.NOTHING
    fake = Fake([])
    p = ic.prepare(ic.SKILLS, {"skillName": "FR Sales", "description": "d"}, TARGET, fake)
    ic.apply(p, TARGET, client=fake)
    assert fake.writes == [("create", "FR Sales", "d")]


GROUP = {"groupName": "FR Service", "groupDisplayId": "3301", "groupMaxUnexpectedTime": 60, "groupMaxWrapUpTime": 30}


def test_a_new_group_keeps_its_id_and_times():
    fake = Fake([{"groupName": "Other", "groupDisplayId": "1"}])
    p = ic.prepare(ic.GROUPS, GROUP, TARGET, fake)
    assert p.action == ic.CREATE
    ic.apply(p, TARGET, client=fake)
    assert fake.writes == [("create", "3301", "FR Service", 60, 30)]


def test_a_group_matched_by_name_gets_the_times_and_keeps_its_id():
    there = {"groupId": "g", "groupName": "FR Service", "groupDisplayId": "1002", "groupMaxUnexpectedTime": 500,
             "groupMaxWrapUpTime": 30}
    fake = Fake([there])
    p = ic.prepare(ic.GROUPS, GROUP, TARGET, fake)
    assert p.action == ic.UPDATE and "its ID stays" in p.warnings[0]
    ic.apply(p, TARGET, client=fake)
    assert fake.writes == [("update", there, {"groupMaxUnexpectedTime": 60})]


def test_a_group_whose_id_is_used_offers_update_auto_or_own_id():
    there = {"groupId": "g", "groupName": "Old name", "groupDisplayId": "3301"}
    for choice, own, expected in ((ic.UPDATE_THAT, "", ("update", there, {"groupName": "FR Service",
                                                                         "groupMaxUnexpectedTime": 60,
                                                                         "groupMaxWrapUpTime": 30})),
                                  (ic.AUTO_ID, "", ("create", "", "FR Service", 60, 30)),
                                  (ic.OWN_ID, "4400", ("create", "4400", "FR Service", 60, 30))):
        fake = Fake([there])
        p = ic.prepare(ic.GROUPS, GROUP, TARGET, fake)
        assert p.action == ic.CONFLICT and "used in the target by the group 'Old name'" in p.warnings[0]
        ic.apply(p, TARGET, choice, own, client=fake)
        assert fake.writes == [expected]
    with pytest.raises(ValueError):
        ic.apply(p, TARGET, ic.OWN_ID, "3301", client=Fake([there]))


def schedule(name="S", **changes):
    s = {"id": "s-id", "name": name, "timezone": "Europe/Paris", "defaultTarget": "Closed", "is24HourFormat": True,
         "targets": ["Open", "Closed"], "dayDefinitions": {"d": {"periods": [{"start": "09:00:00", "end": "17:00:00",
                                                                              "target": "Open"}]}},
         "dayOfWeek": {"monday": "d"}, "customDays": [{"name": "Xmas", "date": "12-25", "dayDefinition": "d",
                                                       "enabled": True}]}
    s.update(changes)
    return s


def test_replacing_a_schedule_says_what_is_removed_and_applied():
    old = schedule(timezone="Europe/Madrid", is24HourFormat=False, targets=["Open", "Closed", "Lunch"],
                   customDays=[{"name": "Gone", "date": "05-01", "dayDefinition": "d", "enabled": True}])
    new = schedule(customDays=[{"name": "Xmas", "date": "12-25", "dayDefinition": "d", "enabled": True},
                               {"name": "Past", "date": "2020-01-01", "dayDefinition": "d", "enabled": True}])
    fake = Fake([old])
    p = ic.prepare(ic.SCHEDULES, new, TARGET, fake)
    assert p.action == ic.UPDATE
    assert "Time zone changes: Europe/Madrid → Europe/Paris" in p.lines
    assert "Format changes: 12-hour → 24-hour" in p.lines
    assert any(x.startswith("Special day added: 'Xmas'") for x in p.lines)
    assert "Service statuses: Lunch" in p.removed and any(x.startswith("Special day 'Gone'") for x in p.removed)
    assert any("service statuses change" in w for w in p.warnings)
    assert any("'Past' (2020-01-01) left out" in w for w in p.warnings)  # past special days are not copied
    ic.apply(p, TARGET, client=fake)
    assert fake.writes[0][:2] == ("update", "s-id") and [c["name"] for c in fake.writes[0][2]["customDays"]] == ["Xmas"]


def test_the_same_schedule_is_not_copied():
    assert ic.prepare(ic.SCHEDULES, schedule(), TARGET, Fake([schedule()])).action == ic.NOTHING
