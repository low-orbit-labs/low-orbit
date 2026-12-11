import collections
import contextlib
import os
import pathlib
import re
import signal
import urllib.parse

import ptyprocess
import PySide6.QtCore

# The shell integration, which zsh starts from: it marks where each command's output starts and ends, and the folder.
INTEGRATION = pathlib.Path(__file__).parent / "zsh"


# The environment that starts zsh from the integration, which loads the user's own startup files from where they were.
def environment():
    return os.environ | {
        "TERM": "xterm-256color",
        "ZDOTDIR": str(INTEGRATION),
        "LOW_ORBIT_ZDOTDIR": os.environ.get("ZDOTDIR", ""),
    }


# A shell's name, by its program: zsh, bash or fish, which each have an integration in the folder of that name.
def kind(program):
    return pathlib.Path(program).name


# The command line and environment that start a shell from its integration.
def startup(program):
    folder = pathlib.Path(__file__).parent
    variables = os.environ | {"TERM": "xterm-256color"}
    match kind(program):
        case "bash":
            return [program, "--rcfile", str(folder / "bash" / "integration.bash"), "-i"], variables
        case "fish":
            variables["LOW_ORBIT_INTEGRATION"] = str(folder / "fish" / "integration.fish")
            return [program, "--init-command", "source $LOW_ORBIT_INTEGRATION"], variables
    return [program], environment()


class Shell(PySide6.QtCore.QObject):
    started = PySide6.QtCore.Signal()
    output = PySide6.QtCore.Signal(bytes)
    finished = PySide6.QtCore.Signal(int)
    moved = PySide6.QtCore.Signal(str)
    exited = PySide6.QtCore.Signal()
    # The machine zsh went to, as user@host, by /ssh's command, or "" once it's back on this one.
    remote_changed = PySide6.QtCore.Signal(str)

    # Wrap, if it's given, turns zsh's command line into the one that starts it, like a sandbox's.
    def __init__(self, directory, parent=None, wrap=None, program="zsh"):
        super().__init__(parent)
        command, variables = startup(program)
        command = wrap(command) if wrap is not None else command
        self._process = ptyprocess.PtyProcess.spawn(command, cwd=directory, env=variables)
        # zsh's own process group, which is in the foreground at its prompt; None until its first, since the process
        # started may only wrap zsh, like a sandbox does, and isn't to be interrupted.
        self._group = None
        self._remote = ""
        # What it printed before its first prompt, the last of it, like why a login over ssh failed.
        self.before = b""
        self._prompted = False
        self._running = False
        self._unread = b""
        # Commands wait until zsh is at its prompt: one typed while another runs would be echoed into its output.
        self._commands = collections.deque()
        self._at_prompt = False
        # The command sent that hasn't ended yet, or None.
        self._sent = None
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
            self._sent = self._commands.popleft()
            # Sent as a paste, so zsh takes a command of several lines as one.
            self.write(f"\x1b[200~{self._sent}\x1b[201~\r")

    def write(self, text):
        self._process.write(text.encode())

    def resize(self, rows, columns):
        self._process.setwinsize(rows, columns)

    def kill(self):
        # On another machine, the program in this one's foreground is ssh, and killing it would end the connection.
        if self._remote:
            self.write("\x03")
            return
        if self._group is None:
            return
        try:
            group = os.tcgetpgrp(self._process.fd)
            # zsh itself is in the foreground when it runs a command of its own, like a loop, and an interrupt stops it.
            if group != self._group:
                # Signal 0 only checks that the job can be signaled.
                os.killpg(group, 0)
        except PermissionError:
            self.write("\x03")
            return
        except OSError:
            return
        # zsh is interrupted first, so it can't start the line's next command once this one is killed.
        os.killpg(self._group, signal.SIGINT)
        if group != self._group:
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
        # zsh itself is in the foreground when it runs a command of its own, like a loop. On another machine, only ssh
        # is to be seen.
        if self._group is None or group == self._group or self._remote:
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

    # How the process ended, once it has: its exit status, or None if a signal ended it.
    @property
    def status(self):
        return self._process.exitstatus

    def close(self):
        self._notifier.setEnabled(False)
        self._process.close()

    def _read(self):
        def pass_on(chunk):
            if self._running and chunk:
                self.output.emit(chunk)
            elif not self._prompted:
                self.before = (self.before + chunk)[-16384:]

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
        marks = rb"\x1b\]133;(?:C|D;(\d+)(?:;aid=([^\x07]*))?)\x07|\x1b\]7;file://[^/\x07]*([^\x07]*)\x07"
        for mark in re.finditer(marks, data):
            pass_on(data[position : mark.start()])
            position = mark.end()
            if mark[3] is not None:
                if mark[3]:
                    self.moved.emit(os.fsdecode(urllib.parse.unquote_to_bytes(mark[3])))
            elif mark[1] is None:
                if not self._running:
                    self._running = True
                    self.started.emit()
            else:
                # zsh is at its prompt, which it also marks once when it starts. The mark names the machine only when
                # it's another; the first from there ends /ssh's command, which did all it was meant to.
                status = int(mark[1])
                remote = os.fsdecode(mark[2] or b"")
                if remote != self._remote:
                    status = 0 if remote else status
                    self._remote = remote
                    self.remote_changed.emit(remote)
                # A command with nothing to run, like one that's all comments or can't be parsed, ends without
                # having started, so it's started here. The status is then the one before's, unless it couldn't be
                # parsed, so one that's all comments, or blank, is given none.
                if self._sent is not None and not self._running:
                    self._running = True
                    self.started.emit()
                    if not self._sent.strip() or self._sent.lstrip().startswith("#"):
                        status = 0
                self._sent = None
                if self._running:
                    self._running = False
                    self.finished.emit(status)
                self._at_prompt = True
                self._prompted = True
                if not self._remote:
                    with contextlib.suppress(OSError):
                        self._group = os.tcgetpgrp(self._process.fd)
                self._send_command()
        pass_on(data[position:])
