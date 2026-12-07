import PySide6.QtCore

import ai.llm
import gui.response_blocks
import terminal.settings

INSTRUCTIONS = (
    "You turn a request into one shell command for zsh on Linux. "
    "Reply with only the command: no explanation, no comments and no code fences."
)


class Session(PySide6.QtCore.QObject):
    mode_changed = PySide6.QtCore.Signal()
    fill = PySide6.QtCore.Signal(str)

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self._name = name
        self._blocks = gui.response_blocks.ResponseBlocks(("command",), self)
        self._mode = ""
        self._original = None
        key = terminal.settings.load().get("anthropic_api_key")
        self._llm = ai.llm.LLM(key, INSTRUCTIONS, self)
        self._llm.answered.connect(self._show_answer)
        self._llm.failed.connect(self._show_failure)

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
        self._llm.cancel()
        self._mode = "AI" if self._mode == "" else ""
        self.mode_changed.emit()

    @PySide6.QtCore.Slot(result=list)
    def status(self):
        return ["📁 ~/Documents/low-orbit", "🌿 trunk", "🐍 3.14"]

    @PySide6.QtCore.Slot(str)
    def submit(self, text):
        def run(command):
            self._blocks.append({"command": command})

        text = text.strip()
        if not text:
            return
        elif self._mode == "Thinking":
            self.fill.emit(text)
        elif self._mode == "AI":
            self._original = text
            self._mode = "Thinking"
            self.mode_changed.emit()
            self.fill.emit(text)
            self._llm.ask(text)
        elif self._mode == "Staged":
            self._mode = "AI"
            self.mode_changed.emit()
            run(text)
        else:
            run(text)

    @PySide6.QtCore.Slot()
    def escape(self):
        if self._mode not in ("Thinking", "Staged"):
            return
        self._llm.cancel()
        self._mode = "AI"
        self.mode_changed.emit()
        self.fill.emit(self._original)

    def _show_answer(self, suggestion):
        self._mode = "Staged"
        self.mode_changed.emit()
        self.fill.emit(ai.llm.strip_fences(suggestion))

    def _show_failure(self, message):
        self._mode = "AI"
        self.mode_changed.emit()
        self.fill.emit(self._original)
        self._blocks.append({"command": message})
