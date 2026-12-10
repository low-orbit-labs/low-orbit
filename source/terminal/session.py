import collections
import html
import pathlib
import shlex
import time

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQuick

import ai.llm
import gui.code
import gui.history
import gui.response_blocks
import gui.status
import terminal.completer
import terminal.highlighter
import terminal.keys
import terminal.output
import terminal.shell
import terminal.status

# The terminal's own meta-commands, besides those every app has.
COMMANDS = {"cat": ("/cat <file>", "Show a file, colored by its language")}
# The most bytes of a file that /cat shows.
CAT_LIMIT = 250_000


class Session(PySide6.QtCore.QObject):
    mode_changed = PySide6.QtCore.Signal()
    fill = PySide6.QtCore.Signal(str)
    ended = PySide6.QtCore.Signal()
    running_changed = PySide6.QtCore.Signal()
    busy_changed = PySide6.QtCore.Signal()
    interactive_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    # A command's exit status when it ends, unless it ended as a program you work in, like python or vim.
    finished = PySide6.QtCore.Signal(int)

    def __init__(self, directory, theme, providers, parent=None):
        super().__init__(parent)
        # The tab is named for the shell's folder until /rename gives it a name.
        self._folder = directory
        self._name = None
        self._blocks = gui.response_blocks.ResponseBlocks(("command", "output", "status", "duration"), self)
        self._mode = ""
        self._original = None
        # Shell commands and AI requests are recalled separately; switching modes starts both from the newest.
        self._commands = gui.history.History(self)
        self._requests = gui.history.History(self)
        self.mode_changed.connect(self._commands.reset)
        self.mode_changed.connect(self._requests.reset)
        instructions = (
            "You turn a request into one shell command for zsh on Linux. "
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
        self._shell = terminal.shell.Shell(directory, self)
        self._shell.started.connect(self._start_block)
        self._shell.output.connect(self._show_output)
        self._shell.finished.connect(self._finish_block)
        self._shell.moved.connect(self._status.move)
        self._shell.moved.connect(self._move)
        self._shell.exited.connect(self.ended)
        # Rows of the blocks whose commands were sent to the shell but haven't started yet.
        self._queued = collections.deque()
        self._running = None
        self._output = None
        # When the running command started, by time.monotonic.
        self._started = 0.0
        self._theme = theme
        self._colors = terminal.output.palette(theme)
        theme.changed.connect(self._follow_theme)
        # The size the window last gave, in characters; until then, the pseudo-terminal's own.
        self._columns = 80
        self._rows = 24
        # Output that arrives soon after it was last shown waits for this, since each showing lays out the whole block.
        self._show_timer = PySide6.QtCore.QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._unshown = False
        # A command is busy once it has run a moment, but not while it's a program you work in, like python or vim,
        # which this timer checks for as long as it runs. It's precise, since one that came early could come before the
        # moment had passed.
        self._busy = False
        self._interactive = False
        self._busy_timer = PySide6.QtCore.QTimer(self, interval=500, timerType=PySide6.QtCore.Qt.TimerType.PreciseTimer)
        self._busy_timer.timeout.connect(self._check_busy)
        # Ticks the running command's duration, which a command quicker than one tick never shows until it finishes.
        self._clock_timer = PySide6.QtCore.QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)
        self._highlighter = terminal.highlighter.Highlighter(directory, theme, self)
        self._completer = terminal.completer.Completer(directory, self)
        self._shell.moved.connect(self._highlighter.move)
        self._shell.moved.connect(self._completer.move)
        self.mode_changed.connect(self._follow_mode)

    @PySide6.QtCore.Property(str, notify=name_changed)
    def name(self):
        if self._name is not None:
            return self._name
        return "~" if self._folder == pathlib.Path.home() else self._folder.name or str(self._folder)

    def rename(self, name):
        self._name = name
        self.name_changed.emit()

    def _move(self, folder):
        if pathlib.Path(folder) != self._folder:
            self._folder = pathlib.Path(folder)
            self.name_changed.emit()

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def blocks(self):
        return self._blocks

    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode(self):
        return self._mode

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
        # Commands are colored and completed as they're typed, but not AI requests, which are English.
        command = self._mode in ("", "Staged")
        self._highlighter.set_enabled(command)
        self._completer.set_enabled(command)

    # Runs a command whatever the mode, like the cd that the file explorer sends.
    @PySide6.QtCore.Slot(str)
    def run(self, command):
        self._commands.add(command)
        self._blocks.append({"command": command, "output": "", "status": -2, "duration": ""})
        self._queued.append(self._blocks.rowCount() - 1)
        self._shell.run(command)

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
            self._llm.ask([{"role": "user", "content": text}])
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

    # /cat shows a file as a command's output, colored by its language, which the app reads it to find. The file is one
    # word, quoted or escaped as the shell's are, since zsh completes it. It can't show one that's missing, a folder,
    # binary or too big to color quickly.
    def command(self, name, argument):
        try:
            words = shlex.split(argument)
            if name != "cat" or len(words) != 1:
                return False
            path = self._folder / pathlib.Path(words[0]).expanduser()
            if not path.is_file() or path.stat().st_size > CAT_LIMIT:
                return False
            text = path.read_text(encoding="utf-8")
        # Splitting fails on a quote left open, reading on text that isn't UTF-8, and expanding on a ~ before a name
        # that isn't a user's.
        except OSError, ValueError, RuntimeError:
            return False
        if "\0" in text:
            return False
        output = terminal.output.file_html(text, gui.code.file_colors(path.name, text), self._theme)
        self._blocks.append({"command": f"/cat {argument}", "output": output, "status": 0, "duration": ""})
        return True

    def _show_usage(self):
        self._status.right.show(gui.status.usage(self._choice.model, self._choice.effort_used(), self._llm.tokens))

    # Updated in place, since the running command's output holds it too. Output already shown keeps its colors.
    def _follow_theme(self):
        self._colors.update(terminal.output.palette(self._theme))

    def _show_answer(self, suggestion):
        command = ai.llm.strip_fences(suggestion)
        staged = self._highlighter.is_command(command)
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
        self._blocks.append({"command": "", "output": html.escape(message), "status": 1, "duration": ""})

    def close(self):
        self._llm.cancel()
        self._shell.close()
        self._completer.close()

    @PySide6.QtCore.Slot(int, int)
    def resize(self, columns, rows):
        if columns < 1 or rows < 1 or (columns, rows) == (self._columns, self._rows):
            return
        self._columns = columns
        self._rows = rows
        self._shell.resize(rows, columns)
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
        self._output = terminal.output.Output(self._columns, self._rows, self._colors, self._shell.write)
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

        self._set_interactive(
            self._output.alternate or any(is_session(name, arguments) for name, arguments in self._shell.foreground())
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
