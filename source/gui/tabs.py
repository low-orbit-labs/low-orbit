from collections.abc import Callable, Iterable
from typing import Final
from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, QPersistentModelIndex, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from gui.sounds import Sounds

import PySide6.QtCore

# The start page is the app's start view in a tab, for an app whose tabs need a target, like the harness's folder.
PAGE_TITLES = {"settings": "Settings", "keybindings": "Keybindings", "start": "New tab"}


class _Page(QObject):
    def __init__(self, kind: str, parent: QObject | None = None):
        super().__init__(parent)
        self.kind: Final = kind

    @PySide6.QtCore.Property(str, constant=True)
    def name(self) -> str:
        return PAGE_TITLES[self.kind]

    def close(self):
        pass


class Tabs(QAbstractListModel):
    SESSION = int(Qt.ItemDataRole.UserRole)
    KIND = SESSION + 1
    UNSEEN = SESSION + 2

    # targets are what the first tabs open. new_session returns None for a target that makes no tab, and the start page
    # shows instead.
    def __init__(
        self,
        new_session: Callable,
        targets: Iterable[QUrl] = (),
        sounds: Sounds | None = None,
        parent: QObject | None = None,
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

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return len(self.sessions)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        session = self.sessions[index.row()]
        if role == self.SESSION:
            return session
        if role == self.KIND:
            return session.kind if isinstance(session, _Page) else "session"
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

    @PySide6.QtCore.Slot(int, QUrl, result=int)
    def add(self, row: int, target: QUrl, start: bool = True) -> int:
        # If a tab already shows what the target opens, like a saved chat, its row is returned and no second tab opens.
        for open_row, session in enumerate(self.sessions):
            if not target.isEmpty() and getattr(session, "target", None) == target:
                return open_row
        session = self._new_session(target, self)
        if session is None:
            return self.open_page("start", row) if start else -1
        self.beginInsertRows(QModelIndex(), row, row)

        # The tab may be closed already while its session lives on, if the session is kept, like a harness subagent's.
        def on_close_requested():
            if session in self.sessions:
                self.close(self.sessions.index(session))

        # Whether the user can't see a session: it's in another tab, or the app isn't the active one.
        def is_away(other: QObject) -> bool:
            active = Qt.ApplicationState.ApplicationActive
            return self._shown is not other or QGuiApplication.applicationState() != active

        def play(name: str):
            if self._sounds is not None and session in self.sessions:
                self._sounds.play(name)

        # A failure always sounds. Success sounds only while the user is away. In another tab, the status stays on the
        # tab until the user comes back, and a failure stays even if a later command succeeds.
        def on_response_finished(status: int):
            if session in self.sessions and self._shown is not session and self._unseen.get(session, -1) <= 0:
                self._unseen[session] = status
                index = self.index(self.sessions.index(session))
                self.dataChanged.emit(index, index, [self.UNSEEN])
            if status != 0 or is_away(session):
                play("done" if status == 0 else "failed")

        # Work that waits on the user, like a call to allow, sounds unless the user is looking at its tab. A subagent's
        # sounds even in its parent's tab, where only the status bar shows it.
        def on_permission_requested(asking: QObject):
            if is_away(asking):
                play("asking")

        connections = [
            session.close_requested.connect(on_close_requested, Qt.ConnectionType.QueuedConnection),
            session.response_finished.connect(on_response_finished),
        ]
        # Only some sessions wait on the user.
        if hasattr(session, "permission_requested"):
            connections.append(session.permission_requested.connect(on_permission_requested))
        self._connections[session] = connections
        self.sessions.insert(row, session)
        self.endInsertRows()
        return row

    @PySide6.QtCore.Slot(str, int, result=int)
    def open_page(self, kind: str, row: int) -> int:
        for open_row, session in enumerate(self.sessions):
            if isinstance(session, _Page) and session.kind == kind:
                return open_row
        self.beginInsertRows(QModelIndex(), row, row)
        self.sessions.insert(row, _Page(kind, self))
        self.endInsertRows()
        return row

    @PySide6.QtCore.Slot(int, int)
    def move(self, row: int, to: int):
        if to == row or not 0 <= to < len(self.sessions):
            return
        root = QModelIndex()
        # Qt counts the destination as the row to land before, with the moved row still in place.
        self.beginMoveRows(root, row, row, root, to + 1 if to > row else to)
        self.sessions.insert(to, self.sessions.pop(row))
        self.endMoveRows()

    @PySide6.QtCore.Slot(int)
    # A kept session, like a harness subagent's, belongs to another session, so it isn't closed with its tab.
    def close(self, row: int):
        self.beginRemoveRows(QModelIndex(), row, row)
        session = self.sessions.pop(row)
        self.endRemoveRows()
        self._unseen.pop(session, None)
        for connection in self._connections.pop(session, []):
            QObject.disconnect(connection)
        if not getattr(session, "kept", False):
            session.close()
            session.deleteLater()
