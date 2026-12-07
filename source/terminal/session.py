import PySide6.QtCore

import gui.response_blocks


class Session(PySide6.QtCore.QObject):
    mode_changed = PySide6.QtCore.Signal()
    fill = PySide6.QtCore.Signal(str)

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self._name = name
        self._blocks = gui.response_blocks.ResponseBlocks(("command",), self)
        self._mode = ""
        self._original = None

    @PySide6.QtCore.Property(str, constant=True)
    def name(self):
        return self._name

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def blocks(self):
        return self._blocks

    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode(self):
        return self._mode

    @PySide6.QtCore.Slot()
    def toggle_mode(self):
        self._mode = "AI" if self._mode == "" else ""
        self.mode_changed.emit()

    @PySide6.QtCore.Slot(result=list)
    def status(self):
        return ["📁 ~/Documents/low-orbit", "🌿 trunk", "🐍 3.14"]

    @PySide6.QtCore.Slot(str)
    def submit(self, text):
        def run(command):
            self._blocks.append({"command": command})

        def ask_ai(request):
            return f"Cool response to '{request}'"

        text = text.strip()
        if not text:
            return
        elif self._mode == "AI":
            self._original = text
            self._mode = "Staged"
            self.mode_changed.emit()
            self.fill.emit(ask_ai(text))
        elif self._mode == "Staged":
            self._mode = "AI"
            self.mode_changed.emit()
            run(text)
        else:
            run(text)

    @PySide6.QtCore.Slot()
    def escape(self):
        if self._mode != "Staged":
            return
        self._mode = "AI"
        self.mode_changed.emit()
        self.fill.emit(self._original)
