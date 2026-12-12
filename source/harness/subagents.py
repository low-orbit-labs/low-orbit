import secrets

import PySide6.QtCore

import harness.transcript

# Every tab's subagents, as {key: subagent}, so a tab can open a subagent's transcript by the target subagent:key.
SUBAGENTS = {}


# A tab's subagents. Each is a session of its own, started by a task call, that works in the background.
# new(key, name, quick) makes one.
class Subagents(PySide6.QtCore.QObject):
    # A subagent started, ended, or changed whether it's working or waiting for the user.
    changed = PySide6.QtCore.Signal()
    # A call is done: its step, what the agent is told, why it failed, and its status.
    finished = PySide6.QtCore.Signal(object, str, str, int)
    # A subagent is done: its call's step.
    ended = PySide6.QtCore.Signal(object)
    # A message for the agent, with its attached files, like the reply of a subagent that's done.
    told = PySide6.QtCore.Signal(str, list)

    def __init__(self, new, parent=None):
        super().__init__(parent)
        self._new = new
        # By key: the subagents, the steps of the calls that started them, and the turns their changes count toward.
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

    # The subagent that a step's call started, if it's still working, or None.
    def working_on(self, step):
        key = step.get("subagent")
        return self._subagents[key] if key in self._subagents and not step.get("ended") else None

    # Hands the step's work to a subagent, which starts at once. The call's line opens the subagent's transcript, and
    # the files the subagent changes count as the turn's changes.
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
        # The subagent works in the background: the call is done at once, and the agent is told its reply later.
        self._turns[key] = turn
        subagent.submit(prompt)
        self.changed.emit()
        told = (
            f"A subagent, {name}, is working on it in the background. Go on, or end your turn: you're told "
            "when it's done, with its reply."
        )
        self.finished.emit(step, told, "", 0)

    # A subagent isn't done just because its turn ended: work it left running in the background sets it going again
    # when it reports back. It's done once it has settled.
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

    # Stops the subagent that a step's call started, if it's still working, without telling the agent, as when the
    # agent's turn is dropped. What the subagent changed so far counts as the turn's changes.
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
