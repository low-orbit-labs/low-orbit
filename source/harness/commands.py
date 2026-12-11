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

# What the assistant is told, to name the commands running, as they're listed once their status bar icon is clicked.
LABELING = (
    "You name the shell commands an agent runs, for a list of those running. Given a command, reply with only a short "
    "name for what it does, of one to four words, like Running the tests, with no quotes and no ending punctuation."
)
# A command that runs longer is stopped.
COMMAND_TIMEOUT = 10 * 60
DROPPED = "Its turn was dropped."


# A tab's commands: the one the agent waits for, in the tab's zsh, and those in the background, each in a zsh of its
# own. A command is its call's step, and what it changes in files counts as its turn's changes.
class Commands(PySide6.QtCore.QObject):
    # What's running changed.
    changed = PySide6.QtCore.Signal()
    # A command, as its step, printed something.
    printed = PySide6.QtCore.Signal(object)
    # A call is done: its step, what the agent is told, why it failed, and its status.
    finished = PySide6.QtCore.Signal(object, str, str, int)
    # A command in the background ended, as its step; and its layer was applied, to the turn given.
    ended = PySide6.QtCore.Signal(object)
    applied = PySide6.QtCore.Signal(object)
    # What the agent is to be told, with files, as of a command in the background that ended.
    told = PySide6.QtCore.Signal(str, list)

    # Root is the workspace's folder, where what's pending of the tab's commands is kept, in its session's pending
    # folder, as keep_pending_in says.
    def __init__(self, workspace, host, policy, theme, assistant_choice, root, parent=None):
        super().__init__(parent)
        self._workspace = workspace
        self._host = host
        self._theme = theme
        self.policy = policy
        # Why commands can't be sandboxed, if they can't; on another machine, they are if it has bubblewrap.
        self.problem = harness.sandbox.available() if host is None else host.sandbox
        # Whether /sandbox turned the sandbox off.
        self.unsandboxed = False
        # Where sandboxed commands write, each to a layer of its own that's applied once it ends; None where that can't
        # be, as without a sandbox, or on another machine.
        self._pending = (
            None
            if self.problem or host is not None or not harness.pending.possible(workspace, root)
            else harness.pending.Pending(root)
        )
        self._shell = None
        self._command = None
        # Those in the background, by their names, like bg-1, as their steps.
        self._background = {}
        self._columns = 80
        self._lines = 24
        self._command_timer = PySide6.QtCore.QTimer(self, singleShot=True, interval=COMMAND_TIMEOUT * 1000)
        self._command_timer.timeout.connect(self._time_out)
        self._kill_timer = PySide6.QtCore.QTimer(self, interval=100)
        self._kill_timer.timeout.connect(self._kill_again)
        # Names the commands running, one at a time: the one it's naming.
        self.labeler = ai.llm.LLM(assistant_choice, LABELING, self)
        self.labeler.answered.connect(self._take_label)
        self.labeler.failed.connect(lambda error: setattr(self, "_labeling", None))
        self._labeling = None

    # Commands run in the sandbox unless it can't run, or /sandbox turned it off.
    @property
    def sandboxed(self):
        return not self.problem and not self.unsandboxed

    # The commands running, as their steps.
    @property
    def running(self):
        running = [step for step in self._background.values() if step.get("code") is None]
        return [self._command, *running] if self._command is not None else running

    # Every command that may still print, as its step.
    @property
    def steps(self):
        return [*filter(None, [self._command]), *self._background.values()]

    # Whether something works in the background that ends by itself; a direct command, like a server, may never.
    @property
    def working(self):
        return any(s.get("code") is None and not s["arguments"].get("direct") for s in self._background.values())

    # Whether a step is a command in the background that's still running.
    def runs(self, step):
        return step.get("background") in self._background and step.get("code") is None

    # What's pending of the tab's commands is kept in a session's pending folder from its next command on, which
    # starts where the last command of that session ended, with what it exported.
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

    # Stops the command the agent waits for, which is told why.
    def stop(self, why):
        if self._command is not None:
            if self._shell is not None:
                self._shell.kill()
            self._end_command(130, why)

    # Ends a command in the background without telling the agent, as when its turn is dropped.
    def drop(self, step):
        if self.runs(step):
            self._end_background(step, 137, DROPPED, now=True)

    def close(self):
        self.end_backgrounds()
        if self._shell is not None:
            self._shell.close()

    # Asks the assistant to name the commands running that have no name yet, one after another.
    def name(self):
        if self._labeling is not None:
            return
        for step in self.running:
            if not step.get("label"):
                self._labeling = step
                self.labeler.ask([{"role": "user", "content": step["arguments"]["command"]}])
                return

    def _take_label(self, label):
        step, self._labeling = self._labeling, None
        if step is not None:
            step["label"] = " ".join(label.split()).strip("\"'.")[:40]
            self.changed.emit()
        self.name()

    # Kills a command running, by its call's id; the agent is told, and goes on. It's tried again until the command has
    # ended, since one zsh has only just started, or not yet, isn't in the foreground to kill.
    def kill(self, call):
        if (step := self._background_step(call)) is not None:
            self._end_background(step, 137, "The user killed it.")
            return
        if self._command is not None and self._command["id"] == call and self._shell is not None:
            self._command["killed"] = True
            self._shell.kill()
            self._kill_timer.start()

    def _kill_again(self):
        if self._command is not None and self._command.get("killed") and self._shell is not None:
            self._shell.kill()
        else:
            self._kill_timer.stop()

    # Why nothing can run in the scratchpad now, if it can't: there's none without the sandbox.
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
        # A command runs in a zsh of its own, over a fresh layer; without them, commands share the tab's zsh. One in
        # the scratchpad runs in a zsh of its own either way, and the tab's, if it has one, waits for the next.
        sandboxed = self.sandboxed
        step["since"] = time.time_ns()
        step["layered"] = None
        if scratch:
            step["tab_shell"] = self._shell
            self._shell = None
        elif self._pending is not None:
            step["layered"] = self._pending.policy(
                self.policy if sandboxed else harness.sandbox.unconfined(self.policy)
            )
            if self._shell is not None:
                self._shell.close()
                self._shell = None
        if self._shell is None:
            self._shell = self._new_shell(harness.sandbox.in_scratch(self.policy) if scratch else step["layered"])
            self._shell.sandboxed = sandboxed
            self._shell.output.connect(self._take_output)
            self._shell.finished.connect(self._end_command)
            self._shell.exited.connect(self._lose_shell)
        self._command = step
        step["turn"] = turn
        step["data"] = b""
        step["screen"] = shell.output.Output(
            self._columns, self._lines, shell.output.palette(self._theme), self._shell.write
        )
        step["started"] = time.monotonic()
        self._command_timer.start()
        self.changed.emit()
        self._shell.run(command)

    # A zsh for a command, under the policy given, as its layer's or the scratchpad's, or else the tab's.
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
            self._command["data"] += data
            self._command["screen"].feed(data)
            self.printed.emit(self._command)

    def _end_command(self, code, note=""):
        step = self._command
        if step is None:
            return
        self._command = None
        self._command_timer.stop()
        self._kill_timer.stop()
        self.changed.emit()
        step["duration"] = gui.response_blocks.duration(time.monotonic() - step.pop("started"))
        step["code"] = code
        text = harness.transcript.plain(step.pop("data"))
        # Its screen only answered the terminal queries it made.
        step.pop("screen")
        if step.pop("killed", False):
            note = note or "The user killed it."
        content = f"{text}\n\n(Exit status {code}.{' ' + note if note else ''})".strip()
        since = step.pop("since")
        # What a layered command wrote is applied once its zsh, and all it started, has ended.
        if (layered := step.pop("layered")) is not None:
            if self._shell is not None:
                self._shell.close()
                self._shell.deleteLater()
                self._shell = None
            if kept := self._apply_layer(layered, since, step.pop("turn")):
                content += f"\n\nThese of its changes weren't kept:\n{kept}"
        if "tab_shell" in step:
            if self._shell is not None:
                self._shell.close()
                self._shell.deleteLater()
            self._shell = step.pop("tab_shell")
        self.renew()
        self.finished.emit(step, content, "", code if code else 0)

    # Applies a command's layer to the workspace, under the policy it ran with. What it changed counts as the turn's
    # changes, as the file tools' do. Gives what it changed that wasn't kept, with why, as lines, or "".
    def _apply_layer(self, policy, since, turn):
        changed, refused = self._pending.apply(policy, since)
        if turn is not None:
            for path, (before, after) in changed.items():
                harness.transcript.changed(turn, path, before, after)
        return "\n".join(f"{path}: {why}" for path, why in sorted(refused.items()))

    # The command line for zsh on the workspace's machine, in the workspace, which a shell starts in place of its own.
    def _remote_program(self, program):
        confine = harness.sandbox.remote_command(self.policy) if self.sandboxed else None
        return self._host.program(self._workspace, confine)

    # A shell that's sandboxed, or isn't, as it no longer should be, as after /sandbox, is closed, so the next command
    # starts one that is. One running a command is closed once it's done.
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

    # Starts a command in the background, in a shell of its own, sandboxed as the tab's mode has it now. The call is
    # done at once; its line's details show what the command prints, while they're shown.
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
        # It writes to a layer of its own, applied once it ends, as the turn's changes, unless it's to write to the
        # workspace directly, as a server or a watcher that other commands need to see what it writes at once, or it's
        # in the scratchpad, where it writes nothing else.
        sandboxed = self.sandboxed
        since = time.time_ns()
        layered = None
        if self._pending is not None and not scratch and step["arguments"].get("direct") is not True:
            open_policy = self.policy if sandboxed else harness.sandbox.unconfined(self.policy)
            layered = self._pending.policy(open_policy, saves=False)
        background = self._new_shell(harness.sandbox.in_scratch(self.policy) if scratch else layered)
        step.update(background=name, shell=background, data=b"", started=time.monotonic(), code=None)
        step.update(layered=layered, since=since, turn=turn)
        self._background[name] = step
        background.output.connect(lambda data: self._take_background(step, data))
        background.finished.connect(lambda code: self._end_background(step, code))
        background.exited.connect(lambda: self._end_background(step, 1, "The shell ended."))
        background.run(command)
        self.changed.emit()
        told = (
            f"It's running in the background as {name}. Read what it prints with command_output, and stop it with "
            "kill_command."
        )
        self.finished.emit(step, told, "", 0)

    # What's printed is kept to its last megabyte, and shown, plainly, to its last lines, since it can go on for long.
    def _take_background(self, step, data):
        if step.get("code") is None:
            step["data"] = (step["data"] + data)[-1_000_000:]
            self.printed.emit(step)

    # Ends a command in the background, as when it ended by itself, or was killed, which its shell's closing does. Its
    # layer is applied once it's closed; now, as when the tab closes, or else later.
    def _end_background(self, step, code, note="", now=False):
        if step.get("code") is not None:
            return
        step["code"] = code
        step["note"] = note
        step["duration"] = gui.response_blocks.duration(time.monotonic() - step["started"])
        background = step.pop("shell")
        layered, since, turn = step.pop("layered", None), step.pop("since", None), step.pop("turn", None)

        def finish():
            background.close()
            if layered is not None:
                if kept := self._apply_layer(layered, since, turn):
                    step["note"] = f"{step['note']} These of its changes weren't kept:\n{kept}".strip()
                self.applied.emit(turn)
            # The agent is told once what it wrote is in the workspace, unless it stopped it itself, or it's no longer
            # wanted.
            if note not in ("The agent killed it.", "The tab closed.", DROPPED):
                output = harness.transcript.plain(step["data"])[-4000:] or "(It printed nothing.)"
                if step["note"]:
                    output += f"\n\n({step['note']})"
                name = step["background"]
                command = " ".join(step["arguments"]["command"].split())
                self.told.emit(
                    f"(Background) The command {name}, {command}, ended with exit status {code}; what it printed last "
                    "is attached.",
                    [harness.transcript.text_file(f"{name} output", output)],
                )

        # Later, so the shell isn't closed while it tells of its own end.
        if now:
            finish()
        else:
            PySide6.QtCore.QTimer.singleShot(0, finish)
        self.ended.emit(step)
        self.changed.emit()

    def end_backgrounds(self):
        for step in list(self._background.values()):
            self._end_background(step, 137, "The tab closed.", now=True)
        self._background = {}

    # A command in the background by its name, or by the id of the call that started it, as the status bar has it.
    def _background_step(self, key):
        return self._background.get(key) or next((s for s in self._background.values() if s["id"] == key), None)

    # The agent looks at a command in the background, or stops it.
    def look(self, step):
        name = step["arguments"].get("id")
        found = self._background_step(name) if isinstance(name, str) else None
        if found is None:
            told = f"There's no command in the background called {name}."
            self.finished.emit(step, told, told, 1)
            return
        if step["name"] == "kill_command":
            ended = found.get("code") is not None
            self._end_background(found, 137, "The agent killed it.")
            told = "It had already ended." if ended else "Killed it."
            self.finished.emit(step, told, told, 0)
            return
        if found.get("code") is None:
            state = "(It's still running.)"
        else:
            state = f"(It ended with exit status {found['code']}.{' ' + found['note'] if found['note'] else ''})"
        text = harness.transcript.plain(found["data"])
        self.finished.emit(step, f"{text}\n\n{state}".strip(), "\n".join(text.split("\n")[-40:]), 0)
