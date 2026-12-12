import PySide6.QtCore

import ai.llm


# A model in a tool loop: it answers, and while an answer calls tools, it's given their results and asked again. Its
# owner runs the tools when called is emitted, and passes their results to give.
class Agent(ai.llm.LLM):
    # An answer's calls, each {id, name, arguments}. Their results go to give. It's emitted after answered.
    called = PySide6.QtCore.Signal(object)
    # Once an answer calls no tools.
    finished = PySide6.QtCore.Signal()

    # Tools are those it may call, as answer in ai.backends.router takes them.
    def __init__(self, choice, tools, parent=None):
        super().__init__(choice, "", parent, cache=True)
        self._tools = list(tools)
        self._messages = []
        self._told = ""
        self._searches = False
        self.replied.connect(self._take)

    # The conversation so far, with its answers and the results of their calls, as answer takes it.
    @property
    def messages(self):
        return list(self._messages)

    # Starts on messages, which end with the user's, with these instructions. search is whether it may search the web.
    def start(self, messages, instructions, search):
        self._messages = list(messages)
        self._told = instructions
        self._searches = search
        self._ask()

    # Goes on with the results of the last answer's calls, each {id, name, content, failed}. said is messages to add
    # after them, like those the user sent while the calls ran.
    def give(self, results, said):
        self._messages.append({"role": "tool", "results": list(results)})
        self._messages += said
        self._ask()

    def _ask(self):
        self.ask(self._messages, self._told, self._searches, self._tools)

    def _take(self, reply):
        message = {"role": "assistant", "content": reply["content"], "calls": reply["calls"], "native": reply["native"]}
        self._messages.append(message)
        if reply["calls"]:
            self.called.emit(reply["calls"])
        else:
            self.finished.emit()
