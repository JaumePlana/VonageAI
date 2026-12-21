"""The rows as a Qt model, and the tree view of one panel.

Both panels show the same model, the left one its column 0 and the right one its column 1, and share the
selection: so their rows always line up.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import QAbstractItemModel, QModelIndex, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QFocusEvent, QMouseEvent, QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QStyle, QStyledItemDelegate, QStyleOption, QStyleOptionViewItem,
                               QTreeView, QWidget)

from vccflow.ui import texts, theme
from vccflow.ui.rows import APPLET, CONTAINER, FOLDER, PLAN, Row, State, Workspace


def date_text(iso: str | None) -> str:
    return datetime.fromisoformat(iso).strftime("%d %b %H:%M") if iso else ""


class PairModel(QAbstractItemModel):
    def __init__(self, workspace: Workspace, parent: Any = None):
        super().__init__(parent)
        self.ws = workspace
        self.reading: set[tuple[int, str]] = set()  # (side, container or plan ID) being read
        # Indexes carry a row's number, not the row: an outdated index then finds nothing, instead of freed memory.
        self._rows: dict[int, Row] = {}
        self._register(workspace.root)

    def _register(self, row: Row) -> None:
        self._rows[row.id] = row
        for c in row.children:
            self._register(c)

    def _forget(self, row: Row) -> None:
        self._rows.pop(row.id, None)
        for c in row.children:
            self._forget(c)

    # --- structure ---

    def row_at(self, index: QModelIndex) -> Row | None:
        return self._rows.get(index.internalId()) if index.isValid() else self.ws.root

    def index_of(self, row: Row, column: int = 0) -> QModelIndex:
        if row is self.ws.root or row.id not in self._rows:
            return QModelIndex()
        return self.createIndex(row.position, column, row.id)

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        above = self.row_at(parent)
        if above is None or not (0 <= row < len(above.children) and 0 <= column < 2):
            return QModelIndex()
        return self.createIndex(row, column, above.children[row].id)

    def parent(self, index: QModelIndex = QModelIndex()) -> QModelIndex:
        row = self.row_at(index) if index.isValid() else None
        return self.index_of(row.parent) if row is not None and row.parent is not None else QModelIndex()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        row = self.row_at(parent)
        return len(row.children) if row is not None and parent.column() <= 0 else 0

    def columnCount(self, _parent: QModelIndex = QModelIndex()) -> int:
        return 2

    def hasChildren(self, parent: QModelIndex = QModelIndex()) -> bool:
        row = self.row_at(parent)
        if row is None:
            return False
        return bool(row.children) or any(self.opens(row, side) for side in (0, 1))

    def opens(self, row: Row, side: int) -> bool:
        """Whether a panel offers to open the row: it has children there, or they have not been read yet."""
        s = self.ws.sides[side]
        if not self.there(row, side):
            return False
        if row.kind == CONTAINER:
            return row.container not in s.errors and (row.container not in s.lists or bool(s.lists[row.container]))
        if row.kind == PLAN:
            data = s.plans.get(row.items[side].id)
            return data is None or data.listing is None or bool(data.listing)
        if row.kind == FOLDER:
            return True
        return False

    def there(self, row: Row, side: int) -> bool:
        """Whether the row is something in that panel's account."""
        return bool(self.ws.sides[side].account) and row.items[side] is not None

    # --- changes ---

    def replace_children(self, parent: Row, children: list[Row]) -> None:
        index = self.index_of(parent)
        if parent.children:
            self.beginRemoveRows(index, 0, len(parent.children) - 1)
            for c in parent.children:
                self._forget(c)
            parent.adopt([])
            self.endRemoveRows()
        if children:
            self.beginInsertRows(index, 0, len(children) - 1)
            parent.adopt(children)
            for c in children:
                self._register(c)
            self.endInsertRows()

    def changed(self, row: Row) -> None:
        """The row's text or colour changed, and perhaps those of the rows it is in."""
        while row is not None and row is not self.ws.root:
            self.dataChanged.emit(self.index_of(row, 0), self.index_of(row, 1))
            row = row.parent

    def all_changed(self) -> None:
        def level(row: Row) -> None:
            if row.children:
                self.dataChanged.emit(self.index_of(row.children[0], 0), self.index_of(row.children[-1], 1))
                for c in row.children:
                    level(c)
        level(self.ws.root)

    # --- what is shown ---

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        row, side = self.row_at(index), index.column()
        if row is None or not index.isValid() or not self.there(row, side):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.text(row, side)
        if role == Qt.ItemDataRole.ForegroundRole:
            return theme.colour(row.state)
        if role == Qt.ItemDataRole.DecorationRole:
            return theme.icon(row.state)
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{self.text(row, side)}\n{self.state_text(row)}"
        return None

    def state_text(self, row: Row) -> str:
        if row.state == State.ONE_SIDE:
            return texts.ONLY_IN.format(self.ws.sides[0 if row.items[0] else 1].account)
        if row.state == State.DIFFERENT and not row.differences:
            return texts.DIFFERENT_INSIDE
        return texts.STATES[row.state.value]

    def path(self, row: Row, side: int) -> str:
        """Where the row is: "Interaction Plans / FR Hotline Voice / Announcer Emergency"."""
        parts = []
        while row is not None and row is not self.ws.root:
            it = row.items[side] or row.items[1 - side]
            parts.insert(0, texts.CONTAINERS[row.container] if row.kind == CONTAINER
                         else it.label or it.name or texts.NO_NAME)
            row = row.parent
        return " / ".join(parts)

    def text(self, row: Row, side: int) -> str:
        s, item = self.ws.sides[side], row.items[side]
        if row.kind == CONTAINER:
            title, key = texts.CONTAINERS[row.container], row.container
            if key in s.errors:
                return f"{title} — {texts.NOT_AVAILABLE}"
            if (side, key) in self.reading:
                return f"{title}   {texts.READING}"
            return f"{title} ({len(s.lists[key])})" if key in s.lists else title
        name = item.label or item.name or texts.NO_NAME
        hint = item.hint
        if row.kind == PLAN:
            if (side, item.id) in self.reading:
                hint = texts.READING
            elif item.id in s.errors:
                hint = texts.NOT_AVAILABLE
            elif item.id in s.plans and (at := s.plans[item.id].read_at):
                hint = texts.SETTINGS_READ.format(date_text(at))
        elif row.kind == APPLET:
            hint = f"({hint})" if hint else ""
        return f"{name}   {hint}" if hint else name


class RowDelegate(QStyledItemDelegate):
    """Keeps a selected row's own colour, which Qt would replace with the selection's."""

    def initStyleOption(self, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        super().initStyleOption(option, index)
        brush = index.data(Qt.ItemDataRole.ForegroundRole)
        if brush is not None:
            option.palette.setColor(QPalette.ColorRole.HighlightedText, brush)


class Pinned(QWidget):
    """The parents of the first row in view, kept at the top while their children scroll (user, 2026-12-21).
    A click selects the parent and goes to it; on its arrow, it closes it."""

    def __init__(self, tree: "PanelTree"):
        super().__init__(tree)  # not the viewport, whose children move when it scrolls
        self.tree = tree
        self.rows: list[Row] = []
        self.hide()

    def show_rows(self, rows: list[Row]) -> None:
        self.rows = rows
        area = self.tree.viewport().geometry()
        self.setGeometry(area.x(), area.y(), area.width(), len(rows) * self.tree.row_height())
        self.setVisible(bool(rows))
        self.raise_()
        self.update()

    def _index(self, row: Row) -> QModelIndex:
        return self.tree.model().index_of(row, self.tree.side)

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter, tree, h = QPainter(self), self.tree, self.tree.row_height()
        painter.fillRect(self.rect(), theme.pinned())
        icon = tree.style().pixelMetric(QStyle.PixelMetric.PM_SmallIconSize)
        for n, row in enumerate(self.rows):
            index = self._index(row)
            line = QRect(0, n * h, self.width(), h)
            if tree.selectionModel().isSelected(index):
                painter.fillRect(line, theme.selection())
            if not (text := index.data()):
                continue
            x = tree.visualRect(index).x()
            option = QStyleOption()
            option.initFrom(self)
            option.rect = QRect(x - tree.indentation(), line.y(), tree.indentation(), h)
            option.state |= QStyle.StateFlag.State_Children | QStyle.StateFlag.State_Open
            tree.style().drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorBranch, option, painter, self)
            theme.icon(row.state).paint(painter, QRect(x + 3, line.y(), icon, h))
            area = line.adjusted(x + icon + 9, 0, -4, 0)
            painter.setPen(theme.colour(row.state))
            painter.drawText(area, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, area.width()))
        painter.setPen(self.palette().color(QPalette.ColorRole.Mid))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        n = int(event.position().y()) // self.tree.row_height()
        if not 0 <= n < len(self.rows):
            return
        index = self._index(self.rows[n])
        x = self.tree.visualRect(index).x()
        self.tree.setCurrentIndex(index)
        if x - self.tree.indentation() <= event.position().x() < x:
            self.tree.collapse(index.siblingAtColumn(0))
        self.tree.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtTop)


class PanelTree(QTreeView):
    def __init__(self, model: PairModel, side: int, parent: QWidget | None = None):
        super().__init__(parent)
        self.side = side
        self.setModel(model)
        self.setItemDelegate(RowDelegate(self))
        self.setColumnHidden(1 - side, True)
        self.setTreePosition(side)
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)  # the same heights in both panels, and fast with thousands of rows
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        # One panel with a horizontal scroll bar would be shorter than the other; long names end in "…".
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlternatingRowColors(True)
        self.used = lambda: None  # called when this panel gets the keyboard
        self.other: PanelTree | None = None  # the other panel's tree, which shares the selection
        # A row's arrow is outside of the area Qt repaints for a change of the row.
        model.dataChanged.connect(lambda *_: self.viewport().update())
        self.pinned = Pinned(self)
        self.verticalScrollBar().valueChanged.connect(lambda _: self.pin())
        self.use_theme()

    def use_theme(self) -> None:
        self.setPalette(theme.with_stripes())

    def blank(self) -> bool:
        """Whether the panel has no account: it then shows nothing at all."""
        return not self.model().ws.sides[self.side].account

    def drawRow(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        if not self.blank():
            super().drawRow(painter, option, index)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self.blank():
            return
        # Qt selects what is under the mouse after it has made the row the current one. The other panel must not
        # scroll to that row in between, and both with it: another row would be under the mouse then.
        self.other.setAutoScroll(False)
        try:
            super().mousePressEvent(event)
        finally:
            self.other.setAutoScroll(True)

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.used()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not event.buttons():  # moving with the button down would select row after row
            super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if not self.blank():
            super().mouseDoubleClickEvent(event)

    # --- parents at the top ---

    def row_height(self) -> int:
        return max(self.rowHeight(self.model().index(0, 0)), 1)

    def parents_above(self) -> list[Row]:
        """The open rows scrolled out of view whose children are the first ones in view, the outermost first."""
        model: PairModel = self.model()
        found: list[Row] = []
        height = self.row_height()
        while True:
            y = len(found) * height
            row = model.row_at(index) if (index := self.indexAt(QPoint(0, y))).isValid() else None
            chain = []
            while row is not None and row is not model.ws.root:
                if chain or (row.expanded and row.children):
                    chain.insert(0, row)
                row = row.parent
            # The row under the pinned ones belongs to another parent: what is pinned is all there is.
            if len(chain) <= len(found) or chain[:len(found)] != found:
                return found
            if self.visualRect(model.index_of(chain[len(found)], self.side)).top() >= y:
                return found
            found.append(chain[len(found)])

    def pin(self) -> None:
        self.pinned.show_rows([] if self.blank() else self.parents_above())

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        # Rows were added, removed, opened or closed, or a pinned one has another text or colour.
        if self.pinned.rows or self.verticalScrollBar().value():
            if ([] if self.blank() else self.parents_above()) != self.pinned.rows or self.pinned.width() != self.viewport().width():
                QTimer.singleShot(0, self.pin)

    def scrollTo(self, index: QModelIndex, hint: Any = QAbstractItemView.ScrollHint.EnsureVisible) -> None:
        """Not under the pinned parents, where the row would be hidden."""
        index = index.siblingAtColumn(self.side)  # the other panel's column is hidden here: it has no place
        super().scrollTo(index, hint)
        for _ in range(4):  # another scroll position may pin other parents
            hidden = len(self.parents_above()) * self.row_height() - self.visualRect(index).top()
            if hidden <= 0:
                return
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - hidden)

    def drawBranches(self, painter: QPainter, rect: QRect, index: QModelIndex) -> None:
        model: PairModel = self.model()
        row = model.row_at(index)
        if row is not None and model.opens(row, self.side):
            super().drawBranches(painter, rect, index)
        elif self.selectionModel().isSelected(index):
            painter.fillRect(rect, self.palette().color(QPalette.ColorRole.Highlight))
