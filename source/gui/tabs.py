import PySide6.QtCore
import PySide6.QtGui

# The start page is the app's start view in a tab, for an app whose tabs need a target, like the harness's folder.
PAGES = {"settings": "Settings", "keybindings": "Keybindings", "ai": "AI", "start": "New tab"}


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
    UNSEEN = SESSION + 2

    # Targets are what the first tabs open. New session gives None for a target that makes no tab, which shows the start
    # page instead.
    def __init__(self, new_session, targets=(), sounds=None, parent=None):
        super().__init__(parent)
        self._new_session = new_session
        self._sounds = sounds
        self.sessions = []
        # The session of the tab that shows, and the exit status of what ended in each other tab since it last did.
        self._shown = None
        self._unseen = {}
        # Each session's connections, undone as its tab closes, since a kept session can be opened in a tab again.
        self._connections = {}
        for target in targets:
            self.add(len(self.sessions), target, start=False)

    def roleNames(self):
        return {self.SESSION: b"session", self.KIND: b"kind", self.UNSEEN: b"unseen"}

    def rowCount(self, parent=None):
        return len(self.sessions)

    def data(self, index, role=PySide6.QtCore.Qt.ItemDataRole.DisplayRole):
        session = self.sessions[index.row()]
        if role == self.SESSION:
            return session
        if role == self.KIND:
            return session.kind if isinstance(session, Page) else "session"
        # -1 for nothing.
        if role == self.UNSEEN:
            return self._unseen.get(session, -1)
        return None

    # The window says which tab shows, by its row, whenever that changes. What ended there has now been seen.
    @PySide6.QtCore.Slot(int)
    def show(self, row):
        self._shown = self.sessions[row] if 0 <= row < len(self.sessions) else None
        if self._unseen.pop(self._shown, -1) != -1:
            self.dataChanged.emit(self.index(row), self.index(row), [self.UNSEEN])

    @PySide6.QtCore.Slot(int, PySide6.QtCore.QUrl, result=int)
    def add(self, row, target, start=True):
        # A session that shows what the target opens, like a saved chat, is gone to instead of opened twice.
        for open_row, session in enumerate(self.sessions):
            if not target.isEmpty() and getattr(session, "target", None) == target:
                return open_row
        session = self._new_session(target, self)
        if session is None:
            return self.open_page("start", row) if start else -1
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)

        # Unless its tab was closed already, as a session that's kept, like a harness subagent's, can be.
        def ended():
            if session in self.sessions:
                self.close(self.sessions.index(session))

        # Whether you're not there to see a session: it's in another tab, or the window is behind another.
        def away(other):
            active = PySide6.QtCore.Qt.ApplicationState.ApplicationActive
            return self._shown is not other or PySide6.QtGui.QGuiApplication.applicationState() != active

        def play(name):
            if self._sounds is not None and session in self.sessions:
                self._sounds.play(name)

        # A failure sounds wherever it is; what's done sounds only while you're away. In another tab, its status stays
        # on the tab until you come back, and a failure stays even if a later command succeeds.
        def finished(status):
            if session in self.sessions and self._shown is not session and self._unseen.get(session, -1) <= 0:
                self._unseen[session] = status
                index = self.index(self.sessions.index(session))
                self.dataChanged.emit(index, index, [self.UNSEEN])
            if status != 0 or away(session):
                play("done" if status == 0 else "failed")

        # Work that waits on you, like a call to allow, sounds unless it's in the tab you're looking at. A subagent's
        # sounds in its parent's tab too, whose status bar is all that shows it.
        def needs_you(asking):
            if away(asking):
                play("asking")

        connections = [session.ended.connect(ended)]
        # Only sessions that run commands, like the terminal's, say when one ends, and only some wait on you.
        if hasattr(session, "finished"):
            connections.append(session.finished.connect(finished))
        if hasattr(session, "needs_you"):
            connections.append(session.needs_you.connect(needs_you))
        self._connections[session] = connections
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
    # A session that's kept, like a harness subagent's, which another owns, isn't closed with its tab.
    def close(self, row):
        self.beginRemoveRows(PySide6.QtCore.QModelIndex(), row, row)
        session = self.sessions.pop(row)
        self.endRemoveRows()
        self._unseen.pop(session, None)
        for connection in self._connections.pop(session, []):
            PySide6.QtCore.QObject.disconnect(connection)
        if not getattr(session, "kept", False):
            session.close()
            session.deleteLater()
