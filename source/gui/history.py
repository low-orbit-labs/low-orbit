from collections.abc import Callable
from PySide6.QtCore import QObject

import PySide6.QtCore


class History(QObject):
    entries_changed = PySide6.QtCore.Signal()
    position_changed = PySide6.QtCore.Signal()

    # take_back, if given, returns text for Up to bring back before it steps into the entries, like a chat's messages
    # still waiting to be sent, or "" if there's none.
    def __init__(
        self,
        parent: QObject | None = None,
        take_back: Callable[[], str] | None = None,
    ):
        super().__init__(parent)
        self._take_back = take_back
        self._entries = []
        self._position = 0
        self._draft = ""

    @PySide6.QtCore.Property(list, notify=entries_changed)
    def entries(self) -> list[str]:
        return self._entries

    # Equal to the number of entries when not stepping through them.
    @PySide6.QtCore.Property(int, notify=position_changed)
    def position(self) -> int:
        return self._position

    def add(self, text: str):
        if not self._entries or self._entries[-1] != text:
            self._entries.append(text)
            self.entries_changed.emit()
        self.reset()

    @PySide6.QtCore.Slot()
    def reset(self):
        self._position = len(self._entries)
        self._draft = ""
        self.position_changed.emit()

    @PySide6.QtCore.Slot(str, result=str)
    def go_older(self, text: str) -> str:
        if self._take_back is not None and self._position == len(self._entries) and (taken := self._take_back()):
            return f"{taken}\n\n{text}" if text else taken
        if self._position == 0:
            return text
        if self._position == len(self._entries):
            self._draft = text
        self._move(self._position - 1)
        return self._entries[self._position]

    @PySide6.QtCore.Slot(str, result=str)
    def go_newer(self, text: str) -> str:
        if self._position == len(self._entries):
            return text
        self._move(self._position + 1)
        if self._position == len(self._entries):
            return self._draft
        return self._entries[self._position]

    @PySide6.QtCore.Slot(int, result=str)
    def pick(self, position: int) -> str:
        entry = self._entries[position]
        self.reset()
        return entry

    @PySide6.QtCore.Slot(result=str)
    def cancel(self) -> str:
        draft = self._draft
        self.reset()
        return draft

    def _move(self, position: int):
        self._position = position
        self.position_changed.emit()
