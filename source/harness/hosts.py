from threading import Thread
from PySide6.QtCore import QObject
from shell.ssh import SshHost

import PySide6.QtCore

import gui.status
import shell.ssh


# Opens a folder on another machine for the start page. It lists the machines already logged in to, and logs in on a
# background thread so the page can show that it's connecting. After the login, opened carries the folder as a tab's
# target.
class Hosts(QObject):
    changed = PySide6.QtCore.Signal()
    opened = PySide6.QtCore.Signal(str)
    # Emitted from a login's thread when it ends: the attempt's number, its target or "", and why it failed or "".
    _ended = PySide6.QtCore.Signal(int, str, str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._connecting = False
        self._problem = ""
        # The latest login's number. A login that was cancelled or followed by another is ignored when it ends.
        self._attempt = 0
        self._ended.connect(self._on_ended)

    @PySide6.QtCore.Property(bool, notify=changed)
    def connecting(self) -> bool:
        return self._connecting

    @PySide6.QtCore.Property(str, notify=changed)
    def problem(self) -> str:
        return self._problem

    # Rows for the login box: each machine logged in to, with its user and server, then one for a new connection.
    @PySide6.QtCore.Slot(result=list)
    def list_connections(self) -> list[dict]:
        rows = []
        for arguments in shell.ssh.list_connections():
            user, server = shell.ssh.get_fields(arguments)
            # Font Awesome's globe.
            rows.append(
                gui.status.make_row("item", shell.ssh.describe_host(arguments), "", "yellow", user=user, server=server)
            )
        # Codicons' add.
        return [*rows, gui.status.make_row("item", "New connection", "", "muted", new=True)]

    # A recent folder's target, as the login box's user, server and folder.
    @PySide6.QtCore.Slot(str, result="QVariantMap")
    def get_fields(self, target: str) -> dict[str, str]:
        arguments, folder = shell.ssh.parse_target(target)  # ty: ignore
        user, server = shell.ssh.get_fields(arguments)
        return {"user": user, "server": server, "folder": str(folder)}

    # Logs in with the login box's fields, then opens the folder. password may be empty, and an empty folder means
    # home. Returns whether the login could start, which it can't without a server.
    @PySide6.QtCore.Slot(str, str, str, str, result=bool)
    def open(self, user: str, server: str, password: str, folder: str) -> bool:
        try:
            arguments = shell.ssh.build_arguments(user, server)
        except ValueError as error:
            self._show(False, str(error))
            return False
        self._attempt += 1
        attempt = self._attempt
        self._show(True, "")

        def log_in():
            try:
                real = SshHost(arguments).connect(folder.strip() or "~", password)
                self._ended.emit(attempt, shell.ssh.make_target(arguments, real), "")
            except OSError as error:
                self._ended.emit(attempt, "", str(error))

        Thread(target=log_in, daemon=True).start()
        return True

    @PySide6.QtCore.Slot()
    def cancel(self):
        self._attempt += 1
        self._show(False, "")

    @PySide6.QtCore.Slot()
    def forget_problem(self):
        self._show(self._connecting, "")

    def _on_ended(self, attempt: int, target: str, problem: str):
        if attempt != self._attempt:
            return
        self._show(False, problem)
        if target:
            self.opened.emit(target)

    def _show(self, connecting: bool, problem: str):
        self._connecting, self._problem = connecting, problem
        self.changed.emit()
