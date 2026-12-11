import contextlib
import dataclasses
import fnmatch
import os
import pathlib
import shutil
import stat
import subprocess
import tempfile

import harness.files
import harness.sandbox

# Where each tab keeps the layers its commands write to, with its /tmp and what its shell carries to the next command.
ROOT = pathlib.Path.home() / ".cache" / "low-orbit" / "layers"
# Where the shell's state is saved, inside the sandbox; the shell integration saves it there when LOW_ORBIT_STATE says.
STATE = pathlib.Path("/run/low-orbit")
# Variables zsh sets itself, or that each command's zsh is given, which aren't carried to the next.
OWN = {"PWD", "OLDPWD", "SHLVL", "_", "TERM", "ZDOTDIR", "LOW_ORBIT_ZDOTDIR"}
# How overlayfs marks a folder whose files below it are all gone, as when it was deleted and made again.
OPAQUE = "user.overlay.opaque"
# A repository a command made is kept, but for what could make git run programs outside the sandbox: its hooks, a
# commondir, and all of its config but these settings.
GIT_SETTINGS = [
    "core.repositoryformatversion",
    "core.filemode",
    "core.bare",
    "core.logallrefupdates",
    "core.ignorecase",
    "core.symlinks",
    "core.precomposeunicode",
    "extensions.objectformat",
    "extensions.refstorage",
    "extensions.partialclone",
    "remote.*.url",
    "remote.*.pushurl",
    "remote.*.fetch",
    "remote.*.promisor",
    "remote.*.partialclonefilter",
    "branch.*.remote",
    "branch.*.merge",
]
GIT_CONFIGS = ("config", "config.worktree")


# Whether the sandboxed commands of a tab in workspace can each write to a layer: not when its layers would be in the
# workspace itself, as when it's the home folder.
def possible(workspace):
    return not ROOT.resolve().is_relative_to(workspace) and harness.sandbox.layers(workspace, ROOT)


# Deletes one of a tab's folders, with the folder an overlay leaves in its work folder, which no one can read.
def remove(folder):
    if not folder.exists():
        return
    for top, folders, _ in os.walk(folder):
        for name in folders:
            path = os.path.join(top, name)
            if not os.path.islink(path):
                with contextlib.suppress(OSError):
                    os.chmod(path, 0o700)
    shutil.rmtree(folder, ignore_errors=True)


# A tab's layers. Each command writes to a fresh layer over the workspace, applied once it ends, so what it changed is
# known exactly. A command starts in the last one's folder, with its exports.
class Layers:
    def __init__(self):
        self._folder = None

    # The policy for a command, on a layer of its own. One that saves its state leaves it for the next to start from.
    def policy(self, policy, saves=True):
        if self._folder is None:
            ROOT.mkdir(parents=True, exist_ok=True)
            self._folder = pathlib.Path(tempfile.mkdtemp(dir=ROOT))
        tmp, state = self._folder / "tmp", self._folder / "state"
        tmp.mkdir(exist_ok=True)
        state.mkdir(exist_ok=True)
        layer = pathlib.Path(tempfile.mkdtemp(prefix="layer-", dir=self._folder))
        upper, work = layer / "upper", layer / "work"
        upper.mkdir()
        work.mkdir()
        # Each folder added has a layer of its own, beside the workspace's, so it goes with it.
        added = {}
        for number, folder in enumerate(policy.added):
            inner = layer / "added" / str(number)
            (inner / "upper").mkdir(parents=True)
            (inner / "work").mkdir()
            added[folder] = (inner / "upper", inner / "work")
        variables = {}
        if saves:
            variables["LOW_ORBIT_STATE"] = str((STATE if policy.confined else state) / "environment")
        unset = set()
        directory = None
        try:
            saved = os.fsdecode((state / "environment").read_bytes())
        except OSError:
            saved = None
        if saved is not None:
            environment = dict(entry.split("=", 1) for entry in saved.split("\0") if "=" in entry)
            for name, value in environment.items():
                if name not in OWN and not name.startswith("LOW_ORBIT_") and os.environ.get(name) != value:
                    variables[name] = value
            # Those the sandbox unsets itself are left to it.
            unset = {
                name
                for name in os.environ
                if name not in environment and name not in OWN and not harness.sandbox.secret(name)
            }
            # A folder that's gone isn't started in, nor in the sandbox, one that isn't in the workspace, a folder added
            # or /tmp.
            last = pathlib.Path(environment.get("PWD") or "/")
            if not policy.confined:
                directory = last if last.is_dir() else None
            elif (
                any(last.is_relative_to(folder) for folder in [policy.workspace, *policy.added]) and last.is_dir()
            ) or (last.is_relative_to("/tmp") and (tmp / last.relative_to("/tmp")).is_dir()):
                directory = last
        replaced = {**policy.replaced, pathlib.Path("/tmp"): tmp, STATE: state} if policy.confined else policy.replaced
        return dataclasses.replace(
            policy,
            replaced=replaced,
            layer=(upper, work),
            added_layers=added,
            variables=variables,
            unset=sorted({*policy.unset, *unset}),
            directory=directory,
        )

    # Applies a command's layer under its policy. A file changed since started (time.time_ns()) keeps that change, by
    # its status change time, which can't be set. Gives the text files it changed, as {path: (before, after)}, and those
    # it didn't, as {path: why}.
    def apply(self, policy, started):
        changed = {}
        refused = {}
        upper = policy.layer[0]
        if not upper.is_dir():
            return changed, refused

        def made(path):
            return any(part in harness.sandbox.SKIPPED for part in path.split("/"))

        def record(path, before, after):
            if made(path) or any(data is not None and b"\0" in data[:8192] for data in (before, after)):
                return
            if before != after:
                changed[path] = (harness.files.kept(before), harness.files.kept(after))

        # Whether path may be changed. One in a repository the command made isn't protected as git's files are.
        def allowed(path, found, made_repository=False):
            real = policy.workspace / path
            if harness.sandbox.hidden(policy, real):
                refused[path] = "it holds secrets"
            elif harness.sandbox.protected(policy, real) and not made_repository:
                refused[path] = "it's kept read-only"
            elif found is not None and not stat.S_ISDIR(found.st_mode) and found.st_ctime_ns > started:
                refused[path] = "it changed while the command ran"
            else:
                return True
            return False

        def look(folder, name):
            try:
                return os.stat(name, dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                return None

        def read(folder, name):
            with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=folder), "rb") as file:
                return file.read()

        # Deletes what the workspace has at path, the name in folder, a descriptor; whether it's gone.
        def delete(folder, name, path):
            found = look(folder, name)
            if found is None:
                return True
            if not allowed(path, found):
                return False
            if stat.S_ISDIR(found.st_mode):
                inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
                try:
                    # Every entry is tried, even after one is kept.
                    deleted = [delete(inner, entry, f"{path}/{entry}") for entry in sorted(os.listdir(inner))]
                finally:
                    os.close(inner)
                gone = all(deleted)
                if gone:
                    os.rmdir(name, dir_fd=folder)
                return gone
            before = read(folder, name) if stat.S_ISREG(found.st_mode) and not made(path) else None
            os.unlink(name, dir_fd=folder)
            if before is not None:
                record(path, before, None)
            return True

        # A config for a repository the command made, with only the settings kept from the one it made, as git reads it,
        # without what it includes, or any settings of yours.
        def git_config(source):
            environment = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(upper.parent),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
            }
            command = ["git", "config", "--file", str(source), "--no-includes", "--list", "-z"]
            listed = b""
            if stat.S_ISREG(os.lstat(source).st_mode):
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    run = subprocess.run(
                        command, check=False, capture_output=True, env=environment, cwd=upper.parent, timeout=10
                    )
                    listed = run.stdout if run.returncode == 0 else b""
            sections = {}
            for entry in filter(None, os.fsdecode(listed).split("\0")):
                key, _, value = entry.partition("\n")
                if any(fnmatch.fnmatchcase(key, pattern) for pattern in GIT_SETTINGS):
                    section, name = key.split(".", 1)[0], key.rsplit(".", 1)[1]
                    middle = key[len(section) + 1 : len(key) - len(name) - 1]
                    sections.setdefault((section, middle), []).append((name, value))
            lines = []
            for (section, middle), entries in sections.items():
                quoted = middle.replace("\\", "\\\\").replace('"', '\\"')
                lines.append(f'[{section} "{quoted}"]' if middle else f"[{section}]")
                for name, value in entries:
                    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
                    lines.append(f'\t{name} = "{escaped}"')
            return os.fsencode("".join(f"{line}\n" for line in lines))

        # Applies the layer's folder at path to the workspace's, folder, a descriptor. Inside a repository the command
        # made, a git folder, one with a HEAD, gives git's own files with what could run programs left out.
        def merge(layer, folder, path, made_repository=False):
            names = sorted(os.listdir(layer))
            git_folder = made_repository and "HEAD" in names
            with contextlib.suppress(OSError):
                if os.getxattr(layer, OPAQUE, follow_symlinks=False) == b"y":
                    for name in sorted(set(os.listdir(folder)) - set(names)):
                        delete(folder, name, f"{path}{name}")
            for name in names:
                source = layer / name
                inner = f"{path}{name}"
                try:
                    given = os.lstat(source)
                    found = look(folder, name)
                    # A repository's .git that wasn't there before, which the command made.
                    repository = made_repository or (name == ".git" and found is None and stat.S_ISDIR(given.st_mode))
                    config = git_folder and name in GIT_CONFIGS and not stat.S_ISDIR(given.st_mode)
                    if git_folder and name == "hooks":
                        continue
                    if git_folder and name == "commondir":
                        refused[inner] = "it would lead git to another folder's settings"
                        continue
                    # A file deleted, as overlayfs marks one.
                    if stat.S_ISCHR(given.st_mode) and given.st_rdev == 0:
                        delete(folder, name, inner)
                    elif stat.S_ISDIR(given.st_mode):
                        if found is not None and not stat.S_ISDIR(found.st_mode):
                            if not delete(folder, name, inner):
                                continue
                            found = None
                        if not allowed(inner, None, repository):
                            continue
                        # A folder of what tools made, new, is moved in whole, as it may be big, like node_modules.
                        if made(inner) and found is None and not repository:
                            with contextlib.suppress(OSError):
                                os.removexattr(source, OPAQUE, follow_symlinks=False)
                            try:
                                os.rename(source, name, dst_dir_fd=folder)
                                continue
                            except OSError:
                                pass
                        if found is None:
                            os.mkdir(name, stat.S_IMODE(given.st_mode), dir_fd=folder)
                        descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
                        try:
                            merge(source, descriptor, f"{inner}/", repository)
                        finally:
                            os.close(descriptor)
                    elif stat.S_ISREG(given.st_mode) or config:
                        if not allowed(inner, found, repository):
                            continue
                        data = git_config(source) if config else source.read_bytes()
                        mode = stat.S_IMODE(given.st_mode) if stat.S_ISREG(given.st_mode) else 0o644
                        before = None
                        if found is not None and stat.S_ISREG(found.st_mode):
                            before = read(folder, name)
                            if before == data and stat.S_IMODE(found.st_mode) == mode:
                                continue
                        elif found is not None and not delete(folder, name, inner):
                            continue
                        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
                        with os.fdopen(os.open(name, flags, mode, dir_fd=folder), "wb") as file:
                            file.write(data)
                            os.fchmod(file.fileno(), mode)
                        record(inner, before, data)
                    elif stat.S_ISLNK(given.st_mode):
                        if not allowed(inner, found, repository) or (
                            found is not None and not delete(folder, name, inner)
                        ):
                            continue
                        os.symlink(os.readlink(source), name, dir_fd=folder)
                except OSError as error:
                    refused[inner] = (error.strerror or str(error)).lower()

        # The workspace's layer, with paths relative to it, and those of the folders added, with absolute paths.
        for folder, (top, _) in [(policy.workspace, policy.layer), *policy.added_layers.items()]:
            if not top.is_dir():
                continue
            root = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                merge(top, root, "" if folder == policy.workspace else f"{folder}/")
            finally:
                os.close(root)
        remove(upper.parent)
        return changed, refused

    def close(self):
        if self._folder is not None:
            remove(self._folder)
            self._folder = None
