"""The rows as a Qt model, and the tree view of one panel.

Both panels show the same model, the left one its column 0 and the right one its column 1, and share the
selection: so their rows always line up.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import QAbstractItemModel, QModelIndex, QRect, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QAbstractItemView, QStyledItemDelegate, QStyleOptionViewItem, QTreeView, QWidget

from vccflow.ui import texts, theme
from vccflow.ui.rows import APPLET, CONTAINER, PLAN, Row, State, Workspace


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

    def text(self, row: Row, side: int) -> str:
        s, item = self.ws.sides[side], row.items[side]
        if row.kind == CONTAINER:
            title, key = texts.CONTAINERS[row.container], row.container
            if key in s.errors:
                return f"{title} — {texts.NOT_AVAILABLE}"
            if (side, key) in self.reading:
                return f"{title}   {texts.READING}"
            return f"{title} ({len(s.lists[key])})" if key in s.lists else title
        name = item.name or texts.NO_NAME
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
        self.use_theme()

    def use_theme(self) -> None:
        palette = QPalette()
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            palette.setColor(group, QPalette.ColorRole.Highlight, theme.selection())
        self.setPalette(palette)

    def drawBranches(self, painter: QPainter, rect: QRect, index: QModelIndex) -> None:
        model: PairModel = self.model()
        row = model.row_at(index)
        if row is not None and model.opens(row, self.side):
            super().drawBranches(painter, rect, index)
        elif self.selectionModel().isSelected(index):
            painter.fillRect(rect, self.palette().color(QPalette.ColorRole.Highlight))
