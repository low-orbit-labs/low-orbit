import PySide6.QtCore


class Tabs(PySide6.QtCore.QAbstractListModel):
    SESSION = int(PySide6.QtCore.Qt.ItemDataRole.UserRole)

    emptied = PySide6.QtCore.Signal()

    def __init__(self, session_class, parent=None):
        super().__init__(parent)
        self._session_class = session_class
        self.sessions = []
        self._created = 0
        self.add()

    def roleNames(self):
        return {self.SESSION: b"session"}

    def rowCount(self, parent=None):
        return len(self.sessions)

    def data(self, index, role=PySide6.QtCore.Qt.ItemDataRole.DisplayRole):
        if role == self.SESSION:
            return self.sessions[index.row()]
        return None

    @PySide6.QtCore.Slot()
    def add(self):
        self._created += 1
        row = len(self.sessions)
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        session = self._session_class(f"Tab {self._created}", self)
        session.ended.connect(lambda: self.close(self.sessions.index(session)))
        self.sessions.append(session)
        self.endInsertRows()

    @PySide6.QtCore.Slot(int)
    def close(self, row):
        self.beginRemoveRows(PySide6.QtCore.QModelIndex(), row, row)
        session = self.sessions.pop(row)
        self.endRemoveRows()
        session.close()
        session.deleteLater()
        if not self.sessions:
            self.emptied.emit()
