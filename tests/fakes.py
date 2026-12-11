import PySide6.QtCore
import PySide6.QtGui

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


# A model that gives the answers it's given, in order, and keeps what it was asked.
class Choice(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, answers, parent=None):
        super().__init__(parent)
        # A list, given in order, or a function of what it's asked and told, for agents that work at once.
        self.answers = answers if callable(answers) else list(answers)
        self.asked = []
        self.instructions = []
        # What the checker is answered, in order, allow once there are none, and what it was asked, apart from the rest.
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

    def prepare(self, thinking=True):
        def answer(instructions, messages, search, show, stopped, spend, searched, truncated, cache=False, tools=()):
            if instructions == harness.calls.CHECKING:
                self.checked.append(messages)
                return self.checks.pop(0) if self.checks else {"content": "allow", "calls": [], "native": None}
            self.asked.append(messages)
            self.instructions.append(instructions)
            reply = self.answers(messages, instructions) if callable(self.answers) else self.answers.pop(0)
            if reply["content"]:
                show(reply["content"])
            spend(reply.get("tokens", 1))
            return {key: value for key, value in reply.items() if key != "tokens"}

        return answer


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
