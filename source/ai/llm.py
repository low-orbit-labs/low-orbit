from collections.abc import Sequence
from threading import Thread
from PySide6.QtCore import QObject
from ai.backends.exchange import AIError
from ai.picked_backend import PickedBackend

import dataclasses

import PySide6.QtCore

import ai.backends.router


def strip_fences(text: str) -> str:
    lines = text.strip().splitlines()
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return text.strip()


# A title as the assistant gave it, without the quotes or full stop it may come with.
def clean_title(answer: str) -> str:
    return " ".join(answer.split()).strip("\"'.").strip()[:60]


# All the tokens a conversation has used: those from before it was opened, and those its models have used since.
class TokenUsage(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, models: list, parent: QObject | None = None):
        super().__init__(parent)
        self.total = 0

        def on_model_spent(count: int):
            self.total += count
            self.changed.emit()

        for model in models:
            model.spent.connect(on_model_spent)

    def restore(self, total: int):
        self.total = total


class LLM(QObject):
    answered = PySide6.QtCore.Signal(str)
    # The whole answer, an ai.backends.exchange.ModelReply, tool calls included. Emitted right after answered.
    replied = PySide6.QtCore.Signal(object)
    failed = PySide6.QtCore.Signal(str)
    # A piece of the answer, as it streams in.
    streamed = PySide6.QtCore.Signal(str)
    # The tokens an answer used, when it's answered.
    spent = PySide6.QtCore.Signal(int)
    # A web search started or finished: its query, or "" if that isn't known yet, and whether it has finished.
    searched = PySide6.QtCore.Signal(str, bool)
    # The answer was cut at its length limit. Emitted just before answered.
    truncated = PySide6.QtCore.Signal()
    _finished = PySide6.QtCore.Signal(int, object, bool)
    _streamed = PySide6.QtCore.Signal(int, str)
    _spent = PySide6.QtCore.Signal(int)
    _searched = PySide6.QtCore.Signal(int, str, bool)

    # With cache, Anthropic caches the conversation for the next question. Without thinking, the model thinks as
    # little as it allows.
    def __init__(
        self,
        picked_backend: PickedBackend,
        instructions: str,
        parent: QObject | None = None,
        cache: bool = False,
        thinking: bool = True,
    ):
        super().__init__(parent)
        self.picked_backend = picked_backend
        self._thinking = thinking
        self._instructions = instructions
        self._cache = cache
        self._current = 0
        self._finished.connect(self._on_finished)
        self._streamed.connect(self._on_streamed)
        self._spent.connect(self.spent)
        self._searched.connect(self._on_searched)

    # Messages and tools are as ai.backends.exchange.ModelRequest has them. Instructions, if given, replace the LLM's
    # own.
    def ask(
        self,
        messages: list[dict],
        instructions: str | None = None,
        search_is_allowed: bool = False,
        tools: Sequence[dict] = (),
    ):
        self._current += 1
        number = self._current
        try:
            request = self.picked_backend.prepare_request(thinking=self._thinking)
        except AIError as error:
            self._finished.emit(number, str(error), False)
            return
        request = dataclasses.replace(
            request,
            instructions=instructions or self._instructions,
            messages=list(messages),
            search_is_allowed=search_is_allowed and self.picked_backend.can_search,
            cache=self._cache,
            tools=list(tools),
            stopped=lambda: number != self._current,
            spend=self._spent.emit,
            searched=lambda query, finished: self._searched.emit(number, query, finished),
        )

        def work():
            try:
                reply = ai.backends.router.answer(request, lambda piece: self._streamed.emit(number, piece))
                self._finished.emit(number, reply, True)
            except AIError as error:
                self._finished.emit(number, str(error), False)

        Thread(target=work, daemon=True).start()

    def cancel(self):
        self._current += 1

    @PySide6.QtCore.Slot(int, str)
    def _on_streamed(self, number: int, piece: str):
        if number == self._current:
            self.streamed.emit(piece)

    @PySide6.QtCore.Slot(int, str, bool)
    def _on_searched(self, number: int, query: str, finished: bool):
        if number == self._current:
            self.searched.emit(query, finished)

    @PySide6.QtCore.Slot(int, object, bool)
    def _on_finished(self, number: int, reply, succeeded: bool):
        if number != self._current:
            return
        if succeeded:
            if reply.truncated:
                self.truncated.emit()
            self.answered.emit(reply.content)
            self.replied.emit(reply)
        else:
            self.failed.emit(reply)
