import collections
import html
import os
import pathlib
import platform
import shlex
import time
import urllib.parse

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQuick

import ai.llm
import gui.code
import gui.history
import gui.response_blocks
import gui.status
import shell.output
import shell.shell
import shell.ssh
import terminal.completer
import terminal.highlighter
import terminal.keys
import terminal.status

# The terminal's own meta-commands, besides those every app has.
COMMANDS = {
    "cat": ("/cat <file>", "Show a file, colored by its language"),
    "editor": ("/editor [path]", "Open this folder, or a file or folder in it, in your editor"),
    "harness": ("/harness [folder]", "Open the harness on this folder, or a folder in it"),
    "ssh": ("/ssh", "Go on in another machine's shell: one logged in to, or a new connection"),
}
# The most bytes of a file that /cat shows.
CAT_LIMIT = 250_000


def block(command="", output="", status=0, duration=""):
    return {"command": command, "output": output, "status": status, "duration": duration}


class Session(PySide6.QtCore.QObject):
    mode_changed = PySide6.QtCore.Signal()
    fill = PySide6.QtCore.Signal(str)
    ended = PySide6.QtCore.Signal()
    running_changed = PySide6.QtCore.Signal()
    busy_changed = PySide6.QtCore.Signal()
    interactive_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    # Opens a status bar popup, by its action, like /ssh's connections.
    popup = PySide6.QtCore.Signal(str, str)
    # A command's exit status when it ends, unless it ended as a program you work in, like python or vim.
    finished = PySide6.QtCore.Signal(int)

    def __init__(self, directory, apps, theme, providers, parent=None):
        super().__init__(parent)
        self._apps = apps
        # The tab is named for the shell's folder until /rename gives it a name.
        self._folder = directory
        # The machine the shell is on, by /ssh, as user@host, or "" for this one; the folder it started in there, its
        # home; and the arguments /ssh logged in with, which new tabs opened from this one log in with too.
        self._remote = ""
        self._remote_home = None
        self._ssh = None
        # The file that holds the password a login was given, until ssh has read it or the login is over.
        self._password = None
        # While /ssh logs in: its shell, when it started, and whether the popup shows how it goes. And the folder to
        # come back to.
        self._pending = None
        self._pending_started = 0.0
        self._pending_shown = False
        self._local_folder = directory
        self._name = None
        self._blocks = gui.response_blocks.ResponseBlocks(("command", "output", "status", "duration"), self)
        self._mode = ""
        self._original = None
        # Shell commands and AI requests are recalled separately; switching modes starts both from the newest.
        self._commands = gui.history.History(self)
        self._requests = gui.history.History(self)
        self.mode_changed.connect(self._commands.reset)
        self.mode_changed.connect(self._requests.reset)
        program = apps.shell
        instructions = (
            f"You turn a request into one shell command for {shell.shell.kind(program)} on {platform.system()}. "
            "Reply with only the command: no explanation, no comments and no code fences."
        )
        # The tab's own model, which the status bar's picker changes.
        self._choice = providers.tab_choice(self)
        self._llm = ai.llm.LLM(self._choice, instructions, self)
        self._llm.answered.connect(self._show_answer)
        self._llm.failed.connect(self._show_failure)
        # An answer that isn't a command isn't staged: the mode shows Failed for a moment, working as AI, then is AI again.
        self._failed_timer = PySide6.QtCore.QTimer(self, singleShot=True, interval=1500)
        self._failed_timer.timeout.connect(self._end_failed)
        self._status = terminal.status.Status(directory, self)
        self._llm.tokens_changed.connect(self._show_usage)
        self._choice.changed.connect(self._show_usage)
        self._show_usage()
        # The tab's shell: this machine's, or while /ssh has it on another machine, that one's, with this machine's
        # waiting for it to end.
        self._local = shell.shell.Shell(directory, self, program=program)
        self._shell = self._local
        self._attach(self._local)
        self._status.log_in_asked.connect(lambda arguments, password: self.ssh(arguments, password, shown=True))
        self._status.cancel_asked.connect(self.cancel_login)
        # Rows of the blocks whose commands were sent to the shell but haven't started yet.
        self._queued = collections.deque()
        self._running = None
        self._output = None
        # When the running command started, by time.monotonic.
        self._started = 0.0
        self._theme = theme
        self._colors = shell.output.palette(theme)
        theme.changed.connect(self._follow_theme)
        # The size the window last gave, in characters; until then, the pseudo-terminal's own.
        self._columns = 80
        self._rows = 24
        # Output that arrives soon after it was last shown waits for this, since each showing lays out the whole block.
        self._show_timer = PySide6.QtCore.QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._unshown = False
        # A command is busy once it has run a moment, unless it's a program you work in, which this timer checks for.
        self._busy = False
        self._interactive = False
        self._busy_timer = PySide6.QtCore.QTimer(self, interval=500, timerType=PySide6.QtCore.Qt.TimerType.PreciseTimer)
        self._busy_timer.timeout.connect(self._check_busy)
        # Ticks the running command's duration, which a command quicker than one tick never shows until it finishes.
        self._clock_timer = PySide6.QtCore.QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)
        self._highlighter = terminal.highlighter.Highlighter(directory, theme, program, self)
        self._completer = terminal.completer.Completer(directory, program, self)
        self.mode_changed.connect(self._follow_mode)

    @PySide6.QtCore.Property(str, notify=name_changed)
    def name(self):
        if self._name is not None:
            return self._name
        home = self._remote_home if self._remote else pathlib.Path.home()
        name = "~" if self._folder == home else self._folder.name or str(self._folder)
        return f"{self._remote.partition('@')[2]}:{name}" if self._remote else name

    def rename(self, name):
        self._name = name
        self.name_changed.emit()

    # What a new tab opened from it opens: on another machine, that machine, logged in with the same arguments.
    @PySide6.QtCore.Property(PySide6.QtCore.QUrl, notify=name_changed)
    def new_tab_target(self):
        if not self._remote:
            return PySide6.QtCore.QUrl.fromLocalFile(str(self._folder))
        if self._ssh is None:
            return PySide6.QtCore.QUrl()
        return PySide6.QtCore.QUrl("ssh:" + urllib.parse.quote(shlex.join(self._ssh), safe=""))

    # A folder on another machine isn't one to look in on this one, for the status, colors or completion.
    def _move(self, folder):
        folder = pathlib.Path(folder)
        if self._remote:
            # zsh starts in the home folder there.
            if self._remote_home is None:
                self._remote_home = folder
            self._status.show_remote(self._remote, folder, self._remote_home)
        else:
            self._status.move(str(folder))
            self._highlighter.move(str(folder))
            self._completer.move(str(folder))
        if folder != self._folder:
            self._folder = folder
            self.name_changed.emit()

    def _attach(self, attached):
        attached.started.connect(self._start_block)
        attached.output.connect(self._show_output)
        attached.finished.connect(self._finish_block)
        attached.moved.connect(self._move)
        attached.remote_changed.connect(self._go_remote)
        attached.exited.connect(self._shell_exited)

    def _go_remote(self, remote):
        self._remote = remote
        self._remote_home = None
        self._forget_password()
        if remote and self._ssh is not None:
            shell.ssh.remember(self._ssh)
        self._status.show_remote(remote)
        self._follow_mode()
        self.name_changed.emit()

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def blocks(self):
        return self._blocks

    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode(self):
        return self._mode

    # The mode's color in the input box, by the theme's name for it: a staged command's, an answer that wasn't a
    # command's, and the AI's.
    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode_style(self):
        return {"Staged": "accent3", "Failed": "red"}.get(self._mode, "accent2")

    # The mode breathes while the AI is thinking.
    @PySide6.QtCore.Property(bool, notify=mode_changed)
    def mode_pulsing(self):
        return self._mode == "Thinking"

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, notify=mode_changed)
    def history(self):
        return self._requests if self._mode in ("AI", "Thinking", "Failed") else self._commands

    @PySide6.QtCore.Slot()
    def toggle_mode(self):
        self._llm.cancel()
        self._mode = "AI" if self._mode == "" else ""
        self.mode_changed.emit()

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def status(self):
        return self._status

    @PySide6.QtCore.Slot(PySide6.QtQuick.QQuickTextDocument)
    def highlight(self, document):
        self._highlighter.setDocument(document.textDocument())

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def choice(self):
        return self._choice

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def completion(self):
        return self._completer

    def _follow_mode(self):
        # Commands are colored and completed as they're typed, but not AI requests, which are English, nor commands for
        # another machine, which this one can't tell about.
        command = self._mode in ("", "Staged") and not self._remote
        self._highlighter.set_enabled(command)
        self._completer.set_enabled(command)

    # Runs a command whatever the mode, like the cd that the file explorer sends.
    @PySide6.QtCore.Slot(str)
    def run(self, command):
        self._commands.add(command)
        self._send(command, command)

    # Shows a block for the command as shown, and sends zsh the command, which may be another for it to run instead.
    def _send(self, shown, command):
        self._blocks.append(block(shown, status=-2))
        self._queued.append(self._blocks.rowCount() - 1)
        self._shell.run(command)

    # Logs in with ssh's arguments and makes its shell the tab's once it's in. A tab goes only one machine away.
    def ssh(self, arguments, password="", shown=False):
        if self._shell is not self._local or self._pending is not None or not arguments:
            return False
        try:
            program, self._password = shell.ssh.login(arguments, password)
        except OSError:
            return False
        self._ssh = arguments
        pending = shell.shell.Shell(pathlib.Path.home(), self, wrap=lambda zsh: program)
        pending.resize(self._rows, self._columns)
        pending.remote_changed.connect(self._logged_in)
        pending.exited.connect(self._login_failed)
        self._pending, self._pending_started, self._pending_shown = pending, time.monotonic(), shown
        self._status.show_login(True, "")
        return True

    # The shell logging in is at its prompt on the other machine, so it's the tab's now, as is the machine, and a block
    # says so.
    def _logged_in(self, remote):
        pending = self._pending
        if pending is None or not remote:
            return
        pending.remote_changed.disconnect(self._logged_in)
        pending.exited.disconnect(self._login_failed)
        self._pending = None
        self._local_folder = self._folder
        self._attach(pending)
        self._shell = pending
        took = gui.response_blocks.duration(time.monotonic() - self._pending_started)
        self._blocks.append(block(f"/ssh {shell.ssh.shown(self._ssh)}", duration=took))
        self._go_remote(remote)
        self._status.show_login(False, "")
        self._status.logged_in.emit()

    # It ended before it got in. Why, as ssh said, shows in the popup that asked, or else in a block. Given up on, as
    # closing the popup gives it up, it says nothing.
    def _login_failed(self, stopped=False):
        pending = self._pending
        if pending is None:
            return
        self._pending = None
        self._forget_password()
        pending.deleteLater()
        said = os.fsdecode(pending.before).replace("\r", "").strip()
        said = said or f"Couldn't log in to {shell.ssh.shown(self._ssh)}."
        if stopped or self._pending_shown:
            self._status.show_login(False, "" if stopped else said)
            return
        self._status.show_login(False, "")
        self._blocks.append(block(f"/ssh {shell.ssh.shown(self._ssh)}", html.escape(said), 255))

    def cancel_login(self):
        if self._pending is not None:
            self._pending.close()
            self._login_failed(stopped=True)

    # The tab's shell ended. With this machine's, the tab closes. Another machine's gives the tab back to this one's,
    # in the folder it was in, as logging out or a dropped connection does.
    def _shell_exited(self):
        if self._shell is self._local:
            self.ended.emit()
            return
        gone = self._shell
        self._shell = self._local
        if self._running is not None:
            self._finish_block(gone.status if gone.status is not None else 255)
        # Commands that waited for it never ran.
        for row in self._queued:
            self._blocks.update(row, "status", 1)
        self._queued.clear()
        gone.deleteLater()
        self._go_remote("")
        self._move(str(self._local_folder))

    def _forget_password(self):
        if self._password is not None:
            pathlib.Path(self._password).unlink(missing_ok=True)
            self._password = None

    @PySide6.QtCore.Slot(str)
    def submit(self, text):
        text = text.strip()
        if not text:
            return
        elif self._mode == "Thinking":
            self.fill.emit(text)
        elif self._mode in ("AI", "Failed"):
            self._requests.add(text)
            self._original = text
            self._mode = "Thinking"
            self.mode_changed.emit()
            self.fill.emit(text)
            request = f"{text}\n\nThe command runs on {self._remote}, over SSH." if self._remote else text
            self._llm.ask([{"role": "user", "content": request}])
        elif self._mode == "Staged":
            self._mode = "AI"
            self.mode_changed.emit()
            self.run(text)
        else:
            self.run(text)

    @PySide6.QtCore.Slot()
    def escape(self):
        if self._mode not in ("Thinking", "Staged"):
            return
        self._llm.cancel()
        self._mode = "AI"
        self.mode_changed.emit()
        self.fill.emit(self._original)

    # The running command's block and those waiting for it stay, since their output is still to come.
    def clear(self):
        rows = ([] if self._running is None else [self._running]) + list(self._queued)
        self._blocks.keep(rows)
        if self._running is not None:
            self._running = 0
        self._queued = collections.deque(range(len(rows) - len(self._queued), len(rows)))

    # The newest output as plain text, or "" if no block has any.
    def last_output(self):
        for row in reversed(range(self._blocks.rowCount())):
            if output := self._blocks.get(row, "output"):
                document = PySide6.QtGui.QTextDocument()
                document.setHtml(output)
                return document.toPlainText()
        return ""

    # /cat shows a file as output, colored by its language. /harness and /editor open the shell's folder, or a path.
    # None works on another machine.
    def command(self, name, argument):
        def cat(path):
            if not path.is_file() or path.stat().st_size > CAT_LIMIT:
                return False
            text = path.read_text(encoding="utf-8")
            if "\0" in text:
                return False

            # Tabs are expanded as a terminal shows them, but only once the text is colored, since some languages,
            # like make's, are known by their tabs.
            def expand(part):
                nonlocal column
                lines = part.split("\n")
                for index, line in enumerate(lines):
                    if index:
                        column = 0
                    if "\t" in line:
                        line = (" " * column + line).expandtabs(8)[column:]
                    column += len(line)
                    lines[index] = html.escape(line)
                return "<br>".join(lines)

            runs = gui.code.file_colors(path.name, text)
            # Blank lines at the end aren't shown, as a command's aren't.
            text = text.rstrip("\n")
            column = 0
            pieces = []
            position = 0
            for start, end, name in runs:
                color = self._theme.color(name).name()
                pieces.append(expand(text[position:start]))
                pieces.append(f'<span style="color: {color}">{expand(text[start:end])}</span>')
                position = end
            pieces.append(expand(text[position:]))
            output = '<div style="white-space: pre-wrap">' + "".join(pieces) + "</div>" if text else ""
            self._blocks.append(block(f"/cat {argument}", output))
            return True

        try:
            words = shlex.split(argument)
            # It takes nothing: it lists the machines logged in to, and a new connection.
            if name == "ssh":
                if words or self._shell is not self._local:
                    return False
                self.popup.emit("ssh", "")
                return True
            if len(words) > 1 or (name == "cat" and not words):
                return False
            if self._remote:
                # Low-Orbit's own harness works on another machine, through the same login. A folder there is from the
                # shell's, or from home there with ~.
                if name == "harness" and not self._apps.harness and self._ssh is not None:
                    given = words[0] if words else "."
                    if given == "~" or given.startswith("~/"):
                        folder = self._remote_home / given[2:]
                    else:
                        folder = self._folder / given
                    return self._apps.open_remote_harness(self._ssh, folder)
                if name == "harness":
                    message = html.escape(f"{self._apps.harness_name} can't open a folder on another machine.")
                    self._blocks.append(block(f"/harness {argument}", message, 1))
                    return True
                return False
            path = self._folder / pathlib.Path(*words).expanduser()
            return {"cat": cat, "harness": self._apps.open_harness, "editor": self._apps.open_editor}[name](path)
        # Splitting fails on a quote left open, reading on text that isn't UTF-8, and expanding on a ~ before a name
        # that isn't a user's.
        except OSError, ValueError, RuntimeError:
            return False

    def _show_usage(self):
        self._status.right.show(gui.status.usage(self._choice, self._llm.tokens))

    # Updated in place, since the running command's output holds it too. Output already shown keeps its colors.
    def _follow_theme(self):
        self._colors.update(shell.output.palette(self._theme))

    def _show_answer(self, suggestion):
        command = ai.llm.strip_fences(suggestion)
        # Whether a command is there is known only on this machine.
        staged = bool(self._remote) or self._highlighter.is_command(command)
        self._mode = "Staged" if staged else "Failed"
        self.mode_changed.emit()
        self.fill.emit(command if staged else self._original)
        if not staged:
            self._failed_timer.start()

    def _end_failed(self):
        if self._mode == "Failed":
            self._mode = "AI"
            self.mode_changed.emit()

    def _show_failure(self, message):
        self._mode = "AI"
        self.mode_changed.emit()
        self.fill.emit(self._original)
        # Shown as a failed command's output is.
        self._blocks.append(block(output=html.escape(message), status=1))

    def close(self):
        self._llm.cancel()
        self.cancel_login()
        if self._shell is not self._local:
            self._shell.close()
        self._local.close()
        self._completer.close()
        self._forget_password()

    @PySide6.QtCore.Slot(int, int)
    def resize(self, columns, rows):
        if columns < 1 or rows < 1 or (columns, rows) == (self._columns, self._rows):
            return
        self._columns = columns
        self._rows = rows
        for each in {self._local, self._shell, self._pending} - {None}:
            each.resize(rows, columns)
        if self._output is not None:
            self._output.resize(rows, columns)

    @PySide6.QtCore.Property(bool, notify=running_changed)
    def running(self):
        return self._running is not None

    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def busy(self):
        return self._busy

    @PySide6.QtCore.Property(bool, notify=interactive_changed)
    def interactive(self):
        return self._interactive

    @PySide6.QtCore.Slot(int, int, str)
    def press_key(self, key, modifiers, text):
        if self._output is not None:
            self._shell.write(terminal.keys.encode(key, modifiers, text, self._output.application_keys))

    # Interrupts the running command, and gives whether one was running.
    @PySide6.QtCore.Slot(result=bool)
    def kill(self):
        if self._running is None:
            return False
        self._shell.kill()
        return True

    def _start_block(self):
        self._running = self._queued.popleft() if self._queued else None
        if self._running is not None:
            self._blocks.update(self._running, "status", -1)
        self._started = time.monotonic()
        self._output = shell.output.Output(self._columns, self._rows, self._colors, self._shell.write)
        self._unshown = False
        # The first check comes at once, so a program you work in, like python, hides the input before you see it change.
        self._busy_timer.start(20)
        self._clock_timer.start()
        self.running_changed.emit()

    def _check_busy(self):
        def is_session(name, arguments):
            sessions = {
                "ssh", "mosh-client", "ipython", "bpython", "ptpython", "irb", "ghci", "psql", "mysql", "sqlite3", "gdb"
            }  # fmt: skip
            interpreters = {"python", "pypy", "node", "deno", "lua", "julia", "R"}
            if name in sessions or (len(arguments) > 1 and pathlib.Path(arguments[1]).name in sessions):
                return True
            interpreter = name.rstrip("0123456789.") in interpreters
            return interpreter and all(argument.startswith("-") for argument in arguments[1:])

        # On another machine, only ssh can be seen running, so the command itself tells what it runs.
        if self._remote and self._running is not None:
            words = self._blocks.get(self._running, "command").split()
            programs = [(pathlib.PurePosixPath(words[0]).name, words)] if words else []
        else:
            programs = self._shell.foreground()
        self._set_interactive(
            self._output.alternate or any(is_session(name, arguments) for name, arguments in programs)
        )
        self._set_busy(not self._interactive and time.monotonic() - self._started >= 0.5)
        self._busy_timer.setInterval(500)

    def _set_busy(self, busy):
        if busy != self._busy:
            self._busy = busy
            self.busy_changed.emit()

    def _set_interactive(self, interactive):
        if interactive != self._interactive:
            self._interactive = interactive
            self.interactive_changed.emit()

    def _show_duration(self):
        if self._running is not None:
            took = gui.response_blocks.duration(time.monotonic() - self._started)
            self._blocks.update(self._running, "duration", took)

    def _show_output(self, data):
        if self._running is not None:
            self._output.feed(data)
            # A program that shows its own screen, like vim, is known at once, rather than at the next check.
            if self._output.alternate and not self._interactive:
                self._check_busy()
            # A change shows at once, so typing feels immediate, unless another was just shown.
            if self._show_timer.isActive():
                self._unshown = True
            else:
                self._show_screen()

    def _show_unshown(self):
        if self._unshown:
            self._show_screen()

    def _show_screen(self, cursor=True):
        if self._running is not None:
            start = time.perf_counter()
            self._blocks.update(self._running, "output", self._output.html(cursor))
            self._unshown = False
            # Showing takes longer as output grows, so wait five times as long before the next, to keep up with the shell.
            self._show_timer.start(max(50, round((time.perf_counter() - start) * 5000)))

    def _finish_block(self, status):
        self._show_screen(cursor=False)
        self._show_timer.stop()
        self._busy_timer.stop()
        self._clock_timer.stop()
        self._set_busy(False)
        if self._running is not None:
            self._blocks.update(self._running, "status", status)
            self._show_duration()
            # Quitting a program you work in, like python, isn't news.
            if not self._interactive:
                self.finished.emit(status)
        self._running = None
        self._output = None
        self._set_interactive(False)
        self.running_changed.emit()
