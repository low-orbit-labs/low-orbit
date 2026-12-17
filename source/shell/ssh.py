from pathlib import Path, PurePath, PurePosixPath
from subprocess import CompletedProcess, TimeoutExpired

import hashlib
import os
import shlex
import subprocess
import sys
import tempfile
import urllib.parse

import shell.shell

# The folder of sockets, one for each machine's login. Every tab on a machine shares its login, so only the first asks
# for a password. A login lasts PERSIST_SECONDS after the last tab on its machine closes.
if "XDG_RUNTIME_DIR" in os.environ:
    SOCKETS_FOLDER = Path(os.environ["XDG_RUNTIME_DIR"]) / "low-orbit" / "ssh"
elif sys.platform == "win32":
    SOCKETS_FOLDER = Path(tempfile.gettempdir()) / "low-orbit" / "ssh"
else:
    SOCKETS_FOLDER = Path(tempfile.gettempdir()) / f"low-orbit-{os.getuid()}" / "ssh"
PERSIST_SECONDS = 600


# ssh's options for the shared login.
def build_options() -> list[str]:
    # Windows' ssh can't share a login, which everything here counts on.
    if sys.platform == "win32":
        raise OSError("Logging in to another machine isn't supported on Windows yet.")
    SOCKETS_FOLDER.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Another user could make this folder first, as in /tmp, and then use the logins.
    if SOCKETS_FOLDER.stat().st_uid != os.getuid():
        raise PermissionError(f"{SOCKETS_FOLDER} isn't yours")
    picked = {
        "ControlMaster": "auto",
        "ControlPath": str(SOCKETS_FOLDER / "%C"),
        "ControlPersist": str(PERSIST_SECONDS),
        # A RemoteCommand in the user's ssh config would clash with the scripts.
        "RemoteCommand": "none",
    }
    return [f"-o{key}={value}" for key, value in picked.items()]


# A script for sh that starts zsh with the integration. It writes the integration to a temporary folder, which is
# deleted once zsh has read it. confine is bubblewrap's arguments, to start zsh sandboxed.
def build_bootstrap(folder: PurePath | None = None, confine: list[str] | None = None) -> str:
    names = (".zshenv", ".zprofile", ".zshrc")
    missing = "zsh isn't installed on $(hostname), and it's needed there."
    lines = [f"cd -- {shlex.quote(str(folder))} || exit 1"] if folder is not None else []
    lines.append(f'command -v zsh > /dev/null 2>&1 || {{ echo "{missing}"; exit 127; }}')
    lines.append('d=$(mktemp -d "${TMPDIR:-/tmp}/low-orbit.XXXXXX") || exit 1')
    for name in names:
        text = (shell.shell.INTEGRATION_FOLDER / name).read_text()
        lines.append(f"cat > \"$d/{name}\" <<'LOW_ORBIT_END'\n{text}LOW_ORBIT_END")
    if confine is None:
        lines.append("LOW_ORBIT_ZDOTDIR=${ZDOTDIR-} ZDOTDIR=$d LOW_ORBIT_REMOTE=$d exec zsh -il < /dev/tty")
        return "\n".join(lines) + "\n"
    # The sandbox gets the integration as open files, numbered from 3, and copies them into its own /tmp, so the
    # temporary folder is deleted before the sandbox starts.
    inside = "/tmp/low-orbit"
    numbered = list(enumerate(names, 3))
    sandbox = ["bwrap", *confine, "--dir", inside]
    for number, name in numbered:
        sandbox += ["--file", str(number), f"{inside}/{name}"]
    sandbox += [
        "--setenv",
        "ZDOTDIR",
        inside,
        "--setenv",
        "LOW_ORBIT_REMOTE",
        inside,
        "--unsetenv",
        "LOW_ORBIT_ZDOTDIR",
    ]
    sandbox += ["--chdir", str(folder), "--", "zsh", "-il"]
    lines.append("exec " + " ".join(f'{number}< "$d/{name}"' for number, name in numbered))
    lines.append('rm -rf -- "$d"')
    # The sandbox's home is empty, so a zsh outside it first reads the user's login settings, like PATH from their
    # .zprofile, and then starts the sandbox.
    lines.append(f"exec zsh -lc 'exec \"$@\"' zsh {shlex.join(sandbox)} < /dev/tty")
    return "\n".join(lines) + "\n"


# A command that runs script with sh, for whatever shell the machine has: printf's octal escapes mean the same in all.
# Piped, sh reads the script from its input. Not piped, its input stays free for data.
def build_remote(script: str, arguments: tuple[str, ...] = (), piped: bool = True) -> str:
    script = (f"set -- {shlex.join(arguments)}\n" if arguments else "") + script
    octal = "".join(f"\\{byte:03o}" for byte in script.encode())
    return f"printf '{octal}' | sh" if piped else f"sh -c \"$(printf '{octal}')\""


# ssh runs this instead of asking for a password. It prints the password the login box was given, once, from a file
# that it then deletes.
ASKPASS = """#!/bin/sh
[ -f "$LOW_ORBIT_PASSWORD" ] || exit 1
cat -- "$LOW_ORBIT_PASSWORD"
rm -f -- "$LOW_ORBIT_PASSWORD"
"""


# The command line that logs in and starts zsh there, and the password's file, for the caller to delete. ssh never
# waits for an answer: without a password, only keys work.
def build_login(arguments: list[str], password: str = "") -> tuple[list[str], str | None]:
    shared = build_options()
    words = ["ssh", "-tt", "-oStrictHostKeyChecking=accept-new", "-oConnectTimeout=20"]
    if not password:
        return [*words, "-oBatchMode=yes", *shared, *arguments, build_remote(build_bootstrap())], None
    given, secret = write_password(password)
    words.append("-oNumberOfPasswordPrompts=1")
    return ["env", *given, *words, *shared, *arguments, build_remote(build_bootstrap())], secret


# The variables that make ssh read the password from a file, and the file, for the caller to delete.
def write_password(password: str) -> tuple[list[str], str]:
    askpass = SOCKETS_FOLDER / "askpass"
    if not askpass.exists():
        written = SOCKETS_FOLDER / f"askpass.{os.getpid()}"
        written.write_text(ASKPASS)
        written.chmod(0o700)
        written.replace(askpass)
    descriptor, secret = tempfile.mkstemp(prefix="password.", dir=SOCKETS_FOLDER)
    with os.fdopen(descriptor, "w") as file:
        file.write(password)
    given = [f"LOW_ORBIT_PASSWORD={secret}", f"SSH_ASKPASS={askpass}", "SSH_ASKPASS_REQUIRE=force"]
    return given, secret


# ssh's arguments for a login box's user and server. The server may end with :port. Raises ValueError saying why it
# can't log in with them.
def build_arguments(user: str, server: str) -> list[str]:
    user, server = user.strip(), server.strip()
    host, _, port = server.rpartition(":")
    # A port, unless the server's an IPv6 address, which has colons of its own.
    if not (host and port.isdigit() and ":" not in host):
        host, port = server, ""
    if not host:
        raise ValueError("It needs a server.")
    if any(character.isspace() for character in user + host):
        raise ValueError("Names can't have spaces.")
    return [*(["-p", port] if port else []), f"{user}@{host}" if user else host]


# The reverse of build_arguments: a login box's user and server from ssh's arguments.
def get_fields(arguments: list[str]) -> tuple[str, str]:
    user, _, host = arguments[-1].rpartition("@")
    port = next((arguments[index + 1] for index in range(len(arguments) - 1) if arguments[index] == "-p"), None)
    return user, host + (f":{port}" if port else "")


# Remembers a machine logged in to, for list_connections to find: its ssh arguments go in a file named by their hash.
def remember(arguments: list[str]):
    folder = SOCKETS_FOLDER / "connections"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    (folder / hashlib.sha1(shlex.join(arguments).encode()).hexdigest()).write_text(shlex.join(arguments))


# The machines still logged in to, as ssh's arguments, the newest first. Those whose logins have ended are forgotten.
def list_connections() -> list[list[str]]:
    found = []
    folder = SOCKETS_FOLDER / "connections"
    paths = sorted(folder.iterdir(), key=lambda path: path.stat().st_mtime, reverse=True) if folder.is_dir() else []
    for path in paths:
        try:
            arguments = shlex.split(path.read_text())
            check = ["ssh", *build_options(), "-Ocheck", *arguments]
            alive = subprocess.run(check, check=False, capture_output=True, timeout=5).returncode == 0
        except OSError, ValueError, TimeoutExpired:
            alive = False
        if alive:
            found.append(arguments)
        else:
            path.unlink(missing_ok=True)
    return found


# ssh's arguments as the user sees them: the destination, with the port if there is one, like me@box:2222.
def describe_host(arguments: list[str]) -> str:
    port = next((arguments[index + 1] for index in range(len(arguments) - 1) if arguments[index] == "-p"), None)
    return arguments[-1] + (f":{port}" if port else "")


# A folder on another machine as a target, for a harness tab and its saved sessions: ssh:/the/folder?ssh's arguments,
# percent-encoded.
def make_target(arguments: list[str], folder: PurePath) -> str:
    return "ssh:" + urllib.parse.quote(str(folder)) + "?" + urllib.parse.quote(shlex.join(arguments), safe="")


# A target's ssh arguments and folder, or None for one that isn't a folder on another machine.
def parse_target(target: str) -> tuple[list[str], PurePosixPath] | None:
    if not target.startswith("ssh:") or "?" not in target:
        return None
    folder, _, arguments = target.removeprefix("ssh:").partition("?")
    try:
        arguments = shlex.split(urllib.parse.unquote(arguments))
    except ValueError:
        return None
    folder = PurePosixPath(urllib.parse.unquote(folder))
    return (arguments, folder) if arguments and folder.is_absolute() else None


# A machine reached with ssh's arguments, through the login every tab on it shares.
class SshHost:
    def __init__(self, arguments: list[str]):
        self.arguments = list(arguments)
        # Set by connect: its home folder, and why commands can't be sandboxed there, or None if they can.
        self.home = None
        self.sandbox = None

    # Its name, from the destination, which is the last argument, like box for me@box.
    @property
    def name(self) -> str:
        return self.arguments[-1].rpartition("@")[2]

    # Logs in, unless a tab already has, and finds the machine's home and whether it can sandbox. Returns the folder's
    # real path, or raises OSError.
    def connect(self, folder: PurePath | str, password: str = "") -> PurePosixPath:

        # Starts the shared login, which keeps running in the background, so it mustn't hold any of this process's
        # pipes. What ssh says goes to a file instead, which tells why a login failed.
        def log_in():
            words = ["ssh", "-oStrictHostKeyChecking=accept-new", "-oConnectTimeout=20"]
            environment = None
            secret = None
            if password:
                given, secret = write_password(password)
                environment = os.environ | dict(entry.split("=", 1) for entry in given)
                words.append("-oNumberOfPasswordPrompts=1")
            else:
                words.append("-oBatchMode=yes")
            try:
                with tempfile.TemporaryFile() as said:
                    done = subprocess.run(
                        [*words, *build_options(), "-fN", *self.arguments],
                        check=False,
                        env=environment,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=said,
                        timeout=40,
                    )
                    said.seek(0)
                    why = os.fsdecode(said.read()).replace("\r", "").strip().splitlines()
            finally:
                if secret is not None:
                    Path(secret).unlink(missing_ok=True)
            if done.returncode:
                raise OSError(why[-1] if why else f"Couldn't log in to {self.name}.")

        try:
            check = ["ssh", *build_options(), "-Ocheck", *self.arguments]
            alive = subprocess.run(check, check=False, capture_output=True, timeout=10).returncode == 0
            if not alive:
                log_in()
        except TimeoutExpired:
            raise OSError(f"{self.name} didn't answer.") from None
        script = (
            'case $1 in "~") set -- "$HOME" ;; "~/"*) set -- "$HOME/${1#"~/"}" ;; esac\n'
            "printf '%s\\0' \"$HOME\"\n"
            'cd -- "$1" || exit 1\n'
            "printf '%s\\0' \"$(pwd -P)\"\n"
            "if ! command -v bwrap > /dev/null 2>&1; then printf missing\n"
            'elif ! out=$(bwrap --ro-bind / / --unshare-pid true 2>&1); then printf "failed: %s" "${out#bwrap: }"\n'
            "else printf works; fi\n"
            "printf '\\0'; command -v zsh > /dev/null 2>&1 && printf zsh\n"
        )
        found = self.run(script, str(folder))
        if found.returncode == 255:
            raise OSError(f"Couldn't reach {self.name}.")
        parts = os.fsdecode(found.stdout).split("\0")
        if found.returncode or len(parts) != 4:
            raise OSError(f"{folder} isn't a folder on {self.name}.")
        if parts[3] != "zsh":
            raise OSError(f"zsh isn't installed on {self.name}, and it's needed there.")
        self.home = PurePosixPath(parts[0])
        if parts[2] == "works":
            self.sandbox = None
        elif parts[2] == "missing":
            self.sandbox = f"bubblewrap isn't installed on {self.name}, so commands can't be sandboxed."
        else:
            self.sandbox = f"bubblewrap couldn't start on {self.name}, so commands can't be sandboxed{parts[2][6:]}"
        remember(self.arguments)
        return PurePosixPath(parts[1])

    # Runs script with sh on the machine, and returns what subprocess.run does. It never asks for a password. Status
    # 255 means the machine couldn't be reached.
    def run(self, script: str, *arguments: str, data: bytes = b"", timeout: float = 60) -> CompletedProcess[bytes]:
        words = ["ssh", "-T", "-oBatchMode=yes", "-oControlMaster=no", *build_options(), *self.arguments]
        words.append(build_remote(script, arguments, piped=False))
        try:
            return subprocess.run(words, check=False, input=data, capture_output=True, timeout=timeout)
        except TimeoutExpired:
            return CompletedProcess(words, 255, b"", b"")

    # The command line that starts zsh on the machine, in folder, with the integration, for a pseudo-terminal. confine
    # is bubblewrap's arguments, to start zsh sandboxed.
    def build_program(self, folder: PurePath, confine: list[str] | None = None) -> list[str]:
        return ["ssh", "-tt", *build_options(), *self.arguments, build_remote(build_bootstrap(folder, confine))]
