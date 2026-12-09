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
    # A piece of the answer, as it streams in before it's answered.
    streamed = PySide6.QtCore.Signal(str)
    tokens_changed = PySide6.QtCore.Signal()
    # The tokens an answer used, when it's answered.
    spent = PySide6.QtCore.Signal(int)
    # A web search started or finished, while it answers: its query, or "" if that isn't known yet, and whether it has.
    searched = PySide6.QtCore.Signal(str, bool)
    # The answer stopped at its length limit, just before it's answered.
    truncated = PySide6.QtCore.Signal()
    _finished = PySide6.QtCore.Signal(int, str, bool)
    _streamed = PySide6.QtCore.Signal(int, str)
    _spent = PySide6.QtCore.Signal(int)
    _searched = PySide6.QtCore.Signal(int, str, bool)
    _truncated = PySide6.QtCore.Signal(int)

    # It asks the model of choice, a Choice in providers.py, like a tab's own. One with cache asks about a conversation
    # that goes on, like a chat's, which Anthropic keeps for the next question.
    def __init__(self, choice, instructions, parent=None, cache=False):
        super().__init__(parent)
        self._choice = choice
        self._instructions = instructions
        self._cache = cache
        self._current = 0
        self._tokens = 0
        self._finished.connect(self._finish)
        self._streamed.connect(self._stream)
        self._spent.connect(self._add_tokens)
        self._searched.connect(self._search)
        self._truncated.connect(self._truncate)

    @property
    def tokens(self):
        return self._tokens

    # Messages are the conversation so far, as answer in providers.py takes them. Instructions, if given, are used in
    # place of those the LLM was made with, like a chat's own. With search, the model may search the web, if it can.
    def ask(self, messages, instructions=None, search=False):
        self._current += 1
        number = self._current
        messages = list(messages)
        try:
            answer = self._choice.prepare()
        except AIError as error:
            self._finished.emit(number, str(error), False)
            return
        search = search and self._choice.can_search()

        def work():
            try:
                text = answer(
                    instructions or self._instructions,
                    messages,
                    search,
                    lambda piece: self._streamed.emit(number, piece),
                    lambda: number != self._current,
                    self._spent.emit,
                    lambda query, finished: self._searched.emit(number, query, finished),
                    lambda: self._truncated.emit(number),
                    cache=self._cache,
                )
                self._finished.emit(number, text, True)
            except AIError as error:
                self._finished.emit(number, str(error), False)

        threading.Thread(target=work, daemon=True).start()

    def cancel(self):
        self._current += 1

    @PySide6.QtCore.Slot(int)
    def _add_tokens(self, count):
        self._tokens += count
        self.tokens_changed.emit()
        self.spent.emit(count)

    @PySide6.QtCore.Slot(int, str)
    def _stream(self, number, piece):
        if number == self._current:
            self.streamed.emit(piece)

    @PySide6.QtCore.Slot(int, str, bool)
    def _search(self, number, query, finished):
        if number == self._current:
            self.searched.emit(query, finished)

    @PySide6.QtCore.Slot(int)
    def _truncate(self, number):
        if number == self._current:
            self.truncated.emit()

    @PySide6.QtCore.Slot(int, str, bool)
    def _finish(self, number, text, succeeded):
        if number != self._current:
            return
        if succeeded:
            self.answered.emit(text)
        else:
            self.failed.emit(text)
