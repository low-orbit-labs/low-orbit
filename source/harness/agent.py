from PySide6.QtCore import QObject
from ai.backends.exchange import ModelReply
from ai.llm import LLM
from ai.picked_backend import PickedBackend

import PySide6.QtCore

import gui.saved_dialogues


# A model in a tool loop: it answers, and while an answer calls tools, it's given their results and asked again. Its
# owner runs the tools when called is emitted, and passes their results to give.
class Agent(QObject):
    streamed = PySide6.QtCore.Signal(str)
    # Each answer's text. It's emitted before called.
    answered = PySide6.QtCore.Signal(str)
    # An answer's calls, each {id, name, arguments}. Their results go to give.
    called = PySide6.QtCore.Signal(object)
    # Once an answer calls no tools.
    finished = PySide6.QtCore.Signal()
    failed = PySide6.QtCore.Signal(str)
    searched = PySide6.QtCore.Signal(str, bool)
    truncated = PySide6.QtCore.Signal()
    spent = PySide6.QtCore.Signal(int)

    # Tools are those it may call, as answer in ai.backends.router takes them.
    def __init__(
        self,
        picked_backend: PickedBackend,
        tools: list[dict],
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._llm = LLM(picked_backend, "", self, cache=True)
        self._tools = list(tools)
        self._messages = []
        self._instructions = ""
        self._search_is_allowed = False
        self._llm.streamed.connect(self.streamed)
        self._llm.answered.connect(self.answered)
        self._llm.replied.connect(self._on_llm_replied)
        self._llm.failed.connect(self.failed)
        self._llm.searched.connect(self.searched)
        self._llm.truncated.connect(self.truncated)
        self._llm.spent.connect(self.spent)

    def _on_llm_replied(self, reply: ModelReply):
        message = {"role": "assistant", "content": reply.content, "calls": reply.calls, "native": reply.native}
        self._messages.append(message)
        if reply.calls:
            self.called.emit(reply.calls)
        else:
            self.finished.emit()

    # The conversation so far, with its answers and the results of their calls, as answer takes it.
    @property
    def messages(self) -> list[dict]:
        return list(self._messages)

    # Starts on messages, which end with the user's, with these instructions. search_is_allowed is whether it may
    # search the web.
    def start(self, messages: list[dict], instructions: str, search_is_allowed: bool):
        self._messages = list(messages)
        self._instructions = instructions
        self._search_is_allowed = search_is_allowed
        self._ask()

    # Goes on with the results of the last answer's calls, each {id, name, content, failed}. said is messages to add
    # after them, like those the user sent while the calls ran.
    def give(self, results: list[dict], said: list[dict]):
        self._messages.append({"role": "tool", "results": list(results)})
        self._messages += said
        self._ask()

    # Takes the attachment kept as file_name out of the messages, so the next requests don't send it. A message left
    # with neither text nor files says so, since a model takes no empty message. The changed messages are new dicts,
    # since a request still on its way reads the old ones.
    def drop_file(self, file_name: str):
        messages = []
        for message in self._messages:
            files = message.get("attachments") or []
            kept = [
                file
                for file in files
                if gui.saved_dialogues.make_file_name(file["mime_type"], file["data"]) != file_name
            ]
            if len(kept) < len(files):
                content = message["content"] or ("" if kept else gui.saved_dialogues.NO_FILES)
                message = message | {"content": content, "attachments": kept}
            messages.append(message)
        self._messages = messages

    def cancel(self):
        self._llm.cancel()

    def _ask(self):
        self._llm.ask(self._messages, self._instructions, self._search_is_allowed, self._tools)
