"""Light, dark or the system's theme, and the colours of the row states (user, 2026-12-21)."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

from vccflow.ui.rows import State

SCHEMES = {"system": Qt.ColorScheme.Unknown, "light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}
# State -> (light theme, dark theme). None: the theme's own text colour, black or white.
COLOURS = {
    State.NEUTRAL: None,
    State.EQUAL: None,
    State.ONE_SIDE: ("#7B1FA2", "#CE93D8"),
    State.DIFFERENT: ("#C62828", "#FF8A80"),
    State.UNKNOWN: ("#6E6E6E", "#9E9E9E"),
}
# The same information without the colour.
SYMBOLS = {State.EQUAL: "=", State.ONE_SIDE: "+", State.DIFFERENT: "≠", State.UNKNOWN: "?"}
SELECTION = ("#CFE4FA", "#2F4B66")
STRIPE = ("#EEF3F8", "#363C43")  # every second row
PINNED = ("#DDE6EF", "#3E4751")  # the parents kept at the top of a tree
# Background of a setting that differs, or that only one account has.
MARKED = {State.DIFFERENT: ("#FDE7E7", "#4A2A2A"), State.ONE_SIDE: ("#F5E8F9", "#40304A")}


def apply(app: QApplication, name: str) -> None:
    app.styleHints().setColorScheme(SCHEMES.get(name, Qt.ColorScheme.Unknown))


def is_dark(palette: QPalette | None = None) -> bool:
    palette = palette or QApplication.palette()
    return palette.color(QPalette.ColorRole.Base).lightness() < 128


def colour(state: State) -> QColor:
    pair = COLOURS[state]
    return QColor(pair[is_dark()]) if pair else QApplication.palette().color(QPalette.ColorRole.Text)


def selection() -> QColor:
    return QColor(SELECTION[is_dark()])


def stripe() -> QColor:
    return QColor(STRIPE[is_dark()])


def pinned() -> QColor:
    return QColor(PINNED[is_dark()])


def with_stripes() -> QPalette:
    """The palette of a view with rows in two colours."""
    palette = QPalette()
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        palette.setColor(group, QPalette.ColorRole.AlternateBase, stripe())
        palette.setColor(group, QPalette.ColorRole.Highlight, selection())
    return palette


def marked(state: State) -> QColor:
    return QColor(MARKED[state][is_dark()])


def icon(state: State) -> QIcon:
    return _icon(SYMBOLS.get(state, ""), colour(state).name())


@lru_cache(maxsize=None)
def _icon(symbol: str, name: str) -> QIcon:
    if not symbol:
        return QIcon()
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    font = QFont(QApplication.font())
    font.setPixelSize(28)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor(name))
    painter.drawText(QRect(0, 0, 32, 32), Qt.AlignmentFlag.AlignCenter, symbol)
    painter.end()
    out = QIcon()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Selected):  # Qt would tint the selected row's icon
        out.addPixmap(pixmap, mode)
    return out
