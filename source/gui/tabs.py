import collections.abc

import PySide6.QtCore
import PySide6.QtGui

import gui.sounds

# The start page is the app's start view in a tab, for an app whose tabs need a target, like the harness's folder.
PAGES = {"settings": "Settings", "keybindings": "Keybindings", "ai": "AI", "start": "New tab"}


class Page(PySide6.QtCore.QObject):
    def __init__(self, kind: str, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self.kind = kind

    @PySide6.QtCore.Property(str, constant=True)
    def name(self) -> str:
        return PAGES[self.kind]

    def close(self):
        pass


class Tabs(PySide6.QtCore.QAbstractListModel):
    SESSION = int(PySide6.QtCore.Qt.ItemDataRole.UserRole)
    KIND = SESSION + 1
    UNSEEN = SESSION + 2

    # targets are what the first tabs open. new_session returns None for a target that makes no tab, and the start page
    # shows instead.
    def __init__(
        self,
        new_session: collections.abc.Callable,
        targets: collections.abc.Iterable[PySide6.QtCore.QUrl] = (),
        sounds: gui.sounds.Sounds | None = None,
        parent: PySide6.QtCore.QObject | None = None,
    ):
        super().__init__(parent)
        self._new_session = new_session
        self._sounds = sounds
        self.sessions = []
        # The shown tab's session, and for each other tab, the exit status of what ended there since it was last shown.
        self._shown = None
        self._unseen = {}
        # Each session's connections, disconnected as its tab closes, since a kept session can open in a tab again.
        self._connections = {}
        for target in targets:
            self.add(len(self.sessions), target, start=False)

    def roleNames(self):
        return {self.SESSION: b"session", self.KIND: b"kind", self.UNSEEN: b"unseen"}

    def rowCount(self, parent: PySide6.QtCore.QModelIndex | PySide6.QtCore.QPersistentModelIndex | None = None) -> int:
        return len(self.sessions)

    def data(
        self,
        index: PySide6.QtCore.QModelIndex | PySide6.QtCore.QPersistentModelIndex,
        role: int = PySide6.QtCore.Qt.ItemDataRole.DisplayRole,
    ):
        session = self.sessions[index.row()]
        if role == self.SESSION:
            return session
        if role == self.KIND:
            return session.kind if isinstance(session, Page) else "session"
        # -1 when nothing has ended unseen.
        if role == self.UNSEEN:
            return self._unseen.get(session, -1)
        return None

    # The window calls this with the shown tab's row whenever that changes. What ended in that tab has now been seen.
    @PySide6.QtCore.Slot(int)
    def show(self, row: int):
        self._shown = self.sessions[row] if 0 <= row < len(self.sessions) else None
        if self._unseen.pop(self._shown, -1) != -1:
            self.dataChanged.emit(self.index(row), self.index(row), [self.UNSEEN])

    @PySide6.QtCore.Slot(int, PySide6.QtCore.QUrl, result=int)
    def add(self, row: int, target: PySide6.QtCore.QUrl, start: bool = True) -> int:
        # If a tab already shows what the target opens, like a saved chat, its row is returned and no second tab opens.
        for open_row, session in enumerate(self.sessions):
            if not target.isEmpty() and getattr(session, "target", None) == target:
                return open_row
        session = self._new_session(target, self)
        if session is None:
            return self.open_page("start", row) if start else -1
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)

        # The tab may be closed already while its session lives on, if the session is kept, like a harness subagent's.
        def on_session_ended():
            if session in self.sessions:
                self.close(self.sessions.index(session))

        # Whether the user can't see a session: it's in another tab, or the app isn't the active one.
        def is_away(other: PySide6.QtCore.QObject) -> bool:
            active = PySide6.QtCore.Qt.ApplicationState.ApplicationActive
            return self._shown is not other or PySide6.QtGui.QGuiApplication.applicationState() != active

        def play(name: str):
            if self._sounds is not None and session in self.sessions:
                self._sounds.play(name)

        # A failure always sounds. Success sounds only while the user is away. In another tab, the status stays on the
        # tab until the user comes back, and a failure stays even if a later command succeeds.
        def on_session_finished(status: int):
            if session in self.sessions and self._shown is not session and self._unseen.get(session, -1) <= 0:
                self._unseen[session] = status
                index = self.index(self.sessions.index(session))
                self.dataChanged.emit(index, index, [self.UNSEEN])
            if status != 0 or is_away(session):
                play("done" if status == 0 else "failed")

        # Work that waits on the user, like a call to allow, sounds unless the user is looking at its tab. A subagent's
        # sounds even in its parent's tab, where only the status bar shows it.
        def on_session_needs_you(asking: PySide6.QtCore.QObject):
            if is_away(asking):
                play("asking")

        connections = [session.ended.connect(on_session_ended), session.finished.connect(on_session_finished)]
        # Only some sessions wait on the user.
        if hasattr(session, "needs_you"):
            connections.append(session.needs_you.connect(on_session_needs_you))
        self._connections[session] = connections
        self.sessions.insert(row, session)
        self.endInsertRows()
        return row

    @PySide6.QtCore.Slot(str, int, result=int)
    def open_page(self, kind: str, row: int) -> int:
        for open_row, session in enumerate(self.sessions):
            if isinstance(session, Page) and session.kind == kind:
                return open_row
        self.beginInsertRows(PySide6.QtCore.QModelIndex(), row, row)
        self.sessions.insert(row, Page(kind, self))
        self.endInsertRows()
        return row

    @PySide6.QtCore.Slot(int, int)
    def move(self, row: int, to: int):
        if to == row or not 0 <= to < len(self.sessions):
            return
        root = PySide6.QtCore.QModelIndex()
        # Qt counts the destination as the row to land before, with the moved row still in place.
        self.beginMoveRows(root, row, row, root, to + 1 if to > row else to)
        self.sessions.insert(to, self.sessions.pop(row))
        self.endMoveRows()

    @PySide6.QtCore.Slot(int)
    # A kept session, like a harness subagent's, belongs to another session, so it isn't closed with its tab.
    def close(self, row: int):
        self.beginRemoveRows(PySide6.QtCore.QModelIndex(), row, row)
        session = self.sessions.pop(row)
        self.endRemoveRows()
        self._unseen.pop(session, None)
        for connection in self._connections.pop(session, []):
            PySide6.QtCore.QObject.disconnect(connection)
        if not getattr(session, "kept", False):
            session.close()
            session.deleteLater()
