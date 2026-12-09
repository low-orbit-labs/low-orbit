import PySide6.QtCore

PAGES = {"settings": "Settings", "keybindings": "Keybindings", "ai": "AI Provider"}


class Page(PySide6.QtCore.QObject):
    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind = kind

    @PySide6.QtCore.Property(str, constant=True)
    def name(self):
        return PAGES[self.kind]

    def close(self):
        pass


class Tabs(PySide6.QtCore.QAbstractListModel):
    SESSION = int(PySide6.QtCore.Qt.ItemDataRole.UserRole)
    KIND = SESSION + 1

    emptied = PySide6.QtCore.Signal()

    def __init__(self, new_session, parent=None):
        super().__init__(parent)
        self._new_session = new_session
        self.sessions = []
        self._created = 0
        self.add()

    def roleNames(self):
        return {self.SESSION: b"session", self.KIND: b"kind"}

    def rowCount(self, parent=None):
        return len(self.sessions)

    def data(self, index, role=PySide6.QtCore.Qt.ItemDataRole.DisplayRole):
        session = self.sessions[index.row()]
        if role == self.SESSION:
            return session
        if role == self.KIND:
            return session.kind if isinstance(session, Page) else "session"
        return None

    @PySide6.QtCore.Slot()
    def add(self):
        self._created += 1
        row = len(self.sessions)
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        session = self._new_session(f"Tab {self._created}", self)
        session.ended.connect(lambda: self.close(self.sessions.index(session)))
        self.sessions.append(session)
        self.endInsertRows()

    @PySide6.QtCore.Slot(str, result=int)
    def open_page(self, kind):
        for row, session in enumerate(self.sessions):
            if isinstance(session, Page) and session.kind == kind:
                return row
        row = len(self.sessions)
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        self.sessions.append(Page(kind, self))
        self.endInsertRows()
        return row

    @PySide6.QtCore.Slot(int, int)
    def move(self, row, to):
        if to == row or not 0 <= to < len(self.sessions):
            return
        root = PySide6.QtCore.QModelIndex()
        # Qt counts the destination as the row to land before, with the moved row still in place.
        self.beginMoveRows(root, row, row, root, to + 1 if to > row else to)
        self.sessions.insert(to, self.sessions.pop(row))
        self.endMoveRows()

    @PySide6.QtCore.Slot(int)
    def close(self, row):
        self.beginRemoveRows(PySide6.QtCore.QModelIndex(), row, row)
        session = self.sessions.pop(row)
        self.endRemoveRows()
        session.close()
        session.deleteLater()
        if not self.sessions:
            self.emptied.emit()
