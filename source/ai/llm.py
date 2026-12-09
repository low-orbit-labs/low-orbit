import threading

import PySide6.QtCore


class AIError(Exception):
    pass


def strip_fences(text):
    lines = text.strip().splitlines()
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return text.strip()


class LLM(PySide6.QtCore.QObject):
    answered = PySide6.QtCore.Signal(str)
    failed = PySide6.QtCore.Signal(str)
    tokens_changed = PySide6.QtCore.Signal()
    _finished = PySide6.QtCore.Signal(int, str, bool)
    _spent = PySide6.QtCore.Signal(int)

    def __init__(self, providers, instructions, parent=None):
        super().__init__(parent)
        self._providers = providers
        self._instructions = instructions
        self._current = 0
        self._tokens = 0
        self._finished.connect(self._finish)
        self._spent.connect(self._add_tokens)

    @property
    def tokens(self):
        return self._tokens

    def ask(self, request):
        self._current += 1
        number = self._current
        try:
            answer = self._providers.prepare()
        except AIError as error:
            self._finished.emit(number, str(error), False)
            return

        def work():
            try:
                self._finished.emit(number, answer(self._instructions, request, self._spent.emit), True)
            except AIError as error:
                self._finished.emit(number, str(error), False)

        threading.Thread(target=work, daemon=True).start()

    def cancel(self):
        self._current += 1

    @PySide6.QtCore.Slot(int)
    def _add_tokens(self, count):
        self._tokens += count
        self.tokens_changed.emit()

    @PySide6.QtCore.Slot(int, str, bool)
    def _finish(self, number, text, succeeded):
        if number != self._current:
            return
        if succeeded:
            self.answered.emit(text)
        else:
            self.failed.emit(text)
