from collections.abc import Iterator
from ctypes import CDLL, Structure
from pathlib import Path, PurePath
from subprocess import CompletedProcess
from typing import Final, final
from harness.sandbox import SandboxPolicy
from shell.ssh import SshHost

import base64
import ctypes
import errno
import hashlib
import os
import shlex
import stat
import sys
import time

import harness.sandbox


# Whether a file's data is text: it has no zero byte near its start.
def is_textual(data: bytes) -> bool:
    return b"\0" not in data[:8192]


# A file's bytes as text, and back. Bytes that aren't UTF-8 become surrogates, so encoding the text gives them back.
def decode_text(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def encode_text(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


# Text as it's shown, to the agent or in the tab, with a replacement character for bytes that aren't UTF-8.
def format_for_display(text: str) -> str:
    return encode_text(text).decode("utf-8", "replace")


# A file's contents, given as text or bytes, in the form a turn's changes keep: the text if it's UTF-8 text, or else
# {"data": base64}, so it can be put back exactly. None means the file isn't there.
def encode_for_changes(held: str | bytes | None) -> str | dict | None:
    if held is None:
        return None
    data = encode_text(held) if isinstance(held, str) else held
    if is_textual(data):
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            pass
    return {"data": base64.b64encode(data).decode()}


# The hash kept of what the agent saw of a file, given as its text or, if it isn't text, its bytes.
def digest(held: str | bytes) -> bytes:
    return hashlib.sha256(encode_text(held) if isinstance(held, str) else held).digest()


class ToolError(Exception):
    pass


class Missing(ToolError):
    pass


# Only Linux's kernel resolves a path beneath a folder; elsewhere, _PathFiles does what it can.
if sys.platform == "linux":
    _libc = CDLL(None, use_errno=True)
    _libc.syscall.restype = ctypes.c_long
OPENAT2 = 437
# Path resolution may not leave the folder it starts from, nor follow /proc's links to open files.
RESOLVE_BENEATH = 0x08
RESOLVE_NO_MAGICLINKS = 0x02


class _How(Structure):
    _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64), ("resolve", ctypes.c_uint64)]


# The files a tab's agent works on. The kernel keeps each path inside the workspace or another folder the agent may
# reach. Secrets are never shown, and files that run commands later, like git's hooks, are never changed.
class WorkspaceFiles:
    def __init__(self, policy: SandboxPolicy):
        self.policy = policy
        # A hash of what the agent last saw of each file it read or changed, by path. The agent can change a file only
        # if it still matches, so it must read again a file that something else changed.
        self.seen = {}
        # Whether files outside the workspace can be reached too, which outside mode allows.
        self.outside = False

    # What the file at path holds, or None if it doesn't exist.
    def read_data(self, path: str) -> bytes | None:
        try:
            descriptor = self.open(path, os.O_RDONLY)
        except Missing:
            return None
        with os.fdopen(descriptor, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise ToolError(f"{path} isn't a file.")
            return file.read()

    # Writes given to path: text, bytes, or the form that read_contents returns. Makes the folders the path is in, each
    # opened beneath the one before.
    def write(self, path: str, given: str | bytes | dict):
        relative = self.check_writable(path)
        # An absolute path's folders are made starting from the added folder or the agent's own folder that it's in,
        # or from the root in outside mode.
        folder, parts = ".", relative.parent.parts
        if relative.is_absolute():
            root = self.find_own(relative) or PurePath("/")
            base = next((added for added in self.policy.added if relative.is_relative_to(added)), root)
            folder, parts = str(base), relative.parent.relative_to(base).parts
        for part in parts:
            folder = os.path.join(folder, part)
            descriptor = self.open(os.path.dirname(folder) or ".", os.O_PATH | os.O_DIRECTORY)
            try:
                os.mkdir(part, dir_fd=descriptor)
            except FileExistsError:
                pass
            except OSError as error:
                raise ToolError(f"Couldn't make {folder}: {error.strerror}.") from None
            finally:
                os.close(descriptor)
        if isinstance(given, dict):
            given = base64.b64decode(given["data"])
        # The file is emptied only after open has checked it.
        descriptor = self.open(str(relative), os.O_WRONLY | os.O_CREAT)
        with os.fdopen(descriptor, "wb") as file:
            file.truncate(0)
            file.write(encode_text(given) if isinstance(given, str) else given)

    # Deletes the file at path, as undoing a change does to a file the agent made.
    def delete(self, path: str):
        relative = self.make_relative(path)
        folder = self.open(os.path.dirname(relative) or ".", os.O_PATH | os.O_DIRECTORY)
        try:
            os.unlink(os.path.basename(relative), dir_fd=folder)
        except FileNotFoundError:
            pass
        except OSError as error:
            raise ToolError(f"Couldn't delete {path}: {error.strerror}.") from None
        finally:
            os.close(folder)

    # The workspace's files under folder, as paths relative to the workspace. Each folder's files come before its
    # subfolders'. Links aren't followed and the SKIPPED folders aren't entered.
    def walk(self, folder: str = ".") -> Iterator[str]:
        relative = self.make_relative(folder)
        descriptor = self.open(relative, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for top, folders, files, top_descriptor in os.fwalk(".", dir_fd=descriptor):
                folders[:] = sorted(name for name in folders if name not in harness.sandbox.GENERATED_FOLDERS)
                for name in sorted(files):
                    path = os.path.normpath(os.path.join(relative, top, name))
                    real = self.policy.workspace / path
                    if not harness.sandbox.is_hidden(self.policy, real) and not harness.sandbox.is_secret_file(real):
                        mode = os.stat(name, dir_fd=top_descriptor, follow_symlinks=False).st_mode
                        if stat.S_ISREG(mode):
                            yield path
        finally:
            os.close(descriptor)

    # What's at path, as ("file", its size in bytes) or ("folder", 0). Raises Missing if nothing is, or ToolError if it
    # can't be opened.
    def get_kind(self, path: str) -> tuple[str, int]:
        descriptor = self.open(path, os.O_RDONLY)
        try:
            found = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        return ("folder", 0) if stat.S_ISDIR(found.st_mode) else ("file", found.st_size)

    # A path the model gave, made relative to the workspace if it's inside it. A path elsewhere stays absolute, and
    # raises ToolError unless it's in an added folder or one of the agent's own, or outside mode is on.
    @final
    def make_relative(self, path: str) -> str:
        path = (path or ".").strip()
        if path.startswith("~"):
            path = os.path.expanduser(path)
        if os.path.isabs(path):
            given = Path(os.path.normpath(path))
            if given.is_relative_to(self.policy.workspace):
                return str(given.relative_to(self.policy.workspace)) or "."
            added = any(given.is_relative_to(folder) for folder in self.policy.added)
            if not self.outside and not added and self.find_own(given) is None:
                raise ToolError(
                    f"{path} is outside the workspace, {self.policy.workspace}. The user can let you reach it with "
                    "/add-dir or /confine."
                )
            return str(given)
        return path

    # Which of the agent's own folders, the scratchpad or the artifacts, an absolute path is in, or None.
    @final
    def find_own(self, path: str | PurePath) -> Path | None:
        given = PurePath(path)
        folders = (self.policy.scratch, self.policy.artifacts)
        return next((folder for folder in folders if folder is not None and given.is_relative_to(folder)), None)

    # Opens path beneath the workspace, or raises ToolError. A file to write is checked before it's made, and can't be
    # a link or have other hard links. Opening never waits on something like a named pipe.
    @final
    def open(self, path: str, flags: int, mode: int = 0o644) -> int:

        def check(real: Path):
            if harness.sandbox.is_hidden(self.policy, real) or harness.sandbox.is_secret_file(real):
                raise ToolError(f"{path} holds secrets, which are never shown.")
            if writing and harness.sandbox.is_protected(self.policy, real):
                raise ToolError(
                    f"{path} is kept read-only: it's git's, which the user does, or it would run commands outside the sandbox."
                )

        # A path in an added folder or one of the agent's own is opened beneath that folder, like one in the workspace.
        # A path outside them all, which outside mode allows, is absolute and may lead anywhere.
        def find_base() -> tuple[Path, str, int]:
            base, inside, resolve = self.policy.workspace, relative, RESOLVE_BENEATH | RESOLVE_NO_MAGICLINKS
            if os.path.isabs(relative):
                given = Path(relative)
                folder = next((folder for folder in self.policy.added if given.is_relative_to(folder)), None)
                folder = folder or self.find_own(given)
                if folder is not None:
                    base, inside = folder, str(given.relative_to(folder)) or "."
                else:
                    resolve = RESOLVE_NO_MAGICLINKS
            return base, inside, resolve

        # Opens inside, beneath base, and returns its descriptor, or -1 if that fails.
        def open_beneath(base: Path, inside: str, resolve: int) -> int:
            try:
                root = os.open(base, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
            except FileNotFoundError:
                raise Missing(f"{path} doesn't exist.") from None
            try:
                how = _How(flags | os.O_CLOEXEC, mode if flags & os.O_CREAT else 0, resolve)
                descriptor = _libc.syscall(OPENAT2, root, os.fsencode(inside), ctypes.byref(how), ctypes.sizeof(how))
            finally:
                os.close(root)
            return descriptor

        # Raises the error that opening failed with, as a ToolError.
        def raise_open_error():
            number = ctypes.get_errno()
            if number == errno.EXDEV:
                raise ToolError(f"{path} leads outside the workspace.")
            if number == errno.ENOENT:
                raise Missing(f"{path} doesn't exist.")
            if number == errno.ELOOP and writing:
                raise ToolError(f"{path} is a link. Change the file it leads to instead.")
            raise ToolError(f"Couldn't open {path}: {os.strerror(number)}.")

        relative = self.make_relative(path)
        writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        if writing:
            folder = self.open(os.path.dirname(relative) or ".", os.O_PATH | os.O_DIRECTORY)
            try:
                check(Path(os.readlink(f"/proc/self/fd/{folder}")) / os.path.basename(relative))
            finally:
                os.close(folder)
        if writing:
            flags |= os.O_NOFOLLOW
        if not flags & os.O_PATH:
            flags |= os.O_NONBLOCK
        base, inside, resolve = find_base()
        descriptor = open_beneath(base, inside, resolve)
        if descriptor < 0:
            raise_open_error()
        try:
            check(Path(os.readlink(f"/proc/self/fd/{descriptor}")))
            found = os.fstat(descriptor)
            if not flags & os.O_PATH and not (stat.S_ISREG(found.st_mode) or stat.S_ISDIR(found.st_mode)):
                raise ToolError(f"{path} isn't a file or a folder.")
            if writing and found.st_nlink > 1:
                raise ToolError(f"{path} has other names, as hard links, which changing it would change too.")
        except ToolError:
            os.close(descriptor)
            raise
        return descriptor

    # The text of the file at path, or None if it doesn't exist.
    @final
    def read_text(self, path: str) -> str | None:
        data = self.read_data(path)
        if data is not None and not is_textual(data):
            raise ToolError(f"{path} isn't text: it has {len(data)} bytes of binary data. Change it with replace.")
        return None if data is None else decode_text(data)

    # What the file at path holds, as a turn's changes keep it.
    @final
    def read_contents(self, path: str) -> str | dict | None:
        return encode_for_changes(self.read_data(path))

    # Records what the agent saw of the file at path: its text, or its bytes if it isn't text.
    @final
    def mark_seen(self, path: str, held: str | bytes):
        self.seen[os.path.normpath(self.make_relative(path))] = digest(held)

    # The path of a file that may be written, relative to the workspace. Raises ToolError saying why if it can't be.
    @final
    def check_writable(self, path: str) -> PurePath:
        relative = PurePath(self.make_relative(path))
        if relative.name in ("", ".", ".."):
            raise ToolError(f"{path} isn't a file's path.")
        # A path outside the workspace is absolute, so joining it to the workspace leaves it unchanged.
        if harness.sandbox.is_protected(self.policy, self.policy.workspace / os.path.normpath(relative)):
            raise ToolError(
                f"{path} is kept read-only: it's git's, which the user does, or it would run commands outside the sandbox."
            )
        return relative

    # Raises ToolError unless the agent may change the file at path: it must be writable, and the agent must have seen
    # it as it is now. held is its contents, as mark_seen takes them, or None if it doesn't exist.
    @final
    def check_change(self, path: str, held: str | bytes | None):
        self.check_writable(path)
        if held is None:
            return
        seen = self.seen.get(os.path.normpath(self.make_relative(path)))
        if seen is None:
            raise ToolError(f"Read {path} before you change it.")
        if seen != digest(held):
            raise ToolError(f"{path} changed since you read it. Read it again before you change it.")


# A workspace's files where the kernel can't resolve a path beneath a folder, like on Windows. Each path is resolved
# and checked, as WorkspaceFiles.open checks one, before it's used, so a link swapped in between isn't caught.
class _PathFiles(WorkspaceFiles):
    def get_kind(self, path: str) -> tuple[str, int]:
        real, there = self._resolve(path)
        if not there:
            raise Missing(f"{path} doesn't exist.")
        return ("folder", 0) if real.is_dir() else ("file", real.stat().st_size)

    def read_data(self, path: str) -> bytes | None:
        real, there = self._resolve(path)
        if not there:
            return None
        if not real.is_file():
            raise ToolError(f"{path} isn't a file.")
        try:
            return real.read_bytes()
        except OSError as error:
            raise ToolError(f"Couldn't open {path}: {error.strerror}.") from None

    def write(self, path: str, given: str | bytes | dict):
        self.check_writable(path)
        real, _ = self._resolve(path, writing=True)
        if isinstance(given, dict):
            given = base64.b64decode(given["data"])
        try:
            real.parent.mkdir(parents=True, exist_ok=True)
            real.write_bytes(encode_text(given) if isinstance(given, str) else given)
        except OSError as error:
            raise ToolError(f"Couldn't write {path}: {error.strerror}.") from None

    # If path is a link, the link is deleted, not what it leads to.
    def delete(self, path: str):
        relative = self.make_relative(path)
        folder, there = self._resolve(os.path.dirname(relative) or ".")
        try:
            if there:
                (folder / os.path.basename(relative)).unlink(missing_ok=True)
        except OSError as error:
            raise ToolError(f"Couldn't delete {path}: {error.strerror}.") from None

    def walk(self, folder: str = ".") -> Iterator[str]:
        relative = self.make_relative(folder)
        real, there = self._resolve(folder)
        if not there:
            raise Missing(f"{folder} doesn't exist.")
        if not real.is_dir():
            raise ToolError(f"{folder} isn't a folder.")
        for top, folders, files in os.walk(real):
            folders[:] = sorted(name for name in folders if name not in harness.sandbox.GENERATED_FOLDERS)
            for name in sorted(files):
                path = os.path.normpath(os.path.join(relative, os.path.relpath(top, real), name))
                whole = self.policy.workspace / path
                secret = harness.sandbox.is_hidden(self.policy, whole) or harness.sandbox.is_secret_file(whole)
                if not secret and stat.S_ISREG(os.lstat(os.path.join(top, name)).st_mode):
                    yield path

    # The real path that path leads to, and whether it's there.
    def _resolve(self, path: str, writing: bool = False) -> tuple[Path, bool]:
        relative = self.make_relative(path)
        given = self.policy.workspace / relative
        real = Path(os.path.realpath(given))
        # A path in an added folder or one of the agent's own must stay in that folder, like one in the workspace. A
        # path outside them all, which outside mode allows, may lead anywhere.
        base = self.policy.workspace
        if os.path.isabs(relative):
            base = next((folder for folder in self.policy.added if given.is_relative_to(folder)), self.find_own(given))
        if base is not None and not real.is_relative_to(os.path.realpath(base)):
            raise ToolError(f"{path} leads outside the workspace.")
        if writing and (given.is_symlink() or given.is_junction()):
            raise ToolError(f"{path} is a link. Change the file it leads to instead.")
        try:
            found = os.stat(real)
        except FileNotFoundError:
            found = None
        except OSError as error:
            raise ToolError(f"Couldn't open {path}: {error.strerror}.") from None
        # A missing file is checked only when it's about to be made.
        if found is None and not writing:
            return real, False
        if harness.sandbox.is_hidden(self.policy, real) or harness.sandbox.is_secret_file(real):
            raise ToolError(f"{path} holds secrets, which are never shown.")
        if writing and harness.sandbox.is_protected(self.policy, real):
            raise ToolError(
                f"{path} is kept read-only: it's git's, which the user does, or it would run commands outside the sandbox."
            )
        if found is None:
            return real, False
        if not (stat.S_ISREG(found.st_mode) or stat.S_ISDIR(found.st_mode)):
            raise ToolError(f"{path} isn't a file or a folder.")
        if writing and found.st_nlink > 1:
            raise ToolError(f"{path} has other names, as hard links, which changing it would change too.")
        return real, True


# The files of a workspace on this machine.
def make_local(policy: SandboxPolicy) -> WorkspaceFiles:
    return WorkspaceFiles(policy) if sys.platform == "linux" else _PathFiles(policy)


# The shell script RemoteFiles runs on the other machine. Its first argument names the operation.
REMOTE_FILES = r"""
operation=$1
shift
case $operation in
resolve)
    cd -- "$2" || exit 2
    found=$1 rest=
    while [ ! -e "$found" ] && [ ! -L "$found" ]; do
        rest=$(basename -- "$found")${rest:+/$rest}
        found=$(dirname -- "$found")
    done
    link=0 names=1
    [ -L "$1" ] && link=1
    [ -n "$(find "$1" -prune -links +1 2>/dev/null)" ] && names=2
    printf '%s\0%s\0%s\0%s' "$(realpath -- "$found")" "$rest" "$link" "$names" ;;
kind)
    if [ -d "$1" ]; then printf folder; elif [ -f "$1" ]; then printf 'file\0'; wc -c < "$1"; else exit 3; fi ;;
read)
    [ -f "$1" ] || exit 3
    cat -- "$1" ;;
write)
    mkdir -p -- "$(dirname -- "$1")" && cat > "$1" ;;
delete)
    rm -f -- "$1" ;;
walk)
    cd -- "$1" && find . \( -type d \( SKIPPED \) -prune \) -o -type f -print0 ;;
esac
"""
# Seconds that a path's kind stays cached, since the input's highlighting asks again on each key press.
KIND_CACHE_SECONDS = 3


# A workspace's files on another machine. That machine resolves each path, which must be in the workspace unless
# outside mode is on.
class RemoteFiles(WorkspaceFiles):
    def __init__(self, policy: SandboxPolicy, host: SshHost):
        super().__init__(policy)
        self.host: Final = host
        # What get_kind found at each path, as {path from the workspace: (when, what get_kind returned or raised)}.
        self._known = {}

    def get_kind(self, path: str) -> tuple[str, int]:
        key = os.path.normpath(self.make_relative(path))
        if key in self._known and time.monotonic() - self._known[key][0] < KIND_CACHE_SECONDS:
            found = self._known[key][1]
        else:
            try:
                real, there = self._resolve(path)
                if not there:
                    raise Missing(f"{path} doesn't exist.")
                done = self._run_script("kind", str(real))
                if done.returncode:
                    raise ToolError(f"{path} isn't a file or a folder.")
                name, _, size = os.fsdecode(done.stdout).partition("\0")
                found = (name, int(size or 0))
            except ToolError as error:
                found = error
            self._known[key] = (time.monotonic(), found)
        if isinstance(found, ToolError):
            raise found
        return found

    def read_data(self, path: str) -> bytes | None:
        real, there = self._resolve(path)
        if not there:
            return None
        done = self._run_script("read", str(real))
        if done.returncode == 3:
            raise ToolError(f"{path} isn't a file.")
        if done.returncode:
            raise ToolError(f"Couldn't read {path}.")
        return done.stdout

    def write(self, path: str, given: str | bytes | dict):
        self.check_writable(path)
        real, _ = self._resolve(path, writing=True)
        if isinstance(given, dict):
            given = base64.b64decode(given["data"])
        self._known.clear()
        if self._run_script(
            "write", str(real), data=encode_text(given) if isinstance(given, str) else given
        ).returncode:
            raise ToolError(f"Couldn't write {path}.")

    def delete(self, path: str):
        real, there = self._resolve(path)
        self._known.clear()
        if there and self._run_script("delete", str(real)).returncode:
            raise ToolError(f"Couldn't delete {path}.")

    # In WorkspaceFiles.walk's order: each folder's files, then its subfolders'.
    def walk(self, folder: str = ".") -> Iterator[str]:
        relative = self.make_relative(folder)
        real, there = self._resolve(folder)
        if not there:
            raise Missing(f"{folder} doesn't exist.")
        done = self._run_script("walk", str(real))
        if done.returncode:
            raise ToolError(f"{folder} isn't a folder.")
        found = [
            Path(os.path.normpath(os.path.join(relative, os.fsdecode(name))))
            for name in done.stdout.split(b"\0")
            if name
        ]
        for path in sorted(found, key=lambda path: (path.parent.parts, path.name)):
            whole = self.policy.workspace / path
            if not harness.sandbox.is_hidden(self.policy, whole) and not harness.sandbox.is_secret_file(whole):
                yield str(path)

    def _run_script(self, *arguments: str, data: bytes = b"") -> CompletedProcess[bytes]:
        skipped = " -o ".join(f"-name {shlex.quote(name)}" for name in sorted(harness.sandbox.GENERATED_FOLDERS))
        done = self.host.run(REMOTE_FILES.replace("SKIPPED", skipped), *arguments, data=data)
        if done.returncode == 255:
            raise ToolError(f"Couldn't reach {self.host.name}.")
        return done

    # The real path that path leads to on the other machine, checked as WorkspaceFiles.open checks one, and whether it's
    # there.
    def _resolve(self, path: str, writing: bool = False) -> tuple[Path, bool]:
        relative = self.make_relative(path)
        given = relative if os.path.isabs(relative) else os.path.join(".", relative)
        done = self._run_script("resolve", given, str(self.policy.workspace))
        parts = os.fsdecode(done.stdout).split("\0")
        if done.returncode or len(parts) != 4:
            raise ToolError(f"Couldn't find {path} on {self.host.name}.")
        found, rest, link, names = parts
        real = Path(found, rest)
        workspace = self.policy.workspace
        if not self.outside and real != workspace and not real.is_relative_to(workspace):
            raise ToolError(f"{path} leads outside the workspace.")
        if harness.sandbox.is_hidden(self.policy, real) or harness.sandbox.is_secret_file(real):
            raise ToolError(f"{path} holds secrets, which are never shown.")
        if writing and harness.sandbox.is_protected(self.policy, real):
            raise ToolError(f"{path} is kept read-only: it's git's, which the user does.")
        if writing and link == "1":
            raise ToolError(f"{path} is a link. Change the file it leads to instead.")
        if writing and names == "2":
            raise ToolError(f"{path} has other names, as hard links, which changing it would change too.")
        return real, not rest
