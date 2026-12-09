import PySide6.QtCore

PAGES = {"settings": "Settings", "keybindings": "Keybindings", "ai": "AI"}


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

    # Targets are what the first tabs open, like the saved chats that were open when the app last quit; with none, it
    # starts with one new tab.
    def __init__(self, new_session, targets=(), parent=None):
        super().__init__(parent)
        self._new_session = new_session
        self.sessions = []
        for row, target in enumerate(targets or [PySide6.QtCore.QUrl()]):
            self.add(row, target)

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

    @PySide6.QtCore.Slot(int, PySide6.QtCore.QUrl, result=int)
    def add(self, row, target):
        # A session that shows what the target opens, like a saved chat, is gone to instead of opened twice.
        for open_row, session in enumerate(self.sessions):
            if not target.isEmpty() and getattr(session, "target", None) == target:
                return open_row
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        session = self._new_session(target, self)
        session.ended.connect(lambda: self.close(self.sessions.index(session)))
        self.sessions.insert(row, session)
        self.endInsertRows()
        return row

    @PySide6.QtCore.Slot(str, int, result=int)
    def open_page(self, kind, row):
        for open_row, session in enumerate(self.sessions):
            if isinstance(session, Page) and session.kind == kind:
                return open_row
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        self.sessions.insert(row, Page(kind, self))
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
