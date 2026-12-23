"""copying: the steps of the desktop app's copy wizard, without VCC."""

from vccflow import copying
from vccflow.config import Account

SOURCE = [{"key": "Language", "value": "fr"}, {"key": "Brand", "value": "V"}]
TARGET = [{"key": "language", "value": "de"}, {"key": "Region", "value": "EU"}]


def test_plan_data_sources_kept_added_or_applied():
    assert copying.properties_after(SOURCE, TARGET, copying.KEEP) == TARGET
    assert copying.properties_after(SOURCE, TARGET, copying.APPLY) == SOURCE
    # Added on top: a key both have (letter case aside) takes the source's value, keeping the target's spelling.
    assert copying.properties_after(SOURCE, TARGET, copying.ADD) == [
        {"key": "language", "value": "fr"}, {"key": "Region", "value": "EU"}, {"key": "Brand", "value": "V"}]
    assert copying.properties_after(None, None, copying.ADD) == []


class FakeAdmin:
    plans = []
    writes = []

    def __init__(self, account, log=None):
        pass

    def create_plan(self, name, properties=None):
        self.writes.append(("create", name, properties))
        return {"id": "new-id"}

    def list_plans(self):
        return self.plans

    def update_plan(self, plan, **changes):
        self.writes.append(("update", plan["id"], changes))


def job(target_id):
    a, b = Account(name="A", region="emea"), Account(name="B", region="emea", allow_portal_writes=True)
    return copying.Copy(a, "s-id", "FR", b, target_id, "FR", folder="x")


def run(monkeypatch, j, target_props=None):
    imported = []
    monkeypatch.setattr(copying, "PlanAdmin", FakeAdmin)
    monkeypatch.setattr(FakeAdmin, "writes", [])
    monkeypatch.setattr(FakeAdmin, "plans", [{"id": "t-id", "name": "FR", "interactionProperties": target_props}])
    monkeypatch.setattr(copying, "PortalClient", lambda account: account.name)
    monkeypatch.setattr(copying, "_import", lambda j, portal, plan_id, dry, log, report=None: imported.append(plan_id) or [])
    monkeypatch.setattr(copying, "plan_metadata", lambda *a: None)
    monkeypatch.setattr(copying.compare, "compare_plans", lambda *a: {"differences": [], "problems": []})
    monkeypatch.setattr(copying.compare, "format_report", lambda r: "same")
    lines = []
    result = copying.run(j, SOURCE, lines.append)
    return result, imported, lines


def test_a_new_plan_is_created_with_the_source_data_sources_then_filled(monkeypatch):
    j = job(None)
    j.properties = copying.APPLY
    result, imported, _ = run(monkeypatch, j)
    assert FakeAdmin.writes == [("create", "FR", {"Language": "fr", "Brand": "V"})]
    assert imported == ["new-id"] and result["plan_id"] == "new-id" and j.target_plan_id == "new-id"


def test_an_existing_plan_gets_its_data_sources_after_the_applets(monkeypatch):
    j = job("t-id")
    j.properties = copying.ADD
    _, imported, _ = run(monkeypatch, j, TARGET)
    assert imported == ["t-id"]
    assert FakeAdmin.writes == [("update", "t-id", {"interactionProperties": [
        {"key": "language", "value": "fr"}, {"key": "Region", "value": "EU"}, {"key": "Brand", "value": "V"}]})]


def test_left_unchanged_the_plan_is_not_written(monkeypatch):
    run(monkeypatch, job("t-id"), TARGET)
    assert FakeAdmin.writes == []


def test_the_source_plan_settings_the_type_only_for_a_new_plan():
    plan = {"description": "d", "reportingGroup": "FR", "tags": ["x"], "enableDtmfTransfer": True,
            "allowTransfer": False, "allowScvTransfer": True, "appletRestrictionLevel": "Advanced", "name": "FR"}
    assert copying.plan_settings(plan, True)["appletRestrictionLevel"] == "Advanced"
    assert "appletRestrictionLevel" not in copying.plan_settings(plan, False)
    assert "name" not in copying.plan_settings(plan, True)


def test_an_existing_plan_gets_the_source_settings_that_differ(monkeypatch):
    j = job("t-id")
    j.settings = {"description": "new", "reportingGroup": None}
    run(monkeypatch, j)
    assert FakeAdmin.writes == [("update", "t-id", {"description": "new"})]  # its reporting group was None already
