import base64
import ctypes
import errno
import hashlib
import os
import pathlib
import shlex
import stat
import sys
import time

import harness.sandbox


# Whether what a file holds is text, as for a file that has no zero bytes at its start.
def textual(data):
    return b"\0" not in data[:8192]


# A file's text, with its bytes that aren't UTF-8 kept as they are, each as a surrogate, so writing it back gives them
# again; and that text as bytes.
def decoded(data):
    return data.decode("utf-8", "surrogateescape")


def encoded(text):
    return text.encode("utf-8", "surrogateescape")


# Text as it's shown, to the agent or in the tab, with a replacement character for bytes that aren't UTF-8.
def shown(text):
    return encoded(text).decode("utf-8", "replace")


# What a file holds, as text or bytes, as a turn's changes keep it: its text, if it's UTF-8 text, or else {data}, in
# base64, so it can be put back exactly; None for one that isn't there.
def kept(held):
    if held is None:
        return None
    data = encoded(held) if isinstance(held, str) else held
    if textual(data):
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            pass
    return {"data": base64.b64encode(data).decode()}


# What the agent saw of a file, its text or, for one that isn't text, its bytes, as it's kept.
def digest(held):
    return hashlib.sha256(encoded(held) if isinstance(held, str) else held).digest()


class ToolError(Exception):
    pass


class Missing(ToolError):
    pass


# Only Linux's kernel resolves a path beneath a folder; elsewhere, PathFiles does what it can.
if sys.platform == "linux":
    _libc = ctypes.CDLL(None, use_errno=True)
    _libc.syscall.restype = ctypes.c_long
OPENAT2 = 437
# Path resolution may not leave the folder it starts from, nor follow /proc's links to open files.
RESOLVE_BENEATH = 0x08
RESOLVE_NO_MAGICLINKS = 0x02


class _How(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64), ("resolve", ctypes.c_uint64)]


# The files a tab's agent works on: only those in its workspace, its scratchpad and its artifacts, as the kernel
# resolves their paths, and never its secrets; and it changes none that run commands later, like git's hooks.
class Files:
    def __init__(self, policy):
        self.policy = policy
        # What the agent last saw of each file it read or changed, by its path, as a hash of what it holds. It changes
        # a file only as it last saw it, so it reads one again that something else changed since.
        self.seen = {}
        # Whether files outside the workspace can be reached too, as outside mode lets them be.
        self.outside = False

    # A path the model gave, relative to the workspace, or absolute inside it; or absolute, or from ~, in a folder
    # added or the agent's own, or with outside mode, anywhere.
    def relative(self, path):
        path = (path or ".").strip()
        if path.startswith("~"):
            path = os.path.expanduser(path)
        if os.path.isabs(path):
            given = pathlib.Path(os.path.normpath(path))
            if given.is_relative_to(self.policy.workspace):
                return str(given.relative_to(self.policy.workspace)) or "."
            added = any(given.is_relative_to(folder) for folder in self.policy.added)
            if not self.outside and not added and self.own(given) is None:
                raise ToolError(
                    f"{path} is outside the workspace, {self.policy.workspace}. The user can let you reach it with "
                    "/add-dir or /confine."
                )
            return str(given)
        return path

    # The agent's own folder an absolute path is in, its scratchpad or its artifacts, or else None.
    def own(self, path):
        given = pathlib.PurePath(path)
        folders = (self.policy.scratch, self.policy.artifacts)
        return next((folder for folder in folders if folder is not None and given.is_relative_to(folder)), None)

    # Opens path beneath the workspace, or raises ToolError. A file to write is checked before it's made, and isn't
    # reached through a link or opened if it has other names. Nothing that waits, like a named pipe, is opened.
    def open(self, path, flags, mode=0o644):
        relative = self.relative(path)
        writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))

        def check(real):
            if harness.sandbox.hidden(self.policy, real) or harness.sandbox.secret_file(real):
                raise ToolError(f"{path} holds secrets, which are never shown.")
            if writing and harness.sandbox.protected(self.policy, real):
                raise ToolError(
                    f"{path} is kept read-only: it's git's, which the user does, or it would run commands outside the sandbox."
                )

        if writing:
            folder = self.open(os.path.dirname(relative) or ".", os.O_PATH | os.O_DIRECTORY)
            try:
                check(pathlib.Path(os.readlink(f"/proc/self/fd/{folder}")) / os.path.basename(relative))
            finally:
                os.close(folder)
        if writing:
            flags |= os.O_NOFOLLOW
        if not flags & os.O_PATH:
            flags |= os.O_NONBLOCK
        # One in a folder added, or the agent's own, is opened beneath it, as one in the workspace is beneath that; one
        # outside them all, as outside mode reaches, has an absolute path, which may lead anywhere.
        base, inside, resolve = self.policy.workspace, relative, RESOLVE_BENEATH | RESOLVE_NO_MAGICLINKS
        if os.path.isabs(relative):
            given = pathlib.Path(relative)
            folder = next((folder for folder in self.policy.added if given.is_relative_to(folder)), None)
            folder = folder or self.own(given)
            if folder is not None:
                base, inside = folder, str(given.relative_to(folder)) or "."
            else:
                resolve = RESOLVE_NO_MAGICLINKS
        try:
            root = os.open(base, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        except FileNotFoundError:
            raise Missing(f"{path} doesn't exist.") from None
        try:
            how = _How(flags | os.O_CLOEXEC, mode if flags & os.O_CREAT else 0, resolve)
            descriptor = _libc.syscall(OPENAT2, root, os.fsencode(inside), ctypes.byref(how), ctypes.sizeof(how))
        finally:
            os.close(root)
        if descriptor < 0:
            number = ctypes.get_errno()
            if number == errno.EXDEV:
                raise ToolError(f"{path} leads outside the workspace.")
            if number == errno.ENOENT:
                raise Missing(f"{path} doesn't exist.")
            if number == errno.ELOOP and writing:
                raise ToolError(f"{path} is a link. Change the file it leads to instead.")
            raise ToolError(f"Couldn't open {path}: {os.strerror(number)}.")
        try:
            check(pathlib.Path(os.readlink(f"/proc/self/fd/{descriptor}")))
            found = os.fstat(descriptor)
            if not flags & os.O_PATH and not (stat.S_ISREG(found.st_mode) or stat.S_ISDIR(found.st_mode)):
                raise ToolError(f"{path} isn't a file or a folder.")
            if writing and found.st_nlink > 1:
                raise ToolError(f"{path} has other names, as hard links, which changing it would change too.")
        except ToolError:
            os.close(descriptor)
            raise
        return descriptor

    # What the file at path holds, or None if it doesn't exist.
    def data(self, path):
        try:
            descriptor = self.open(path, os.O_RDONLY)
        except Missing:
            return None
        with os.fdopen(descriptor, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise ToolError(f"{path} isn't a file.")
            return file.read()

    # The text of the file at path, or None if it doesn't exist.
    def text(self, path):
        data = self.data(path)
        if data is not None and not textual(data):
            raise ToolError(f"{path} isn't text: it has {len(data)} bytes of binary data. Change it with replace.")
        return None if data is None else decoded(data)

    # What the file at path holds, as a turn's changes keep it.
    def contents(self, path):
        return kept(self.data(path))

    # The agent saw what the file at path holds, as text, or as bytes for one that isn't text.
    def saw(self, path, held):
        self.seen[os.path.normpath(self.relative(path))] = digest(held)

    # The path of a file that may be written, relative to the workspace, or else ToolError saying why it can't be.
    def writable(self, path):
        relative = pathlib.PurePath(self.relative(path))
        if relative.name in ("", ".", ".."):
            raise ToolError(f"{path} isn't a file's path.")
        # One outside the workspace has an absolute path, which joined to it stays as it was.
        if harness.sandbox.protected(self.policy, self.policy.workspace / os.path.normpath(relative)):
            raise ToolError(
                f"{path} is kept read-only: it's git's, which the user does, or it would run commands outside the sandbox."
            )
        return relative

    # Raises ToolError unless the agent may change the file at path, what it holds given as saw takes it, or None if it
    # doesn't exist: one that may be written, and that it has seen as it is.
    def check_change(self, path, held):
        self.writable(path)
        if held is None:
            return
        seen = self.seen.get(os.path.normpath(self.relative(path)))
        if seen is None:
            raise ToolError(f"Read {path} before you change it.")
        if seen != digest(held):
            raise ToolError(f"{path} changed since you read it. Read it again before you change it.")

    # Writes what's given to path, making the folders it's in, each beneath the one before: text, bytes, or what a
    # turn's changes keep, as contents gives it.
    def write(self, path, given):
        relative = self.writable(path)
        # One with an absolute path, in a folder added, the agent's own or, with outside mode, anywhere, has its folders
        # made from that folder's, or from the root.
        folder, parts = ".", relative.parent.parts
        if relative.is_absolute():
            root = self.own(relative) or pathlib.PurePath("/")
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
        # It's emptied only once it's been checked.
        descriptor = self.open(str(relative), os.O_WRONLY | os.O_CREAT)
        with os.fdopen(descriptor, "wb") as file:
            file.truncate(0)
            file.write(encoded(given) if isinstance(given, str) else given)

    # Deletes the file at path, as undoing a change does to a file the agent made.
    def delete(self, path):
        relative = self.relative(path)
        folder = self.open(os.path.dirname(relative) or ".", os.O_PATH | os.O_DIRECTORY)
        try:
            os.unlink(os.path.basename(relative), dir_fd=folder)
        except FileNotFoundError:
            pass
        except OSError as error:
            raise ToolError(f"Couldn't delete {path}: {error.strerror}.") from None
        finally:
            os.close(folder)

    # The workspace's files under folder, as paths relative to the workspace, the folders above them first, without
    # following links or going into the skipped folders.
    def walk(self, folder="."):
        relative = self.relative(folder)
        descriptor = self.open(relative, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for top, folders, files, top_descriptor in os.fwalk(".", dir_fd=descriptor):
                folders[:] = sorted(name for name in folders if name not in harness.sandbox.SKIPPED)
                for name in sorted(files):
                    path = os.path.normpath(os.path.join(relative, top, name))
                    real = self.policy.workspace / path
                    if not harness.sandbox.hidden(self.policy, real) and not harness.sandbox.secret_file(real):
                        mode = os.stat(name, dir_fd=top_descriptor, follow_symlinks=False).st_mode
                        if stat.S_ISREG(mode):
                            yield path
        finally:
            os.close(descriptor)

    # What's at path, as ("file", its size in bytes) or ("folder", 0). Raises Missing if nothing is, or ToolError if it
    # can't be opened.
    def kind(self, path):
        descriptor = self.open(path, os.O_RDONLY)
        try:
            found = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        return ("folder", 0) if stat.S_ISDIR(found.st_mode) else ("file", found.st_size)


# A workspace's files where the kernel can't resolve a path beneath a folder, as on Windows: each path is resolved, and
# checked as open checks one, before it's used, so a link put in its way in between isn't caught.
class PathFiles(Files):
    # The real path that path leads to, and whether it's there.
    def _real(self, path, writing=False):
        relative = self.relative(path)
        given = self.policy.workspace / relative
        real = pathlib.Path(os.path.realpath(given))
        # One in a folder added, or the agent's own, has to stay in it, as one in the workspace does there; one outside
        # them all, as outside mode reaches, may lead anywhere.
        base = self.policy.workspace
        if os.path.isabs(relative):
            base = next((folder for folder in self.policy.added if given.is_relative_to(folder)), self.own(given))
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
        # One that isn't there is only checked before it's made.
        if found is None and not writing:
            return real, False
        if harness.sandbox.hidden(self.policy, real) or harness.sandbox.secret_file(real):
            raise ToolError(f"{path} holds secrets, which are never shown.")
        if writing and harness.sandbox.protected(self.policy, real):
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

    def kind(self, path):
        real, there = self._real(path)
        if not there:
            raise Missing(f"{path} doesn't exist.")
        return ("folder", 0) if real.is_dir() else ("file", real.stat().st_size)

    def data(self, path):
        real, there = self._real(path)
        if not there:
            return None
        if not real.is_file():
            raise ToolError(f"{path} isn't a file.")
        try:
            return real.read_bytes()
        except OSError as error:
            raise ToolError(f"Couldn't open {path}: {error.strerror}.") from None

    def write(self, path, given):
        self.writable(path)
        real, _ = self._real(path, writing=True)
        if isinstance(given, dict):
            given = base64.b64decode(given["data"])
        try:
            real.parent.mkdir(parents=True, exist_ok=True)
            real.write_bytes(encoded(given) if isinstance(given, str) else given)
        except OSError as error:
            raise ToolError(f"Couldn't write {path}: {error.strerror}.") from None

    # The name is deleted, not what it leads to, if it's a link.
    def delete(self, path):
        relative = self.relative(path)
        folder, there = self._real(os.path.dirname(relative) or ".")
        try:
            if there:
                (folder / os.path.basename(relative)).unlink(missing_ok=True)
        except OSError as error:
            raise ToolError(f"Couldn't delete {path}: {error.strerror}.") from None

    def walk(self, folder="."):
        relative = self.relative(folder)
        real, there = self._real(folder)
        if not there:
            raise Missing(f"{folder} doesn't exist.")
        if not real.is_dir():
            raise ToolError(f"{folder} isn't a folder.")
        for top, folders, files in os.walk(real):
            folders[:] = sorted(name for name in folders if name not in harness.sandbox.SKIPPED)
            for name in sorted(files):
                path = os.path.normpath(os.path.join(relative, os.path.relpath(top, real), name))
                whole = self.policy.workspace / path
                secret = harness.sandbox.hidden(self.policy, whole) or harness.sandbox.secret_file(whole)
                if not secret and stat.S_ISREG(os.lstat(os.path.join(top, name)).st_mode):
                    yield path


# The files of a workspace on this machine.
def local(policy):
    return Files(policy) if sys.platform == "linux" else PathFiles(policy)


# What RemoteFiles runs on the machine, by its first argument: resolve, kind, read, write, delete or walk.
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
# How long what's at a path stays known, in seconds, as the input's highlighting asks again with each key.
KNOWN = 3


# A workspace's files on another machine. The machine resolves each path, which has to be in the workspace, but for
# outside mode's.
class RemoteFiles(Files):
    def __init__(self, policy, host):
        super().__init__(policy)
        self.host = host
        # What's at each path, by its path from the workspace, as (when it was found, what kind gives or raises).
        self._known = {}

    def _run(self, *arguments, data=b""):
        skipped = " -o ".join(f"-name {shlex.quote(name)}" for name in sorted(harness.sandbox.SKIPPED))
        done = self.host.run(REMOTE_FILES.replace("SKIPPED", skipped), *arguments, data=data)
        if done.returncode == 255:
            raise ToolError(f"Couldn't reach {self.host.name}.")
        return done

    # The real path that path leads to on the machine, checked as open checks one here, and whether it's there.
    def _real(self, path, writing=False):
        relative = self.relative(path)
        given = relative if os.path.isabs(relative) else os.path.join(".", relative)
        done = self._run("resolve", given, str(self.policy.workspace))
        parts = os.fsdecode(done.stdout).split("\0")
        if done.returncode or len(parts) != 4:
            raise ToolError(f"Couldn't find {path} on {self.host.name}.")
        found, rest, link, names = parts
        real = pathlib.Path(found, rest)
        workspace = self.policy.workspace
        if not self.outside and real != workspace and not real.is_relative_to(workspace):
            raise ToolError(f"{path} leads outside the workspace.")
        if harness.sandbox.hidden(self.policy, real) or harness.sandbox.secret_file(real):
            raise ToolError(f"{path} holds secrets, which are never shown.")
        if writing and harness.sandbox.protected(self.policy, real):
            raise ToolError(f"{path} is kept read-only: it's git's, which the user does.")
        if writing and link == "1":
            raise ToolError(f"{path} is a link. Change the file it leads to instead.")
        if writing and names == "2":
            raise ToolError(f"{path} has other names, as hard links, which changing it would change too.")
        return real, not rest

    def kind(self, path):
        key = os.path.normpath(self.relative(path))
        if key in self._known and time.monotonic() - self._known[key][0] < KNOWN:
            found = self._known[key][1]
        else:
            try:
                real, there = self._real(path)
                if not there:
                    raise Missing(f"{path} doesn't exist.")
                done = self._run("kind", str(real))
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

    def data(self, path):
        real, there = self._real(path)
        if not there:
            return None
        done = self._run("read", str(real))
        if done.returncode == 3:
            raise ToolError(f"{path} isn't a file.")
        if done.returncode:
            raise ToolError(f"Couldn't read {path}.")
        return done.stdout

    def write(self, path, given):
        self.writable(path)
        real, _ = self._real(path, writing=True)
        if isinstance(given, dict):
            given = base64.b64decode(given["data"])
        self._known.clear()
        if self._run("write", str(real), data=encoded(given) if isinstance(given, str) else given).returncode:
            raise ToolError(f"Couldn't write {path}.")

    def delete(self, path):
        real, there = self._real(path)
        self._known.clear()
        if there and self._run("delete", str(real)).returncode:
            raise ToolError(f"Couldn't delete {path}.")

    # In the order Files.walk gives them: each folder's files, then its folders'.
    def walk(self, folder="."):
        relative = self.relative(folder)
        real, there = self._real(folder)
        if not there:
            raise Missing(f"{folder} doesn't exist.")
        done = self._run("walk", str(real))
        if done.returncode:
            raise ToolError(f"{folder} isn't a folder.")
        found = [
            pathlib.Path(os.path.normpath(os.path.join(relative, os.fsdecode(name))))
            for name in done.stdout.split(b"\0")
            if name
        ]
        for path in sorted(found, key=lambda path: (path.parent.parts, path.name)):
            whole = self.policy.workspace / path
            if not harness.sandbox.hidden(self.policy, whole) and not harness.sandbox.secret_file(whole):
                yield str(path)
