from os import stat_result
from pathlib import Path
from subprocess import TimeoutExpired
from harness.sandbox import SandboxPolicy

import contextlib
import dataclasses
import fnmatch
import os
import shutil
import stat
import subprocess
import tempfile

import harness.sandbox
import harness.workspace_files

# Where the shell's state is saved inside the sandbox. The shell integration saves it to the path in LOW_ORBIT_STATE.
STATE_FOLDER = Path("/run/low-orbit")
# Variables that zsh sets itself or that each command's zsh is given, so they aren't carried to the next command.
SHELL_VARIABLES = {"PWD", "OLDPWD", "SHLVL", "_", "TERM", "ZDOTDIR", "LOW_ORBIT_ZDOTDIR"}
# How overlayfs marks a folder that hides everything in the folder below it, like one that was deleted and made again.
OPAQUE = "user.overlay.opaque"
# A repository that a command made is kept, except for what could make git run programs outside the sandbox: its hooks,
# a commondir, and every config setting but these.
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


# Whether a tab's commands in workspace can each write to a layer kept in root. They can't when root is inside the
# workspace.
def is_possible(workspace: Path, root: Path) -> bool:
    return not root.resolve().is_relative_to(workspace) and harness.sandbox.can_layer(workspace, root)


# Deletes one of a tab's folders, including the unreadable folder that an overlay leaves in its work folder.
def remove(folder: Path):
    if not folder.exists():
        return
    for top, folders, _ in os.walk(folder):
        for name in folders:
            path = os.path.join(top, name)
            if not os.path.islink(path):
                with contextlib.suppress(OSError):
                    os.chmod(path, 0o700)
    shutil.rmtree(folder, ignore_errors=True)


# What's pending of a tab's commands, kept in root, its session's pending folder, which is made when the first command
# runs. Each command writes to a fresh layer over the workspace, applied once it ends, so what it changed is known
# exactly. The tab's /tmp and its shell's state are kept too, so a reopened session carries on from them: a command
# starts in the last one's folder, with its exports.
class PendingChanges:
    def __init__(self, root: Path):
        self.root = root

    # The policy for a command, with a layer of its own. With saves, its shell's state is left for the next command.
    def make_policy(self, policy: SandboxPolicy, saves: bool = True) -> SandboxPolicy:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp, state = self.root / "tmp", self.root / "state"
        tmp.mkdir(exist_ok=True)
        state.mkdir(exist_ok=True)
        layer = Path(tempfile.mkdtemp(prefix="layer-", dir=self.root))
        upper, work = layer / "upper", layer / "work"
        upper.mkdir()
        work.mkdir()
        # Each added folder gets its own layer, kept beside the workspace's so that both are deleted together.
        added = {}
        for number, folder in enumerate(policy.added):
            inner = layer / "added" / str(number)
            (inner / "upper").mkdir(parents=True)
            (inner / "work").mkdir()
            added[folder] = (inner / "upper", inner / "work")
        variables = {}
        if saves:
            variables["LOW_ORBIT_STATE"] = str((STATE_FOLDER if policy.confined else state) / "environment")
        unset = set()
        directory = None
        try:
            saved = os.fsdecode((state / "environment").read_bytes())
        except OSError:
            saved = None
        if saved is not None:
            environment = dict(entry.split("=", 1) for entry in saved.split("\0") if "=" in entry)
            for name, value in environment.items():
                if name not in SHELL_VARIABLES and not name.startswith("LOW_ORBIT_") and os.environ.get(name) != value:
                    variables[name] = value
            # Secret variables are left out, since the sandbox unsets them itself.
            unset = {
                name
                for name in os.environ
                if name not in environment and name not in SHELL_VARIABLES and not harness.sandbox.is_secret(name)
            }
            # The command starts in the last one's folder only if it still exists and, in the sandbox, only if it's in
            # the workspace, an added folder or /tmp.
            last = Path(environment.get("PWD") or "/")
            if not policy.confined:
                directory = last if last.is_dir() else None
            elif (
                any(last.is_relative_to(folder) for folder in [policy.workspace, *policy.added]) and last.is_dir()
            ) or (last.is_relative_to("/tmp") and (tmp / last.relative_to("/tmp")).is_dir()):
                directory = last
        replaced = {**policy.replaced, Path("/tmp"): tmp, STATE_FOLDER: state} if policy.confined else policy.replaced
        return dataclasses.replace(
            policy,
            replaced=replaced,
            layer=(upper, work),
            added_layers=added,
            variables=variables,
            unset=sorted({*policy.unset, *unset}),
            directory=directory,
        )

    # Applies a command's layer under its policy. A workspace file changed since started, a time.time_ns(), keeps that
    # change, going by its status change time, which programs can't set. Returns the text files it changed, as
    # {path: (before, after)}, and the paths it left alone, as {path: why}.
    def apply_layer(self, policy: SandboxPolicy, started: int) -> tuple[dict[str, tuple], dict[str, str]]:
        changed = {}
        refused = {}
        upper = policy.layer[0]  # ty: ignore
        if not upper.is_dir():
            return changed, refused

        def is_made(path: str) -> bool:
            return any(part in harness.sandbox.GENERATED_FOLDERS for part in path.split("/"))

        def record(path: str, before: bytes | None, after: bytes | None):
            if is_made(path) or any(data is not None and b"\0" in data[:8192] for data in (before, after)):
                return
            if before != after:
                changed[path] = (
                    harness.workspace_files.encode_for_changes(before),
                    harness.workspace_files.encode_for_changes(after),
                )

        # Whether path may be changed. A path in a repository the command made isn't protected like git's other files.
        def is_allowed(path: str, found: stat_result | None, made_repository: bool = False) -> bool:
            real = policy.workspace / path
            if harness.sandbox.is_hidden(policy, real):
                refused[path] = "it holds secrets"
            elif harness.sandbox.is_protected(policy, real) and not made_repository:
                refused[path] = "it's kept read-only"
            elif found is not None and not stat.S_ISDIR(found.st_mode) and found.st_ctime_ns > started:
                refused[path] = "it changed while the command ran"
            else:
                return True
            return False

        def look(folder: int, name: str) -> stat_result | None:
            try:
                return os.stat(name, dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                return None

        def read(folder: int, name: str) -> bytes:
            with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=folder), "rb") as file:
                return file.read()

        # Deletes what the workspace has at path, which is name in folder, a descriptor. Returns whether it's gone.
        def delete(folder: int, name: str, path: str) -> bool:
            found = look(folder, name)
            if found is None:
                return True
            if not is_allowed(path, found):
                return False
            if stat.S_ISDIR(found.st_mode):
                inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
                try:
                    # Every entry is tried, even after one can't be deleted.
                    deleted = [delete(inner, entry, f"{path}/{entry}") for entry in sorted(os.listdir(inner))]
                finally:
                    os.close(inner)
                gone = all(deleted)
                if gone:
                    os.rmdir(name, dir_fd=folder)
                return gone
            before = read(folder, name) if stat.S_ISREG(found.st_mode) and not is_made(path) else None
            os.unlink(name, dir_fd=folder)
            if before is not None:
                record(path, before, None)
            return True

        # A config for a repository the command made, holding only the GIT_SETTINGS from the config the command wrote.
        # Git reads that config without its includes or the user's settings.
        def build_git_config(source: Path) -> bytes:
            environment = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(upper.parent),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
            }
            command = ["git", "config", "--file", str(source), "--no-includes", "--list", "-z"]
            listed = b""
            if stat.S_ISREG(os.lstat(source).st_mode):
                with contextlib.suppress(OSError, TimeoutExpired):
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

        # Applies the layer's folder at path to the workspace's, folder, a descriptor. In a repository the command
        # made, a folder with a HEAD is a git folder, and is applied without what could run programs.
        def merge_layer(layer: Path, folder: int, path: str, made_repository: bool = False):

            def merge_folder(
                source: Path, name: str, inner: str, given: stat_result, found: stat_result | None, repository: bool
            ):
                if found is not None and not stat.S_ISDIR(found.st_mode):
                    if not delete(folder, name, inner):
                        return
                    found = None
                if not is_allowed(inner, None, repository):
                    return
                # A new folder of generated files, like node_modules, is moved in whole, since it may be big.
                if is_made(inner) and found is None and not repository:
                    with contextlib.suppress(OSError):
                        os.removexattr(source, OPAQUE, follow_symlinks=False)
                    try:
                        os.rename(source, name, dst_dir_fd=folder)
                        return
                    except OSError:
                        pass
                if found is None:
                    os.mkdir(name, stat.S_IMODE(given.st_mode), dir_fd=folder)
                descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
                try:
                    merge_layer(source, descriptor, f"{inner}/", repository)
                finally:
                    os.close(descriptor)

            def merge_file(
                source: Path,
                name: str,
                inner: str,
                given: stat_result,
                found: stat_result | None,
                repository: bool,
                config: bool,
            ):
                if not is_allowed(inner, found, repository):
                    return
                data = build_git_config(source) if config else source.read_bytes()
                mode = stat.S_IMODE(given.st_mode) if stat.S_ISREG(given.st_mode) else 0o644
                before = None
                if found is not None and stat.S_ISREG(found.st_mode):
                    before = read(folder, name)
                    if before == data and stat.S_IMODE(found.st_mode) == mode:
                        return
                elif found is not None and not delete(folder, name, inner):
                    return
                flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
                with os.fdopen(os.open(name, flags, mode, dir_fd=folder), "wb") as file:
                    file.write(data)
                    os.fchmod(file.fileno(), mode)
                record(inner, before, data)

            def merge_link(source: Path, name: str, inner: str, found: stat_result | None, repository: bool):
                if not is_allowed(inner, found, repository) or (found is not None and not delete(folder, name, inner)):
                    return
                os.symlink(os.readlink(source), name, dir_fd=folder)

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
                    # A .git folder that wasn't there before is a repository the command made.
                    repository = made_repository or (name == ".git" and found is None and stat.S_ISDIR(given.st_mode))
                    config = git_folder and name in GIT_CONFIGS and not stat.S_ISDIR(given.st_mode)
                    if git_folder and name == "hooks":
                        continue
                    if git_folder and name == "commondir":
                        refused[inner] = "it would lead git to another folder's settings"
                        continue
                    # How overlayfs marks a deleted file.
                    if stat.S_ISCHR(given.st_mode) and given.st_rdev == 0:
                        delete(folder, name, inner)
                    elif stat.S_ISDIR(given.st_mode):
                        merge_folder(source, name, inner, given, found, repository)
                    elif stat.S_ISREG(given.st_mode) or config:
                        merge_file(source, name, inner, given, found, repository, config)
                    elif stat.S_ISLNK(given.st_mode):
                        merge_link(source, name, inner, found, repository)
                except OSError as error:
                    refused[inner] = (error.strerror or str(error)).lower()

        # Paths are relative to the workspace in its layer, and absolute in the added folders' layers.
        for folder, (top, _) in [(policy.workspace, policy.layer), *policy.added_layers.items()]:  # ty: ignore
            if not top.is_dir():
                continue
            root = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                merge_layer(top, root, "" if folder == policy.workspace else f"{folder}/")
            finally:
                os.close(root)
        remove(upper.parent)
        return changed, refused
