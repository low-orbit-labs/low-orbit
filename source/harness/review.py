from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from PySide6.QtCore import QCoreApplication, QFileSystemWatcher, QObject, QTimer
from gui.meta_commands import MetacommandError
from harness.workspace_files import ToolError, WorkspaceFiles

import os
import re
import shutil
import subprocess

import harness.diffs

# The labels on a review's conflict markers: the current file, the file before, and the session's.
CONFLICT_LABELS = ["Current", "Before", "Session"]
CONFLICT_MARKER = re.compile(rb"^<<<<<<< ", re.MULTILINE)
# git as run on the user's repository. The session's paths are taken literally, not as patterns, and the repository
# can't make git run a program to watch files.
GIT_COMMAND = ["git", "--literal-pathspecs", "-c", "core.fsmonitor=false", "-c", "safe.bareRepository=explicit"]


def run_git(folder: Path, *arguments: str, given: bytes | None = None) -> CompletedProcess[bytes]:
    return subprocess.run(
        [*GIT_COMMAND, "-C", str(folder), *arguments],
        input=given,
        capture_output=True,
        check=False,
        timeout=60,
        creationflags=harness.diffs.NO_WINDOW_FLAG,
    )


# Stages each of paths in folder's index as entries has it, in the form list_staged returns, and unstages a path that
# entries lacks. Returns whether it could, which it can't while the index is busy.
def restage(folder: Path, paths: list[str], entries: dict[str, bytes]) -> bool:
    removed = b"".join(os.fsencode(path) + b"\0" for path in paths if path not in entries)
    given = b"".join(entries[path] for path in paths if path in entries)
    done = (
        not removed or run_git(folder, "update-index", "-z", "--force-remove", "--stdin", given=removed).returncode == 0
    )
    return done and (not given or run_git(folder, "update-index", "-z", "--index-info", given=given).returncode == 0)


# What a worktree has staged for each of paths, as {path: git ls-files -s records}, one record ending in NUL per stage.
def list_staged(folder: Path, paths: list[str]) -> dict[str, bytes]:
    entries = {}
    for record in run_git(folder, "ls-files", "-s", "-z", "--", *paths).stdout.split(b"\0"):
        if b"\t" in record:
            path = os.fsdecode(record.split(b"\t", 1)[1])
            entries[path] = entries.get(path, b"") + record + b"\0"
    return entries


# Deletes a review worktree and has its repository forget it.
def drop(worktree: Path):
    common = run_git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
    shutil.rmtree(worktree, ignore_errors=True)
    if common.returncode == 0:
        found = f"--git-dir={os.fsdecode(common.stdout).strip()}"
        subprocess.run(
            [*GIT_COMMAND, found, "worktree", "prune"],
            capture_output=True,
            check=False,
            timeout=60,
            creationflags=harness.diffs.NO_WINDOW_FLAG,
        )


# Merges the change from base to theirs into current. Returns (the result, whether it's clean), with conflict markers
# where both changed the same lines. A file that one side lacks is merged as an empty one. A file that isn't text can't
# be merged, so the result is theirs, and not clean.
def merge_contents(current: bytes | None, base: bytes | None, theirs: bytes | None) -> tuple[bytes | None, bool]:
    if current == theirs or base == theirs:
        return current, True
    if current == base:
        return theirs, True
    if any(side is not None and b"\0" in side[:8192] for side in (current, base, theirs)):
        return theirs, False
    with TemporaryDirectory() as made:
        names = []
        for name, side in zip(("current", "base", "theirs"), (current, base, theirs), strict=True):
            (Path(made) / name).write_bytes(side or b"")
            names.append(name)
        labels = [option for label in CONFLICT_LABELS for option in ("-L", label)]
        done = harness.diffs.run_alone(made, "merge-file", "-p", *labels, *names)
    if done.returncode < 0 or done.returncode > 127:
        return theirs, False
    return done.stdout, done.returncode == 0


def read(path: Path) -> bytes | None:
    try:
        return path.read_bytes() if path.is_file() and not path.is_symlink() else None
    except OSError:
        return None


# A worktree holding only the files a session changed, for the user to stage. Staging there stages in the repository,
# and edits to its files and the workspace's follow each other. It's made again each time it's opened.
class Review(QObject):
    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        # _staged is what the worktree had staged when the repository last matched it; _held is what both copies of
        # each file last held.
        self._folder = None
        self._root = None
        self._workspace = None
        self._files = []
        self._tools = None
        self._paths = []
        self._staged = {}
        # What the repository had staged of each of the paths when the worktree last matched it.
        self._repository = {}
        self._held = {}
        self._watcher = QFileSystemWatcher(self)
        self._timer = QTimer(self, singleShot=True, interval=300)
        self._watcher.directoryChanged.connect(lambda _: self._timer.start())
        self._timer.timeout.connect(self._stage)
        self._follower = QTimer(self, interval=1000)
        self._follower.timeout.connect(self._follow)
        if (app := QCoreApplication.instance()) is not None:
            app.aboutToQuit.connect(self.close)

    # Makes the worktree in folder, the session's, replacing any made before, for the paths the session changed, which
    # are relative to the workspace. Each file starts as the repository has it staged, or as the workspace has it if it
    # isn't staged. The session's changes, as its turns keep them, are then merged in, with conflict markers where both
    # changed the same lines. Returns the worktree's folder, or raises MetacommandError with why it can't be made. The
    # workspace's files are reached only through files.
    def make_worktree(
        self,
        folder: Path,
        changes: dict[str, dict],
        workspace: Path,
        paths: list[str],
        name: str,
        files: WorkspaceFiles,
    ) -> Path:

        # The repository's top folder, and the workspace's path in it.
        def find_repository() -> tuple[Path, str]:
            found = run_git(workspace, "rev-parse", "--show-toplevel", "--show-prefix")
            lines = os.fsdecode(found.stdout).split("\n")
            if found.returncode != 0 or len(lines) < 2:
                raise MetacommandError("The meta-command `/git` needs the workspace to be in a git repository.")
            root, prefix = Path(lines[0]), lines[1]
            return root, prefix

        # The worktree starts from HEAD or, in a repository with no commit yet, from an empty commit on no branch.
        def find_base() -> str:
            base = os.fsdecode(run_git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}").stdout).strip()
            if not base:
                empty = os.fsdecode(
                    run_git(root, "hash-object", "-t", "tree", "-w", "--stdin", given=b"").stdout
                ).strip()
                identity = ["-c", "user.name=Low-Orbit", "-c", "user.email=low-orbit@localhost"]
                made = run_git(root, *identity, "commit-tree", empty, "-m", "Nothing committed yet")
                base = os.fsdecode(made.stdout).strip() if made.returncode == 0 else ""
            return base

        # Adds the review's worktree, which starts from base.
        def add_worktree(base: str) -> Path:
            worktree = folder / (re.sub(r"[^\w .-]+", "", name).strip() or "Session")
            folder.mkdir(parents=True, exist_ok=True)
            if (
                not base
                or run_git(root, "worktree", "add", "--no-checkout", "--detach", str(worktree), base).returncode != 0
            ):
                raise MetacommandError("The meta-command `/git` couldn't make a worktree for the review.")
            # Its index holds everything in its commit, but only the session's files are in its working tree. The others
            # are marked skip-worktree, so git doesn't look for them.
            run_git(worktree, "read-tree", base)
            kept = {os.fsencode(path) for path in given}
            listed = run_git(worktree, "ls-files", "-z").stdout.split(b"\0")
            others = b"".join(path + b"\0" for path in listed if path and path not in kept)
            run_git(worktree, "update-index", "-z", "--skip-worktree", "--stdin", given=others)
            return worktree

        # Writes the file to the worktree, with the session's changes merged in.
        def merge_file(path: str, inner: str):
            there = self._read_theirs(path)
            current = run_git(root, "cat-file", "blob", f":0:{inner}")
            current = current.stdout if current.returncode == 0 else there
            mine, clean = merge_contents(current, harness.diffs.get_data(before.get(path)), after.get(path))
            target = worktree / inner
            if mine is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(mine)
                if os.access(workspace / path, os.X_OK):
                    target.chmod(0o755)
            # What each side last held, and the base that a worktree change is carried to the workspace from: the
            # worktree's file or, until its conflicts are resolved, the session's version, which the workspace has.
            self._held[inner] = (mine, there, mine if clean else after.get(path))

        self.close()
        root, prefix = find_repository()
        given = [prefix + path for path in paths]
        before = {path: change["before"] for path, change in changes.items()}
        after = {path: harness.diffs.get_data(change.get("after")) for path, change in changes.items()}
        for old in folder.glob("*/"):
            drop(old)
        run_git(root, "worktree", "prune")
        worktree = add_worktree(find_base())
        # The session's files are staged as the repository has them staged.
        self._repository = list_staged(root, given)
        restage(worktree, given, self._repository)
        self._tools = files
        self._held = {}
        for path, inner in zip(paths, given, strict=True):
            merge_file(path, inner)
        self._folder, self._root, self._workspace = worktree, root, workspace
        self._files, self._paths = list(paths), given
        self._staged = list_staged(worktree, given)
        self._watcher.addPath(os.fsdecode(run_git(worktree, "rev-parse", "--absolute-git-dir").stdout.strip()))
        self._follower.start()
        return worktree

    # Stops following and staging. The worktree stays in the session's folder until the session is deleted.
    def close(self):
        self._timer.stop()
        self._follower.stop()
        if paths := self._watcher.directories():
            self._watcher.removePaths(paths)
        self._folder = None

    # Stages in the repository what was staged in the worktree since last time, file by file, so what was staged
    # elsewhere stays. A file staged in the repository from outside since then is left for _follow, because the
    # repository's staging wins. If the index is busy, it tries again soon.
    def _stage(self):
        if self._folder is None:
            return
        now = list_staged(self._folder, self._paths)
        theirs = list_staged(self._root, self._paths)  # ty: ignore
        changed = [
            path
            for path in self._paths
            if now.get(path) != self._staged.get(path) and theirs.get(path) == self._repository.get(path)
        ]
        if not changed:
            return
        if not restage(self._root, changed, now):  # ty: ignore
            self._timer.start(500)
            return
        for path in changed:
            self._staged[path] = self._repository[path] = now.get(path)  # ty: ignore

    # What the workspace's file at path holds, as bytes, or None if it's not there, or can't be read.
    def _read_theirs(self, path: str) -> bytes | None:
        try:
            return self._tools.read_data(path)
        except ToolError:
            return None

    # Keeps the worktree's staging in step with the repository's, and its files in step with the workspace's. A change
    # made on one side since the last look is merged into the other, unless it would conflict there. If both sides
    # changed, the workspace's change wins. A worktree file that still has conflict markers isn't carried to the
    # workspace until they're resolved.
    def _follow(self):

        # Whether a file still has the conflict markers that merge put in.
        def is_marked(held: bytes | None) -> bool:
            return held is not None and CONFLICT_MARKER.search(held) is not None

        if self._folder is None:
            return
        # A file staged in the repository from outside is staged the same way in the worktree, and recorded as already
        # staged there, so neither side undoes the other's staging.
        theirs = list_staged(self._root, self._paths)  # ty: ignore
        outside = [path for path in self._paths if theirs.get(path) != self._repository.get(path)]
        if outside and restage(self._folder, outside, theirs):
            for path in outside:
                self._staged[path] = self._repository[path] = theirs.get(path)  # ty: ignore
        for path, inner in zip(self._files, self._paths, strict=True):
            mine = self._folder / inner
            here, there = read(mine), self._read_theirs(path)
            held_here, held_there, carried = self._held[inner]
            try:
                if there != held_there:
                    result, clean = merge_contents(here, held_there, there)
                    if clean and result != here:
                        if result is None:
                            mine.unlink(missing_ok=True)
                        else:
                            mine.parent.mkdir(parents=True, exist_ok=True)
                            mine.write_bytes(result)
                        here = result
                    carried = here if clean and not is_marked(here) else carried
                elif here != held_here and not is_marked(here):
                    result, clean = merge_contents(there, carried, here)
                    if clean and result != there:
                        if result is None:
                            self._tools.delete(path)
                        else:
                            self._tools.write(path, result)
                        there = result
                    carried = here
            except OSError, ToolError:
                continue
            self._held[inner] = (here, there, carried)
