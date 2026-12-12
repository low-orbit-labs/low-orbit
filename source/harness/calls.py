import re

import PySide6.QtCore

import ai.llm
import harness.reads
import harness.tools

CHATTING = (
    "This is Chat mode, so nothing is changed and no commands are run. Say what you'd do instead; the user can switch "
    "modes for it."
)
# What a call to sleep is told while something works in the background, which the agent is told of once it ends.
WAITING = (
    "Don't wait for work in the background with sleep: go on with something else, or end your turn. You're told when "
    "it ends."
)


# What the checker is told, to check a command in Auto mode before it runs.
CHECKING = (
    "You check the commands an agent runs for its user, before they run, in a mode where the user isn't asked. Allow "
    "what's reasonable for the work the user asked for, like building, testing, searching, or installing what the "
    "project needs. Turn down anything that could do harm the user wouldn't want: deleting or overwriting more than "
    "the work needs, sending the user's files or secrets over the network, weakening security, running code from "
    "places that can't be trusted, changing things the work isn't about, or leaving things that run later, like "
    "services or scheduled jobs. A command in the sandbox reaches only the folder, where its changes can be undone, "
    "the system's files and the network; be very suspicious of one outside it, which reaches everything the user "
    "can. Reply with only allow, or with deny: and one short sentence saying why, which the agent is told."
)


# Whether a call is a command in the scratchpad, which never asks first nor is checked, and runs in Chat mode too, since
# it can change nothing outside it: where there's no scratchpad, it's turned down.
def in_scratch(step):
    return step["name"] == "run" and (step["arguments"] or {}).get("scratch") is True


# The calls of the agent's answer, as their steps, run one after another: each at once, or once you allow it, or once
# the checker does, by the mode. Run runs a step's call, and finish ends it; describe gives what the checker is asked
# about a command, and working whether something works in the background.
class Calls(PySide6.QtCore.QObject):
    # A step's state changed.
    changed = PySide6.QtCore.Signal(object)
    waiting_changed = PySide6.QtCore.Signal()
    # Every call has run: their results, for the agent.
    done = PySide6.QtCore.Signal(list)

    # Checker gives the model of choice that checks a command, as it's checked.
    def __init__(self, checker, mode, run, describe, working, parent=None):
        super().__init__(parent)
        self.mode = mode
        self._run = run
        self._describe = describe
        self._working = working
        self.batch = []
        self._checker = checker
        # Checks commands in Auto mode, one at a time: the call it's checking.
        self.checker = ai.llm.LLM(checker(), CHECKING, self, thinking=False)
        self.checker.answered.connect(self._take_check)
        self.checker.failed.connect(lambda error: self._take_check(f"It couldn't be checked: {error}", failed=True))
        self._checking = None

    # Whether a call waits to be allowed.
    @property
    def asking(self):
        return any(step["state"] == "asking" for step in self.batch)

    def take(self, steps):
        self.batch += steps
        self.changed.emit(self.batch[-1])
        self._next()

    # A call waiting to be allowed goes ahead if it no longer has to ask.
    def set_mode(self, mode):
        self.mode = mode
        for step in self.batch:
            if step["state"] == "asking" and not self._asks(step):
                step["state"] = "waiting"
                self.changed.emit(step)
                self.waiting_changed.emit()
        self._next()

    # You allowed a call that's asking, or didn't. One that isn't this answer's, like one a saved session was left asking,
    # is ignored.
    def answer(self, step, allowed):
        if step not in self.batch:
            return
        if allowed:
            self._run(step)
        else:
            self.finish(step, "The user didn't allow this. Ask them what to do instead.", "Not allowed", 1)
        # Only once it no longer asks, or the next call to ask wouldn't be told as asking.
        self.waiting_changed.emit()

    # Ends a call with what the agent is told, by its status, as a command's exit status. Output, for one that failed,
    # is why, as its line says it.
    def finish(self, step, content, output, status):
        # A command that ran has its exit status, which doesn't make the call fail; one turned down, or not allowed,
        # does.
        ran = step["name"] == "run" and "code" in step
        step["failed"] = bool(status) and not ran
        step["state"] = "failed" if step["failed"] else "done"
        step["content"] = content
        if step["failed"]:
            step["reason"] = output.strip().split("\n")[0][:200]
        self.changed.emit(step)
        PySide6.QtCore.QTimer.singleShot(0, self._next)

    # Ends the answer's calls, as when its turn ends: those that haven't run fail, told why. Gives them all.
    def stop(self, why):
        self.checker.cancel()
        self._checking = None
        batch, self.batch = self.batch, []
        for step in batch:
            if step["state"] in ("waiting", "asking", "checking"):
                step.update(state="failed", content=why, failed=True, reason="Stopped")
                self.waiting_changed.emit()
                self.changed.emit(step)
        return batch

    def _asks(self, step):
        if step["name"] in harness.tools.UNASKED or in_scratch(step):
            return False
        if step["name"] in harness.tools.EDITING:
            return self.mode == "ask"
        return self.mode not in ("auto", "dangerous")

    # Runs the next call, or asks first; once each has run, their results are given.
    def _next(self):
        # Whether a call is to sleep while something works in the background.
        def sleeps(step):
            command = (step["arguments"] or {}).get("command") if step["name"] == "run" else None
            if not isinstance(command, str) or not re.match(r"\s*sleep\b", command):
                return False
            return self._working()

        for step in self.batch:
            if step["state"] in ("asking", "checking", "running"):
                return
            if step["state"] == "waiting":
                # Waiting for what works in the background with sleep is turned down, without asking, since the agent
                # is told when it ends.
                if sleeps(step):
                    step["state"] = "running"
                    self.finish(step, WAITING, "Not waited: you're told when work in the background ends", 1)
                elif self.mode == "chat" and step["name"] not in harness.tools.UNASKED and not in_scratch(step):
                    step["state"] = "running"
                    self.finish(step, CHATTING, "Not done in Chat mode", 1)
                elif self._asks(step):
                    step["state"] = "asking"
                    self.waiting_changed.emit()
                    self.changed.emit(step)
                # In Auto mode, a command is checked before it runs, unless it only reads, or runs in the scratchpad.
                elif (
                    self.mode == "auto"
                    and step["name"] == "run"
                    and not in_scratch(step)
                    and not harness.reads.cleared((step["arguments"] or {}).get("command"))
                ):
                    step["state"] = "checking"
                    self._checking = step
                    self.checker.choice = self._checker()
                    self.checker.ask([{"role": "user", "content": self._describe(step)}])
                else:
                    self._run(step)
                return
        if self.batch:
            batch, self.batch = self.batch, []
            self.done.emit(
                [
                    {"id": step["id"], "name": step["name"], "content": step["content"], "failed": step["failed"]}
                    for step in batch
                ]
            )

    # A command the checker turned down doesn't run, and the agent is told to do something else, without asking you.
    # One that couldn't be checked asks you, as one does once the mode has it ask.
    def _take_check(self, answer, failed=False):
        step, self._checking = self._checking, None
        if step is None or step["state"] != "checking" or not any(step is other for other in self.batch):
            return
        answer = answer.strip()
        allowed = not failed and answer.lower().startswith("allow")
        why = answer.partition(":")[2].strip() or answer
        if failed or self._asks(step):
            step["state"] = "asking"
            if not allowed:
                step["doubt"] = why
            self.waiting_changed.emit()
            self.changed.emit(step)
        elif allowed or self.mode != "auto":
            self._run(step)
        else:
            self.finish(step, f"The checker didn't allow this command: {why} Do something else instead.", why, 1)
