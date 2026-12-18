from pathlib import Path
from PySide6.QtCore import QObject, QSocketNotifier, QTimer
from PySide6.QtNetwork import QHostAddress, QTcpServer
from shell.process import Process

import os
import secrets
import sys

import PySide6.QtCore

import gui.meta_commands
import shell.shell
import terminal.shells

# Meta-commands whose argument the shell completes, as {name: the shell command it's completed as}.
COMPLETED_ARGUMENTS = {"cat": "cat", "editor": "cat", "harness": "cd"}


class CommandCompleter(QObject):
    ghost_changed = PySide6.QtCore.Signal()
    options_changed = PySide6.QtCore.Signal()
    # Asks the input box to show this text, with its cursor at this position.
    replace_requested = PySide6.QtCore.Signal(str, int)

    def __init__(self, directory: Path, program: str, parent: QObject | None):
        super().__init__(parent)
        self._directory = str(directory)
        self._program = program
        # bash and fish read requests from a pipe; zsh takes them as pastes.
        self._piped = terminal.shells.get_kind(program).piped
        self._requests = None
        # On Windows bash can't be passed a pipe, so it connects to this server for requests. It answers there too,
        # because a console redraws what it prints. Only the bash that was started knows the token.
        self._server = None
        self._connection = None
        self._token = None
        self._enabled = True
        # The input box's text and cursor.
        self._text = ""
        self._cursor = 0
        # The ghost text, the text it was found for, and the text and cursor that taking it gives.
        self._ghost = ""
        self._typed = None
        self._taken = None
        # The options listed, the text they're listed for, and the text they complete, as (before the cursor, after it).
        self._options = []
        self._listed_text = None
        self._listed = None
        # Requests as (number, kind, text before the cursor, text after it, the option picked or "").
        self._number = 0
        self._next = None
        self._sent = None
        self._start_shell()
        self._pause = QTimer(self, singleShot=True, interval=50)
        self._pause.timeout.connect(lambda: self._ask("typing", self._text))
        self._timeout = QTimer(self, singleShot=True, interval=3000)
        self._timeout.timeout.connect(self._interrupt)

    @PySide6.QtCore.Property(str, notify=ghost_changed)
    def ghost(self) -> str:
        return self._ghost

    @PySide6.QtCore.Property(list, notify=options_changed)
    def options(self) -> list[dict]:
        return self._options

    @PySide6.QtCore.Slot(str, int)
    def on_input_changed(self, text: str, cursor: int):
        if (text, cursor) == (self._text, self._cursor):
            return
        self._text, self._cursor = text, cursor
        if text != self._listed_text:
            self._list([], None)
        self._pause.stop()
        if text != self._typed:
            self._typed = None
            self._show_ghost("", None)
            if self._can_complete(text, cursor) and cursor == len(text) and text.strip():
                self._pause.start()

    @PySide6.QtCore.Slot()
    def on_tab_pressed(self):
        if not self._can_complete(self._text, self._cursor):
            return
        if self._taken is not None and self._typed == self._text and self._cursor == len(self._text):
            self.replace_requested.emit(*self._taken)
        else:
            # The typing pause's request would be newer, and so take the place of Tab's while it waits for the shell.
            self._pause.stop()
            self._ask("tab", self._text[: self._cursor], self._text[self._cursor :])

    @PySide6.QtCore.Slot(int)
    def pick(self, index: int):
        if self._listed is not None and 0 <= index < len(self._options):
            self._ask("pick", *self._listed, self._options[index]["word"])

    @PySide6.QtCore.Slot()
    def dismiss(self):
        self._list([], None)

    # Only the first to connect is heard, and only once it gives the token.
    def _on_server_connected(self):
        connection = self._server.nextPendingConnection()
        self._server.close()
        self._connection = connection
        connection.readyRead.connect(lambda: self._take(bytes(connection.readAll().data())))

    def _on_notifier_activated(self):
        try:
            data = self._process.read(65536)
        except EOFError:
            self.close()
            return
        if self._server is None:
            self._take(data)

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        if not enabled:
            self._pause.stop()
            self._typed = None
            self._show_ghost("", None)
            self._list([], None)

    def move(self, directory: str):
        self._directory = directory
        self._typed = None

    def close(self):
        self._ready = False
        self._notifier.setEnabled(False)
        self._process.close()
        if self._requests is not None:
            os.close(self._requests)
            self._requests = None
        for made in (self._connection, self._server):
            if made is not None:
                made.close()
                made.deleteLater()
        self._connection = self._server = None

    def _start_shell(self):
        self._ready = False
        self._unread = b""
        # The integration sources the completion script after the user's startup files. Typed in, it would go into
        # their history.
        command, environment = shell.shell.build_startup(self._program)
        environment["LOW_ORBIT_COMPLETION"] = str(terminal.shells.get_completion(self._program))
        passed = ()
        if self._piped and sys.platform == "win32":
            self._server = QTcpServer(self)
            self._server.newConnection.connect(self._on_server_connected)
            self._server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost))
            self._token = secrets.token_hex(16)
            environment["LOW_ORBIT_PORT"] = str(self._server.serverPort())
            environment["LOW_ORBIT_TOKEN"] = self._token
        elif self._piped:
            reading, self._requests = os.pipe()
            os.set_inheritable(reading, True)
            environment["LOW_ORBIT_REQUESTS"] = str(reading)
            passed = (reading,)
        try:
            self._process = Process.spawn(
                command, cwd=self._directory, env=environment, dimensions=(24, 1000), pass_fds=passed
            )
        finally:
            for descriptor in passed:
                os.close(descriptor)
        self._notifier = QSocketNotifier(self._process.fd, QSocketNotifier.Type.Read, self)
        self._notifier.activated.connect(self._on_notifier_activated)

    # Shell commands are completed while the completer is enabled. The arguments of the meta-commands in
    # COMPLETED_ARGUMENTS always are, and other meta-commands never are.
    def _can_complete(self, text: str, cursor: int) -> bool:
        span = gui.meta_commands.find_name_span(text)
        if span is None:
            return self._enabled
        return text[span[0] + 1 : span[1]] in COMPLETED_ARGUMENTS and cursor > span[1]

    def _show_ghost(self, ghost: str, taken: tuple[str, int] | None):
        self._taken = taken
        if ghost != self._ghost:
            self._ghost = ghost
            self.ghost_changed.emit()

    def _list(self, options: list[dict], text: str | None):
        self._listed_text = text
        if options != self._options:
            self._options = options
            self.options_changed.emit()

    def _ask(self, kind: str, before: str, after: str = "", pick: str = ""):
        # Only the newest request waits: what was typed since makes older ones moot.
        self._number += 1
        self._next = (self._number, kind, before, after, pick)
        self._send_request()

    def _send_request(self):
        if not self._ready or self._sent is not None or self._next is None:
            return
        self._sent, self._next = self._next, None
        number, _, before, after, pick = self._sent
        # The shell is asked about a meta-command's argument as its shell command's, like /cat's file as cat's.
        if (span := gui.meta_commands.find_name_span(before + after)) is not None:
            before = before[: span[0]] + COMPLETED_ARGUMENTS[before[span[0] + 1 : span[1]]] + before[span[1] :]
        request = f"{number}\n{self._directory}\n{pick}\n{before}"
        if self._connection is not None:
            self._connection.write(f"{request}\0".encode())
        elif self._piped:
            os.write(self._requests, f"{request}\0".encode())  # ty: ignore
        else:
            self._process.write(f"\x1b[200~{request}\x1b[201~".encode())
        self._timeout.start()

    def _interrupt(self):
        # Ctrl+C stops zsh's completion, and zsh starts a new line for the next request. bash and fish are restarted.
        if self._piped:
            self.close()
            self._notifier.deleteLater()
            self._start_shell()
        else:
            self._process.write(b"\x03")
        self._sent = None
        self._send_request()

    def _take(self, data: bytes):

        def handle(answer: str):

            def parse_options(matches: list[str]) -> list[dict]:
                options = {}
                for match in matches:
                    word, _, shown = match.partition("\x1f")
                    if word not in options:
                        # zsh shows a description as the word, some space, `--` and then the description itself.
                        options[word] = shown.removeprefix(word).strip().removeprefix("--").strip()
                return [{"word": word, "description": description} for word, description in options.items()]

            if not self._ready:
                # The first answer says the shell is ready. It's empty, or over a connection it's the token.
                if self._token is not None and not secrets.compare_digest(answer.encode(), self._token.encode()):
                    self.close()
                    return
                self._ready = True
                self._send_request()
                return
            head, *matches = answer.split("\x1e")
            number, left, right = (head.split("\x1f") + ["", ""])[:3]
            if self._sent is None or number != str(self._sent[0]):
                # An answer to a request that was given up on.
                return
            _, kind, before, after, _ = self._sent
            self._sent = None
            # The argument was completed as its shell command's, so the meta-command's name goes back in.
            if (span := gui.meta_commands.find_name_span(before + after)) is not None:
                name = before[span[0] : span[1]]
                left = left[: span[0]] + name + left[span[0] + len(COMPLETED_ARGUMENTS[name[1:]]) :]
            self._timeout.stop()
            options = parse_options(matches)
            completed = left + right
            unchanged = self._text == before + after and self._cursor == len(before)
            if kind == "typing" and unchanged:
                self._typed = before
                if len(options) == 1 and completed.startswith(before) and completed != before:
                    self._show_ghost(completed[len(before) :], (completed, len(left)))
                else:
                    self._show_ghost("", None)
            elif kind == "tab" and unchanged and options:
                if len(options) > 1:
                    self._listed = (before, after)
                    self._list(options, completed + after)
                if completed != before:
                    self.replace_requested.emit(completed + after, len(left))
            elif kind == "pick" and self._text == self._listed_text:
                self._list([], None)
                self.replace_requested.emit(completed + after, len(left))
            self._send_request()

        data = self._unread + data
        # Answers come between \x02 and \x03, maybe over several reads; anything else is zsh drawing its line.
        while (end := data.find(b"\x03")) != -1:
            start = data.rfind(b"\x02", 0, end)
            if start != -1:
                handle(data[start + 1 : end].decode(errors="replace").replace("\r\n", "\n"))
            data = data[end + 1 :]
        start = data.rfind(b"\x02")
        self._unread = data[start:] if start != -1 else b""
