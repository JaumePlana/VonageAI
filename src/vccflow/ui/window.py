"""The main window: two panels with an account each, the settings of the selected item under them."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Callable

from dotenv import find_dotenv
from PySide6.QtCore import QEvent, QSettings, Qt, Signal
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QKeySequence, QMouseEvent, QShortcut,
                           QTextDocumentFragment)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMainWindow,
                               QMenu, QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser,
                               QVBoxLayout, QWidget)

from vccflow.config import load_account, load_accounts_file
from vccflow.portal import SessionExpired
from vccflow.ui import inventory, settings, texts, theme
from vccflow.ui.connection import NewConnection
from vccflow import item_copy
from vccflow.ui.copy_wizard import CopyWizard
from vccflow.ui.item_copy_dialog import ItemCopyDialog
from vccflow.ui.inventory import PLANS
from vccflow.ui.model import PairModel, PanelTree
from vccflow.ui.rows import APPLET, CONTAINER, DATA_SOURCES, ITEM, PLAN, PROPERTY, PROPERTY_LISTS, USAGE, Row, Side, State, Workspace
from vccflow.ui.worker import ALL, OPEN, SELECTED, Job, Worker

ADD = object()  # the entry of the account list that adds one
# Copying the selected plan from the left panel to the right one, and from the right to the left (user, 2026-12-23).


def copyable(row: Row) -> bool:
    """A plan, skill, group or schedule: what can be copied into the other account."""
    return row.kind == PLAN or (row.kind == ITEM and row.container in item_copy.KINDS)


COPY_KEYS = ("Ctrl+R", "Ctrl+L")
MAX_FINDINGS = 130  # pixels; a longer list scrolls


class Panel(QWidget):
    """One account: which one, whether it is locked, and its tree."""

    def __init__(self, model: PairModel, side: int, accounts: dict[str, dict]):
        super().__init__()
        self.elsewhere: str | None = None  # the other panel's account, not offered here
        self.choice = QComboBox()
        self.fill(accounts)
        self.choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.lock = QLabel()
        self.status = QLabel()
        self.button = QPushButton(texts.CONNECT)
        self.tree = PanelTree(model, side)
        top = QHBoxLayout()
        top.addWidget(self.choice)
        top.addWidget(self.button)
        top.addWidget(self.lock)
        top.addWidget(self.status, 1)
        box = QVBoxLayout(self)
        box.setContentsMargins(4, 4, 4, 0)
        box.addLayout(top)
        box.addWidget(self.tree, 1)
        self.show_account(None, False)

    def fill(self, accounts: dict[str, dict]) -> None:
        """The accounts to choose from; the chosen one stays."""
        chosen = self.choice.currentData()
        self.accounts = accounts
        self.choice.clear()
        self.choice.addItem(texts.CHOOSE, None)
        for name in sorted(accounts, key=str.lower):
            if name != self.elsewhere:
                self.choice.addItem(name, name)
        self.choice.insertSeparator(self.choice.count())
        self.choice.addItem(texts.ADD, ADD)
        self.choice.setCurrentIndex(self._place(chosen))

    def leave_out(self, name: str | None) -> None:
        """Do not offer the account the other panel has (user, 2026-12-21)."""
        self.elsewhere = name
        self.fill(self.accounts)

    def _place(self, name: str | None) -> int:
        return next((i for i in range(1, self.choice.count()) if name and self.choice.itemData(i) == name), 0)

    def show_account(self, name: str | None, connected: bool) -> None:
        """The header for the chosen account."""
        self.choice.setCurrentIndex(self._place(name))
        self.button.setEnabled(name is not None)
        self.button.setText(texts.DISCONNECT if connected else texts.CONNECT)
        self.button.setToolTip(texts.DISCONNECT_TIP if connected else "")
        writes = bool(self.accounts.get(name or "", {}).get("allow_portal_writes"))
        self.lock.setVisible(name is not None)
        self.lock.setText(texts.UNLOCKED if writes else texts.LOCKED)
        self.lock.setToolTip(texts.UNLOCKED_TIP if writes else texts.LOCKED_TIP)


class Title(QLabel):
    """The selected item's name: a click goes back to it in the tree. Its text can still be selected and copied."""

    clicked = Signal()
    menu = Signal(object)  # where, on the screen

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.hasSelectedText():
            self.clicked.emit()

    def contextMenuEvent(self, event: Any) -> None:
        self.menu.emit(event.globalPos())

    def plain(self) -> str:
        return self.selectedText() or QTextDocumentFragment.fromHtml(self.text()).toPlainText()


class Details(QWidget):
    """The selected item: what differs, and its settings in both accounts."""

    go = Signal(object)  # a row of the tree to go to; None: the selected item

    def __init__(self) -> None:
        super().__init__()
        self.targets: list[Any] = []  # per row of the table, the row of the tree it is about, if any
        self.show_menu: Callable[[QMenu, Any], Any] = lambda menu, at: menu.exec(at)
        self.title = Title(texts.DETAILS_EMPTY)
        self.title.setToolTip(texts.TITLE_TIP)
        self.title.setWordWrap(True)
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.title.setCursor(Qt.CursorShape.PointingHandCursor)
        self.findings = QTextBrowser()
        self.read_all = QPushButton(texts.USAGE_BUTTON)
        self.read_all.hide()
        self.table = QTableWidget(0, 3)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setWordWrap(True)
        self.table.setAlternatingRowColors(True)
        self.table.setPalette(theme.with_stripes())
        self.table.cellClicked.connect(self._clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.title.menu.connect(self._title_menu)
        copy = QShortcut(QKeySequence.StandardKey.Copy, self.table, context=Qt.ShortcutContext.WidgetShortcut)
        copy.activated.connect(self.copy_cells)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        box = QVBoxLayout(self)
        box.setContentsMargins(4, 0, 4, 4)
        for w in (self.title, self.findings):
            box.addWidget(w)
        box.addWidget(self.read_all, 0, Qt.AlignmentFlag.AlignLeft)
        box.addWidget(self.table, 1)
        self.findings.hide()

    def show_item(self, title: str, findings: str, accounts: list[str | None],
                  rows: list[tuple[str, str, str, State]], setting: str = texts.SETTING,
                  read_all: bool = False, targets: list[Any] | None = None) -> None:
        self.targets = list(targets or [])
        self.title.setText(title)
        self.read_all.setVisible(read_all)
        self.findings.setVisible(bool(findings))
        self.findings.setHtml(findings)
        self.findings.document().setTextWidth(self.table.width() - 24)
        self.findings.setFixedHeight(min(int(self.findings.document().size().height()) + 6, MAX_FINDINGS))
        self.table.setHorizontalHeaderLabels([setting, accounts[0] or texts.LEFT, accounts[1] or texts.RIGHT])
        self.table.setRowCount(len(rows))
        for r, (*values, state) in enumerate(rows):
            for c, text in enumerate(values):
                cell = QTableWidgetItem(text)
                if c:
                    cell.setToolTip(text[:1000])
                if state in theme.MARKED:
                    cell.setForeground(QBrush(theme.colour(state)))
                    cell.setBackground(QBrush(theme.marked(state)))
                if not c and self._target(r) is not None:
                    font = cell.font()
                    font.setUnderline(True)
                    cell.setFont(font)
                    cell.setToolTip(texts.GO_TIP)
                self.table.setItem(r, c, cell)
        self.table.resizeRowsToContents()

    def _target(self, r: int) -> Any:
        return self.targets[r] if 0 <= r < len(self.targets) else None

    def _clicked(self, r: int, c: int) -> None:
        if c == 0 and self._target(r) is not None:
            self.go.emit(self._target(r))

    def copy_cells(self) -> None:
        """The selected cells as text: tabs between columns, a line per row."""
        cells = sorted((i.row(), i.column(), i.text()) for i in self.table.selectedItems())
        rows: dict[int, list[str]] = {}
        for r, _, text in cells:
            rows.setdefault(r, []).append(text)
        QApplication.clipboard().setText("\n".join("\t".join(t) for t in rows.values()))

    def _menu(self, at: Any, copy: Callable[[], None], target: Any, enabled: bool) -> None:
        menu = QMenu(self)
        menu.addAction(texts.COPY, QKeySequence.StandardKey.Copy, copy)
        go = menu.addAction(texts.GO_TO, lambda: self.go.emit(target))
        go.setEnabled(enabled)
        self.show_menu(menu, at)

    def _table_menu(self, pos: Any) -> None:
        cell = self.table.itemAt(pos)
        if cell is None:
            return
        if not cell.isSelected():
            self.table.setCurrentItem(cell)
        target = self._target(cell.row())
        self._menu(self.table.viewport().mapToGlobal(pos), self.copy_cells, target, target is not None)

    def _title_menu(self, at: Any) -> None:
        self._menu(at, lambda: QApplication.clipboard().setText(self.title.plain()), None,
                   self.title.text() != texts.DETAILS_EMPTY)


class MainWindow(QMainWindow):
    def __init__(self, config: Path, preferences: QSettings, make_worker: Callable[[str, Path], Worker] = Worker,
                 env_file: Path | None = None):
        super().__init__()
        self.config, self.preferences, self.make_worker = config, preferences, make_worker
        self.env_file = env_file or config.with_name(".env")
        self.ws = Workspace()
        self.model = PairModel(self.ws, self)
        self.workers: list[Worker | None] = [None, None]
        self.unsaved: set[tuple[int, str]] = set()  # (side, plan) with settings read since they were last saved
        self.everything = False  # "Compare everything" is under way
        self.usage = False  # "Read all plans" is under way
        self.last_side = 0  # the panel used last
        # Hooks, replaced by the tests: a menu shown at a place, a dialog run.
        self.show_menu: Callable[[QMenu, Any], Any] = lambda menu, at: menu.exec(at)
        self.run_dialog: Callable[[Any], Any] = lambda dialog: dialog.exec()
        self.copy_engine: Any = None  # None: vccflow.copying
        self.item_engine: Any = None  # None: vccflow.item_copy
        accounts = load_accounts_file(config)
        self.panels = [Panel(self.model, i, accounts) for i in (0, 1)]
        self.details = Details()
        self._layout()
        self._menus()
        self._connect_signals()
        self.setWindowTitle(texts.APP)
        self.resize(1300, 850)
        if geometry := preferences.value("geometry"):
            self.restoreGeometry(geometry)
        self._progress()

    # --- building ---

    def _layout(self) -> None:
        across = QSplitter(Qt.Orientation.Horizontal)
        for p in self.panels:
            across.addWidget(p)
        across.setChildrenCollapsible(False)
        down = QSplitter(Qt.Orientation.Vertical)
        down.addWidget(across)
        down.addWidget(self.details)
        down.setSizes([560, 290])
        down.setChildrenCollapsible(False)
        self.setCentralWidget(down)
        self.legend = QLabel()
        self.statusBar().addPermanentWidget(self.legend)
        self._legend()

    def _legend(self) -> None:
        parts = []
        for state in (State.EQUAL, State.ONE_SIDE, State.DIFFERENT, State.UNKNOWN):
            parts.append(f'<span style="color:{theme.colour(state).name()}"><b>{theme.SYMBOLS[state]}</b> '
                         f'{html.escape(texts.LEGEND[state.value])}</span>')
        self.legend.setText("&nbsp;&nbsp;&nbsp;".join(parts) + "&nbsp;")

    def _menus(self) -> None:
        def action(menu, text: str, call: Callable, keys: Any = None, tip: str = "") -> QAction:
            a = QAction(text, self)
            a.triggered.connect(lambda _checked=False: call())
            if keys:
                a.setShortcut(keys)
            a.setStatusTip(tip)
            menu.addAction(a)
            return a

        action(self.menuBar().addMenu(texts.MENU_FILE), texts.EXIT, self.close, QKeySequence.StandardKey.Quit)
        view = self.menuBar().addMenu(texts.MENU_VIEW)
        themes = view.addMenu(texts.MENU_THEME)
        group = QActionGroup(self)
        chosen = self.preferences.value("theme", "system")
        for name, text in texts.THEMES.items():
            a = action(themes, text, lambda n=name: self.set_theme(n))
            a.setCheckable(True)
            a.setChecked(name == chosen)
            group.addAction(a)
        edit = self.menuBar().addMenu(texts.MENU_EDIT)
        self.copy_actions = [action(edit, texts.COPY_RIGHT.format(""), lambda: self.copy_selected(0),
                                    QKeySequence(COPY_KEYS[0])),
                             action(edit, texts.COPY_LEFT.format(""), lambda: self.copy_selected(1),
                                    QKeySequence(COPY_KEYS[1]))]
        menu = self.menuBar().addMenu(texts.MENU_COMPARE)
        self.refresh_action = action(menu, texts.REFRESH, self.refresh, QKeySequence(Qt.Key.Key_F5))
        self.usage_action = action(menu, texts.READ_USAGE, self.read_for_usage, tip=texts.READ_USAGE_TIP)
        self.all_action = action(menu, texts.COMPARE_ALL, self.compare_everything, tip=texts.COMPARE_ALL_TIP)
        self.stop_action = action(menu, texts.STOP, self.stop_reading, QKeySequence(Qt.Key.Key_Escape))

    def _connect_signals(self) -> None:
        a, b = (p.tree for p in self.panels)
        b.setSelectionModel(a.selectionModel())
        a.other, b.other = b, a
        a.used, b.used = (lambda s=s: setattr(self, "last_side", s) for s in (0, 1))
        a.selectionModel().currentRowChanged.connect(lambda *_: self.selected())
        for tree in (a, b):  # a pinned parent is drawn apart from the rows
            a.selectionModel().selectionChanged.connect(lambda *_, t=tree: t.pinned.update())
            self.model.dataChanged.connect(lambda *_, t=tree: t.pinned.update())
        for this, other in ((a, b), (b, a)):
            this.expanded.connect(lambda i, o=other: self._opened(i, o, True))
            this.collapsed.connect(lambda i, o=other: self._opened(i, o, False))
            this.verticalScrollBar().valueChanged.connect(other.verticalScrollBar().setValue)
        self.details.title.clicked.connect(self.go_to_selected)
        self.details.go.connect(lambda row: self.go_to(row) if row is not None else self.go_to_selected())
        self.details.read_all.clicked.connect(self.read_for_usage)
        for side, p in enumerate(self.panels):
            p.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            p.tree.customContextMenuRequested.connect(lambda pos, s=side: self._tree_menu(s, pos))
            copy = QShortcut(QKeySequence.StandardKey.Copy, p.tree, context=Qt.ShortcutContext.WidgetShortcut)
            copy.activated.connect(lambda s=side: self.copy_text(s, self.current()))
            p.choice.activated.connect(lambda _i, s=side: self.choose(s))
            p.button.clicked.connect(lambda _checked=False, s=side: self.press(s))

    # --- theme ---

    def set_theme(self, name: str) -> None:
        self.preferences.setValue("theme", name)
        theme.apply(QApplication.instance(), name)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange) and hasattr(self, "legend"):
            for p in self.panels:
                p.tree.use_theme()
            self.details.table.setPalette(theme.with_stripes())
            self._legend()
            self.model.all_changed()
            self.selected(read=False)

    # --- accounts ---

    def _show_account(self, side: int, name: str | None, connected: bool) -> None:
        self.panels[side].show_account(name, connected)
        self.panels[1 - side].leave_out(name)

    def choose(self, side: int) -> None:
        name = self.panels[side].choice.currentData()
        if name is ADD:
            now = self.workers[side].name if self.workers[side] else self.ws.sides[side].account
            self._show_account(side, now, bool(self.workers[side]))
            name = self.new_connection()
            if name is None:
                return
            self._show_account(side, name, False)
        if name == self.ws.sides[side].account and self.workers[side]:
            return
        self.disconnect_side(side)
        if name:
            self.connect_side(side, name)

    def new_connection(self) -> str | None:
        """Ask for a new account and save it; return its alias, or None if the user gave up."""
        dialog = NewConnection(self.config, self.env_file, self)
        if dialog.exec() != NewConnection.DialogCode.Accepted:
            return None
        accounts = load_accounts_file(self.config)
        for p in self.panels:
            p.fill(accounts)
        return dialog.alias.text().strip()

    def press(self, side: int) -> None:
        name = self.panels[side].choice.currentData()
        if self.workers[side]:
            self.disconnect_side(side)
        elif name:
            self.connect_side(side, name)

    def connect_side(self, side: int, name: str, login: bool = False) -> None:
        """Connect, after a login in the browser if asked for. What was read of the same account is kept."""
        self._drop_worker(side)
        worker = self.workers[side] = self.make_worker(name, self.config)
        worker.done.connect(lambda job, result: self._done(side, worker, job, result))
        worker.failed.connect(lambda job, error: self._failed(side, worker, job, error))
        self._show_account(side, name, True)
        self.panels[side].status.setText(texts.WAITING_LOGIN if login else texts.CONNECTING)
        worker.request(Job("login") if login else Job("connect"))

    def _drop_worker(self, side: int) -> None:
        self.save(side)
        if self.workers[side]:
            self.workers[side].stop()
            self.workers[side] = None
        self.model.reading = {r for r in self.model.reading if r[0] != side}

    def disconnect_side(self, side: int) -> None:
        """Empty a panel. The login stays: vccflow never logs out of VCC."""
        self._drop_worker(side)
        self.everything = self.usage = False
        self.ws.sides[side] = Side()
        self._show_account(side, None, False)
        self.panels[side].status.clear()
        for c in self.ws.root.children:
            self.rebuild(c.container)
        self.selected()
        self._progress()

    def _connected(self, side: int) -> None:
        name = self.workers[side].name
        if self.ws.sides[side].account != name:
            self.ws.sides[side] = Side(name)
        self.panels[side].status.clear()
        self.resume()

    def resume(self) -> None:
        """Ask for whatever is open in the tree and has not been read."""
        for c in self.ws.root.children:
            loaded = any(c.container in s.lists for s in self.ws.sides)
            if c.expanded or loaded or self.everything or (self.usage and c.container in PROPERTY_LISTS):
                self._need_list(c.container, OPEN if c.expanded or loaded else ALL)
            self.ws.settle(c)
            for plan in c.children:
                if plan.kind == PLAN and (plan.expanded or self.usage):
                    self._need_plan(plan, OPEN if plan.expanded else ALL)
        self.model.all_changed()
        self.selected()

    # --- asking for what is missing ---

    def _ask(self, side: int, job: Job, priority: int) -> None:
        if self.workers[side] and self.ws.sides[side].account:
            self.workers[side].request(job, priority)
            if job.kind in ("list", "applets"):
                self.model.reading.add((side, job.key or job.plan))
            self._progress()

    def _need_list(self, key: str, priority: int) -> None:
        for i, s in enumerate(self.ws.sides):
            if key not in s.lists and key not in s.errors:
                self._ask(i, Job("list", key=key), priority)
        self.model.changed(self.ws.container(key))

    def _need_plan(self, plan: Row, priority: int) -> None:
        """The plan's applets and, if both accounts have it, their settings; all of them for the usage."""
        for i, it in enumerate(plan.items):
            if it and it.id not in self.ws.sides[i].errors and self.ws.sides[i].plan(it.id).listing is None:
                self._ask(i, Job("applets", it.id), priority)
        self.model.changed(plan)
        if (plan.both or self.usage) and self.ws.listed(plan):
            for applet in plan.children:
                if self.usage or (applet.both and applet.items[0].hint == applet.items[1].hint):
                    self._need_applet(applet, priority)

    def _need_applet(self, applet: Row, priority: int) -> None:
        for i, it in enumerate(applet.items):
            if it and self.ws.entry(applet, i) is None:
                plan = applet.parent.items[i].id
                if f"{plan}/{it.id}" not in self.ws.sides[i].errors:
                    self._ask(i, Job("applet", plan, it.id), priority)

    # --- answers ---

    def _done(self, side: int, worker: Worker, job: Job, result: Any) -> None:
        if worker is not self.workers[side]:
            return  # the panel has another account now
        s = self.ws.sides[side]
        if job.kind == "login":
            self.panels[side].status.setText(texts.CONNECTING)
            worker.request(Job("connect"))
        elif job.kind == "connect":
            self._connected(side)
        elif job.kind == "list":
            self.model.reading.discard((side, job.key))
            s.lists[job.key] = result
            self.rebuild(job.key)
            if self._showing_usage():
                self.selected(read=False)
        elif job.kind == "applets":
            self.model.reading.discard((side, job.plan))
            s.plans[job.plan] = result
            for plan in self._plan_rows(side, job.plan):
                self.rebuild_plan(plan)
            if self._showing_usage():
                self.selected(read=False)
        elif job.kind == "applet":
            s.plan(job.plan).entries[job.key] = result
            self.unsaved.add((side, job.plan))
            self._applet_read(side, job)
            if not worker.pending(job.plan):
                self.save(side, job.plan)
        self._progress()

    def _failed(self, side: int, worker: Worker, job: Job, error: Exception) -> None:
        if worker is not self.workers[side]:
            return
        name = worker.name
        if isinstance(error, SessionExpired) and job.kind != "login":
            self._offline(side, name)
            if self.ask_login(name):
                self.connect_side(side, name, login=True)
            return
        if job.kind in ("login", "connect"):
            self._offline(side, name)
            self.show_error(name, str(error) or type(error).__name__)
            return
        s = self.ws.sides[side]
        self.model.reading.discard((side, job.key or job.plan))
        s.errors["/".join(x for x in (job.plan, job.key) if x)] = str(error) or type(error).__name__
        if job.kind == "list":
            self.rebuild(job.key)
        else:
            for plan in self._plan_rows(side, job.plan):
                self.model.changed(plan)
            self.selected(read=False)
        self._progress()

    def _offline(self, side: int, name: str) -> None:
        """No connection, but the panel keeps what it shows."""
        self._drop_worker(side)
        self._show_account(side, name, False)
        self.panels[side].status.clear()
        self.model.all_changed()
        self._progress()

    def _plan_rows(self, side: int, plan_id: str) -> list[Row]:
        return [r for r in self.ws.container(PLANS).children if r.items[side] and r.items[side].id == plan_id]

    def _applet_read(self, side: int, job: Job) -> None:
        for plan in self._plan_rows(side, job.plan):
            for applet in plan.children:
                if applet.items[side] and applet.items[side].id == job.key:
                    for row in (applet, plan, plan.parent):
                        self.ws.settle(row)
                    self.model.changed(applet)
                    if self.current() in (applet, plan):
                        self.selected(read=False)
        if self._showing_usage():
            self.selected(read=False)

    def _showing_usage(self) -> bool:
        row = self.current()
        return row is not None and row.kind == ITEM and row.container in USAGE

    # --- the tree ---

    def rebuild(self, key: str) -> None:
        """Show a list again after it was read, keeping what is open and selected."""
        parent = self.ws.container(key)
        chosen = self.current()
        self.model.replace_children(parent, self.ws.item_rows(key))
        self.ws.settle(parent)
        self.model.changed(parent)
        self._reopen(parent)
        for plan in parent.children:
            if plan.kind == PLAN and (plan.expanded or (self.everything and plan.both) or self.usage):
                self._need_plan(plan, OPEN if plan.expanded else ALL)
        self._reselect(chosen, parent)
        if key == DATA_SOURCES and chosen is not None and (chosen.kind == APPLET or chosen.container in PROPERTY_LISTS):
            self.selected(read=False)  # its data sources can be gone to now

    def rebuild_plan(self, plan: Row) -> None:
        chosen = self.current()
        rows = self.ws.applet_rows(plan)
        self.model.replace_children(plan, rows)
        self.ws.evaluate(plan)
        self.ws.settle(plan.parent)
        self.model.changed(plan)
        self._reopen(plan)
        if plan.expanded or (self.everything and plan.both) or self.usage:
            self._need_plan(plan, OPEN if plan.expanded else ALL)
        self._reselect(chosen, plan)

    def _reopen(self, row: Row) -> None:
        for r in [row, *row.below()]:
            if r.expanded and r.children:
                for p in self.panels:
                    # Off and on: a row opened while it had no children yet would stay closed.
                    p.tree.blockSignals(True)
                    p.tree.setExpanded(self.model.index_of(r), False)
                    p.tree.setExpanded(self.model.index_of(r), True)
                    p.tree.blockSignals(False)

    def _reselect(self, chosen: Row | None, under: Row) -> None:
        """Select again the item that was selected, if its row was made anew."""
        above = chosen
        while above is not None and above is not under:
            above = above.parent
        if chosen is None or chosen is under or above is None:
            return

        def same(r: Row) -> bool:
            return r.kind == chosen.kind and any(a and b and (a.id, a.name) == (b.id, b.name)
                                                 for a, b in zip(r.items, chosen.items))
        if row := next((r for r in under.below() if same(r)), None):
            self.panels[0].tree.setCurrentIndex(self.model.index_of(row))

    def _opened(self, index: Any, other: PanelTree, open_: bool) -> None:
        row = self.model.row_at(index)
        if row is None:
            return
        row.expanded = open_
        other.setExpanded(self.model.index_of(row), open_)
        if open_:
            if row.kind == CONTAINER:
                self._need_list(row.container, OPEN)
            elif row.kind == PLAN:
                self._need_plan(row, OPEN)

    def current(self) -> Row | None:
        index = self.panels[0].tree.selectionModel().currentIndex()
        return self.model.row_at(index) if index.isValid() else None

    # --- the selected item ---

    def go_to_selected(self) -> None:
        """Bring the selected item into view again, opening what it is in, with the keyboard on it."""
        self.go_to(self.current())

    def go_to(self, row: Row | None) -> None:
        """Select a row of the tree and bring it into view, opening what it is in, with the keyboard on it."""
        if row is None:
            return
        # The panel that has the item; the one last used if both do.
        side = next((i for i in (self.last_side, 0, 1) if self.model.there(row, i)), None)
        if side is None:
            return
        tree, index = self.panels[side].tree, self.model.index_of(row, side)
        tree.setFocus()
        above = row.parent
        while above is not None and above is not self.ws.root:
            tree.expand(self.model.index_of(above))
            above = above.parent
        self.panels[0].tree.setCurrentIndex(self.model.index_of(row))
        area = tree.visualRect(index)
        if area.top() < tree.pinned.height() * tree.pinned.isVisible() or area.bottom() > tree.viewport().height():
            tree.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def selected(self, read: bool = True) -> None:
        self._copy_actions()
        row = self.current()
        accounts = [s.account for s in self.ws.sides]
        if row is None or not any(self.model.there(row, i) for i in (0, 1)):
            self.details.show_item(texts.DETAILS_EMPTY, "", accounts, [])
            return
        if read and row.kind == APPLET:
            self._need_applet(row, SELECTED)
        side = 0 if self.model.there(row, 0) else 1
        kind = f" ({html.escape(row.items[side].hint)})" if row.kind == APPLET else ""
        title = f"<b>{html.escape(self.model.path(row, side))}</b>{kind} — {html.escape(self.model.state_text(row))}"
        if row.kind == ITEM and row.container in USAGE:
            targets: list[Row] = []
            rows = self.ws.usage(row, targets)
            summary = "<b>" + texts.USAGE + "</b><ul style='margin:0'>" + "".join(
                f"<li>{html.escape(x)}</li>" for x in self.ws.usage_summary(row, rows)) + "</ul>"
            busy = self.usage and any(w and w.pending() for w in self.workers)
            self.details.show_item(title, self._findings(row) + summary, accounts, rows, texts.WHERE,
                                   read_all=not busy and not self.ws.usage_complete() and any(self.workers),
                                   targets=targets)
            return
        targets = []
        rows = self.ws.details(row, targets)
        if any(k.startswith((settings.SOURCE, PROPERTY)) for k, *_ in rows) and not all(
                DATA_SOURCES in s.lists or DATA_SOURCES in s.errors for s, w in zip(self.ws.sides, self.workers) if w):
            self._need_list(DATA_SOURCES, OPEN)  # for going to the data sources it sets
        if row.kind == APPLET and any(it and self.ws.entry(row, i) is None and self._reading_applet(row, i)
                                      for i, it in enumerate(row.items)):
            title += f" · {texts.DETAILS_READING}"
        self.details.show_item(title, self._findings(row), accounts, rows, targets=targets)

    def _reading_applet(self, row: Row, side: int) -> bool:
        worker = self.workers[side]
        return bool(worker) and worker.waiting(Job("applet", row.parent.items[side].id, row.items[side].id))

    def _findings(self, row: Row) -> str:
        def lines(title: str, found: list[str]) -> str:
            return f"<b>{title}</b><ul style='margin:0'>" + "".join(f"<li>{html.escape(x)}</li>" for x in found) + "</ul>"

        out = []
        for i, s in enumerate(self.ws.sides):
            keys = [row.container] if row.kind == CONTAINER else []
            if row.items[i] and row.kind == PLAN:
                keys = [row.items[i].id]
            elif row.items[i] and row.kind == APPLET and row.parent.items[i]:
                keys = [f"{row.parent.items[i].id}/{row.items[i].id}"]
            out += [lines(f"{html.escape(s.account or '')}: {texts.ERROR}", [s.errors[k]]) for k in keys if k in s.errors]
        if row.differences:
            out.append(lines(texts.DIFFERENCES, row.differences))
        if row.notes:
            out.append(lines(texts.NOTES, row.notes))
        if row.kind == APPLET and (row.differences or row.notes):
            out.append(html.escape(texts.SOURCE_TARGET.format(*(s.account for s in self.ws.sides))))
        if row.container == "audio" and row.both and row.state == State.EQUAL:
            out.append(texts.AUDIO_NOTE)
        return "".join(out)

    # --- menu ---

    def refresh(self) -> None:
        """Read the selected item again: a list, a plan with its applets, or one applet."""
        row = self.current()
        if row is None:
            return
        if row.kind == APPLET:
            for i, it in enumerate(row.items):
                if it and self.workers[i]:
                    plan = row.parent.items[i].id
                    self.ws.sides[i].plan(plan).entries.pop(it.id, None)
                    self.ws.sides[i].errors.pop(f"{plan}/{it.id}", None)
            for r in (row, row.parent, row.parent.parent):
                self.ws.settle(r)
            self.model.changed(row)
            self._need_applet(row, SELECTED)
        elif row.kind == PLAN:
            for i, it in enumerate(row.items):
                if it and self.workers[i]:
                    s = self.ws.sides[i]
                    for key in [k for k in s.errors if k.split("/")[0] == it.id]:
                        del s.errors[key]
                    s.plans.pop(it.id, None)
                    inventory.forget_cache(s.account, it.id)
            row.expanded = True
            self.rebuild_plan(row)
            # The plan's own settings and data sources come with the list of plans, and the account lists its
            # data sources too (user, 2026-12-23).
            self._reread([PLANS, DATA_SOURCES], always=[PLANS])
        else:
            # A data source's usage also comes from the data sources of plans, mappings and destinations.
            self._reread([row.container, *(PROPERTY_LISTS if row.container in USAGE else ())],
                         always=[row.container])
        self.selected()

    def _reread(self, keys: list[str], always: list[str]) -> None:
        """Read these lists again: those in always, and the others if they had been read."""
        for key in keys:
            again = False
            for i, s in enumerate(self.ws.sides):
                if self.workers[i] and (key in always or key in s.lists or key in s.errors):
                    s.lists.pop(key, None)
                    s.errors.pop(key, None)
                    again = True
            if again:
                self._need_list(key, SELECTED)

    def _tree_menu(self, side: int, pos: Any) -> None:
        tree = self.panels[side].tree
        index = tree.indexAt(pos)
        row = self.model.row_at(index) if index.isValid() else None
        if row is None:
            return
        self.last_side = side
        self.panels[0].tree.setCurrentIndex(self.model.index_of(row))
        menu = self.tree_menu(side, row)
        if menu is not None:
            self.show_menu(menu, tree.viewport().mapToGlobal(pos))
            menu.deleteLater()  # its actions' shortcuts must not stay next to the Edit menu's

    def tree_menu(self, side: int, row: Row) -> QMenu | None:
        """The menu of a row of one panel: Copy (its text), and for a plan, copying it into the other panel's
        account (user, 2026-12-22 and 23). None where the panel does not have the row."""
        if not self.model.there(row, side):
            return None
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        text = menu.addAction(texts.COPY)
        text.setShortcut(QKeySequence.StandardKey.Copy)
        text.setShortcutVisibleInContextMenu(True)
        text.triggered.connect(lambda _checked=False: self.copy_text(side, row))
        if copyable(row) and row.items[side]:
            menu.addSeparator()
            enabled, label, tip = self.copy_choice(side, row)
            action = menu.addAction(label)
            action.setToolTip(tip)
            action.setEnabled(enabled)
            action.setShortcut(QKeySequence(COPY_KEYS[side]))
            action.setShortcutVisibleInContextMenu(True)
            action.triggered.connect(lambda _checked=False: self.copy_row(side, row))
        return menu

    def row_text(self, row: Row, side: int) -> str:
        """What Copy puts on the clipboard: the item's name as the panel shows it, or the list's title."""
        if row.kind == CONTAINER:
            return texts.CONTAINERS[row.container]
        it = row.items[side] or row.items[1 - side]
        return it.label or it.name or texts.NO_NAME

    def copy_text(self, side: int, row: Row | None) -> None:
        if row is not None and self.model.there(row, side):
            QApplication.clipboard().setText(self.row_text(row, side))

    def copy_choice(self, side: int, row: Row | None) -> tuple[bool, str, str]:
        """Whether the row's plan can be copied from this panel into the other one: (possible, the menu's text, its
        tip). Never offered and then refused (user, 2026-12-22)."""
        other = 1 - side
        name = self.ws.sides[other].account if self.workers[other] else None
        if row is None or not copyable(row) or not row.items[side]:
            return False, texts.COPY_NO_PLAN.format(self.ws.sides[side].account or ""), ""
        if name is None:
            return False, texts.COPY_NO_OTHER, texts.COPY_NO_OTHER_TIP
        if not self.panels[other].accounts.get(name, {}).get("allow_portal_writes"):
            return False, texts.COPY_READ_ONLY.format(name), texts.COPY_READ_ONLY_TIP.format(name)
        if row.container == item_copy.SKILLS and row.items[other]:
            return False, texts.COPY_EXISTS.format(name), texts.COPY_EXISTS_TIP
        if row.container not in self.ws.sides[other].lists:
            return False, texts.COPY_NOT_READ.format(name), ""
        return True, texts.COPY_TO.format(name), texts.COPY_TO_TIP

    def copy_selected(self, side: int) -> None:
        """Ctrl+R / Ctrl+L: the selected plan of this panel into the other one, whichever panel has the keyboard."""
        row = self.current()
        if self.copy_choice(side, row)[0]:
            self.copy_row(side, row)

    def copy_row(self, side: int, row: Row) -> None:
        if row.kind == PLAN:
            self.copy_plan(side, row)
        else:
            self.copy_item(side, row)

    def copy_item(self, side: int, row: Row) -> None:
        """A skill, group or schedule into the other panel's account, after a confirmation (user, 2026-12-23).
        The target is read now, so the confirmation says what the copy really does; its list is read again after."""
        other, kind = 1 - side, row.container
        source, target = (load_account(self.ws.sides[i].account, self.config) for i in (side, other))
        engine = self.item_engine or item_copy
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            proposal = engine.prepare(kind, row.items[side].raw, target)
        except Exception as e:  # shown, whatever it is
            QApplication.restoreOverrideCursor()
            self.show_error(target.name, str(e) or type(e).__name__)
            return
        QApplication.restoreOverrideCursor()
        dialog = ItemCopyDialog(proposal, source.name, target.name, self)
        self.run_dialog(dialog)
        if dialog.result() != QDialog.DialogCode.Accepted or proposal.action == item_copy.NOTHING:
            return
        try:
            done = engine.apply(proposal, target, dialog.choice(), dialog.own_id.text())
        except Exception as e:
            self.show_error(target.name, texts.IC_FAILED_TITLE + ": " + (str(e) or type(e).__name__))
            return
        finally:
            if self.workers[other]:
                self._reread([kind], always=[kind])
        self.show_done(done)

    def show_done(self, message: str) -> None:
        QMessageBox.information(self, texts.IC_DONE_TITLE, message)

    def _copy_actions(self) -> None:
        """The Edit menu's copies, for the selected row: what each would do, or why it cannot."""
        if not hasattr(self, "copy_actions"):
            return
        row = self.current()
        for side, (a, label) in enumerate(zip(self.copy_actions, (texts.COPY_RIGHT, texts.COPY_LEFT))):
            enabled, text, tip = self.copy_choice(side, row)
            a.setEnabled(enabled)
            why = self.ws.sides[1 - side].account if enabled else text.replace("&", "")
            a.setText(label.format(f" ({why})"))
            a.setStatusTip(tip)

    def copy_plan(self, side: int, row: Row) -> None:
        """The copy wizard for a plan of one panel into the other panel's account; the copy is read again after."""
        other = 1 - side
        source, target = (load_account(self.ws.sides[i].account, self.config) for i in (side, other))
        extra = {} if self.copy_engine is None else {"engine": self.copy_engine}
        wizard = CopyWizard(source, row.items[side], target, self.ws.sides[other].lists[PLANS], parent=self, **extra)
        self.run_dialog(wizard)
        if wizard.copied and self.workers[other]:
            s = self.ws.sides[other]
            s.lists.pop(PLANS, None)
            s.errors.pop(PLANS, None)
            s.plans.pop(wizard.copied, None)
            inventory.forget_cache(s.account, wizard.copied)
            self._need_list(PLANS, SELECTED)

    def read_for_usage(self) -> None:
        """Every applet of every plan of both accounts, for the usage of data sources and Custom Configurations."""
        self.usage = True
        for key in PROPERTY_LISTS:
            self._need_list(key, ALL)
        for plan in self.ws.container(PLANS).children:
            self._need_plan(plan, ALL)
        self.selected(read=False)

    def compare_everything(self) -> None:
        self.everything = True
        for c in self.ws.root.children:
            self._need_list(c.container, ALL)
        for plan in self.ws.container(PLANS).children:
            if plan.both:
                self._need_plan(plan, ALL)

    def stop_reading(self) -> None:
        self.everything = self.usage = False
        for i, w in enumerate(self.workers):
            if w and self.ws.sides[i].account:
                w.clear()
                self.save(i)
                self.model.reading = {(s, k) for s, k in self.model.reading if s != i
                                      or w.waiting(Job("list", key=k)) or w.waiting(Job("applets", k))}
        self.model.all_changed()
        self.selected(read=False)
        self._progress()

    # --- the rest ---

    def _progress(self) -> None:
        left = [(w.name, w.pending()) for w in self.workers if w]
        busy = [texts.READS_LEFT.format(n, c) for n, c in left if c]
        self.statusBar().showMessage("   ".join(busy) or texts.READY)
        if not busy:
            if self.usage and self._showing_usage():
                self.usage = False
                self.selected(read=False)  # the button again, if something could not be read
            self.everything = self.usage = False
        both = all(s.account for s in self.ws.sides) and all(self.workers)
        self.usage_action.setEnabled(any(self.workers) and not self.usage)
        self.all_action.setEnabled(both and not self.everything)
        self.stop_action.setEnabled(bool(busy))
        self.refresh_action.setEnabled(any(self.workers))
        self._copy_actions()

    def save(self, side: int, plan: str | None = None) -> None:
        """Keep the settings read of a plan, or of every plan, for the next time."""
        account = self.ws.sides[side].account
        for s, p in [x for x in self.unsaved if x[0] == side and plan in (None, x[1])]:
            self.unsaved.discard((s, p))
            if account and p in self.ws.sides[side].plans:
                inventory.save_cache(account, p, self.ws.sides[side].plans[p])

    def ask_login(self, name: str) -> bool:
        return QMessageBox.question(self, texts.LOGIN_TITLE, texts.LOGIN_ASK.format(name)) == QMessageBox.StandardButton.Yes

    def show_error(self, name: str, message: str) -> None:
        QMessageBox.warning(self, texts.ERROR_TITLE.format(name), message)

    def closeEvent(self, event: Any) -> None:
        self.preferences.setValue("geometry", self.saveGeometry())
        for side in (0, 1):
            self._drop_worker(side)
        super().closeEvent(event)


def run(config: Path) -> int:
    """Open the window; return when it is closed."""
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")  # the same look, and a full dark theme, on Windows, Mac and Linux
    preferences = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "vccflow", "vccflow")
    theme.apply(app, preferences.value("theme", "system"))
    # The .env the command line has read (cli.main), which is not always next to accounts.toml.
    window = MainWindow(config, preferences, env_file=Path(find_dotenv() or config.with_name(".env")))
    window.show()
    return app.exec()
