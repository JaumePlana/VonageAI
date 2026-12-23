"""The confirmation before copying a skill, group or schedule into the other panel's account (user, 2026-12-23):
what is created or changed, what the target loses, warnings, and for a group whose ID the target uses for another
group, the choice of what to do."""

from __future__ import annotations

import html

from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QLabel, QLineEdit, QRadioButton, QVBoxLayout,
                               QWidget)

from vccflow import item_copy
from vccflow.ui import texts, theme
from vccflow.ui.copy_wizard import CopyLabel
from vccflow.ui.rows import State


def _list(title: str, lines: list[str], colour: str | None = None) -> str:
    if not lines:
        return ""
    style = f' style="color:{colour}"' if colour else ""
    return (f"<b>{html.escape(title)}</b><ul style='margin-top:0'{style}>"
            + "".join(f"<li>{html.escape(x)}</li>" for x in lines) + "</ul>")


class ItemCopyDialog(QDialog):
    def __init__(self, proposal: item_copy.Proposal, source: str, target: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.p = proposal
        self.setWindowTitle(texts.IC_WINDOW.format(texts.IC_ONE[proposal.kind], proposal.name, target))
        self.resize(640, 420)
        red = theme.colour(State.DIFFERENT).name()
        body = (f"<p>{html.escape(texts.IC_FROM.format(texts.IC_ONE[proposal.kind], proposal.name, source, target))}</p>"
                + _list(texts.IC_APPLIED if proposal.action == item_copy.UPDATE else texts.IC_WHAT, proposal.lines)
                + _list(texts.IC_REMOVED, proposal.removed, red)
                + _list(texts.IC_WARNINGS, proposal.warnings, red))
        self.text = CopyLabel(body)
        box = QVBoxLayout(self)
        box.addWidget(self.text)
        self.error = QLabel()  # why Copy is greyed out
        self.error.setStyleSheet(f"color:{red}")
        self.ok = None
        self.choices = QButtonGroup(self)
        self.own_id = QLineEdit()
        if proposal.action == item_copy.CONFLICT:
            there = proposal.target or {}
            for choice, label in ((item_copy.UPDATE_THAT, texts.IC_UPDATE_THAT.format(there.get("groupName"),
                                                                                       there.get("groupDisplayId"))),
                                  (item_copy.AUTO_ID, texts.IC_AUTO_ID), (item_copy.OWN_ID, texts.IC_OWN_ID)):
                b = QRadioButton(label)
                b.setProperty("choice", choice)
                self.choices.addButton(b)
                box.addWidget(b)
                b.toggled.connect(lambda _on: self._valid())
            self.choices.buttons()[0].setChecked(True)
            self.own_id.setPlaceholderText(texts.IC_OWN_ID_HINT)
            self.own_id.textChanged.connect(lambda _t: self._valid())
            box.addWidget(self.own_id)
        box.addStretch(1)
        self.buttons = QDialogButtonBox()
        if proposal.action == item_copy.NOTHING:
            self.buttons.addButton(QDialogButtonBox.StandardButton.Close)
        else:
            self.ok = self.buttons.addButton(texts.IC_COPY if proposal.action != item_copy.UPDATE else texts.IC_REPLACE,
                                             QDialogButtonBox.ButtonRole.AcceptRole)
            self.buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        box.addWidget(self.buttons)
        box.addWidget(self.error)
        self._valid()

    def choice(self) -> str:
        b = self.choices.checkedButton()
        return b.property("choice") if b else item_copy.UPDATE_THAT

    def _valid(self) -> None:
        """An ID of one's own is entered, and free in the target; never accepted and then refused."""
        if self.p.action != item_copy.CONFLICT:
            return
        own = self.choice() == item_copy.OWN_ID
        self.own_id.setEnabled(own)
        wanted = self.own_id.text().strip()
        why = "" if not own else texts.IC_ENTER_ID if not wanted else (
            texts.IC_ID_USED.format(wanted) if wanted in self.p.used_ids else "")
        self.error.setText(why)
        if self.ok is not None:
            self.ok.setEnabled(not why)
