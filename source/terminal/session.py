import PySide6.QtCore

import gui.response_blocks


class Session(PySide6.QtCore.QObject):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self._name = name
        self._blocks = gui.response_blocks.ResponseBlocks(("command",), self)

    @PySide6.QtCore.Property(str, constant=True)
    def name(self):
        return self._name

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def blocks(self):
        return self._blocks

    @PySide6.QtCore.Slot(result=list)
    def status(self):
        return ["📁 ~/Documents/low-orbit", "🌿 trunk", "🐍 3.14"]

    @PySide6.QtCore.Slot(str)
    def submit(self, text):
        if text.strip():
            self._blocks.append({"command": text})
