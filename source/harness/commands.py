import dataclasses
import pathlib
import time

import PySide6.QtCore

import ai.llm
import gui.response_blocks
import harness.pending
import harness.sandbox
import harness.transcript
import shell.output
import shell.shell

# Tells the assistant how to name the running commands, for the list that their status bar icon opens.
LABELING = (
    "You name the shell commands an agent runs, for a list of those running. Given a command, reply with only a short "
    "name for what it does, of one to four words, like Running the tests, with no quotes and no ending punctuation."
)
# Seconds a command may run before it's stopped.
COMMAND_TIMEOUT = 10 * 60
DROPPED = "Its turn was dropped."


# A running command, kept after it ends if it's in the background. turn is the turn its changes count toward. started
# is from time.monotonic and since from time.time_ns. layered is its layer's policy, if it has a layer.
@dataclasses.dataclass
class Run:
    step: dict
    turn: dict
    started: float
    since: int
    layered: object = None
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
class Commands(PySide6.QtCore.QObject):
    # What's running changed.
    changed = PySide6.QtCore.Signal()
    # A command printed something. Carries its step.
    printed = PySide6.QtCore.Signal(object)
    # A call is done: its step, what the agent is told, why it failed, and its status.
    finished = PySide6.QtCore.Signal(object, str, str, int)
    # ended: a background command ended, given as its step. applied: its layer was applied to the given turn.
    ended = PySide6.QtCore.Signal(object)
    applied = PySide6.QtCore.Signal(object)
    # A message for the agent, with files, sent when a background command ends.
    told = PySide6.QtCore.Signal(str, list)

    # root is the workspace's folder in the app's data. What's pending of the tab's commands is kept under it, in the
    # session's pending folder, which keep_pending_in sets.
    def __init__(self, workspace, host, policy, theme, assistant_choice, root, parent=None):
        super().__init__(parent)
        self._workspace = workspace
        self._host = host
        self._theme = theme
        self.policy = policy
        # Why commands can't be sandboxed, or None if they can. Another machine sandboxes them if it has bubblewrap.
        self.problem = harness.sandbox.available() if host is None else host.sandbox
        # Whether /sandbox turned the sandbox off.
        self.unsandboxed = False
        # Gives each command its own layer to write to, applied once the command ends. None where layers can't be used,
        # like when commands can't be sandboxed or the workspace is on another machine.
        self._pending = (
            None
            if self.problem or host is not None or not harness.pending.possible(workspace, root)
            else harness.pending.Pending(root)
        )
        self._shell = None
        self._command = None
        # Background commands by name, like bg-1.
        self._background = {}
        self._columns = 80
        self._lines = 24
        self._command_timer = PySide6.QtCore.QTimer(self, singleShot=True, interval=COMMAND_TIMEOUT * 1000)
        self._command_timer.timeout.connect(self._time_out)
        self._kill_timer = PySide6.QtCore.QTimer(self, interval=100)
        self._kill_timer.timeout.connect(self._kill_again)
        # Names the running commands, one at a time. _labeling is the step being named.
        self.labeler = ai.llm.LLM(assistant_choice, LABELING, self)
        self.labeler.answered.connect(self._take_label)
        self.labeler.failed.connect(lambda error: setattr(self, "_labeling", None))
        self._labeling = None

    # Commands run in the sandbox unless it can't run, or /sandbox turned it off.
    @property
    def sandboxed(self):
        return not self.problem and not self.unsandboxed

    @property
    def running(self):
        running = [run for run in self._background.values() if run.step.get("code") is None]
        return [self._command, *running] if self._command is not None else running

    # Whether a background command is running that will end by itself. A direct command, like a server, may never end.
    @property
    def working(self):
        steps = [run.step for run in self._background.values()]
        return any(step.get("code") is None and not step["arguments"].get("direct") for step in steps)

    # What a step's command has printed, or None unless it's running or ran in the background.
    def output(self, step):
        runs = [*filter(None, [self._command]), *self._background.values()]
        return next((run.data for run in runs if run.step is step), None)

    # Whether a step is a command in the background that's still running.
    def runs(self, step):
        return step.get("background") in self._background and step.get("code") is None

    # From the next command on, what's pending of the tab's commands is kept in folder, a session's pending folder.
    # That command starts where the session's last command ended, with what it exported.
    def keep_pending_in(self, folder):
        if self._pending is not None:
            self._pending.root = folder

    # The tab's zsh, if it's idle, starts again under the new policy.
    def set_policy(self, policy):
        self.policy = policy
        if self._shell is not None and self._command is None:
            self._shell.close()
            self._shell = None

    def resize(self, columns, lines):
        self._columns = max(20, columns)
        self._lines = max(5, lines)
        if self._shell is not None:
            self._shell.resize(self._lines, self._columns)

    # Stops the command the agent waits for, and tells the agent why.
    def stop(self, why):
        if self._command is not None:
            if self._shell is not None:
                self._shell.kill()
            self._end_command(130, why)

    # Ends a command in the background without telling the agent, as when its turn is dropped.
    def drop(self, step):
        if self.runs(step):
            self._end_background(self._background[step["background"]], 137, DROPPED, now=True)

    def close(self):
        self.end_backgrounds()
        if self._shell is not None:
            self._shell.close()

    # Asks the assistant to name the commands running that have no name yet, one after another.
    def name(self):
        if self._labeling is not None:
            return
        for run in self.running:
            if not run.step.get("label"):
                self._labeling = run.step
                self.labeler.ask([{"role": "user", "content": run.step["arguments"]["command"]}])
                return

    def _take_label(self, label):
        step, self._labeling = self._labeling, None
        if step is not None:
            step["label"] = " ".join(label.split()).strip("\"'.")[:40]
            self.changed.emit()
        self.name()

    # Kills a running command by its call's id. The agent is told, and carries on. The kill is repeated until the
    # command ends, because a command that zsh hasn't started yet isn't in the foreground to be killed.
    def kill(self, call):
        if (run := self._background_run(call)) is not None:
            self._end_background(run, 137, "The user killed it.")
            return
        if self._command is not None and self._command.step["id"] == call and self._shell is not None:
            self._command.killed = True
            self._shell.kill()
            self._kill_timer.start()

    def _kill_again(self):
        if self._command is not None and self._command.killed and self._shell is not None:
            self._shell.kill()
        else:
            self._kill_timer.stop()

    # Why nothing can run in the scratchpad, or "" if it can. There's no scratchpad without the sandbox.
    def _scratch_problem(self):
        if self.problem:
            return f"Nothing can run in the scratchpad: {self.problem}"
        if self.policy.scratch is None:
            return "There's no scratchpad here."
        return ""

    def run(self, step, turn):
        command = step["arguments"].get("command")
        if not isinstance(command, str) or not command.strip():
            self.finished.emit(step, "It needs a command.", "It needs a command.", 1)
            return
        scratch = step["arguments"].get("scratch") is True
        if scratch and (problem := self._scratch_problem()):
            self.finished.emit(step, problem, problem, 1)
            return
        # With layers, each command runs in its own zsh over a fresh layer. Without them, commands share the tab's zsh.
        # A command in the scratchpad gets its own zsh either way, and the tab's is set aside until it ends.
        sandboxed = self.sandboxed
        run = Run(step, turn, time.monotonic(), time.time_ns(), scratch=scratch)
        if scratch:
            run.tab_shell = self._shell
            self._shell = None
        elif self._pending is not None:
            run.layered = self._pending.policy(self.policy if sandboxed else harness.sandbox.unconfined(self.policy))
            if self._shell is not None:
                self._shell.close()
                self._shell = None
        if self._shell is None:
            self._shell = self._new_shell(harness.sandbox.in_scratch(self.policy) if scratch else run.layered)
            self._shell.sandboxed = sandboxed
            self._shell.output.connect(self._take_output)
            self._shell.finished.connect(self._end_command)
            self._shell.exited.connect(self._lose_shell)
        self._command = run
        run.screen = shell.output.Output(
            self._columns, self._lines, shell.output.palette(self._theme), self._shell.write
        )
        self._command_timer.start()
        self.changed.emit()
        self._shell.run(command)

    # A zsh for a command, under the given policy, like its layer's or the scratchpad's, or the tab's if None.
    def _new_shell(self, given):
        if self._host is not None:
            made = shell.shell.Shell(pathlib.Path.home(), self, wrap=self._remote_program)
        else:
            policy = given or self.policy
            confined = self.sandboxed or given
            wrap = (lambda program: harness.sandbox.command(policy, program)) if confined else None
            made = shell.shell.Shell(self._workspace, self, wrap=wrap)
        made.resize(self._lines, self._columns)
        return made

    def _take_output(self, data):
        if self._command is not None:
            self._command.data += data
            self._command.screen.feed(data)
            self.printed.emit(self._command.step)

    def _end_command(self, code, note=""):
        run = self._command
        if run is None:
            return
        step = run.step
        self._command = None
        self._command_timer.stop()
        self._kill_timer.stop()
        self.changed.emit()
        step["duration"] = gui.response_blocks.duration(time.monotonic() - run.started)
        step["code"] = code
        text = harness.transcript.plain(run.data)
        if run.killed:
            note = note or "The user killed it."
        content = f"{text}\n\n(Exit status {code}.{' ' + note if note else ''})".strip()
        # What a layered command wrote is applied once its zsh, and all it started, has ended.
        if run.layered is not None:
            if self._shell is not None:
                self._shell.close()
                self._shell.deleteLater()
                self._shell = None
            if kept := self._apply_layer(run.layered, run.since, run.turn):
                content += f"\n\nThese of its changes weren't kept:\n{kept}"
        if run.scratch:
            if self._shell is not None:
                self._shell.close()
                self._shell.deleteLater()
            self._shell = run.tab_shell
        self.renew()
        self.finished.emit(step, content, "", code if code else 0)

    # Applies a command's layer to the workspace, under the policy it ran with. What it changed counts as the turn's
    # changes, like the file tools' changes. Returns the changes that weren't kept, one "path: why" per line, or "".
    def _apply_layer(self, policy, since, turn):
        changed, refused = self._pending.apply(policy, since)
        if turn is not None:
            for path, (before, after) in changed.items():
                harness.transcript.changed(turn, path, before, after)
        return "\n".join(f"{path}: {why}" for path, why in sorted(refused.items()))

    # The command line that starts zsh in the workspace, on its machine. A shell runs it in place of its own.
    def _remote_program(self, program):
        confine = harness.sandbox.remote_command(self.policy) if self.sandboxed else None
        return self._host.program(self._workspace, confine)

    # Closes an idle shell whose sandboxing no longer matches, like after /sandbox, so the next command starts a new
    # one. A shell that's running a command is closed once the command is done.
    def renew(self):
        if self._shell is not None and self._command is None and self._shell.sandboxed != self.sandboxed:
            self._shell.close()
            self._shell = None

    def _time_out(self):
        if self._command is not None and self._shell is not None:
            self._shell.kill()
            self._end_command(1, f"It ran for {COMMAND_TIMEOUT // 60} minutes, so it was stopped.")

    def _lose_shell(self):
        self._shell = None
        if self._command is not None:
            self._end_command(1, "The shell ended.")

    # Starts a command in the background, in its own shell, sandboxed as the tab is now. The call is done at once, and
    # its line's details show what the command prints.
    def run_background(self, step, turn):
        command = step["arguments"].get("command")
        if not isinstance(command, str) or not command.strip():
            self.finished.emit(step, "It needs a command.", "It needs a command.", 1)
            return
        scratch = step["arguments"].get("scratch") is True
        if scratch and (problem := self._scratch_problem()):
            self.finished.emit(step, problem, problem, 1)
            return
        name = f"bg-{len(self._background) + 1}"
        # It writes to its own layer, applied as the turn's changes once it ends. A direct command writes straight to
        # the workspace instead, like a server or a watcher whose writes other commands must see at once. A command in
        # the scratchpad needs no layer, since it writes nowhere else.
        sandboxed = self.sandboxed
        since = time.time_ns()
        layered = None
        if self._pending is not None and not scratch and step["arguments"].get("direct") is not True:
            open_policy = self.policy if sandboxed else harness.sandbox.unconfined(self.policy)
            layered = self._pending.policy(open_policy, saves=False)
        background = self._new_shell(harness.sandbox.in_scratch(self.policy) if scratch else layered)
        step.update(background=name, code=None)
        run = Run(step, turn, time.monotonic(), since, layered, shell=background)
        self._background[name] = run
        background.output.connect(lambda data: self._take_background(run, data))
        background.finished.connect(lambda code: self._end_background(run, code))
        background.exited.connect(lambda: self._end_background(run, 1, "The shell ended."))
        background.run(command)
        self.changed.emit()
        told = (
            f"It's running in the background as {name}. Read what it prints with command_output, and stop it with "
            "kill_command."
        )
        self.finished.emit(step, told, "", 0)

    # Keeps only the last megabyte printed, since a background command can run for long.
    def _take_background(self, run, data):
        if run.step.get("code") is None:
            run.data = (run.data + data)[-1_000_000:]
            self.printed.emit(run.step)

    # Ends a background command, whether it ended by itself or is being killed, which closing its shell does. Its layer
    # is applied once the shell is closed: at once if now, like when the tab closes, or else a moment later.
    def _end_background(self, run, code, note="", now=False):
        step = run.step
        if step.get("code") is not None:
            return
        step["code"] = code
        step["note"] = note
        step["duration"] = gui.response_blocks.duration(time.monotonic() - run.started)

        def finish():
            run.shell.close()
            if run.layered is not None:
                if kept := self._apply_layer(run.layered, run.since, run.turn):
                    step["note"] = f"{step['note']} These of its changes weren't kept:\n{kept}".strip()
                self.applied.emit(run.turn)
            # The agent is told once the command's writes are in the workspace, unless the agent killed it or the
            # result is no longer wanted.
            if note not in ("The agent killed it.", "The tab closed.", DROPPED):
                output = harness.transcript.plain(run.data)[-4000:] or "(It printed nothing.)"
                if step["note"]:
                    output += f"\n\n({step['note']})"
                name = step["background"]
                command = " ".join(step["arguments"]["command"].split())
                self.told.emit(
                    f"(Background) The command {name}, {command}, ended with exit status {code}; what it printed last "
                    "is attached.",
                    [harness.transcript.text_file(f"{name} output", output)],
                )

        # Deferred, so the shell isn't closed while it's still reporting its own end.
        if now:
            finish()
        else:
            PySide6.QtCore.QTimer.singleShot(0, finish)
        self.ended.emit(step)
        self.changed.emit()

    def end_backgrounds(self):
        for run in list(self._background.values()):
            self._end_background(run, 137, "The tab closed.", now=True)
        self._background = {}

    # A background command by its name, or by the id of the call that started it, which the status bar uses.
    def _background_run(self, key):
        return self._background.get(key) or next((r for r in self._background.values() if r.step["id"] == key), None)

    # The agent looks at a command in the background, or stops it.
    def look(self, step):
        name = step["arguments"].get("id")
        found = self._background_run(name) if isinstance(name, str) else None
        if found is None:
            told = f"There's no command in the background called {name}."
            self.finished.emit(step, told, told, 1)
            return
        if step["name"] == "kill_command":
            ended = found.step.get("code") is not None
            self._end_background(found, 137, "The agent killed it.")
            told = "It had already ended." if ended else "Killed it."
            self.finished.emit(step, told, told, 0)
            return
        if found.step.get("code") is None:
            state = "(It's still running.)"
        else:
            note = found.step["note"]
            state = f"(It ended with exit status {found.step['code']}.{' ' + note if note else ''})"
        text = harness.transcript.plain(found.data)
        self.finished.emit(step, f"{text}\n\n{state}".strip(), "\n".join(text.split("\n")[-40:]), 0)
