from PySide6.QtCore import QObject
from PySide6.QtGui import QColor, QFont
from ai.backends.exchange import ModelRequest

import PySide6.QtCore

import ai.backends.router
import gui.settings
import harness.tool_calls


class Theme(QObject):
    changed = PySide6.QtCore.Signal()

    @property
    def ansi(self):
        return [QColor("#808080")] * 8

    def get_color(self, name):
        return QColor("#808080")


class Fonts(QObject):
    changed = PySide6.QtCore.Signal()

    @property
    def font(self):
        return QFont("monospace", 11)

    @property
    def prose(self):
        return QFont("sans", 11)

    @property
    def code(self):
        return QFont("monospace", 10)


# A scripted model. It gives the answers it's handed, in order, and keeps what it was asked.
class PickedBackend(QObject):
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

    @property
    def effort_used(self):
        return ""

    @property
    def can_search(self):
        return False

    @property
    def context(self):
        return None

    # Requests go to the scripted backend, registered below, with this object as the client.
    def prepare_request(self, thinking=True):
        return ModelRequest("scripted", "the script", self, self.model, "", None)

    def ask(self, request, reply):
        instructions, messages = request.instructions, request.messages
        if instructions == harness.tool_calls.CHECKING_INSTRUCTIONS:
            self.checked.append(messages)
            answer = self.checks.pop(0) if self.checks else {"content": "allow", "calls": [], "native": None}
            reply.take(answer["content"])
        else:
            self.asked.append(messages)
            self.instructions.append(instructions)
            answer = self.answers(messages, instructions) if callable(self.answers) else self.answers.pop(0)
            if answer["content"]:
                reply.take(answer["content"])
            request.tokens_used(answer.get("tokens", 1))
        reply.calls, reply.native = answer["calls"], answer["native"]


class Scripted:
    @staticmethod
    def ask(request, reply):
        request.client.ask(request, reply)


ai.backends.router.BACKENDS["scripted"] = Scripted
ai.backends.router.PROVIDER_COMPANIES["scripted"] = "the script"


class BackendAccounts(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, answers):
        super().__init__()
        self.picked_backend = None
        self.answers = answers
        self.auto_compact = True
        self.context_tokens = 0
        self.search_is_allowed = True

    def make_tab_picked_backend(self, parent, assistant=False, settings=None):
        if assistant:
            self.assistant = PickedBackend([{"content": "A title", "calls": [], "native": None}] * 5, parent)
            return self.assistant
        self.picked_backend = PickedBackend(self.answers, parent)
        return self.picked_backend


class Settings:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)

    # Real settings over these, in a file or only in memory, like a workspace's or a session's own.
    def override_with(self, path):
        return gui.settings.Settings(path, "test", self)


def make_reply(content, *calls, tokens=1):
    return {"content": content, "calls": list(calls), "native": None, "tokens": tokens}


def make_call(number, name, **arguments):
    return {"id": f"call_{number}", "name": name, "arguments": arguments}
