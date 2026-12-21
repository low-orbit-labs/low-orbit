from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from PySide6.QtCore import QObject, QTimer
from ai.llm import LLM
from ai.picked_backend import PickedBackend
from harness.pending_changes import PendingChanges
from harness.sandbox import SandboxPolicy
from harness.sessions import SessionTurn, ToolCallStep
from shell.output import Output
from shell.shell import Shell
from shell.ssh import SshHost

import time

import PySide6.QtCore

import gui.response_blocks
import harness.pending_changes
import harness.sandbox
import harness.transcript

# Tells the assistant how to name the running commands, for the list that their status bar icon opens.
LABELING_INSTRUCTIONS = (
    "You name the shell commands an agent runs, for a list of those running. Given a command, reply with only a short "
    "name for what it does, of one to four words, like Running the tests, with no quotes and no ending punctuation."
)
# Seconds a command may run before it's stopped.
COMMAND_TIMEOUT_SECONDS = 10 * 60
DROPPED = "Its turn was dropped."


# A running command, kept after it ends if it's in the background. turn is the turn its changes count toward. started
# is from time.monotonic and since from time.time_ns. layered is its layer's policy, if it has a layer.
@dataclass
class _CommandRun:
    step: ToolCallStep
    turn: SessionTurn | None
    started: float
    since: int
    layered: SandboxPolicy | None = None
    data: bytes = b""
    # The command the agent waits for has a screen, which answers the terminal queries it makes. One in the scratchpad
    # holds the tab's zsh, to put back when it ends. killed is whether the user killed it.
    screen: object = None
    scratch: bool = False
    tab_shell: object = None
    killed: bool = False
    # A background command's own zsh.
    shell: object = None


# A tab's commands: the one the agent waits for, in the tab's zsh, and those in the background, each in a zsh of its
# own. What a command changes in files counts as its turn's changes.
class CommandRunner(QObject):
    # What's running changed.
    changed = PySide6.QtCore.Signal()
    # A command printed something. Carries its step.
    printed = PySide6.QtCore.Signal(object)
    # A call is done: its step, what the agent is told, and whether it failed.
    call_finished = PySide6.QtCore.Signal(object, str, bool)
    # background_command_finished: a background command ended, given as its step. applied: its layer was
    # applied to the given turn.
    background_command_finished = PySide6.QtCore.Signal(object)
    applied = PySide6.QtCore.Signal(object)
    # A message for the agent, with files, sent when a background command ends.
    told = PySide6.QtCore.Signal(str, list)

    # policy() returns the sandbox's policy as it is now. root is the workspace's folder in the app's data. What's
    # pending of the tab's commands is kept under it, in the session's pending folder, which keep_pending_in sets.
    def __init__(
        self,
        workspace: Path,
        host: SshHost | None,
        policy: Callable[[], SandboxPolicy],
        picked_assistant_backend: PickedBackend,
        root: Path,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._workspace = workspace
        self._host = host
        self._policy = policy
        # Why commands can't be sandboxed, or None if they can. Another machine sandboxes them if it has bubblewrap.
        self.problem: Final = harness.sandbox.find_sandbox_problem() if host is None else host.sandbox
        # Whether /sandbox turned the sandbox off.
        self.unsandboxed = False
        # Gives each command its own layer to write to, applied once the command ends. None where layers can't be used,
        # like when commands can't be sandboxed or the workspace is on another machine.
        self._pending_changes = (
            None
            if self.problem or host is not None or not harness.pending_changes.is_possible(workspace, root)
            else PendingChanges(root)
        )
        self._shell = None
        self._command = None
        # Background commands by name, like bg-1.
        self._background = {}
        self._columns = 80
        self._lines = 24
        self._command_timer = QTimer(self, singleShot=True, interval=COMMAND_TIMEOUT_SECONDS * 1000)
        self._command_timer.timeout.connect(self._time_out)
        self._kill_timer = QTimer(self, interval=100)
        self._kill_timer.timeout.connect(self._kill_again)
        # Names the running commands, one at a time. _labeling is the step being named.
        self.labeler: Final = LLM(picked_assistant_backend, LABELING_INSTRUCTIONS, self)
        self.labeler.answered.connect(self._on_labeler_answered)
        self.labeler.answering_failed.connect(lambda error: setattr(self, "_labeling", None))
        self._labeling = None

    def _on_labeler_answered(self, label: str):
        step, self._labeling = self._labeling, None
        if step is not None:
            step.label = " ".join(label.split()).strip("\"'.")[:40]
            self.changed.emit()
        self.name_running()

    def _on_shell_output(self, data: bytes):
        if self._command is not None:
            self._command.data += data
            self._command.screen.feed(data)  # ty: ignore
            self.printed.emit(self._command.step)

    def _on_shell_exited(self):
        self._shell = None
        if self._command is not None:
            self._end_command(1, "The shell ended.")

    # Commands run in the sandbox unless it can't run, or /sandbox turned it off.
    @property
    def sandboxed(self) -> bool:
        return not self.problem and not self.unsandboxed

    @property
    def running(self) -> list[_CommandRun]:
        running = [run for run in self._background.values() if run.step.code is None]
        return [self._command, *running] if self._command is not None else running

    # Whether a background command is running that will end by itself. A direct command, like a server, may never end.
    @property
    def working(self) -> bool:
        steps = [run.step for run in self._background.values()]
        return any(step.code is None and not step.arguments.get("direct") for step in steps)

    # What a step's command has printed, or None unless it's running or ran in the background.
    def get_output(self, step: ToolCallStep) -> bytes | None:
        runs = [*filter(None, [self._command]), *self._background.values()]
        return next((run.data for run in runs if run.step is step), None)

    # Whether a step is a command in the background that's still running.
    def is_running(self, step: ToolCallStep) -> bool:
        return step.background in self._background and step.code is None

    # From the next command on, what's pending of the tab's commands is kept in folder, a session's pending folder.
    # That command starts where the session's last command ended, with what it exported.
    def keep_pending_in(self, folder: Path):
        if self._pending_changes is not None:
            self._pending_changes.root = folder

    def resize(self, columns: int, lines: int):
        self._columns = max(20, columns)
        self._lines = max(5, lines)
        if self._shell is not None:
            self._shell.resize(self._lines, self._columns)  # ty: ignore

    # Stops the command the agent waits for, and tells the agent why.
    def stop(self, why: str):
        if self._command is not None:
            if self._shell is not None:
                self._shell.kill()  # ty: ignore
            self._end_command(130, why)

    # Ends a command in the background without telling the agent, as when its turn is dropped.
    def drop(self, step: ToolCallStep):
        if self.is_running(step):
            self._end_background(self._background[step.background], 137, DROPPED, now=True)

    def close(self):
        self.end_backgrounds()
        if self._shell is not None:
            self._shell.close()  # ty: ignore

    # Asks the assistant to name the commands running that have no name yet, one after another.
    def name_running(self):
        if self._labeling is not None:
            return
        for run in self.running:
            if not run.step.label:
                self._labeling = run.step
                self.labeler.ask([{"role": "user", "content": run.step.arguments["command"]}])  # ty: ignore
                return

    # Kills a running command by its call's id. The agent is told, and carries on. The kill is repeated until the
    # command ends, because a command that zsh hasn't started yet isn't in the foreground to be killed.
    def kill(self, call: str):
        if (run := self._find_background(call)) is not None:
            self._end_background(run, 137, "The user killed it.")
            return
        if self._command is not None and self._command.step.id == call and self._shell is not None:
            self._command.killed = True
            self._shell.kill()  # ty: ignore
            self._kill_timer.start()

    def run(self, step: ToolCallStep, turn: SessionTurn | None):
        command = step.arguments.get("command")
        if not isinstance(command, str) or not command.strip():
            self.call_finished.emit(step, "It needs a command.", True)
            return
        scratch = step.arguments.get("scratch") is True
        if scratch and (problem := self._find_scratch_problem()):
            self.call_finished.emit(step, problem, True)
            return
        # With layers, each command runs in its own zsh over a fresh layer. Without them, commands share the tab's zsh,
        # until the policy changes or /sandbox turns the sandbox on or off. A command in the scratchpad gets its own
        # zsh either way, and the tab's is set aside until it ends.
        policy, sandboxed = self._policy(), self.sandboxed
        run = _CommandRun(step, turn, time.monotonic(), time.time_ns(), scratch=scratch)
        if scratch:
            run.tab_shell = self._shell
            self._shell = None
        elif self._pending_changes is not None:
            run.layered = self._pending_changes.make_policy(policy if sandboxed else harness.sandbox.unconfine(policy))
        if self._shell is not None and (run.layered is not None or self._shell.started_under != (policy, sandboxed)):  # ty: ignore
            self._shell.close()  # ty: ignore
            self._shell = None
        if self._shell is None:
            self._shell = self._make_shell(harness.sandbox.confine_to_scratch(policy) if scratch else run.layered)
            self._shell.started_under = (policy, sandboxed)  # ty: ignore
            self._shell.output.connect(self._on_shell_output)
            self._shell.command_finished.connect(self._end_command)
            self._shell.exited.connect(self._on_shell_exited)
        self._command = run
        run.screen = Output(self._columns, self._lines, {}, self._shell.write)  # ty: ignore
        self._command_timer.start()
        self.changed.emit()
        self._shell.run(command)  # ty: ignore

    # Starts a command in the background, in its own shell, sandboxed as the tab is now. The call is done at once, and
    # its line's details show what the command prints.
    def run_background(self, step: ToolCallStep, turn: SessionTurn | None):
        command = step.arguments.get("command")
        if not isinstance(command, str) or not command.strip():
            self.call_finished.emit(step, "It needs a command.", True)
            return
        scratch = step.arguments.get("scratch") is True
        if scratch and (problem := self._find_scratch_problem()):
            self.call_finished.emit(step, problem, True)
            return
        name = f"bg-{len(self._background) + 1}"
        # It writes to its own layer, applied as the turn's changes once it ends. A direct command writes straight to
        # the workspace instead, like a server or a watcher whose writes other commands must see at once. A command in
        # the scratchpad needs no layer, since it writes nowhere else.
        policy = self._policy()
        since = time.time_ns()
        layered = None
        if self._pending_changes is not None and not scratch and step.arguments.get("direct") is not True:
            open_policy = policy if self.sandboxed else harness.sandbox.unconfine(policy)
            layered = self._pending_changes.make_policy(open_policy, saves=False)
        background = self._make_shell(harness.sandbox.confine_to_scratch(policy) if scratch else layered)
        step.background = name
        run = _CommandRun(step, turn, time.monotonic(), since, layered, shell=background)
        self._background[name] = run
        background.output.connect(lambda data: self._take_background(run, data))
        background.command_finished.connect(lambda code: self._end_background(run, code))
        background.exited.connect(lambda: self._end_background(run, 1, "The shell ended."))
        background.run(command)
        self.changed.emit()
        told = (
            f"It's running in the background as {name}. Read what it prints with command_output, and stop it with "
            "kill_command."
        )
        self.call_finished.emit(step, told, False)

    def end_backgrounds(self):
        for run in list(self._background.values()):
            self._end_background(run, 137, "The tab closed.", now=True)
        self._background = {}

    # The agent looks at a command in the background, or stops it.
    def look(self, step: ToolCallStep):
        name = step.arguments.get("id")
        found = self._find_background(name) if isinstance(name, str) else None
        if found is None:
            told = f"There's no command in the background called {name}."
            self.call_finished.emit(step, told, True)
            return
        if step.name == "kill_command":
            ended = found.step.code is not None
            self._end_background(found, 137, "The agent killed it.")
            self.call_finished.emit(step, "It had already ended." if ended else "Killed it.", False)
            return
        if found.step.code is None:
            state = "(It's still running.)"
        else:
            note = found.step.note
            state = f"(It ended with exit status {found.step.code}.{' ' + note if note else ''})"
        self.call_finished.emit(step, f"{harness.transcript.make_plain(found.data)}\n\n{state}".strip(), False)

    def _kill_again(self):
        if self._command is not None and self._command.killed and self._shell is not None:
            self._shell.kill()  # ty: ignore
        else:
            self._kill_timer.stop()

    # Why nothing can run in the scratchpad, or "" if it can. There's no scratchpad without the sandbox.
    def _find_scratch_problem(self) -> str:
        if self.problem:
            return f"Nothing can run in the scratchpad: {self.problem}"
        if self._policy().scratch is None:
            return "There's no scratchpad here."
        return ""

    # A zsh for a command, under the given policy, like its layer's or the scratchpad's, or the tab's if None.
    def _make_shell(self, given: SandboxPolicy | None) -> Shell:
        if self._host is not None:
            made = Shell(Path.home(), self, wrap=self._build_remote_program)
        else:
            policy = given or self._policy()
            confined = self.sandboxed or given
            wrap = (lambda program: harness.sandbox.build_command(policy, program)) if confined else None
            made = Shell(self._workspace, self, wrap=wrap)
        made.resize(self._lines, self._columns)
        return made

    def _end_command(self, code: int, note: str = ""):
        run = self._command
        if run is None:
            return
        step = run.step
        self._command = None
        self._command_timer.stop()
        self._kill_timer.stop()
        self.changed.emit()
        step.duration = gui.response_blocks.format_duration(time.monotonic() - run.started)
        step.code = code
        text = harness.transcript.make_plain(run.data)
        if run.killed:
            note = note or "The user killed it."
        content = f"{text}\n\n(Exit status {code}.{' ' + note if note else ''})".strip()
        # What a layered command wrote is applied once its zsh, and all it started, has ended.
        if run.layered is not None:
            if self._shell is not None:
                self._shell.close()  # ty: ignore
                self._shell.deleteLater()  # ty: ignore
                self._shell = None
            if kept := self._apply_layer(run.layered, run.since, run.turn):
                content += f"\n\nThese of its changes weren't kept:\n{kept}"
        if run.scratch:
            if self._shell is not None:
                self._shell.close()  # ty: ignore
                self._shell.deleteLater()  # ty: ignore
            self._shell = run.tab_shell
        # A command that ran doesn't fail its call, whatever its exit status.
        self.call_finished.emit(step, content, False)

    # Applies a command's layer to the workspace, under the policy it ran with. What it changed counts as the turn's
    # changes, like the file tools' changes. Returns the changes that weren't kept, one "path: why" per line, or "".
    def _apply_layer(self, policy: SandboxPolicy, since: int, turn: SessionTurn | None) -> str:
        changed, refused = self._pending_changes.apply_layer(policy, since)
        if turn is not None:
            for path, (before, after) in changed.items():
                harness.transcript.record_change(turn, path, before, after)
        return "\n".join(f"{path}: {why}" for path, why in sorted(refused.items()))

    # The command line that starts zsh in the workspace, on its machine. A shell runs it in place of its own.
    def _build_remote_program(self, program: list[str]) -> list[str]:
        confine = harness.sandbox.build_remote_command(self._policy()) if self.sandboxed else None
        return self._host.build_program(self._workspace, confine)

    def _time_out(self):
        if self._command is not None and self._shell is not None:
            self._shell.kill()  # ty: ignore
            self._end_command(1, f"It ran for {COMMAND_TIMEOUT_SECONDS // 60} minutes, so it was stopped.")

    # Keeps only the last megabyte printed, since a background command can run for long.
    def _take_background(self, run: _CommandRun, data: bytes):
        if run.step.code is None:
            run.data = (run.data + data)[-1_000_000:]
            self.printed.emit(run.step)

    # Ends a background command, whether it ended by itself or is being killed, which closing its shell does. Its layer
    # is applied once the shell is closed: at once if now, like when the tab closes, or else a moment later.
    def _end_background(self, run: _CommandRun, code: int, note: str = "", now: bool = False):
        step = run.step
        if step.code is not None:
            return
        step.code = code
        step.note = note
        step.duration = gui.response_blocks.format_duration(time.monotonic() - run.started)

        def finish():
            run.shell.close()  # ty: ignore
            if run.layered is not None:
                if kept := self._apply_layer(run.layered, run.since, run.turn):
                    step.note = f"{step.note} These of its changes weren't kept:\n{kept}".strip()
                self.applied.emit(run.turn)
            # The agent is told once the command's writes are in the workspace, unless the agent killed it or the
            # result is no longer wanted.
            if note not in ("The agent killed it.", "The tab closed.", DROPPED):
                output = harness.transcript.make_plain(run.data)[-4000:] or "(It printed nothing.)"
                if step.note:
                    output += f"\n\n({step.note})"
                name = step.background
                command = " ".join(step.arguments["command"].split())  # ty: ignore
                self.told.emit(
                    f"(Background) The command {name}, {command}, ended with exit status {code}; what it printed last "
                    "is attached.",
                    [(f"{name} output", output)],
                )

        # Deferred, so the shell isn't closed while it's still reporting its own end.
        if now:
            finish()
        else:
            QTimer.singleShot(0, finish)
        self.background_command_finished.emit(step)
        self.changed.emit()

    # A background command by its name, or by the id of the call that started it, which the status bar uses.
    def _find_background(self, key: str) -> _CommandRun | None:
        return self._background.get(key) or next((r for r in self._background.values() if r.step.id == key), None)
