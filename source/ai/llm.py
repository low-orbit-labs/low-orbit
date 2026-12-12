import dataclasses
import threading

import PySide6.QtCore

import ai.backends.router


class AIError(Exception):
    pass


def strip_fences(text):
    lines = text.strip().splitlines()
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return text.strip()


# A title as the assistant gave it, without the quotes or full stop it may come with.
def title(answer):
    return " ".join(answer.split()).strip("\"'.").strip()[:60]


# The tokens a conversation used in all: those before it was opened, and those its models, like its LLMs, used since.
class Usage(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, models, parent=None):
        super().__init__(parent)
        self._models = models
        self._before = 0
        for model in models:
            model.tokens_changed.connect(self.changed)

    @property
    def total(self):
        return self._before + sum(model.tokens for model in self._models)

    def restore(self, total):
        self._before += total - self.total


class LLM(PySide6.QtCore.QObject):
    answered = PySide6.QtCore.Signal(str)
    # The whole answer, as answer in ai.backends.router returns it, with the tools it calls, just after it's answered.
    replied = PySide6.QtCore.Signal(object)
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
    _finished = PySide6.QtCore.Signal(int, object, bool)
    _streamed = PySide6.QtCore.Signal(int, str)
    _spent = PySide6.QtCore.Signal(int)
    _searched = PySide6.QtCore.Signal(int, str, bool)
    _truncated = PySide6.QtCore.Signal(int)

    # Asks the model of choice, an ai.backendchoice.Choice. With cache, Anthropic keeps the conversation for the next
    # question; without thinking, it thinks the least the model allows.
    def __init__(self, choice, instructions, parent=None, cache=False, thinking=True):
        super().__init__(parent)
        self.choice = choice
        self._thinking = thinking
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

    # Messages and tools are as ai.backends.exchange.Request has them. Instructions, if given, replace the LLM's own.
    def ask(self, messages, instructions=None, search=False, tools=()):
        self._current += 1
        number = self._current
        try:
            request = self.choice.prepare(thinking=self._thinking)
        except AIError as error:
            self._finished.emit(number, str(error), False)
            return
        request = dataclasses.replace(
            request,
            instructions=instructions or self._instructions,
            messages=list(messages),
            search=search and self.choice.can_search(),
            cache=self._cache,
            tools=list(tools),
            stopped=lambda: number != self._current,
            spend=self._spent.emit,
            searched=lambda query, finished: self._searched.emit(number, query, finished),
            truncated=lambda: self._truncated.emit(number),
        )

        def work():
            try:
                reply = ai.backends.router.answer(request, lambda piece: self._streamed.emit(number, piece))
                self._finished.emit(number, reply, True)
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

    @PySide6.QtCore.Slot(int, object, bool)
    def _finish(self, number, reply, succeeded):
        if number != self._current:
            return
        if succeeded:
            self.answered.emit(reply["content"])
            self.replied.emit(reply)
        else:
            self.failed.emit(reply)
