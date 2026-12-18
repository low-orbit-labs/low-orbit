from pathlib import Path, PurePosixPath
from PySide6.QtCore import QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QTextDocument
from PySide6.QtQuick import QQuickTextDocument
from ai.backend_accounts import BackendAccounts
from ai.llm import LLM, TokenUsage
from ai.picked_backend import PickedBackend
from gui.fonts import Fonts
from gui.history import History
from gui.meta_commands import MetacommandError
from gui.response_blocks import ResponseBlocks
from gui.theme import Theme
from shell.output import Output
from shell.shell import Shell
from terminal.apps import Apps
from terminal.command_completer import CommandCompleter
from terminal.command_highlighter import CommandHighlighter
from terminal.status_bar import TerminalStatusBar

import collections
import html
import os
import platform
import shlex
import time
import urllib.parse

import PySide6.QtCore

import ai.markdown
import gui.code_blocks
import gui.markdown
import gui.response_blocks
import gui.status
import shell.output
import shell.shell
import shell.ssh
import terminal.keys

# The terminal's own meta-commands, besides those every app has.
METACOMMANDS = {
    "clear": ("/clear", "Clear the tab"),
    "cat": ("/cat <file>", "Show a file, colored by its language"),
    "editor": ("/editor [path]", "Open this folder, or a file or folder in it, in your editor"),
    "harness": ("/harness [folder]", "Open the harness on this folder, or a folder in it"),
    "ssh": ("/ssh", "Go on in another machine's shell: one logged in to, or a new connection"),
}
# The most bytes of a file that /cat shows.
CAT_LIMIT = 250_000


def make_block(command: str = "", output: str = "", status: int = 0, duration: str = "") -> dict:
    return {"command": command, "output": output, "status": status, "duration": duration}


class TerminalTab(QObject):
    mode_changed = PySide6.QtCore.Signal()
    fill_requested = PySide6.QtCore.Signal(str)
    close_requested = PySide6.QtCore.Signal()
    running_changed = PySide6.QtCore.Signal()
    busy_changed = PySide6.QtCore.Signal()
    interactive_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    # Opens a popup by its action, like "ssh" for /ssh's connections.
    popup_requested = PySide6.QtCore.Signal(str, str)
    # /ssh's popups follow a login with login_changed, and close on logged_in.
    login_changed = PySide6.QtCore.Signal()
    logged_in = PySide6.QtCore.Signal()
    # A command's exit status when it ends. Not emitted for an interactive program, like python or vim.
    response_finished = PySide6.QtCore.Signal(int)
    # Why something went wrong, as Markdown, which the tab shows in a popup.
    error_popup_requested = PySide6.QtCore.Signal(str)

    def __init__(
        self,
        directory: Path,
        apps: Apps,
        theme: Theme,
        fonts: Fonts,
        accounts: BackendAccounts,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._apps = apps
        # The tab is named for the shell's folder until /name gives it a name.
        self._folder = directory
        # _remote is the machine /ssh put the shell on, as user@host, or "" for this one. _remote_home is the home
        # folder there. _ssh holds the arguments /ssh logged in with, which a new tab opened from this one reuses.
        self._remote = ""
        self._remote_home = None
        self._ssh = None
        # The file that holds the password a login was given, until ssh has read it or the login is over.
        self._password = None
        # While /ssh logs in: the login's shell, when it started, and whether a popup asked for it and shows the result.
        # _login_problem is why the last login a popup asked for failed, if it did. _local_folder is this machine's
        # folder to come back to.
        self._pending_login = None
        self._pending_login_started = 0.0
        self._pending_shown = False
        self._login_problem = ""
        self._local_folder = directory
        self._name = None
        self._blocks = ResponseBlocks(("command", "output", "status", "duration"), self)
        self._mode = ""
        self._original = None
        # Shell commands and AI requests are recalled separately; switching modes starts both from the newest.
        self._commands = History(self)
        self._requests = History(self)
        self.mode_changed.connect(self._commands.reset)
        self.mode_changed.connect(self._requests.reset)
        program = apps.shell
        instructions = (
            f"You turn a request into one shell command for {shell.shell.get_kind(program)} on {platform.system()}. "  # ty: ignore
            "Reply with only the command: no explanation, no comments and no code fences."
        )
        # The tab's own model, which the status bar's picker changes.
        self._picked_backend = accounts.make_tab_picked_backend(self)
        self._llm = LLM(self._picked_backend, instructions, self)
        self._llm.answered.connect(self._on_llm_answered)
        self._llm.answering_failed.connect(self._on_answering_failed)
        # An answer that isn't a command isn't staged: the mode shows Failed for a moment, then goes back to AI.
        self._failed_timer = QTimer(self, singleShot=True, interval=1500)
        self._failed_timer.timeout.connect(self._end_failed)
        self._status = TerminalStatusBar(directory, self)
        self._usage = TokenUsage([self._llm], self)
        self._usage.changed.connect(self._show_usage)
        self._picked_backend.changed.connect(self._show_usage)
        self._show_usage()
        # _shell is the tab's shell. While /ssh has it on another machine, _local waits for that machine's shell to end.
        self._local = Shell(directory, self, program=program)  # ty: ignore
        self._shell = self._local
        self._attach(self._local)
        # Rows of the blocks whose commands were sent to the shell but haven't started yet.
        self._queued = collections.deque()
        self._running = None
        self._output = None
        # When the running command started, by time.monotonic.
        self._started = 0.0
        self._theme = theme
        self._fonts = fonts
        self._colors = shell.output.make_palette(theme)
        theme.changed.connect(self._on_theme_changed)
        # The size in characters that the window last gave. Until it gives one, the pseudo-terminal's default.
        self._columns = 80
        self._rows = 24
        # Output that arrives soon after the last showing waits for this timer, since showing lays out the whole block.
        self._show_timer = QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._unshown = False
        # A command is busy once it has run a moment, unless it's an interactive program, which this timer checks for.
        self._busy = False
        self._interactive = False
        self._busy_timer = QTimer(self, interval=500, timerType=Qt.TimerType.PreciseTimer)
        self._busy_timer.timeout.connect(self._check_busy)
        # Updates the running command's duration. A command quicker than one tick shows its duration only once it ends.
        self._clock_timer = QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)
        self._highlighter = CommandHighlighter(directory, theme, program, self)  # ty: ignore
        self._completer = CommandCompleter(directory, program, self)  # ty: ignore
        self.mode_changed.connect(self._on_mode_changed)

    @PySide6.QtCore.Property(str, notify=name_changed)
    def name(self) -> str:
        if self._name is not None:
            return self._name
        home = self._remote_home if self._remote else Path.home()
        name = "~" if self._folder == home else self._folder.name or str(self._folder)
        return f"{self._remote.partition('@')[2]}:{name}" if self._remote else name

    # What a new tab opened from this one opens: the shell's folder, or the other machine with the same login arguments.
    @PySide6.QtCore.Property(QUrl, notify=name_changed)
    def new_tab_target(self) -> QUrl:
        if not self._remote:
            return QUrl.fromLocalFile(str(self._folder))
        if self._ssh is None:
            return QUrl()
        return QUrl("ssh:" + urllib.parse.quote(shlex.join(self._ssh), safe=""))

    @PySide6.QtCore.Property(QObject, constant=True)
    def blocks(self) -> ResponseBlocks:
        return self._blocks

    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode(self) -> str:
        return self._mode

    # The theme's name for the mode's color in the input box.
    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode_style(self) -> str:
        return {"Staged": "accent3", "Failed": "red"}.get(self._mode, "accent2")

    @PySide6.QtCore.Property(QObject, notify=mode_changed)
    def history(self) -> History:
        return self._requests if self._mode in ("AI", "Thinking", "Failed") else self._commands

    @PySide6.QtCore.Slot()
    def toggle_mode(self):
        self._llm.cancel()
        self._mode = "AI" if self._mode == "" else ""
        self.mode_changed.emit()

    @PySide6.QtCore.Property(QObject, constant=True)
    def status(self) -> TerminalStatusBar:
        return self._status

    @PySide6.QtCore.Slot(QQuickTextDocument)
    def highlight(self, document: QQuickTextDocument):
        self._highlighter.setDocument(document.textDocument())

    @PySide6.QtCore.Property(QObject, constant=True)
    def picked_backend(self) -> PickedBackend:
        return self._picked_backend

    @PySide6.QtCore.Property(QObject, constant=True)
    def completion(self) -> CommandCompleter:
        return self._completer

    # Runs a command whatever the mode, like the cd that the file explorer sends.
    @PySide6.QtCore.Slot(str)
    def run(self, command: str):
        self._commands.add(command)
        self._blocks.append(make_block(command, status=-2))
        self._queued.append(self._blocks.rowCount() - 1)
        self._shell.run(command)

    @PySide6.QtCore.Slot()
    def cancel_login(self):
        if self._pending_login is not None:
            self._pending_login.close()
            self._on_login_failed(stopped=True)

    @PySide6.QtCore.Property(bool, notify=login_changed)
    def connecting(self) -> bool:
        return self._pending_login is not None

    @PySide6.QtCore.Property(str, notify=login_changed)
    def login_problem(self) -> str:
        return self._login_problem

    @PySide6.QtCore.Slot()
    def forget_problem(self):
        self._show_login("")

    # The rows of /ssh's popup: the machines still logged in to, each with the arguments that reach it without a
    # password, then "New connection", which opens the login box.
    @PySide6.QtCore.Slot(result=list)
    def list_connections(self) -> list[dict]:
        # Font Awesome's globe, and Codicons' add.
        rows = [
            gui.status.make_row("item", shell.ssh.describe_host(arguments), "\uf0ac", "yellow", arguments=arguments)
            for arguments in shell.ssh.list_connections()
        ]
        return [*rows, gui.status.make_row("item", "New connection", "\uea60", "muted", new=True)]

    @PySide6.QtCore.Slot(list)
    def go_to(self, arguments: list[str]):
        self.start_login(arguments, shown=True)

    # Logs in from the login box. The server may end with :port, and the password is empty to log in with keys. A user
    # or server that can't be used, like an empty server, shows why instead.
    @PySide6.QtCore.Slot(str, str, str)
    def log_in(self, user: str, server: str, password: str):
        try:
            arguments = shell.ssh.build_arguments(user, server)
        except ValueError as error:
            self._show_login(str(error))
            return
        self.start_login(arguments, password, shown=True)

    @PySide6.QtCore.Slot(str)
    def send_input(self, text: str):
        text = text.strip()
        if not text:
            return
        elif self._mode == "Thinking":
            self.fill_requested.emit(text)
        elif self._mode in ("AI", "Failed"):
            self._requests.add(text)
            self._original = text
            self._mode = "Thinking"
            self.mode_changed.emit()
            self.fill_requested.emit(text)
            request = f"{text}\n\nThe command runs on {self._remote}, over SSH." if self._remote else text
            self._llm.ask([{"role": "user", "content": request}])
        elif self._mode == "Staged":
            self._mode = "AI"
            self.mode_changed.emit()
            self.run(text)
        else:
            self.run(text)

    @PySide6.QtCore.Slot()
    def cancel_request(self):
        if self._mode not in ("Thinking", "Staged"):
            return
        self._llm.cancel()
        self._mode = "AI"
        self.mode_changed.emit()
        self.fill_requested.emit(self._original)

    @PySide6.QtCore.Slot(int, int)
    def resize(self, columns: int, rows: int):
        if columns < 1 or rows < 1 or (columns, rows) == (self._columns, self._rows):
            return
        self._columns = columns
        self._rows = rows
        for each in {self._local, self._shell, self._pending_login} - {None}:
            each.resize(rows, columns)
        if self._output is not None:
            self._output.resize(rows, columns)

    @PySide6.QtCore.Property(bool, notify=running_changed)
    def running(self) -> bool:
        return self._running is not None

    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def busy(self) -> bool:
        return self._busy

    @PySide6.QtCore.Property(bool, notify=interactive_changed)
    def interactive(self) -> bool:
        return self._interactive

    @PySide6.QtCore.Slot(int, int, str)
    def press_key(self, key: int, modifiers: int, text: str):
        if self._output is not None:
            self._shell.write(terminal.keys.encode_key(key, modifiers, text, self._output.application_keys))

    # Interrupts the running command, and returns whether one was running.
    @PySide6.QtCore.Slot(result=bool)
    def stop(self) -> bool:
        if self._running is None:
            return False
        self._shell.kill()
        return True

    def _on_mode_changed(self):
        # Only commands for this machine are colored and completed: AI requests are English, and another machine's
        # commands can't be checked from here.
        command = self._mode in ("", "Staged") and not self._remote
        self._highlighter.set_enabled(command)
        self._completer.set_enabled(command)

    # The login's shell reached its prompt on the other machine, so it becomes the tab's shell, and a block says so.
    def _on_logged_in(self, remote: str):
        pending = self._pending_login
        if pending is None or not remote:
            return
        pending.remote_changed.disconnect(self._on_logged_in)
        pending.exited.disconnect(self._on_login_failed)
        self._pending_login = None
        self._local_folder = self._folder
        self._attach(pending)
        self._shell = pending
        took = gui.response_blocks.format_duration(time.monotonic() - self._pending_login_started)
        self._blocks.append(make_block(f"/ssh {shell.ssh.describe_host(self._ssh)}", duration=took))  # ty: ignore
        self._go_remote(remote)
        self.login_changed.emit()
        self.logged_in.emit()

    # The login ended before it got in. What ssh said shows in the popup that asked, or else in a block. A login the
    # user cancelled, as closing the popup does, says nothing.
    def _on_login_failed(self, stopped: bool = False):
        pending = self._pending_login
        if pending is None:
            return
        self._pending_login = None
        self._forget_password()
        pending.deleteLater()
        said = os.fsdecode(pending.before).replace("\r", "").strip()
        said = said or f"Couldn't log in to {shell.ssh.describe_host(self._ssh)}."  # ty: ignore
        self._show_login(said if self._pending_shown and not stopped else "")
        if not stopped and not self._pending_shown:
            self._blocks.append(make_block(f"/ssh {shell.ssh.describe_host(self._ssh)}", html.escape(said), 255))  # ty: ignore

    # The tab's shell ended. If it was this machine's, the tab closes. If it was another machine's, after a logout or a
    # dropped connection, the tab goes back to this machine's shell, in the folder it was in.
    def _on_shell_exited(self):
        if self._shell is self._local:
            self.close_requested.emit()
            return
        gone = self._shell
        self._shell = self._local
        if self._running is not None:
            self._finish_block(gone.status if gone.status is not None else 255)
        # Commands queued for the shell that ended never ran.
        for row in self._queued:
            self._blocks.update(row, "status", 1)
        self._queued.clear()
        gone.deleteLater()
        self._go_remote("")
        self._move(str(self._local_folder))

    # The palette is updated in place, since the running command's output holds it too. Shown output keeps its colors.
    def _on_theme_changed(self):
        self._colors.update(shell.output.make_palette(self._theme))

    def _on_llm_answered(self, suggestion: str):

        def strip_fences(text: str) -> str:
            lines = text.strip().splitlines()
            if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
                return "\n".join(lines[1:-1]).strip()
            return text.strip()

        command = strip_fences(suggestion)
        # Only this machine's commands can be checked, so an answer for another machine is always staged.
        staged = bool(self._remote) or self._highlighter.is_command(command)
        self._mode = "Staged" if staged else "Failed"
        self.mode_changed.emit()
        self.fill_requested.emit(command if staged else self._original)
        if not staged:
            self._failed_timer.start()

    def _on_answering_failed(self, message: str):
        self._mode = "AI"
        self.mode_changed.emit()
        self.fill_requested.emit(self._original)
        # Shown as a failed command's output is.
        self._blocks.append(make_block(output=gui.markdown.render(message, self._theme, self._fonts), status=1))

    def _on_shell_started(self):
        self._running = self._queued.popleft() if self._queued else None
        if self._running is not None:
            self._blocks.update(self._running, "status", -1)
        self._started = time.monotonic()
        self._output = Output(self._columns, self._rows, self._colors, self._shell.write)
        self._unshown = False
        # The first check comes at once, so an interactive program hides the input before the user sees it change.
        self._busy_timer.start(20)
        self._clock_timer.start()
        self.running_changed.emit()

    def _on_shell_output(self, data: bytes):
        if self._running is not None:
            self._output.feed(data)
            # A program that takes over the screen, like vim, is noticed at once rather than at the next check.
            if self._output.alternate and not self._interactive:
                self._check_busy()
            # A change shows at once, so typing feels immediate, unless another was just shown.
            if self._show_timer.isActive():
                self._unshown = True
            else:
                self._show_screen()

    # The newest output as plain text, or "" if no block has any.
    @property
    def last_output(self) -> str:
        for row in reversed(range(self._blocks.rowCount())):
            if output := self._blocks.get(row, "output"):
                document = QTextDocument()
                document.setHtml(output)
                return document.toPlainText()
        return ""

    def set_name(self, name: str):
        self._name = name
        self.name_changed.emit()

    # Logs in with ssh's arguments and makes its shell the tab's once it's in. A tab goes only one machine away.
    def start_login(self, arguments: list[str], password: str = "", shown: bool = False) -> bool:
        if self._shell is not self._local or self._pending_login is not None or not arguments:
            return False
        try:
            program, self._password = shell.ssh.build_login(arguments, password)
        except OSError:
            return False
        self._ssh = arguments
        pending = Shell(Path.home(), self, wrap=lambda zsh: program)
        pending.resize(self._rows, self._columns)
        pending.remote_changed.connect(self._on_logged_in)
        pending.exited.connect(self._on_login_failed)
        self._pending_login, self._pending_login_started, self._pending_shown = pending, time.monotonic(), shown
        self._show_login("")
        return True

    # The running command's block and the queued ones stay, since their output is still to come.
    def clear(self):
        rows = ([] if self._running is None else [self._running]) + list(self._queued)
        self._blocks.keep(rows)
        if self._running is not None:
            self._running = 0
        self._queued = collections.deque(range(len(rows) - len(self._queued), len(rows)))

    # /cat shows a file as output, colored by its language. /harness and /editor open the shell's folder, or a path.
    # On another machine only /harness works, and only with Low-Orbit's own harness.
    def run_metacommand(self, name: str, argument: str):
        if name == "clear":
            self.clear()
            return

        def cat(path: Path):
            if not path.is_file():
                raise MetacommandError(
                    f"The meta-command `/cat` found no file at {ai.markdown.make_code_span(argument)}."
                )
            if path.stat().st_size > CAT_LIMIT:
                raise MetacommandError(
                    f"The meta-command `/cat` shows files up to {CAT_LIMIT // 1000} kB, and "
                    f"{ai.markdown.make_code_span(argument)} is bigger."
                )
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                text = None
            if text is None or "\0" in text:
                raise MetacommandError(
                    f"The meta-command `/cat` can't show {ai.markdown.make_code_span(argument)}, since it isn't text."
                )

            # Expands tabs as a terminal shows them. This comes after coloring, since some languages, like make's, are
            # recognized by their tabs.
            def expand_tabs(part: str) -> str:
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

            runs = gui.code_blocks.find_file_colors(path.name, text)
            # Blank lines at the end aren't shown, as a command's aren't.
            text = text.rstrip("\n")
            column = 0
            pieces = []
            position = 0
            for start, end, kind in runs:
                color = self._theme.get_color(kind).name()
                pieces.append(expand_tabs(text[position:start]))
                pieces.append(f'<span style="color: {color}">{expand_tabs(text[start:end])}</span>')
                position = end
            pieces.append(expand_tabs(text[position:]))
            output = '<div style="white-space: pre-wrap">' + "".join(pieces) + "</div>" if text else ""
            self._blocks.append(make_block(f"/cat {argument}", output))

        try:
            words = shlex.split(argument)
            # /ssh takes no argument: its popup lists the machines logged in to, and a new connection.
            if name == "ssh":
                if words:
                    raise MetacommandError(
                        "The meta-command `/ssh` takes no argument: it lists the machines to log in to."
                    )
                if self._shell is not self._local:
                    raise MetacommandError(
                        "The meta-command `/ssh` can't run in a tab that's on another machine already."
                    )
                self.popup_requested.emit("ssh", "")
                return
            if len(words) > 1:
                raise MetacommandError(
                    f"The meta-command `/{name}` takes one path, so put quotes around a path with spaces."
                )
            if self._remote:
                # Low-Orbit's own harness works on another machine, through the same login. The folder is relative to
                # the shell's folder, or with ~ to the home folder there.
                if name == "harness" and not self._apps.harness and self._ssh is not None:
                    given = words[0] if words else "."
                    if given == "~" or given.startswith("~/"):
                        folder = self._remote_home / given[2:]  # ty: ignore
                    else:
                        folder = self._folder / given
                    self._apps.open_remote_harness(self._ssh, folder)
                    return
                if name == "harness":
                    raise MetacommandError(
                        "The meta-command `/harness` can't open a folder on another machine in "
                        f"{ai.markdown.escape(self._apps.harness_name)}."
                    )
                raise MetacommandError(f"The meta-command `/{name}` works only with this machine's files.")
            path = self._folder / Path(*words).expanduser()
            {"cat": cat, "harness": self._apps.open_harness, "editor": self._apps.open_editor}[name](path)
        # shlex.split fails on a quote left open, and expanduser on a ~ before a name that isn't a user's.
        except ValueError, RuntimeError:
            raise MetacommandError(
                f"The meta-command `/{name}` can't read {ai.markdown.make_code_span(argument)} as a path."
            )
        except OSError as error:
            raise MetacommandError(
                f"The meta-command `/{name}` couldn't read {ai.markdown.make_code_span(argument)}: "
                f"{ai.markdown.escape(error.strerror or str(error))}."
            )

    def close(self):
        self._llm.cancel()
        self.cancel_login()
        if self._shell is not self._local:
            self._shell.close()
        self._local.close()
        self._completer.close()
        self._forget_password()

    # The status, colors and completion look in folders on this machine, so they don't follow one on another machine.
    def _move(self, folder: str | Path):
        folder = Path(folder)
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

    def _attach(self, attached: Shell):
        attached.started.connect(self._on_shell_started)
        attached.output.connect(self._on_shell_output)
        attached.command_finished.connect(self._finish_block)
        attached.moved.connect(self._move)
        attached.remote_changed.connect(self._go_remote)
        attached.exited.connect(self._on_shell_exited)

    def _go_remote(self, remote: str):
        self._remote = remote
        self._remote_home = None
        self._forget_password()
        if remote and self._ssh is not None:
            shell.ssh.remember(self._ssh)
        self._status.show_remote(remote)
        self._on_mode_changed()
        self.name_changed.emit()

    def _show_login(self, problem: str):
        self._login_problem = problem
        self.login_changed.emit()

    def _forget_password(self):
        if self._password is not None:
            Path(self._password).unlink(missing_ok=True)
            self._password = None

    def _show_usage(self):
        self._status.right.show(gui.status.build_usage(self._picked_backend, self._usage.total))  # ty: ignore

    def _end_failed(self):
        if self._mode == "Failed":
            self._mode = "AI"
            self.mode_changed.emit()

    def _check_busy(self):

        def is_session(name: str, arguments: list[str]) -> bool:
            sessions = {
                "ssh", "mosh-client", "ipython", "bpython", "ptpython", "irb", "ghci", "psql", "mysql", "sqlite3", "gdb"
            }  # fmt: skip
            interpreters = {"python", "pypy", "node", "deno", "lua", "julia", "R"}
            if name in sessions or (len(arguments) > 1 and Path(arguments[1]).name in sessions):
                return True
            interpreter = name.rstrip("0123456789.") in interpreters
            return interpreter and all(argument.startswith("-") for argument in arguments[1:])

        # On another machine only ssh is seen running from here, so the program is read from the command's text.
        if self._remote and self._running is not None:
            words = self._blocks.get(self._running, "command").split()
            programs = [(PurePosixPath(words[0]).name, words)] if words else []
        else:
            programs = self._shell.list_foreground()
        self._set_interactive(
            self._output.alternate or any(is_session(name, arguments) for name, arguments in programs)
        )
        self._set_busy(not self._interactive and time.monotonic() - self._started >= 0.5)
        self._busy_timer.setInterval(500)

    def _set_busy(self, busy: bool):
        if busy != self._busy:
            self._busy = busy
            self.busy_changed.emit()

    def _set_interactive(self, interactive: bool):
        if interactive != self._interactive:
            self._interactive = interactive
            self.interactive_changed.emit()

    def _show_duration(self):
        if self._running is not None:
            took = gui.response_blocks.format_duration(time.monotonic() - self._started)
            self._blocks.update(self._running, "duration", took)

    def _show_unshown(self):
        if self._unshown:
            self._show_screen()

    def _show_screen(self, cursor: bool = True):
        if self._running is not None:
            start = time.perf_counter()
            self._blocks.update(self._running, "output", self._output.render_html(cursor))
            self._unshown = False
            # The next showing waits five times as long as this one took, which keeps up with the shell as output grows.
            self._show_timer.start(max(50, round((time.perf_counter() - start) * 5000)))

    def _finish_block(self, status: int):
        self._show_screen(cursor=False)
        self._show_timer.stop()
        self._busy_timer.stop()
        self._clock_timer.stop()
        self._set_busy(False)
        if self._running is not None:
            self._blocks.update(self._running, "status", status)
            self._show_duration()
            # Quitting an interactive program, like python, isn't reported.
            if not self._interactive:
                self.response_finished.emit(status)
        self._running = None
        self._output = None
        self._set_interactive(False)
        self.running_changed.emit()
