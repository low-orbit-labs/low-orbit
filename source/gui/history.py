from collections.abc import Callable
from PySide6.QtCore import QObject

import PySide6.QtCore


class History(QObject):
    entries_changed = PySide6.QtCore.Signal()
    position_changed = PySide6.QtCore.Signal()

    # take_back, if given, returns text for Up to bring back before it steps into the entries, like a chat's messages
    # still waiting to be sent, or "" if there's none. With prefix_search, the entries are searched as the text is
    # typed: only those that start with it are listed and stepped through, each once.
    def __init__(
        self,
        parent: QObject | None = None,
        take_back: Callable[[], str] | None = None,
        prefix_search: bool = False,
    ):
        super().__init__(parent)
        self._take_back = take_back
        self._prefix_search = prefix_search
        self._entries = []
        # The text searched for, and the entries found for it: all of them without prefix_search.
        self._typed = ""
        self._found = self._entries
        self._position = 0
        self._draft = ""

    @PySide6.QtCore.Property(list, notify=entries_changed)
    def entries(self) -> list[str]:
        return self._found

    # Whether entries were found for typed text, to list them while typing.
    @PySide6.QtCore.Property(bool, notify=entries_changed)
    def suggesting(self) -> bool:
        return self._typed != "" and len(self._found) > 0

    # Equal to the number of entries when not stepping through them.
    @PySide6.QtCore.Property(int, notify=position_changed)
    def position(self) -> int:
        return self._position

    @PySide6.QtCore.Slot()
    def reset(self):
        self.search("")

    @PySide6.QtCore.Slot(str)
    def search(self, text: str):
        if self._prefix_search:
            self._typed = text
            # The newest copy of each, leaving out the text itself.
            found = [entry for entry in reversed(self._entries) if entry.startswith(text) and entry != text]
            self._found = list(dict.fromkeys(found))[::-1]
        self._position = len(self._found)
        self._draft = ""
        self.entries_changed.emit()
        self.position_changed.emit()

    @PySide6.QtCore.Slot(str, result=str)
    def go_older(self, text: str) -> str:
        if self._take_back is not None and self._position == len(self._found) and (taken := self._take_back()):
            return f"{taken}\n\n{text}" if text else taken
        if self._position == len(self._found):
            self.search(text)
            self._draft = text
        if self._position == 0:
            return text
        self._move(self._position - 1)
        return self._found[self._position]

    @PySide6.QtCore.Slot(str, result=str)
    def go_newer(self, text: str) -> str:
        if self._position == len(self._found):
            return text
        self._move(self._position + 1)
        if self._position == len(self._found):
            return self._draft
        return self._found[self._position]

    @PySide6.QtCore.Slot(int, result=str)
    def pick(self, position: int) -> str:
        entry = self._found[position]
        self.reset()
        return entry

    @PySide6.QtCore.Slot(result=str)
    def cancel(self) -> str:
        draft = self._draft
        self.reset()
        return draft

    def add(self, text: str):
        if not self._entries or self._entries[-1] != text:
            self._entries.append(text)
        self.reset()

    def _move(self, position: int):
        self._position = position
        self.position_changed.emit()
