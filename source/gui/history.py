import PySide6.QtCore


class History(PySide6.QtCore.QObject):
    entries_changed = PySide6.QtCore.Signal()
    position_changed = PySide6.QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries = []
        self._position = 0
        self._draft = ""

    @PySide6.QtCore.Property(list, notify=entries_changed)
    def entries(self):
        return self._entries

    # Equal to the number of entries when not stepping through them.
    @PySide6.QtCore.Property(int, notify=position_changed)
    def position(self):
        return self._position

    def add(self, text):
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
    def older(self, text):
        if self._position == 0:
            return text
        if self._position == len(self._entries):
            self._draft = text
        self._move(self._position - 1)
        return self._entries[self._position]

    @PySide6.QtCore.Slot(str, result=str)
    def newer(self, text):
        if self._position == len(self._entries):
            return text
        self._move(self._position + 1)
        if self._position == len(self._entries):
            return self._draft
        return self._entries[self._position]

    @PySide6.QtCore.Slot(int, result=str)
    def choose(self, position):
        self._move(position)
        return self._entries[position]

    @PySide6.QtCore.Slot(result=str)
    def cancel(self):
        draft = self._draft
        self.reset()
        return draft

    def _move(self, position):
        self._position = position
        self.position_changed.emit()
