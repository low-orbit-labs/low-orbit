import threading

import PySide6.QtCore

import gui.status
import shell.ssh


# The start page's way to a folder on another machine: the machines logged in to, and a login, made in the background,
# so the page can say it's connecting. Once it's in, opened gives the folder as a target for a tab.
class Hosts(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    opened = PySide6.QtCore.Signal(str)
    # A login that ended, from its thread: its number, the target it gives, or "", and why it failed, or "".
    _ended = PySide6.QtCore.Signal(int, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._connecting = False
        self._problem = ""
        # The number of the latest login, so one given up on, or followed by another, is ignored once it ends.
        self._attempt = 0
        self._ended.connect(self._end)

    @PySide6.QtCore.Property(bool, notify=changed)
    def connecting(self):
        return self._connecting

    @PySide6.QtCore.Property(str, notify=changed)
    def problem(self):
        return self._problem

    def _show(self, connecting, problem):
        self._connecting, self._problem = connecting, problem
        self.changed.emit()

    # The machines logged in to, each with its user and server, for the login box, and then a new connection.
    @PySide6.QtCore.Slot(result=list)
    def connections(self):
        rows = []
        for arguments in shell.ssh.connections():
            user, server = shell.ssh.fields(arguments)
            # Font Awesome's globe.
            rows.append(
                gui.status.popup_row("item", shell.ssh.shown(arguments), "", "yellow", user=user, server=server)
            )
        # Codicons' add.
        return [*rows, gui.status.popup_row("item", "New connection", "", "muted", new=True)]

    # A recent folder's target, as the login box's user, server and folder.
    @PySide6.QtCore.Slot(str, result="QVariantMap")
    def fields(self, target):
        arguments, folder = shell.ssh.parse(target)
        user, server = shell.ssh.fields(arguments)
        return {"user": user, "server": server, "folder": str(folder)}

    # Logs in with the login box's user, server, password, which may be empty, and folder there, empty for home, and once
    # it's in, opens it. Gives whether it could start, which it can't without a server.
    @PySide6.QtCore.Slot(str, str, str, str, result=bool)
    def open(self, user, server, password, folder):
        try:
            arguments = shell.ssh.arguments(user, server)
        except ValueError as error:
            self._show(False, str(error))
            return False
        self._attempt += 1
        attempt = self._attempt
        self._show(True, "")

        def log_in():
            try:
                real = shell.ssh.Host(arguments).connect(folder.strip() or "~", password)
                self._ended.emit(attempt, shell.ssh.target(arguments, real), "")
            except OSError as error:
                self._ended.emit(attempt, "", str(error))

        threading.Thread(target=log_in, daemon=True).start()
        return True

    @PySide6.QtCore.Slot()
    def cancel(self):
        self._attempt += 1
        self._show(False, "")

    @PySide6.QtCore.Slot()
    def forget_problem(self):
        self._show(self._connecting, "")

    def _end(self, attempt, target, problem):
        if attempt != self._attempt:
            return
        self._show(False, problem)
        if target:
            self.opened.emit(target)
