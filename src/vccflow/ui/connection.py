"""The dialog that adds an account to accounts.toml and .env."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                               QWidget)

from vccflow.config import REGIONS, ConfigError, add_account
from vccflow.ui import texts, theme
from vccflow.ui.rows import State


class NewConnection(QDialog):
    def __init__(self, config: Path, env_file: Path, parent: QWidget | None = None):
        super().__init__(parent)
        self.config, self.env_file = config, env_file
        self.setWindowTitle(texts.NEW_TITLE)
        self.setMinimumWidth(460)
        self.region = QComboBox()
        self.region.addItem(texts.NEW_CHOOSE_REGION, "")
        for r in REGIONS:
            self.region.addItem(texts.REGIONS[r], r)
        self.account, self.alias, self.client_id, self.secret = (QLineEdit() for _ in range(4))
        self.account.setToolTip(texts.NEW_ACCOUNT_TIP)
        self.alias.setToolTip(texts.NEW_ALIAS_TIP)
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        for w in (self.client_id, self.secret):
            w.setPlaceholderText(texts.NEW_OPTIONAL)
        self.writes = QCheckBox(texts.NEW_WRITES)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color: {theme.colour(State.DIFFERENT).name()}")
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        form = QFormLayout(self)
        for label, w in ((texts.NEW_REGION, self.region), (texts.NEW_ACCOUNT, self.account),
                         (texts.NEW_ALIAS, self.alias), (texts.NEW_CLIENT_ID, self.client_id),
                         (texts.NEW_SECRET, self.secret), ("", self.writes)):
            form.addRow(label, w)
        form.addRow(self.message)
        form.addRow(self.buttons)
        self.account.textEdited.connect(self._follow)
        self._followed = ""
        self.region.currentIndexChanged.connect(self._check)
        for w in (self.account, self.alias):
            w.textChanged.connect(self._check)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        self._check()

    def _follow(self, text: str) -> None:
        """The alias is the account's name until somebody writes another one."""
        if self.alias.text() == self._followed:
            self.alias.setText(text)
        self._followed = text

    def _check(self) -> None:
        complete = bool(self.region.currentData() and self.account.text().strip() and self.alias.text().strip())
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(complete)

    def save(self) -> None:
        try:
            add_account(self.config, self.env_file, self.alias.text(), self.region.currentData(), self.account.text(),
                        self.client_id.text(), self.secret.text(), self.writes.isChecked())
        except (ConfigError, OSError, ValueError) as e:
            self.message.setText(str(e))
            return
        self.accept()
