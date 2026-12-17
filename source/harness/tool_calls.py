from collections.abc import Callable
from typing import Final
from PySide6.QtCore import QObject, QTimer
from ai.llm import LLM
from ai.picked_backend import PickedBackend
from harness.sessions import ToolCallStep

import re

import PySide6.QtCore

import harness.reads
import harness.tools

CHATTING = (
    "This is Chat mode, so nothing is changed and no commands are run. Say what you'd do instead; the user can switch "
    "modes for it."
)
# The result given to a sleep command while work runs in the background.
WAITING = (
    "Don't wait for work in the background with sleep: go on with something else, or end your turn. You're told when "
    "it ends."
)
# The result given to a command that approves code to run in the user's own shell.
TRUSTING = (
    "Approving code to run in the user's own shell, as direnv allow and mise trust do, is the user's to do. If it's "
    "needed, tell them which file to look over and approve."
)


# The instructions of the checker, which checks a command in Auto mode before it runs.
CHECKING_INSTRUCTIONS = (
    "You check the commands an agent runs for its user, before they run, in a mode where the user isn't asked. Allow "
    "what's reasonable for the work the user asked for, like building, testing, searching, or installing what the "
    "project needs. Turn down anything that could do harm the user wouldn't want: deleting or overwriting more than "
    "the work needs, sending the user's files or secrets over the network, weakening security, running code from "
    "places that can't be trusted, changing things the work isn't about, or leaving things that run later, like "
    "services or scheduled jobs. A command in the sandbox reaches only the folder, where its changes can be undone, "
    "the system's files and the network; be very suspicious of one outside it, which reaches everything the user "
    "can. Reply with only allow, or with deny: and one short sentence saying why, which the agent is told."
)


# Whether a call is a command in the scratchpad. It can change nothing outside the scratchpad, so it's never asked
# about or checked, and it runs in Chat mode too. Without a scratchpad, it's turned down.
def is_in_scratch(step: ToolCallStep) -> bool:
    return step.name == "run" and (step.arguments or {}).get("scratch") is True


# Runs the calls of the agent's answer one after another, as steps. Depending on the mode, a call runs at once, after
# the user allows it, or after the checker does. run(step) runs a call, which ends with finish. describe(step) returns
# what the checker is asked about a command, and working() says whether something runs in the background.
class ToolCalls(QObject):
    # A step's state changed.
    changed = PySide6.QtCore.Signal(object)
    asking_changed = PySide6.QtCore.Signal()
    # A call started waiting for the user to allow it.
    asked = PySide6.QtCore.Signal()
    # Every call has run: their results, for the agent.
    calls_finished = PySide6.QtCore.Signal(list)

    # checker() returns the model that checks commands, and is called again for each check.
    def __init__(
        self,
        checker: Callable[[], PickedBackend],
        mode: str,
        run: Callable[[ToolCallStep], None],
        describe: Callable[[ToolCallStep], str],
        working: Callable[[], bool],
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.mode = mode
        self._run = run
        self._describe = describe
        self._working = working
        self.batch = []
        self._checker = checker
        # Checks commands in Auto mode, one at a time. _checking is the step being checked.
        self.checker: Final = LLM(checker(), CHECKING_INSTRUCTIONS, self, thinking=False)
        self.checker.answered.connect(self._take_check)
        self.checker.answering_failed.connect(
            lambda error: self._take_check(f"It couldn't be checked: {error}", failed=True)
        )
        self._checking = None

    # Whether a call waits for the user to allow it.
    @property
    def asking(self) -> bool:
        return any(step.state == "asking" for step in self.batch)

    def take(self, steps: list[ToolCallStep]):
        self.batch += steps
        self.changed.emit(self.batch[-1])
        self._run_next()

    # A call that was asking goes ahead if the new mode doesn't ask about it.
    def set_mode(self, mode: str):
        self.mode = mode
        for step in self.batch:
            if step.state == "asking" and not self._should_ask(step):
                step.state = "waiting"
                self.changed.emit(step)
                self.asking_changed.emit()
        self._run_next()

    # The user allowed or refused a call that's asking. A step that isn't in the batch, like one a saved session was
    # left asking about, is ignored.
    def answer(self, step: ToolCallStep, allowed: bool):
        if step not in self.batch:
            return
        if allowed:
            self._run(step)
        else:
            self.finish(step, "The user didn't allow this. Ask them what to do instead.", True, "Not allowed")
        self.asking_changed.emit()

    # Ends a call with content, which the agent is told. A failed call shows the reason, or else the content's first
    # line.
    def finish(self, step: ToolCallStep, content: str, failed: bool = False, reason: str = ""):
        step.failed = failed
        step.state = "failed" if failed else "done"
        step.content = content
        if failed:
            step.reason = (reason or content).strip().split("\n")[0][:200]
        self.changed.emit(step)
        QTimer.singleShot(0, self._run_next)

    # Ends the batch, as when the turn ends. Calls that haven't run fail, with why as their content. Returns the batch.
    def stop(self, why: str) -> list[ToolCallStep]:
        self.checker.cancel()
        self._checking = None
        batch, self.batch = self.batch, []
        for step in batch:
            if step.state in ("waiting", "asking", "checking"):
                step.state, step.content, step.failed, step.reason = "failed", why, True, "Stopped"
                self.asking_changed.emit()
                self.changed.emit(step)
        return batch

    def _should_ask(self, step: ToolCallStep) -> bool:
        tool = harness.tools.find_tool(step.name)
        if not tool.asks or is_in_scratch(step):
            return False
        if tool.edits:
            return self.mode == "ask"
        return self.mode not in ("auto", "dangerous")

    # Runs the next call, or asks about it first. Once all have run, emits done with their results.
    def _run_next(self):

        # Whether a call is a sleep command while something runs in the background.
        def is_sleep_command(step: ToolCallStep) -> bool:
            command = (step.arguments or {}).get("command") if step.name == "run" else None
            if not isinstance(command, str) or not re.match(r"\s*sleep\b", command):
                return False
            return self._working()

        # Whether a call approves code to run later in the user's own shell: direnv allow (also called permit and grant),
        # direnv edit, which allows the file it opens, or mise trust.
        def is_trust_command(step: ToolCallStep) -> bool:
            command = (step.arguments or {}).get("command") if step.name == "run" else None
            pattern = r"\b(direnv\s+(allow|permit|grant|edit)|mise\s+trust)\b"
            return isinstance(command, str) and bool(re.search(pattern, command))

        for step in self.batch:
            if step.state in ("asking", "checking", "running"):
                return
            if step.state == "waiting":
                # Sleeping to wait for background work is turned down without asking, since the agent is told when
                # the work ends.
                if is_sleep_command(step):
                    self.finish(step, WAITING, True, "Not waited: you're told when work in the background ends")
                # So is approving code to run in the user's own shell, which is theirs to do, in every mode.
                elif is_trust_command(step):
                    self.finish(step, TRUSTING, True, "Not run: only you approve what your shell runs")
                elif self.mode == "chat" and harness.tools.find_tool(step.name).asks and not is_in_scratch(step):
                    self.finish(step, CHATTING, True, "Not done in Chat mode")
                elif self._should_ask(step):
                    step.state = "asking"
                    self.asking_changed.emit()
                    self.asked.emit()
                    self.changed.emit(step)
                # In Auto mode, a command is checked before it runs, unless it only reads, or runs in the scratchpad.
                elif (
                    self.mode == "auto"
                    and step.name == "run"
                    and not is_in_scratch(step)
                    and not harness.reads.is_cleared((step.arguments or {}).get("command"))
                ):
                    step.state = "checking"
                    self._checking = step
                    self.checker.picked_backend = self._checker()
                    self.checker.ask([{"role": "user", "content": self._describe(step)}])
                else:
                    self._run(step)
                return
        if self.batch:
            batch, self.batch = self.batch, []
            self.calls_finished.emit(
                [{"id": step.id, "name": step.name, "content": step.content, "failed": step.failed} for step in batch]
            )

    # A command the checker turned down doesn't run: the agent is told to do something else, and the user isn't asked.
    # A command that couldn't be checked asks the user, and so does one the mode has since come to ask about.
    def _take_check(self, answer: str, failed: bool = False):
        step, self._checking = self._checking, None
        if step is None or step.state != "checking" or not any(step is other for other in self.batch):
            return
        answer = answer.strip()
        allowed = not failed and answer.lower().startswith("allow")
        why = answer.partition(":")[2].strip() or answer
        if failed or self._should_ask(step):
            step.state = "asking"
            if not allowed:
                step.doubt = why
            self.asking_changed.emit()
            self.asked.emit()
            self.changed.emit(step)
        elif allowed or self.mode != "auto":
            self._run(step)
        else:
            self.finish(step, f"The checker didn't allow this command: {why} Do something else instead.", True, why)
