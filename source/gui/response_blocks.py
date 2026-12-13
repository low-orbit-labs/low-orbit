import collections.abc
import html

import PySide6.QtCore


def format_duration(seconds: float) -> str:
    if round(seconds, 1) < 10:
        return f"{seconds:.1f}".removesuffix(".0") + "s"
    if round(seconds) < 60:
        return f"{round(seconds)}s"
    minutes, seconds = divmod(round(seconds), 60)
    if minutes < 60:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


# A notice as rich text that keeps its line breaks and spacing.
def format_notice(text: str) -> str:
    lines = "<br>".join(html.escape(line) for line in text.split("\n"))
    return f'<div style="white-space: pre-wrap">{lines}</div>'


class ResponseBlocks(PySide6.QtCore.QAbstractListModel):
    FIRST_ROLE = int(PySide6.QtCore.Qt.ItemDataRole.UserRole)

    def __init__(self, fields: tuple[str, ...], parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._fields = fields
        self._content = []

    def roleNames(self):
        return {self.FIRST_ROLE + i: field.encode() for i, field in enumerate(self._fields)}

    def rowCount(self, parent: PySide6.QtCore.QModelIndex | PySide6.QtCore.QPersistentModelIndex | None = None) -> int:
        return len(self._content)

    def data(
        self,
        index: PySide6.QtCore.QModelIndex | PySide6.QtCore.QPersistentModelIndex,
        role: int = PySide6.QtCore.Qt.ItemDataRole.DisplayRole,
    ):
        field = self.roleNames().get(role)
        if field is None:
            return None
        return self._content[index.row()][field.decode()]

    def append(self, block: dict):
        row = len(self._content)
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        self._content.append(block)
        self.endInsertRows()

    # Adds a block before the one at row, like a reply above the messages still waiting to be sent.
    def insert(self, row: int, block: dict):
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        self._content.insert(row, block)
        self.endInsertRows()

    # Moves the block at row to before the one at destination, like a waiting message that's sent into a reply.
    def move(self, row: int, destination: int):
        if destination in (row, row + 1):
            return
        self.beginMoveRows(PySide6.QtCore.QModelIndex(), row, row, PySide6.QtCore.QModelIndex(), destination)
        self._content.insert(destination - (destination > row), self._content.pop(row))
        self.endMoveRows()

    def get(self, row: int, field: str):
        return self._content[row][field]

    # Removes every block but those at rows, which keep their order.
    def keep(self, rows: collections.abc.Iterable[int]):
        self.beginResetModel()
        self._content = [self._content[row] for row in rows]
        self.endResetModel()

    def update(self, row: int, field: str, value):
        self._content[row][field] = value
        index = self.index(row)
        self.dataChanged.emit(index, index, [self.FIRST_ROLE + self._fields.index(field)])
