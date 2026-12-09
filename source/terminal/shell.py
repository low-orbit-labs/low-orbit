import collections
import os
import pathlib
import re
import signal
import urllib.parse

import ptyprocess
import PySide6.QtCore


class Shell(PySide6.QtCore.QObject):
    started = PySide6.QtCore.Signal()
    output = PySide6.QtCore.Signal(bytes)
    finished = PySide6.QtCore.Signal(int)
    moved = PySide6.QtCore.Signal(str)
    exited = PySide6.QtCore.Signal()

    def __init__(self, directory, parent=None):
        super().__init__(parent)
        environment = os.environ | {
            "TERM": "xterm-256color",
            # zsh reads its startup files from the integration, which loads the user's own from here.
            "ZDOTDIR": str(pathlib.Path(__file__).parent / "zsh"),
            "LOW_ORBIT_ZDOTDIR": os.environ.get("ZDOTDIR", ""),
        }
        self._process = ptyprocess.PtyProcess.spawn(["zsh"], cwd=directory, env=environment)
        self._running = False
        self._unread = b""
        # Commands wait until zsh is at its prompt: one typed while another runs would be echoed into its output.
        self._commands = collections.deque()
        self._at_prompt = False
        self._notifier = PySide6.QtCore.QSocketNotifier(
            self._process.fd, PySide6.QtCore.QSocketNotifier.Type.Read, self
        )
        self._notifier.activated.connect(self._read)

    def run(self, command):
        self._commands.append(command)
        self._send_command()

    def _send_command(self):
        if self._at_prompt and self._commands:
            self._at_prompt = False
            # Sent as a paste, so zsh takes a command of several lines as one.
            self.write(f"\x1b[200~{self._commands.popleft()}\x1b[201~\r")

    def write(self, text):
        self._process.write(text.encode())

    def resize(self, rows, columns):
        self._process.setwinsize(rows, columns)

    def kill(self):
        try:
            group = os.tcgetpgrp(self._process.fd)
            # zsh itself is in the foreground when it runs a command of its own, like a loop, and an interrupt stops it.
            if group != self._process.pid:
                # Signal 0 only checks that the job can be signaled.
                os.killpg(group, 0)
        except PermissionError:
            self.write("\x03")
            return
        except OSError:
            return
        # zsh is interrupted first, so it can't start the line's next command once this one is killed.
        os.kill(self._process.pid, signal.SIGINT)
        if group != self._process.pid:
            try:
                os.killpg(group, signal.SIGKILL)
            except ProcessLookupError:
                # It ended.
                pass

    def foreground(self):
        try:
            group = os.tcgetpgrp(self._process.fd)
            pids = [int(name) for name in os.listdir("/proc") if name.isdigit()]
        except OSError:
            return []
        # zsh itself is in the foreground when it runs a command of its own, like a loop.
        if group == self._process.pid:
            return []
        programs = []
        for pid in pids:
            try:
                if os.getpgid(pid) != group:
                    continue
                name = os.fsdecode(pathlib.Path(f"/proc/{pid}/comm").read_bytes()).rstrip("\n")
                command_line = pathlib.Path(f"/proc/{pid}/cmdline").read_bytes()
            except OSError:
                # It ended.
                continue
            # A program that has ended but not been waited on has no arguments.
            if command_line:
                programs.append((name, [os.fsdecode(part) for part in command_line.removesuffix(b"\0").split(b"\0")]))
        return programs

    def close(self):
        self._notifier.setEnabled(False)
        self._process.close()

    def _read(self):
        def pass_on(chunk):
            if self._running and chunk:
                self.output.emit(chunk)

        try:
            data = self._unread + self._process.read(65536)
        except EOFError:
            self.close()
            self.exited.emit()
            return
        # A mark can be split between reads, so keep what may be the start of one for the next read.
        cut = data.rfind(b"\x1b", max(0, len(data) - 16384 + 1))
        partial = cut != -1 and any(
            start.startswith(data[cut : cut + len(start)]) for start in (b"\x1b]133;", b"\x1b]7;")
        )
        if partial and b"\x07" not in data[cut:]:
            data, self._unread = data[:cut], data[cut:]
        else:
            self._unread = b""

        position = 0
        for mark in re.finditer(rb"\x1b\]133;(?:C|D;(\d+))\x07|\x1b\]7;file://[^/\x07]*([^\x07]*)\x07", data):
            pass_on(data[position : mark.start()])
            position = mark.end()
            if mark[2] is not None:
                if mark[2]:
                    self.moved.emit(os.fsdecode(urllib.parse.unquote_to_bytes(mark[2])))
            elif mark[1] is None:
                if not self._running:
                    self._running = True
                    self.started.emit()
            else:
                # zsh is at its prompt, which it also marks once when it starts.
                if self._running:
                    self._running = False
                    self.finished.emit(int(mark[1]))
                self._at_prompt = True
                self._send_command()
        pass_on(data[position:])
