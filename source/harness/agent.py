import PySide6.QtCore

import ai.llm


# A model that works with tools: asked something, it answers, and while an answer calls tools, it's given their results
# and asked again, until an answer calls none. Whoever runs it runs the tools, on called, and gives their results back.
class Agent(PySide6.QtCore.QObject):
    streamed = PySide6.QtCore.Signal(str)
    # Each answer as it's answered, as answer in ai.backends.router returns it, before its calls, if it has any.
    answered = PySide6.QtCore.Signal(object)
    # The calls of an answer, each as {id, name, arguments}, whose results give takes.
    called = PySide6.QtCore.Signal(object)
    # Once an answer calls no tools.
    finished = PySide6.QtCore.Signal()
    failed = PySide6.QtCore.Signal(str)
    searched = PySide6.QtCore.Signal(str, bool)
    truncated = PySide6.QtCore.Signal()
    tokens_changed = PySide6.QtCore.Signal()
    spent = PySide6.QtCore.Signal(int)

    # Tools are those it may call, as answer in ai.backends.router takes them.
    def __init__(self, choice, instructions, tools, parent=None):
        super().__init__(parent)
        self._llm = ai.llm.LLM(choice, instructions, self, cache=True)
        self._tools = list(tools)
        self._messages = []
        self._instructions = None
        self._search = False
        self._llm.streamed.connect(self.streamed)
        self._llm.replied.connect(self._take)
        self._llm.failed.connect(self.failed)
        self._llm.searched.connect(self.searched)
        self._llm.truncated.connect(self.truncated)
        self._llm.tokens_changed.connect(self.tokens_changed)
        self._llm.spent.connect(self.spent)

    # The conversation so far, with its answers and the results of their calls, as answer takes it.
    @property
    def messages(self):
        return list(self._messages)

    @property
    def tokens(self):
        return self._llm.tokens

    # Starts on messages, which end with the user's, with these instructions, if given, in place of its own.
    def start(self, messages, instructions=None, search=False):
        self._messages = list(messages)
        self._instructions = instructions
        self._search = search
        self._ask()

    # The results of the last answer's calls, each as {id, name, content, failed}, which it goes on with; and after
    # them, the messages the user sent while they ran, if any, as answer takes them.
    def give(self, results, said=()):
        self._messages.append({"role": "tool", "results": list(results)})
        self._messages += said
        self._ask()

    def cancel(self):
        self._llm.cancel()

    def _ask(self):
        self._llm.ask(self._messages, self._instructions, self._search, self._tools)

    def _take(self, reply):
        message = {"role": "assistant", "content": reply["content"], "calls": reply["calls"], "native": reply["native"]}
        self._messages.append(message)
        self.answered.emit(reply)
        if reply["calls"]:
            self.called.emit(reply["calls"])
        else:
            self.finished.emit()
