"""The window, with made-up accounts: no VCC, no login, nothing on screen."""

import os
import sys
import threading
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QColor, QContextMenuEvent, QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from vccflow.portal import SessionExpired  # noqa: E402
from vccflow.ui import inventory, theme  # noqa: E402
from vccflow.ui.connection import NewConnection  # noqa: E402
from vccflow.ui.inventory import Item, PlanData, ReadError  # noqa: E402
from vccflow.ui.rows import State  # noqa: E402
from vccflow.ui.window import MainWindow  # noqa: E402
from vccflow.ui.worker import Worker  # noqa: E402

TOML = """
[accounts.acme-test]
region = "emea"
portal_account = "AcmeTest"
allow_portal_writes = true
[accounts.acme-prod]
region = "emea"
portal_account = "AcmeProd"
"""


class FakeAccount:
    """Stands for inventory.Connection. PLANS: plan -> {applet: setting}, per account."""

    PLANS = {"acme-test": {"FR": {"A": "1", "B": "1"}, "Only test": {"Z": "1"}},
             "acme-prod": {"FR": {"A": "1", "B": "2", "C": "1"}}}
    expired: set = set()
    calls: list = []
    gate: threading.Event | None = None

    def __init__(self, account):
        if account.name in self.expired:
            raise SessionExpired("expired")
        self.name = account.name

    def load(self, key):
        self.calls.append((self.name, key))
        if key == "plans":
            return [Item(n, f"{self.name}/{n}") for n in self.PLANS[self.name]]
        if key == "schedules" and self.name == "acme-prod":
            raise ReadError("not allowed")
        return [Item(n, raw={"groupDisplayId": n, "channel": "pstn", "address": n})
                for n in ("Sales", f"Only {self.name}")]

    def list_applets(self, plan_id):
        applets = self.PLANS[self.name][plan_id.split("/")[1]]
        return PlanData([{"name": n, "guid": n, "appletType": "Set Data Source"} for n in applets])

    def read_applet(self, plan_id, applet, listing):
        self.calls.append((self.name, plan_id, applet["name"]))
        if self.gate:
            self.gate.wait(5)
        value = self.PLANS[self.name][plan_id.split("/")[1]][applet["name"]]
        entry = {"name": applet["name"], "kind": "Set Data Source", "type": "SetDataSource", "next": {},
                 "settings": {"x": value, "DataSources": [{"Key": "Team", "Value": value}]}}
        return {"readAt": "2026-12-21T10:00:00", "entry": entry, "uses": inventory.uses(entry)}


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(inventory, "EXPORTS", tmp_path / "exports")
    monkeypatch.setattr(FakeAccount, "calls", [])
    monkeypatch.setattr(FakeAccount, "expired", set())
    config = tmp_path / "accounts.toml"
    config.write_text(TOML, encoding="utf-8")
    w = MainWindow(config, QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat),
                   lambda name, path: Worker(name, path, FakeAccount))
    broken = []  # an exception in a Qt callback is only printed, not raised
    monkeypatch.setattr(sys, "excepthook", lambda *e: broken.append(e))
    monkeypatch.setattr(w, "ask_login", lambda name: False)
    monkeypatch.setattr(w, "show_error", lambda name, message: pytest.fail(message))
    w.show()
    yield w
    w.close()
    assert not broken


def wait(app, done, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if done():
            return
        time.sleep(0.005)
    raise AssertionError("not done in time")


def idle(app, w):
    wait(app, lambda: not any(x and x.pending() for x in w.workers))
    for _ in range(3):
        app.processEvents()
    wait(app, lambda: not any(x and x.pending() for x in w.workers))


def connect(app, w, *sides):
    for side in sides or (0, 1):
        w.connect_side(side, ("acme-test", "acme-prod")[side])
    idle(app, w)


def open_(app, w, row, side=0):
    w.panels[side].tree.expand(w.model.index_of(row, 0))
    idle(app, w)


def child(row, name):
    return next(r for r in row.children if any(i and i.name == name for i in r.items))


def test_panels_start_blank_and_show_the_lock(app, window):
    c = window.ws.container("skills")
    assert window.model.index_of(c).data() is None and not window.model.hasChildren(window.model.index_of(c))
    connect(app, window)
    assert "Read-only" in window.panels[1].lock.text() and "Writes" in window.panels[0].lock.text()
    assert window.model.index_of(c, 1).data() == "Skills"


def test_opening_a_list_in_one_panel_opens_and_reads_it_in_both(app, window):
    connect(app, window)
    skills = window.ws.container("skills")
    open_(app, window, skills, side=1)
    for p in window.panels:
        assert p.tree.isExpanded(window.model.index_of(skills))
    assert {c for c in FakeAccount.calls if c[1] == "skills"} == {("acme-test", "skills"), ("acme-prod", "skills")}
    only = child(skills, "Only acme-test")
    assert only.state == State.ONE_SIDE and child(skills, "Sales").state == State.EQUAL
    assert window.model.index_of(only, 0).data() == "Only acme-test" and window.model.index_of(only, 1).data() is None
    # Shown on the same line in both panels.
    trees = [p.tree for p in window.panels]
    rects = [t.visualRect(window.model.index_of(only, i)) for i, t in enumerate(trees)]
    assert rects[0].height() and (rects[0].top(), rects[0].height()) == (rects[1].top(), rects[1].height())
    window.panels[0].tree.collapse(window.model.index_of(skills))
    assert not window.panels[1].tree.isExpanded(window.model.index_of(skills))


def test_a_list_opened_before_the_second_account_connects(app, window):
    connect(app, window, 0)
    skills = window.ws.container("skills")
    open_(app, window, skills)
    assert {r.state for r in skills.children} == {State.NEUTRAL}
    connect(app, window, 1)
    assert skills.state == State.DIFFERENT and all(p.tree.isExpanded(window.model.index_of(skills)) for p in window.panels)


def test_opening_a_plan_compares_its_applets(app, window):
    connect(app, window)
    plans = window.ws.container("plans")
    open_(app, window, plans)
    fr = child(plans, "FR")
    assert fr.state == State.UNKNOWN
    open_(app, window, fr)
    assert [child(fr, n).state for n in "ABC"] == [State.EQUAL, State.DIFFERENT, State.ONE_SIDE]
    assert fr.state == State.DIFFERENT
    assert ("acme-prod", "acme-prod/FR", "C") not in FakeAccount.calls  # nothing to compare: read only when selected
    window.panels[0].tree.setCurrentIndex(window.model.index_of(child(fr, "C")))
    idle(app, window)
    assert window.details.table.item(0, 2).text() == "1"
    window.panels[0].tree.setCurrentIndex(window.model.index_of(child(fr, "B")))
    assert [window.details.table.item(1, c).text() for c in range(3)] == ["x", "1", "2"]
    assert window.details.table.item(0, 1).foreground().color() == theme.colour(State.DIFFERENT)
    # Saved for the next time, for both accounts.
    assert len(list(inventory.EXPORTS.glob("*/ui-cache/*.json"))) == 2


def test_parents_stay_at_the_top_while_their_children_scroll(app, window, monkeypatch):
    many = {f"A{i:03}": "1" for i in range(100)}
    monkeypatch.setattr(FakeAccount, "PLANS", {"acme-test": {"FR": many, "GR": many}, "acme-prod": {"FR": many}})
    connect(app, window)
    plans = window.ws.container("plans")
    open_(app, window, plans)
    fr, gr = child(plans, "FR"), child(plans, "GR")
    open_(app, window, fr)
    left, right = (p.tree for p in window.panels)
    h = left.row_height()

    def at(row):  # scroll so that this row is the first one in the panel
        bar = left.verticalScrollBar()
        bar.setValue(bar.value() + left.visualRect(window.model.index_of(row)).top())
        app.processEvents()
        assert left.pinned.rows == right.pinned.rows  # also where the right account has no such row
        return left.pinned.rows

    assert left.pinned.rows == []
    assert at(fr.children[50]) == [plans, fr]
    assert left.pinned.isVisible() and left.pinned.height() == 2 * h
    # Selecting a row further up shows it under the pinned ones, not behind them.
    left.setCurrentIndex(window.model.index_of(fr.children[30]))
    app.processEvents()
    assert left.visualRect(window.model.index_of(fr.children[30])).top() >= 2 * h
    open_(app, window, gr)
    assert at(gr.children[50]) == [plans, gr]
    assert "Interaction Plans / FR / A030" in window.details.title.text()
    # A click on the arrow of a pinned parent closes it.
    x = left.visualRect(window.model.index_of(gr)).x() - 5
    QTest.mouseClick(left.pinned, Qt.MouseButton.LeftButton, pos=QPoint(x, h + 3))
    app.processEvents()
    assert not gr.expanded and not right.isExpanded(window.model.index_of(gr)) and window.current() is gr


def test_a_click_marks_the_row_that_is_selected(app, window, monkeypatch):
    many = {f"A{i:03}": "1" for i in range(60)}
    monkeypatch.setattr(FakeAccount, "PLANS", {"acme-test": {"FR": many}, "acme-prod": {"FR": many}})
    connect(app, window)
    plans = window.ws.container("plans")
    open_(app, window, plans)
    open_(app, window, plans.children[0])
    bar, selection = window.panels[0].tree.verticalScrollBar(), window.panels[0].tree.selectionModel()
    clicks = 0
    for tree in (p.tree for p in window.panels):
        for start in range(200, 800, 97):  # rows cut at the top and at the bottom too
            for y in (40, 48, 60, 200, tree.viewport().height() - 3):
                bar.setValue(start)
                app.processEvents()
                wanted = window.model.row_at(tree.indexAt(QPoint(150, y)))
                if y < tree.pinned.height():
                    continue
                QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(150, y))
                app.processEvents()
                clicks += 1
                assert window.current() is wanted
                assert {window.model.row_at(i) for i in selection.selectedIndexes()} == {wanted}
    assert clicks > 40


def test_the_keyboard_and_the_title_keep_the_selected_row_in_view(app, window, monkeypatch):
    many = {f"A{i:03}": "1" for i in range(60)}
    monkeypatch.setattr(FakeAccount, "PLANS", {"acme-test": {"FR": many}, "acme-prod": {"FR": many}})
    connect(app, window)
    plans = window.ws.container("plans")
    open_(app, window, plans)
    fr = plans.children[0]
    open_(app, window, fr)
    left, right = (p.tree for p in window.panels)

    def in_view(tree):
        r = tree.visualRect(window.model.index_of(window.current(), tree.side))
        top = tree.pinned.height() if tree.pinned.isVisible() else 0
        return r.height() and top <= r.top() and r.bottom() <= tree.viewport().height()

    for tree in (left, right):
        left.setCurrentIndex(window.model.index_of(fr.children[0]))
        tree.setFocus()
        for key, last in ((Qt.Key.Key_Down, 55), (Qt.Key.Key_Up, 3)):
            for _ in range(abs(last - window.current().position)):
                QTest.keyClick(tree, key)
                app.processEvents()
                assert in_view(left) and in_view(right)
            assert window.current() is fr.children[last]

    left.verticalScrollBar().setValue(left.verticalScrollBar().maximum())
    app.processEvents()
    assert not in_view(left)
    QTest.mouseClick(window.details.title, Qt.MouseButton.LeftButton, pos=QPoint(20, 8))
    app.processEvents()
    assert window.current() is fr.children[3] and in_view(left) and in_view(right)
    left.collapse(window.model.index_of(plans))  # and if it is in something closed meanwhile
    chosen = window.current()
    window.go_to_selected()
    app.processEvents()
    assert window.current() is chosen and in_view(left) and fr.expanded


def test_an_account_open_in_one_panel_is_not_offered_in_the_other(app, window):
    def offered(side):
        choice = window.panels[side].choice
        return [choice.itemData(i) for i in range(choice.count()) if isinstance(choice.itemData(i), str)]

    assert offered(0) == offered(1) == ["acme-prod", "acme-test"]
    connect(app, window, 0)
    assert (offered(0), offered(1)) == (["acme-prod", "acme-test"], ["acme-prod"])
    connect(app, window, 1)
    assert (offered(0), offered(1)) == (["acme-test"], ["acme-prod"])
    assert [p.choice.currentText() for p in window.panels] == ["acme-test", "acme-prod"]
    window.disconnect_side(0)
    assert (offered(0), offered(1)) == (["acme-test"], ["acme-prod", "acme-test"])


def test_a_panel_without_account_is_blank_and_gets_its_arrows_with_it(app, window, monkeypatch):
    tree = window.panels[1].tree
    app.processEvents()

    def colours():
        image = tree.viewport().grab().toImage()
        return {image.pixel(x, y) for x in range(0, 100, 3) for y in range(0, 150, 3)}

    assert len(colours()) == 1
    connect(app, window, 0)
    assert len(colours()) == 1
    painted = []

    class Watch(QObject):
        def eventFilter(self, _watched, event):
            if event.type() == QEvent.Type.Paint:
                painted.append(event.region().boundingRect().x())
            return False

    watch = Watch()
    tree.viewport().installEventFilter(watch)
    connect(app, window, 1)
    tree.viewport().removeEventFilter(watch)
    assert 0 in painted  # from the left edge, where the arrows are
    assert len(colours()) > 1


def test_usage_of_a_data_source_reads_every_plan(app, window, monkeypatch):
    monkeypatch.setattr(FakeAccount, "load", lambda self, key: [Item("Team")] if key == "data-sources" else [] if key != "plans"
                        else [Item(n, f"{self.name}/{n}") for n in self.PLANS[self.name]])
    connect(app, window)
    sources = window.ws.container("data-sources")
    open_(app, window, sources)
    window.panels[0].tree.setCurrentIndex(window.model.index_of(sources.children[0]))
    app.processEvents()
    assert window.details.read_all.isVisible() and window.details.table.rowCount() == 0
    QTest.mouseClick(window.details.read_all, Qt.MouseButton.LeftButton)
    idle(app, window)
    table = window.details.table
    got = [tuple(table.item(r, c).text() for c in range(3)) for r in range(table.rowCount())]
    assert got == [("Interaction Plans / FR / A (Set Data Source)", "set", "set"), ("Interaction Plans / FR / B (Set Data Source)", "set", "set"),
                   ("Interaction Plans / FR / C (Set Data Source)", "(no such applet)", "set"),
                   ("Interaction Plans / Only test / Z (Set Data Source)", "set", "(no such plan)")]
    assert not window.details.read_all.isVisible() and not window.usage
    assert ("acme-test", "acme-test/Only test", "Z") in FakeAccount.calls  # also the plan one account has
    assert table.horizontalHeaderItem(0).text() == "Where"
    # A click on where it is goes there; right click: copy it, or go there.
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(table.item(3, 0)).center())
    app.processEvents()
    assert window.current() is child(child(window.ws.container("plans"), "Only test"), "Z")
    assert window.details.title.text().startswith("<b>Interaction Plans / Only test / Z</b>")
    window.panels[0].tree.setCurrentIndex(window.model.index_of(sources.children[0]))
    app.processEvents()
    table.setCurrentCell(1, 2)
    table.setFocus()  # Ctrl+C copies from what has the keyboard: the tree has its own
    QTest.keySequence(table, QKeySequence.StandardKey.Copy)
    assert QApplication.clipboard().text() == "set"
    table.selectRow(1)
    window.details.copy_cells()
    assert QApplication.clipboard().text() == "Interaction Plans / FR / B (Set Data Source)\tset\tset"
    menus = []
    window.details.show_menu = lambda menu, at: menus.append([(x.text(), x.isEnabled()) for x in menu.actions()])
    window.details._table_menu(table.visualItemRect(table.item(0, 1)).center())
    window.details.title.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(1, 1), QPoint(1, 1)))
    assert menus == [[("&Copy", True), ("&Go to it in the tree", True)]] * 2


def test_a_new_connection(app, window, monkeypatch):
    def fill(dialog, writes=True):
        assert not dialog.buttons.button(dialog.buttons.StandardButton.Save).isEnabled()
        dialog.region.setCurrentIndex(dialog.region.findData("nam"))
        QTest.keyClicks(dialog.account, "NewCo")
        assert dialog.alias.text() == "NewCo"
        QTest.keyClicks(dialog.alias, " test")  # from here on it is the user's own
        QTest.keyClicks(dialog.account, "Ltd")
        assert (dialog.account.text(), dialog.alias.text()) == ("NewCoLtd", "NewCo test")
        QTest.keyClicks(dialog.client_id, "id")
        dialog.save()
        assert "together" in dialog.message.text() and "NewCo" not in window.config.read_text(encoding="utf-8")
        QTest.keyClicks(dialog.secret, "s#cr'et")
        dialog.writes.setChecked(writes)
        dialog.save()
        return dialog.result()

    for name in ("NEWCO_TEST_CLIENT_ID", "NEWCO_TEST_CLIENT_SECRET"):
        monkeypatch.setenv(name, "")  # so that they are removed again after the test
        monkeypatch.delenv(name)
    monkeypatch.setattr(NewConnection, "exec", fill)
    monkeypatch.setitem(FakeAccount.PLANS, "NewCo test", {})
    choice = window.panels[1].choice
    choice.setCurrentIndex(choice.count() - 1)
    assert choice.currentText() == "Add a new connection…"
    window.choose(1)
    idle(app, window)
    assert window.ws.sides[1].account == choice.currentText() == "NewCo test"
    assert "Writes" in window.panels[1].lock.text() and "NewCo test" in window.panels[0].accounts
    # Giving up leaves the panel as it was.
    monkeypatch.setattr(NewConnection, "exec", lambda self: 0)
    choice.setCurrentIndex(choice.count() - 1)
    window.choose(1)
    assert choice.currentText() == "NewCo test" and window.workers[1]
    window.disconnect_side(1)
    assert window.panels[0].choice.findText("NewCo test") > 0  # free again for the other panel


def test_compare_everything_and_read_again(app, window):
    connect(app, window)
    window.compare_everything()
    idle(app, window)
    plans = window.ws.container("plans")
    assert child(plans, "FR").state == State.DIFFERENT and not window.everything
    assert not [c for c in FakeAccount.calls if "Z" in c]  # a plan of one account only is not read
    assert window.ws.container("skills").state == State.DIFFERENT
    before = len(FakeAccount.calls)
    window.panels[0].tree.setCurrentIndex(window.model.index_of(child(plans, "FR")))
    window.refresh()
    idle(app, window)
    assert len(FakeAccount.calls) == before + 8  # A and B, in both accounts, the plans (their settings), the data sources
    assert child(plans, "FR").state == State.DIFFERENT and window.current() is child(plans, "FR")


def test_a_list_one_account_refuses(app, window):
    connect(app, window)
    s = window.ws.container("schedules")
    open_(app, window, s)
    assert window.model.index_of(s, 1).data() == "Schedules — could not be read"
    assert {r.state for r in s.children} == {State.NEUTRAL}  # not "only in acme-test"
    window.panels[0].tree.setCurrentIndex(window.model.index_of(s))
    assert "not allowed" in window.details.findings.toPlainText()


def test_stop_and_disconnect_while_reading(app, window, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(FakeAccount, "gate", gate)
    connect(app, window)
    plans = window.ws.container("plans")
    open_(app, window, plans)
    fr = child(plans, "FR")
    window.panels[0].tree.expand(window.model.index_of(fr))
    wait(app, lambda: any(len(c) == 3 for c in FakeAccount.calls))
    window.stop_reading()
    window.disconnect_side(1)
    gate.set()
    idle(app, window)
    assert window.ws.sides[1].account is None and window.ws.sides[0].account == "acme-test"
    assert child(plans, "FR").items[1] is None and child(plans, "FR").state == State.NEUTRAL


def test_an_expired_login_asks_before_opening_the_browser(app, window, monkeypatch):
    asked = []
    monkeypatch.setattr(FakeAccount, "expired", {"acme-prod"})
    monkeypatch.setattr(window, "ask_login", lambda name: asked.append(name))
    connect(app, window, 1)
    assert asked == ["acme-prod"] and window.workers[1] is None
    assert window.panels[1].button.text() == "Connect"


def test_the_theme_changes_the_colours_and_is_remembered(app, window):
    connect(app, window)
    for name, purple in (("dark", "#CE93D8"), ("light", "#7B1FA2")):
        window.set_theme(name)
        app.processEvents()
        if theme.is_dark() != (name == "dark"):
            pytest.skip("this platform does not change the colour scheme")
        assert theme.colour(State.ONE_SIDE) == QColor(purple)
    assert window.preferences.value("theme") == "light"


class FakeEngine:
    """Stands for vccflow.copying in the copy wizard."""

    def __init__(self, report):
        self.report, self.calls = report, []

    def export_source(self, job, log):
        self.calls.append("export")
        log("exported")
        job.folder = "somewhere"

    def check(self, job, log):
        self.calls.append(("check", job.target_plan_id))
        return {"applets": ["A", "B"], "left_out": [], "data_sources": [], "skills_later": False,
                "groups_later": False, "groups": [], "schedules": [], "initial": "A", "problems": [], **self.report}

    def run(self, job, source_properties, log):
        self.calls.append(("run", job.target_plan_id, job.skip, job.properties))
        return {"plan_id": job.target_plan_id or "made", "differences": [],
                "report": {"differences": [], "problems": []}}


def plans_row(w, name):
    return next(r for r in w.ws.container("plans").children if r.items[0] and r.items[0].name == name
                or r.items[1] and r.items[1].name == name)


def test_copy_is_offered_only_into_an_account_that_allows_writes(app, window):
    connect(app, window)
    window._need_list("plans", 0)
    idle(app, window)
    fr = plans_row(window, "FR")
    into_test = window.tree_menu(1, fr).actions()[-1]
    assert into_test.text() == "&Copy to acme-test…" and into_test.isEnabled()
    assert into_test.shortcut().toString() == "Ctrl+L"
    into_prod = window.tree_menu(0, fr).actions()[-1]
    assert into_prod.text() == "acme-prod is read-only" and not into_prod.isEnabled()
    assert window.tree_menu(1, plans_row(window, "Only test")) is None  # not in that panel
    # The Edit menu says the same for the selected plan.
    window.go_to(fr)
    right, left = window.copy_actions
    assert not right.isEnabled() and right.text() == "Copy to the &right (acme-prod is read-only)"
    assert left.isEnabled() and left.text() == "Copy to the &left (acme-test)"
    window.disconnect_side(1)
    idle(app, window)
    alone = window.tree_menu(0, plans_row(window, "FR")).actions()[-1]
    assert alone.text() == "Copy to the other account…" and not alone.isEnabled()


def test_copy_wizard_into_the_plan_of_the_same_name(app, window):
    connect(app, window)
    window._need_list("plans", 0)
    idle(app, window)
    engine = FakeEngine({"target_applets": ["A", "B"],
                         "skills": [{"key": "X", "name": "X", "used_by": ["ST"]},
                                    {"key": "Y", "name": "Y", "used_by": ["ST"]}]})
    window.copy_engine = engine
    seen = {}

    def drive(wizard):
        wizard.show()
        target, check = wizard.pages[0], wizard.pages[1]
        assert target.target().name == "FR"  # the same name, chosen already
        assert target.keep.isChecked() and target.add.isVisible()
        assert not target.settings.isChecked()  # an existing plan keeps its settings unless asked
        wizard.next()
        wait(app, lambda: check.report is not None)
        assert engine.calls == ["export", ("check", "acme-test/FR")]
        assert not check.isComplete()  # the target has applets: they are added only when confirmed
        assert check.confirm.text() == "Add the 2 applets to 'FR', which already has 2 applets"
        check.confirm.setChecked(True)
        skills = check.create.topLevelItem(0)
        skills.child(1).setCheckState(0, Qt.CheckState.Unchecked)
        assert check.isComplete()
        wizard.next()
        seen["summary"] = wizard.summary()
        assert wizard.pages[2].title() == "Ready to copy (step 3 of 3)"
        wizard.next()  # "Copy"
        assert not wizard.button(wizard.WizardButton.CancelButton).isVisible()  # never stopped halfway
        wait(app, lambda: wizard.pages[3].done)
        wizard.pages[3].state.copy()
        assert QApplication.clipboard().text() == "Copied into 'FR'. Both plans are the same."
        wizard.accept()

    window.run_dialog = drive
    before = FakeAccount.calls.count(("acme-test", "plans"))
    window.go_to(plans_row(window, "FR"))
    window.copy_actions[1].trigger()  # Ctrl+L: right to left, whichever panel has the keyboard
    assert engine.calls[-1] == ("run", "acme-test/FR", {"skills": {"Y"}}, "keep")
    assert "Skills created: X" in seen["summary"]
    assert "The skill Y is not created: ST created empty and not saved." in seen["summary"]
    idle(app, window)
    assert FakeAccount.calls.count(("acme-test", "plans")) == before + 1  # the target's plans read again


def test_copy_wizard_offers_a_new_plan_with_the_source_name(app):
    from vccflow.config import Account
    from vccflow.ui.copy_wizard import CopyWizard

    engine = FakeEngine({"target_applets": [], "skills": []})
    source = Item("Only test", "s-id", raw={"interactionProperties": [{"key": "Brand", "value": "V"}],
                                             "description": "Hotline", "appletRestrictionLevel": "Advanced"})
    wizard = CopyWizard(Account(name="a", region="emea"), source, Account(name="b", region="emea"),
                        [Item("FR", "fr-id")], engine=engine)
    wizard.show()
    target = wizard.pages[0]
    assert target.plans.item(0).text() == "New plan 'Only test'" and target.target() is None
    assert target.apply.isChecked() and not target.add.isVisible()  # a new plan gets the source's data sources
    assert target.table.item(0, 3).text() == "V"
    assert target.settings.isChecked() and "Interaction plan type: Advanced" in target.settings.toolTip()  # a new plan gets them
    wizard.next()
    assert wizard.job.settings == {"description": "Hotline", "appletRestrictionLevel": "Advanced"}
    wait(app, lambda: wizard.pages[1].report is not None)
    assert wizard.pages[1].isComplete() and engine.calls[-1] == ("check", None)
    wizard.next()
    assert wizard.summary()[0] == "Create the plan 'Only test' in b."
    assert "The source plan's settings are applied: Description: Hotline; Interaction plan type: Advanced" in wizard.summary()
    wizard.close()


def test_every_row_has_copy_and_ctrl_c_copies_its_name(app, window):
    connect(app, window)
    window._need_list("plans", 0)
    idle(app, window)
    container = window.ws.container("plans")
    menu = window.tree_menu(0, container)
    assert [a.text() for a in menu.actions()] == ["&Copy"]
    menu.actions()[0].trigger()
    assert QApplication.clipboard().text() == "Interaction Plans"
    window.go_to(plans_row(window, "Only test"))
    window.panels[0].tree.setFocus()
    QTest.keySequence(window.panels[0].tree, QKeySequence.StandardKey.Copy)
    assert QApplication.clipboard().text() == "Only test"


def test_f5_on_a_plan_reads_its_settings_again(app, window):
    connect(app, window)
    window._need_list("plans", 0)
    idle(app, window)
    window.go_to(plans_row(window, "FR"))
    before = FakeAccount.calls.count(("acme-test", "plans"))
    window.refresh()
    idle(app, window)
    assert FakeAccount.calls.count(("acme-test", "plans")) == before + 1
    assert window.current() is not None and window.current().items[0].name == "FR"


def test_a_set_data_source_goes_to_the_data_source_it_sets(app, window, monkeypatch):
    load = FakeAccount.load
    monkeypatch.setattr(FakeAccount, "load", lambda self, key: (self.calls.append((self.name, key)) or [Item("team")])
                        if key == "data-sources" else load(self, key))
    connect(app, window)
    window._need_list("plans", 0)
    idle(app, window)
    open_(app, window, plans_row(window, "FR"))
    applet = child(plans_row(window, "FR"), "A")
    window.go_to(applet)
    idle(app, window)  # the applet's settings, and the data sources to go to
    table = window.details.table
    r = next(r for r in range(table.rowCount()) if table.item(r, 0).text() == "Data source: Team")
    assert table.item(r, 0).font().underline()
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(table.item(r, 0)).center())
    app.processEvents()
    assert window.current() is window.ws.container("data-sources").children[0]  # names match without letter case


def test_f5_on_a_data_source_reads_the_plans_data_sources_again(app, window, monkeypatch):
    load = FakeAccount.load
    monkeypatch.setattr(FakeAccount, "load", lambda self, key: (self.calls.append((self.name, key)) or [Item("Team")])
                        if key == "data-sources" else load(self, key))
    connect(app, window)
    for key in ("plans", "data-sources"):
        window._need_list(key, 0)
    idle(app, window)
    window.go_to(window.ws.container("data-sources").children[0])
    before = [FakeAccount.calls.count(("acme-test", k)) for k in ("plans", "data-sources", "mappings")]
    window.refresh()
    idle(app, window)
    after = [FakeAccount.calls.count(("acme-test", k)) for k in ("plans", "data-sources", "mappings")]
    assert after == [before[0] + 1, before[1] + 1, before[2]]  # the mappings had not been read: not now either


def test_a_plan_data_source_goes_to_the_data_source(app, window, monkeypatch):
    load = FakeAccount.load
    monkeypatch.setattr(FakeAccount, "load", lambda self, key: (self.calls.append((self.name, key)) or [Item("Log")])
                        if key == "data-sources" else [Item(n, f"{self.name}/{n}", data={"Property log": "1"})
                                                       for n in self.PLANS[self.name]] if key == "plans" else load(self, key))
    connect(app, window)
    window._need_list("plans", 0)
    idle(app, window)
    window.go_to(plans_row(window, "FR"))
    idle(app, window)
    table = window.details.table
    r = next(r for r in range(table.rowCount()) if table.item(r, 0).text() == "Property log")
    assert table.item(r, 0).font().underline()
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(table.item(r, 0)).center())
    app.processEvents()
    assert window.current() is window.ws.container("data-sources").children[0]


def test_copy_wizard_offers_to_log_in_when_the_session_expired(app):
    from vccflow.config import Account
    from vccflow.portal import SessionExpired
    from vccflow.ui.copy_wizard import CopyWizard

    engine = FakeEngine({"target_applets": [], "skills": []})
    expired = [True]
    check = engine.check

    def checking(job, log):
        if expired[0]:
            raise SessionExpired("Portal session for 'b' has expired. Run: vccflow login -a b")
        return check(job, log)
    engine.check = checking
    wizard = CopyWizard(Account(name="a", region="emea"), Item("FR", "s-id"), Account(name="b", region="emea"),
                        [], engine=engine)
    logins = []
    wizard.ask_login = lambda name: logins.append(name) or True
    wizard.log_in = lambda account: expired.__setitem__(0, False)
    wizard.show()
    wizard.next()
    wait(app, lambda: wizard.pages[1].report is not None)  # logged in, then checked again
    assert logins == ["b"] and wizard.pages[1].isComplete()
    wizard.close()


def test_skills_groups_and_schedules_copy_after_a_confirmation(app, window):
    from vccflow import item_copy

    class Engine:
        calls = []

        def prepare(self, kind, raw, target):
            self.calls.append(("prepare", kind, target.name))
            return item_copy.Proposal(kind, raw["groupDisplayId"], item_copy.CONFLICT, ["Source group"],
                                      warnings=["The ID is used"], target={"groupName": "X", "groupDisplayId": "1"},
                                      body={}, used_ids={"1"})

        def apply(self, p, target, choice, own_id):
            self.calls.append(("apply", choice, own_id))
            return "done"

    engine = window.item_engine = Engine()
    connect(app, window)
    for key in ("groups", "skills"):
        window._need_list(key, 0)
    idle(app, window)
    groups = window.ws.container("groups")
    only_test = child(groups, "Only acme-test")
    menu = window.tree_menu(0, only_test)
    copy = menu.actions()[-1]
    assert not copy.isEnabled() and copy.text() == "acme-prod is read-only"  # so: from the right into acme-test
    only_prod = child(groups, "Only acme-prod")
    assert window.tree_menu(1, only_prod).actions()[-1].isEnabled()
    shown = {}

    def drive(dialog):
        shown["text"] = dialog.text.plain()
        own = dialog.choices.buttons()[2]
        own.setChecked(True)
        assert not dialog.ok.isEnabled()  # an ID must be entered
        dialog.own_id.setText("1")
        assert not dialog.ok.isEnabled() and "used in the target" in dialog.error.text()
        dialog.own_id.setText("42")
        assert dialog.ok.isEnabled()
        dialog.accept()
    window.run_dialog = drive
    done = []
    window.show_done = done.append
    window.go_to(only_prod)
    window.copy_actions[1].trigger()  # Ctrl+L
    assert engine.calls == [("prepare", "groups", "acme-test"), ("apply", "own", "42")] and done == ["done"]
    assert "The ID is used" in shown["text"]
    sales = child(window.ws.container("skills"), "Sales")  # both accounts have it
    assert not window.tree_menu(1, sales).actions()[-1].isEnabled()
