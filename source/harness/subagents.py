import secrets

import PySide6.QtCore

import harness.transcript

# The subagents of every tab, by their keys, so a tab can open one's transcript by its target, subagent:key.
SUBAGENTS = {}


# A tab's subagents, each a session of its own that a task call started, which works in the background. New gives one,
# from its key, its name and whether it's to be quick.
class Subagents(PySide6.QtCore.QObject):
    # One started, ended, or changed whether it's working or waiting for you.
    changed = PySide6.QtCore.Signal()
    # A call is done: its step, what the agent is told, why it failed, and its status.
    finished = PySide6.QtCore.Signal(object, str, str, int)
    # A subagent is done, as its call's step.
    ended = PySide6.QtCore.Signal(object)
    # What the agent is to be told, with files, as of a subagent that's done.
    told = PySide6.QtCore.Signal(str, list)

    def __init__(self, new, parent=None):
        super().__init__(parent)
        self._new = new
        # The subagents, the steps of the calls that started them, and the turns their changes count as, by their keys.
        self._subagents = {}
        self._tasks = {}
        self._turns = {}

    @property
    def all(self):
        return list(self._subagents.values())

    @property
    def working(self):
        return [self._subagents[key] for key, step in self._tasks.items() if not step.get("ended")]

    @property
    def busy(self):
        return any(not step.get("ended") for step in self._tasks.values())

    # The subagent still working that a step's call started, if it did.
    def working_on(self, step):
        key = step.get("subagent")
        return self._subagents[key] if key in self._subagents and not step.get("ended") else None

    # Hands the work to a subagent, which starts at once. Its line opens its transcript, and what it changes in files
    # counts as the turn's changes.
    def start(self, step, turn):
        arguments = step["arguments"]
        name, prompt = arguments.get("description"), arguments.get("prompt")
        if not isinstance(name, str) or not isinstance(prompt, str) or not prompt.strip():
            self.finished.emit(step, "It needs a description and a prompt.", "It needs a description and a prompt.", 1)
            return
        key = secrets.token_hex(4)
        name = name.strip() or "Subagent"
        subagent = self._new(key, name, arguments.get("quick") is True)
        self._subagents[key] = subagent
        self._tasks[key] = step
        step["subagent"] = key
        subagent.finished.connect(lambda code: self._end(step, subagent, code))
        subagent.busy_changed.connect(self.changed)
        subagent.waiting_changed.connect(self.changed)
        subagent.subagents_changed.connect(self.changed)
        # It works in the background: the call is done at once, and its reply is told once it has one.
        self._turns[key] = turn
        subagent.submit(prompt)
        self.changed.emit()
        told = (
            f"A subagent, {name}, is working on it in the background. Go on, or end your turn: you're told "
            "when it's done, with its reply."
        )
        self.finished.emit(step, told, "", 0)

    # Not when its turn ends: it goes on once what it left running in the background reports back.
    def _end(self, step, subagent, code):
        if step.get("ended") or not subagent.settled:
            return
        step["ended"] = True
        self._merge(step, subagent)
        reply = subagent.last_output()
        content = reply or subagent.last_error() or "The subagent gave no reply."
        step["reply"] = content
        step["code"] = 1 if code and not reply else 0
        self.ended.emit(step)
        self.changed.emit()
        name = step["arguments"]["description"]
        self.told.emit(
            f"(Background) The subagent {name} is done; its reply is attached.",
            [harness.transcript.text_file(f"{name} (reply)", content)],
        )

    def _merge(self, step, subagent):
        turn = self._turns.pop(step["subagent"])
        for path, change in subagent.changes().items():
            harness.transcript.changed(turn, path, change["before"], change.get("after"))

    def _remove(self, key):
        subagent = self._subagents.pop(key)
        subagent.close()
        subagent.ended.emit()
        SUBAGENTS.pop(key, None)
        return subagent

    # Stops the subagent a step's call started, if it's still working, without telling the agent, as when its turn is
    # dropped. What it changed so far counts as the turn's.
    def drop(self, step):
        if self.working_on(step) is not None:
            step["ended"] = True
            key = step["subagent"]
            del self._tasks[key]
            self._merge(step, self._remove(key))
            self.changed.emit()

    # Stops them all and closes their transcripts, as when the tab closes.
    def close(self):
        for step in self._tasks.values():
            step["ended"] = True
        self._tasks = {}
        self._turns = {}
        for key in list(self._subagents):
            self._remove(key)
        self.changed.emit()
