import PySide6.QtCore


def duration(seconds):
    if round(seconds, 1) < 10:
        return f"{seconds:.1f}".removesuffix(".0") + "s"
    if round(seconds) < 60:
        return f"{round(seconds)}s"
    minutes, seconds = divmod(round(seconds), 60)
    if minutes < 60:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


class ResponseBlocks(PySide6.QtCore.QAbstractListModel):
    FIRST_ROLE = int(PySide6.QtCore.Qt.ItemDataRole.UserRole)

    def __init__(self, fields, parent=None):
        super().__init__(parent)
        self._fields = fields
        self._content = []

    def roleNames(self):
        return {self.FIRST_ROLE + i: field.encode() for i, field in enumerate(self._fields)}

    def rowCount(self, parent=None):
        return len(self._content)

    def data(self, index, role=PySide6.QtCore.Qt.ItemDataRole.DisplayRole):
        field = self.roleNames().get(role)
        if field is None:
            return None
        return self._content[index.row()][field.decode()]

    def append(self, block):
        row = len(self._content)
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        self._content.append(block)
        self.endInsertRows()

    def get(self, row, field):
        return self._content[row][field]

    # Removes every block but those at rows, which keep their order.
    def keep(self, rows):
        self.beginResetModel()
        self._content = [self._content[row] for row in rows]
        self.endResetModel()

    def update(self, row, field, value):
        self._content[row][field] = value
        index = self.index(row)
        self.dataChanged.emit(index, index, [self.FIRST_ROLE + self._fields.index(field)])
