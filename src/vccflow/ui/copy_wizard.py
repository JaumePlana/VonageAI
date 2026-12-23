"""The wizard that copies an Interaction Plan into the other panel's account (user, 2026-12-22).

1. The target plan: the one with the source's name, else a new plan with that name, or any other; and what to do with
   the data sources set at the plan's level.
2. The checks, without writing: the source is exported and the import checked. The skills, groups and schedules the
   target lacks are listed, checked to be created. A target plan with applets needs a confirmation.
3. What will be written; "Copy" starts it.
4. The copy, then both plans compared.
The work runs in threads of its own (vccflow.copying), so the window keeps answering.
"""

from __future__ import annotations

import html
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QMouseEvent, QTextDocumentFragment
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QHeaderView, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QTableWidget, QTableWidgetItem,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QWizard, QWizardPage)

from vccflow import copying
from vccflow.config import Account
from vccflow.portal import SessionExpired
from vccflow.ui import texts, theme
from vccflow.ui.inventory import Item
from vccflow.ui.rows import State

NEW = "new"  # the list entry that creates the plan
STEPS = 3  # the pages up to "Copy"; the copy itself is not counted as a step (user, 2026-12-23)


def _step(n: int, title: str) -> str:
    return texts.CW_STEP.format(title, n, STEPS)


class CopyLabel(QLabel):
    """A message that a click copies to the clipboard, e.g. why a copy failed (user, 2026-12-23). Its text can still
    be selected with the mouse."""

    def __init__(self, text: str = ""):
        super().__init__(text)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(texts.CW_CLICK_TO_COPY)

    def plain(self) -> str:
        return QTextDocumentFragment.fromHtml(self.text()).toPlainText()

    def copy(self) -> None:
        QApplication.clipboard().setText(self.plain())
        self.setToolTip(texts.CW_COPIED)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.hasSelectedText():
            self.copy()

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(texts.CW_CLICK_TO_COPY)


class Task(QObject):
    """fn(log) in a thread; its log lines and its end come back in the window's thread."""

    line = Signal(str)
    finished = Signal(object)
    failed = Signal(object)

    def start(self, fn: Callable[[Callable[[str], None]], Any]) -> None:
        threading.Thread(target=self._run, args=(fn,), name="vccflow copy", daemon=True).start()

    def _run(self, fn: Callable) -> None:
        try:
            result = fn(self.line.emit)
        except Exception as e:  # shown in the wizard, whatever it is
            try:
                self.failed.emit(e)
            except RuntimeError:  # the wizard was closed meanwhile
                pass
            return
        try:
            self.finished.emit(result)
        except RuntimeError:
            pass


def _log_box() -> QPlainTextEdit:
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    return box


def _properties(item: Item | None) -> list[dict]:
    return [{"key": p.get("key"), "value": p.get("value")} for p in ((item.raw or {}) if item else {})
            .get("interactionProperties") or []]


def _value(v: Any) -> str:
    if isinstance(v, (list, tuple)):
        return ", ".join(map(str, v)) or "-"
    return "-" if v in (None, "") else str(v)


def salesforce_notes(report: dict) -> list[str]:
    """What the Salesforce field check left out (importer.check_salesforce_fields)."""
    out = []
    for x in report.get("salesforce") or []:
        if x["empty"]:
            out.append(texts.CW_SF_EMPTY.format(x["applet"], x["empty"], ", ".join(x["missing"]) or "-"))
        else:
            out.append(texts.CW_SF_FIELDS.format(x["applet"], len(x["missing"]), x["fields"], x["object"],
                                                 ", ".join(x["missing"])))
    return out


def _red(text: str) -> str:
    return f'<span style="color:{theme.colour(State.DIFFERENT).name()}">{text}</span>'


class TargetPage(QWizardPage):
    def __init__(self, wizard: "CopyWizard"):
        super().__init__()
        self.w = wizard
        self.setTitle(_step(1, texts.CW_TARGET_TITLE))
        self.setSubTitle(texts.CW_TARGET_SUB.format(wizard.source_plan.name, wizard.source.name, wizard.target.name))
        self.plans = QListWidget()
        same = next((p for p in wizard.target_plans if p.name == wizard.source_plan.name), None)
        if same is None:
            self._add(texts.CW_NEW_PLAN.format(wizard.source_plan.name), NEW)
        others = sorted((p for p in wizard.target_plans if p is not same), key=lambda p: p.name.lower())
        for p in ([same] if same else []) + others:
            self._add(p.name, p)
        self.plans.setCurrentRow(0)
        self.keep, self.add, self.apply = (QRadioButton() for _ in range(3))
        self.modes = QButtonGroup(self)
        for button, mode in ((self.keep, copying.KEEP), (self.add, copying.ADD), (self.apply, copying.APPLY)):
            self.modes.addButton(button)
            button.setProperty("mode", mode)
            button.toggled.connect(self._preview)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(texts.CW_PROPERTY_COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.none = QLabel(texts.CW_NO_PROPERTIES)
        self.settings = QCheckBox()
        box = QVBoxLayout(self)
        box.addWidget(self.plans, 2)
        box.addWidget(self.settings)
        box.addWidget(QLabel(f"<b>{html.escape(texts.CW_PROPERTIES)}</b>"))
        for b in (self.keep, self.add, self.apply):
            box.addWidget(b)
        box.addWidget(self.none)
        box.addWidget(self.table, 1)
        self.plans.currentItemChanged.connect(lambda *_: self._chosen())
        self._chosen()

    def _add(self, text: str, data: Any) -> None:
        entry = QListWidgetItem(text)
        entry.setData(Qt.ItemDataRole.UserRole, data)
        self.plans.addItem(entry)

    def target(self) -> Item | None:
        """The chosen plan; None for a new one."""
        entry = self.plans.currentItem()
        data = entry.data(Qt.ItemDataRole.UserRole) if entry else None
        return None if data == NEW else data

    def mode(self) -> str:
        chosen = self.modes.checkedButton()
        return chosen.property("mode") if chosen else copying.KEEP

    def _chosen(self) -> None:
        new = self.target() is None
        self.keep.setText(texts.CW_DONT_COPY if new else texts.CW_KEEP)
        self.add.setText(texts.CW_ADD)
        self.apply.setText(texts.CW_COPY if new else texts.CW_APPLY)
        self.add.setVisible(not new)
        # The plan's own settings: copied into a new plan, left on an existing one unless asked (user, 2026-12-23).
        self.settings.setText(texts.CW_SETTINGS_NEW if new else texts.CW_SETTINGS)
        self.settings.setChecked(new)
        shown = copying.plan_settings(self.w.source_plan.raw, new)
        self.settings.setToolTip(texts.CW_SETTINGS_TIP.format("\n".join(
            f"{texts.CW_SETTING_NAMES.get(k, k)}: {_value(v)}" for k, v in shown.items())))
        # A new plan gets the source's; an existing one is left as it is unless asked.
        (self.apply if new else self.keep).setChecked(True)
        self._preview()
        self.completeChanged.emit()

    def _preview(self) -> None:
        source, target = _properties(self.w.source_plan), _properties(self.target())
        after = copying.properties_after(source, target, self.mode())
        keys: list[str] = []
        for p in source + target + after:
            if p["key"] and p["key"].lower() not in (k.lower() for k in keys):
                keys.append(p["key"])

        def value(found: list[dict], key: str) -> str:
            return next((str(p.get("value")) for p in found if str(p.get("key")).lower() == key.lower()), "")
        self.none.setVisible(not keys)
        self.table.setVisible(bool(keys))
        for b in (self.keep, self.add, self.apply):
            b.setEnabled(bool(keys))
        self.table.setRowCount(len(keys))
        for r, k in enumerate(keys):
            for c, text in enumerate((k, value(source, k), value(target, k), value(after, k))):
                self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.resizeRowsToContents()

    def isComplete(self) -> bool:
        return self.plans.currentItem() is not None

    def validatePage(self) -> bool:
        target = self.target()
        self.w.job.target_plan_id = target.id if target else None
        self.w.job.target_plan_name = target.name if target else self.w.source_plan.name
        self.w.job.properties = self.mode()
        self.w.job.settings = (copying.plan_settings(self.w.source_plan.raw, target is None)
                               if self.settings.isChecked() else None)
        self.w.target_plan = target
        return True


class CheckPage(QWizardPage):
    def __init__(self, wizard: "CopyWizard"):
        super().__init__()
        self.w = wizard
        self.setTitle(_step(2, texts.CW_CHECK_TITLE))
        self.report: dict | None = None
        self.error: str | None = None
        self.task: Task | None = None
        self.state = CopyLabel()
        self.create = QTreeWidget()
        self.create.setHeaderLabels(texts.CW_CREATE_COLUMNS)
        self.create.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.login = QPushButton()  # when a portal login has expired (user, 2026-12-23)
        self.login.hide()
        self.login.clicked.connect(self._login)
        self.expired: Account | None = None
        self.confirm = QCheckBox()
        self.confirm.toggled.connect(lambda _on: self.completeChanged.emit())
        self.log = _log_box()
        box = QVBoxLayout(self)
        box.addWidget(self.state)
        box.addWidget(self.login, 0, Qt.AlignmentFlag.AlignLeft)
        box.addWidget(self.create, 1)
        box.addWidget(self.confirm)
        box.addWidget(self.log, 1)

    def initializePage(self) -> None:
        job = self.w.job
        self.setSubTitle(texts.CW_CHECK_SUB.format(job.target_plan_name, job.target.name))
        self.report, self.error = None, None
        self.log.clear()
        self.create.clear()
        self.create.hide()
        self.confirm.hide()
        self.confirm.setChecked(False)
        self.login.hide()
        self.expired = None
        self.state.setText(texts.CW_CHECKING)
        engine, exported = self.w.engine, job.folder is not None

        def work(log: Callable[[str], None]) -> dict:
            if not exported:
                engine.export_source(job, log)
            return engine.check(job, log)
        task = self.task = Task()  # an earlier check (the user went back meanwhile) is no longer listened to
        task.line.connect(lambda line: self.log.appendPlainText(line) if task is self.task else None)
        task.finished.connect(lambda report: self._checked(report) if task is self.task else None)
        task.failed.connect(lambda error: self._failed(error) if task is self.task else None)
        task.start(work)
        self.completeChanged.emit()

    def _failed(self, error: Exception) -> None:
        self.error = str(error) or type(error).__name__
        self.state.setText(_red(html.escape(texts.CW_CANNOT.format(self.error)).replace("\n", "<br>")))
        if isinstance(error, SessionExpired):
            # Which login: the account its message names (the source's is used first, for the export).
            named = [a for a in (self.w.source, self.w.target) if f"'{a.name}'" in self.error]
            self.expired = named[0] if named else self.w.target
            self.login.setText(texts.CW_LOGIN_BUTTON.format(self.expired.name))
            self.login.show()
            if self.w.ask_login(self.expired.name):
                self._login()
        self.completeChanged.emit()

    def _login(self) -> None:
        """Log in in the browser, then check again."""
        account = self.expired
        if account is None:
            return
        self.login.setEnabled(False)
        self.state.setText(html.escape(texts.CW_LOGGING_IN.format(account.name)))
        task = self.task = Task()

        def done(_: Any) -> None:
            self.login.setEnabled(True)
            self.initializePage()

        def failed(error: Exception) -> None:
            self.login.setEnabled(True)
            self.state.setText(_red(html.escape(texts.CW_LOGIN_FAILED.format(account.name, error))))
        task.finished.connect(lambda r: done(r) if task is self.task else None)
        task.failed.connect(lambda e: failed(e) if task is self.task else None)
        task.start(lambda log: self.w.log_in(account))

    def _checked(self, report: dict) -> None:
        self.report = report
        if report.get("problems"):
            self._failed(RuntimeError("\n".join(report["problems"])))
            return
        lines = [texts.CW_APPLETS.format(len(report["applets"]))]
        if report["left_out"]:
            lines.append(texts.CW_LEFT_OUT.format("; ".join(report["left_out"])))
        if report["data_sources"]:
            lines.append(texts.CW_DATA_SOURCES.format(", ".join(report["data_sources"])))
        for kind in ("skills", "groups"):
            if report.get(f"{kind}_later"):
                lines.append(texts.CW_LATER[kind])
        lines += salesforce_notes(report)
        if (change := self.w.initial_change(report)):
            lines.append(change)
        if self.w.job.new_plan:
            lines.append((texts.CW_NEW_PLAN_SETTINGS_NOTE if self.w.job.settings else texts.CW_NEW_PLAN_NOTE)
                         .format(self.w.job.target_plan_name))
        self.state.setText("<br>".join(html.escape(x) for x in lines))
        for kind in ("skills", "groups", "schedules"):
            if not report[kind]:
                continue
            group = QTreeWidgetItem(self.create, [texts.CW_KINDS[kind], ""])
            group.setFirstColumnSpanned(False)
            for x in report[kind]:
                entry = QTreeWidgetItem(group, [x["name"], ", ".join(x["used_by"])])
                entry.setFlags(entry.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                entry.setCheckState(0, Qt.CheckState.Checked)
                entry.setData(0, Qt.ItemDataRole.UserRole, (kind, x["key"]))
            group.setExpanded(True)
        self.create.setVisible(self.create.topLevelItemCount() > 0)
        if there := report["target_applets"]:
            self.confirm.setText(texts.CW_CONFIRM_ADD.format(len(report["applets"]), self.w.job.target_plan_name,
                                                             len(there)))
            self.confirm.show()
        self.completeChanged.emit()

    def skipped(self) -> dict[str, set[str]]:
        """What the user unchecked."""
        out: dict[str, set[str]] = {}
        for i in range(self.create.topLevelItemCount()):
            group = self.create.topLevelItem(i)
            for j in range(group.childCount()):
                entry = group.child(j)
                if entry.checkState(0) != Qt.CheckState.Checked:
                    kind, key = entry.data(0, Qt.ItemDataRole.UserRole)
                    out.setdefault(kind, set()).add(key)
        return out

    def isComplete(self) -> bool:
        return (self.report is not None and self.error is None
                and (not self.report["target_applets"] or self.confirm.isChecked()))

    def validatePage(self) -> bool:
        self.w.job.skip = self.skipped()
        return True


class SummaryPage(QWizardPage):
    def __init__(self, wizard: "CopyWizard"):
        super().__init__()
        self.w = wizard
        self.setTitle(_step(3, texts.CW_SUMMARY_TITLE))
        self.setCommitPage(True)
        self.setButtonText(QWizard.WizardButton.CommitButton, texts.CW_COPY_BUTTON)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        self.text.setAlignment(Qt.AlignmentFlag.AlignTop)
        box = QVBoxLayout(self)
        box.addWidget(self.text, 1)

    def initializePage(self) -> None:
        self.text.setText("<ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in self.w.summary()) + "</ul>")


class RunPage(QWizardPage):
    def __init__(self, wizard: "CopyWizard"):
        super().__init__()
        self.w = wizard
        self.setTitle(texts.CW_RUN_TITLE)
        self.done = False
        self.task: Task | None = None
        self.state = CopyLabel(texts.CW_COPYING)
        self.log = _log_box()
        box = QVBoxLayout(self)
        box.addWidget(self.state)
        box.addWidget(self.log, 1)

    def initializePage(self) -> None:
        job, engine, source = self.w.job, self.w.engine, _properties(self.w.source_plan)
        self.setSubTitle(texts.CW_RUN_SUB.format(job.source_plan_name, job.target_plan_name, job.target.name))
        self.task = Task()
        self.task.line.connect(self.log.appendPlainText)
        self.task.finished.connect(self._finished)
        self.task.failed.connect(self._failed)
        self.w.running = True
        # A copy is never stopped halfway: no Cancel, and Close only at the end (user, 2026-12-23).
        self.w.setOption(QWizard.WizardOption.NoCancelButton, True)
        self.task.start(lambda log: engine.run(job, source, log))

    def _end(self, text: str) -> None:
        self.w.running = False
        self.done = True
        self.w.copied = self.w.job.target_plan_id
        self.state.setText(text)
        self.completeChanged.emit()

    def _finished(self, result: dict) -> None:
        report = result.get("report") or {}
        found = len(result.get("differences") or []) + len(report.get("differences") or []) + len(
            report.get("problems") or [])
        notes = "".join("<br>" + html.escape(n) for n in salesforce_notes(result.get("import") or {}))
        self._end((html.escape(texts.CW_DONE.format(self.w.job.target_plan_name)) if not found else
                   _red(html.escape(texts.CW_DONE_DIFFERENT.format(found)))) + notes)

    def _failed(self, error: Exception) -> None:
        self._end(_red(html.escape(texts.CW_FAILED.format(str(error) or type(error).__name__))))

    def isComplete(self) -> bool:
        return self.done


class CopyWizard(QWizard):
    """Copy source_plan (an Item of the source account) into the target account, whose plans are target_plans."""

    def __init__(self, source: Account, source_plan: Item, target: Account, target_plans: list[Item],
                 engine: Any = copying, parent: QWidget | None = None):
        super().__init__(parent)
        self.source, self.target, self.engine = source, target, engine
        self.source_plan, self.target_plans = source_plan, target_plans
        self.target_plan: Item | None = None
        self.running = False
        self.copied: str | None = None  # the target plan's ID, once something has been written
        self.job = copying.Copy(source, source_plan.id, source_plan.name, target, None, source_plan.name)
        self.setWindowTitle(texts.CW_WINDOW.format(source_plan.name, target.name))
        self.setWizardStyle(QWizard.WizardStyle.ClassicStyle)
        self.setOption(QWizard.WizardOption.NoBackButtonOnLastPage)
        self.setButtonText(QWizard.WizardButton.FinishButton, texts.CW_CLOSE)
        self.resize(820, 640)
        self.pages = [TargetPage(self), CheckPage(self), SummaryPage(self), RunPage(self)]
        for p in self.pages:
            self.addPage(p)

    def ask_login(self, name: str) -> bool:
        """Whether to log in now; replaced by tests."""
        return QMessageBox.question(self, texts.LOGIN_TITLE, texts.LOGIN_ASK.format(name)) == \
            QMessageBox.StandardButton.Yes

    def log_in(self, account: Account) -> None:
        """The portal login in the browser, as the panels do; replaced by tests. Runs in a thread of its own."""
        from vccflow.ui.worker import browser_login
        browser_login(account)

    def initial_change(self, report: dict) -> str | None:
        """What happens to the target's initial applet."""
        now = ((self.target_plan.raw or {}).get("initialApplet") if self.target_plan else None) or None
        new = report.get("initial")
        if new and now and now != new:
            return texts.CW_INITIAL_CHANGES.format(now, new)
        if not new:
            return texts.CW_INITIAL_NONE
        return None

    def summary(self) -> list[str]:
        job, check = self.job, self.pages[1]
        report = check.report or {}
        out = [texts.CW_SUM_NEW.format(job.target_plan_name, job.target.name) if job.new_plan else
               texts.CW_SUM_INTO.format(job.target_plan_name, job.target.name, len(report.get("target_applets", [])))]
        out.append(texts.CW_SUM_APPLETS.format(len(report.get("applets", [])), job.source_plan_name, job.source.name))
        out.append(texts.CW_SUM_PROPERTIES[("new-" if job.new_plan else "") + job.properties])
        out.append(texts.CW_SUM_SETTINGS.format("; ".join(f"{texts.CW_SETTING_NAMES.get(k, k)}: {_value(v)}"
                                                          for k, v in job.settings.items()))
                   if job.settings else texts.CW_SUM_NO_SETTINGS)
        for kind in ("skills", "groups", "schedules"):
            made = [x["name"] for x in report.get(kind, []) if x["key"] not in job.skip.get(kind, set())]
            if made:
                out.append(texts.CW_SUM_CREATE[kind].format(", ".join(made)))
            for x in report.get(kind, []):
                if x["key"] in job.skip.get(kind, set()):
                    out.append(texts.CW_SUM_NOT_CREATED.format(texts.CW_ONE[kind], x["name"], ", ".join(x["used_by"])))
        if report.get("data_sources"):
            out.append(texts.CW_DATA_SOURCES.format(", ".join(report["data_sources"])))
        out += salesforce_notes(report)
        if (change := self.initial_change(report)):
            out.append(change)
        out.append(texts.CW_SUM_COMPARE)
        return out

    def reject(self) -> None:
        if self.running:  # a copy under way is never stopped halfway
            return
        super().reject()
