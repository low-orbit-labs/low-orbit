import PySide6.QtCore
import PySide6.QtGui

import ai.backends.exchange
import ai.backends.router
import harness.calls


class Theme(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def color(self, name):
        return PySide6.QtGui.QColor("#808080")

    def ansi(self):
        return [PySide6.QtGui.QColor("#808080")] * 8


class Fonts(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    @property
    def font(self):
        return PySide6.QtGui.QFont("monospace", 11)

    @property
    def prose(self):
        return PySide6.QtGui.QFont("sans", 11)

    @property
    def code(self):
        return PySide6.QtGui.QFont("monospace", 10)


# A scripted model. It gives the answers it's handed, in order, and keeps what it was asked.
class Choice(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, answers, parent=None):
        super().__init__(parent)
        # A list of answers, used in order, or a function of (messages, instructions) for agents that work at once.
        self.answers = answers if callable(answers) else list(answers)
        self.asked = []
        self.instructions = []
        # The checker's answers in order, then allow once they run out, and what the checker was asked.
        self.checks = []
        self.checked = []
        self.model = "scripted"
        self.summary = "scripted"
        self.picked = {}

    def restore(self, picked):
        pass

    def effort_used(self):
        return ""

    def can_search(self):
        return False

    def context(self):
        return None

    # Requests go to the scripted backend, registered below, with this object as the client.
    def prepare(self, thinking=True):
        return ai.backends.exchange.Request("scripted", "the script", self, self.model, "", None)

    def ask(self, request, reply):
        instructions, messages = request.instructions, request.messages
        if instructions == harness.calls.CHECKING:
            self.checked.append(messages)
            answer = self.checks.pop(0) if self.checks else {"content": "allow", "calls": [], "native": None}
        else:
            self.asked.append(messages)
            self.instructions.append(instructions)
            answer = self.answers(messages, instructions) if callable(self.answers) else self.answers.pop(0)
            if answer["content"]:
                reply.take(answer["content"])
            request.spend(answer.get("tokens", 1))
        reply.calls, reply.native = answer["calls"], answer["native"]
        return answer["content"]


class Scripted:
    @staticmethod
    def ask(request, reply):
        return request.client.ask(request, reply)


ai.backends.router.BACKENDS["scripted"] = Scripted
ai.backends.router.SOURCES["scripted"] = "the script"


class Accounts(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, answers):
        super().__init__()
        self.choice = None
        self.answers = answers
        self.auto_compact = True
        self.search = True

    def tab_choice(self, parent, assistant=False, settings=None):
        if assistant:
            self.assistant = Choice([{"content": "A title", "calls": [], "native": None}] * 5, parent)
            return self.assistant
        self.choice = Choice(self.answers, parent)
        return self.choice


class Settings:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)

    def with_overrides(self, path):
        return self


def reply(content, *calls, tokens=1):
    return {"content": content, "calls": list(calls), "native": None, "tokens": tokens}


def call(number, name, **arguments):
    return {"id": f"call_{number}", "name": name, "arguments": arguments}
