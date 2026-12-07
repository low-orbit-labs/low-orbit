import PySide6.QtCore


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
