from collections.abc import Callable
from pathlib import Path
from PySide6.QtCore import QObject, QSocketNotifier
from shell.process import Process

import collections
import contextlib
import os
import re
import shutil
import signal
import sys
import urllib.parse

import PySide6.QtCore

if sys.platform == "win32":
    import psutil

# The integration zsh starts from. It marks where each command's output starts and ends, and reports zsh's folder.
INTEGRATION_FOLDER = Path(__file__).parent / "rc" / "zsh"


# A shell's name from its program: zsh, bash or fish. Each has an integration in rc/<name>.
def get_kind(program: str) -> str:
    name = Path(program).name
    return name.lower().removesuffix(".exe") if sys.platform == "win32" else name


# The default shell: zsh, or on Windows, which has none, the bash that comes with Git. The bash on Windows' PATH may be
# the one that starts Linux instead.
def find_default() -> str:
    if sys.platform != "win32":
        return "zsh"
    git = shutil.which("git")
    folders = [Path(git).parent.parent] if git else []
    for variable, inside in (("ProgramFiles", "Git"), ("ProgramFiles(x86)", "Git"), ("LOCALAPPDATA", "Programs/Git")):
        if variable in os.environ:
            folders.append(Path(os.environ[variable]) / inside)
    found = (folder / "bin" / "bash.exe" for folder in folders)
    return next((str(path) for path in found if path.is_file()), "bash")


# The command line and environment that start a shell from its integration.
def build_startup(program: str) -> tuple[list[str], dict[str, str]]:

    # The environment that starts zsh from the integration. LOW_ORBIT_ZDOTDIR tells the integration where the user's own
    # startup files are.
    def make_environment() -> dict[str, str]:
        return os.environ | {
            "TERM": "xterm-256color",
            "ZDOTDIR": str(INTEGRATION_FOLDER),
            "LOW_ORBIT_ZDOTDIR": os.environ.get("ZDOTDIR", ""),
        }

    folder = Path(__file__).parent / "rc"
    variables = os.environ | {"TERM": "xterm-256color"}
    match get_kind(program):
        case "bash":
            return [program, "--rcfile", str(folder / "bash" / "integration.bash"), "-i"], variables
        case "fish":
            variables["LOW_ORBIT_INTEGRATION"] = str(folder / "fish" / "integration.fish")
            # fish 4 marks prompts and commands itself, which would double the integration's marks. Earlier versions
            # ignore the flag.
            return [
                program,
                "--features",
                "no-mark-prompt",
                "--init-command",
                "source $LOW_ORBIT_INTEGRATION",
            ], variables
    return [program], make_environment()


class Shell(QObject):
    started = PySide6.QtCore.Signal()
    output = PySide6.QtCore.Signal(bytes)
    command_finished = PySide6.QtCore.Signal(int)
    moved = PySide6.QtCore.Signal(str)
    exited = PySide6.QtCore.Signal()
    # The machine /ssh took the shell to, as user@host, or "" once it's back on this one.
    remote_changed = PySide6.QtCore.Signal(str)

    # wrap, if given, turns the shell's command line into the one that starts it, like a sandbox's.
    def __init__(
        self,
        directory: Path,
        parent: QObject | None = None,
        wrap: Callable[[list[str]], list[str]] | None = None,
        program: str | None = None,
    ):
        super().__init__(parent)
        command, variables = build_startup(program or find_default())
        command = wrap(command) if wrap is not None else command
        self._process = Process.spawn(command, cwd=directory, env=variables)
        # The shell's own process group, which is in the foreground at its prompt. None until the first prompt, because
        # the process started may only wrap the shell, like a sandbox, and mustn't be interrupted.
        self._group = None
        self._remote = ""
        # The last of what it printed before its first prompt, like why a login over ssh failed.
        self.before = b""
        self._prompted = False
        self._running = False
        self._unread = b""
        # Commands wait until the shell is at its prompt. One typed while another runs would be echoed into its output.
        self._commands = collections.deque()
        self._at_prompt = False
        # The command sent that hasn't ended yet, or None.
        self._sent = None
        self._notifier = QSocketNotifier(self._process.fd, QSocketNotifier.Type.Read, self)
        self._notifier.activated.connect(self._on_notifier_activated)

    def _on_notifier_activated(self):

        def pass_on(chunk: bytes):
            if self._running and chunk:
                self.output.emit(chunk)
            elif not self._prompted:
                self.before = (self.before + chunk)[-16384:]

        # The shell is at its prompt. It also sends this mark once when it starts. The mark names the machine only when
        # it's another one, and the first mark from there ends /ssh's command with status 0.
        def reach_prompt(status: int, remote: str):
            if remote != self._remote:
                status = 0 if remote else status
                self._remote = remote
                self.remote_changed.emit(remote)
            # A command with nothing to run, like one that's all comments or can't be parsed, ends without having
            # started, so it's started here. The shell then repeats the previous command's status, unless this one
            # couldn't be parsed, so a blank or all-comments command gets 0.
            if self._sent is not None and not self._running:
                self._running = True
                self.started.emit()
                if not self._sent.strip() or self._sent.lstrip().startswith("#"):
                    status = 0
            self._sent = None
            if self._running:
                self._running = False
                self.command_finished.emit(status)
            self._at_prompt = True
            self._prompted = True
            if not self._remote and sys.platform != "win32":
                with contextlib.suppress(OSError):
                    self._group = os.tcgetpgrp(self._process.fd)
            self._send_command()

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
                    folder = os.fsdecode(urllib.parse.unquote_to_bytes(mark[3]))
                    # On Windows, a drive comes after the slash, like /C:/Users.
                    if sys.platform == "win32" and re.match(r"/[A-Za-z]:", folder):
                        folder = folder[1:]
                    self.moved.emit(folder)
            elif mark[1] is None:
                if not self._running:
                    self._running = True
                    self.started.emit()
            else:
                reach_prompt(int(mark[1]), os.fsdecode(mark[2] or b""))
        pass_on(data[position:])

    # How the process ended, once it has: its exit status, or None if a signal ended it.
    @property
    def status(self) -> int | None:
        return self._process.exitstatus

    def run(self, command: str):
        self._commands.append(command)
        self._send_command()

    def write(self, text: str):
        self._process.write(text.encode())

    def resize(self, rows: int, columns: int):
        self._process.setwinsize(rows, columns)

    def kill(self):
        # On another machine, the program in this one's foreground is ssh, and killing it would end the connection.
        if self._remote:
            self.write("\x03")
            return
        # Windows has no jobs to signal. Ctrl+C interrupts the shell, and the processes the command started are killed.
        if sys.platform == "win32":
            started = self._list_started() if self._running else []
            self.write("\x03")
            for process in started:
                with contextlib.suppress(psutil.Error):
                    process.kill()
            return
        if self._group is None:
            return
        try:
            group = os.tcgetpgrp(self._process.fd)
            # The shell itself is in the foreground when it runs its own command, like a loop. An interrupt stops it.
            if group != self._group:
                # Signal 0 only checks that the job can be signaled.
                os.killpg(group, 0)
        except PermissionError:
            self.write("\x03")
            return
        except OSError:
            return
        # The shell is interrupted first, so it can't start the line's next command once this one is killed.
        os.killpg(self._group, signal.SIGINT)
        if group != self._group:
            try:
                os.killpg(group, signal.SIGKILL)
            except ProcessLookupError:
                # It ended.
                pass

    def list_foreground(self) -> list[tuple[str, list[str]]]:
        if sys.platform == "win32":
            programs = []
            for process in self._list_started() if self._running and not self._remote else []:
                with contextlib.suppress(psutil.Error):
                    programs.append((process.name().lower().removesuffix(".exe"), process.cmdline()))
            return programs
        try:
            group = os.tcgetpgrp(self._process.fd)
            pids = [int(name) for name in os.listdir("/proc") if name.isdigit()]
        except OSError:
            return []
        # The shell itself is in the foreground when it runs a command of its own, like a loop. On another machine,
        # only ssh would be seen.
        if self._group is None or group == self._group or self._remote:
            return []
        programs = []
        for pid in pids:
            try:
                if os.getpgid(pid) != group:
                    continue
                name = os.fsdecode(Path(f"/proc/{pid}/comm").read_bytes()).rstrip("\n")
                command_line = Path(f"/proc/{pid}/cmdline").read_bytes()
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

    def _send_command(self):
        if self._at_prompt and self._commands:
            self._at_prompt = False
            self._sent = self._commands.popleft()
            # Sent as a paste, so the shell takes a command of several lines as one.
            self.write(f"\x1b[200~{self._sent}\x1b[201~\r")

    # On Windows, the processes the shell started. Git's bash.exe only starts the real bash, which isn't counted.
    def _list_started(self) -> list:
        try:
            first = psutil.Process(self._process.pid)
            children = first.children()
            real = children[0] if len(children) == 1 and children[0].name() == first.name() else first
            return real.children(recursive=True)
        except psutil.Error:
            return []
