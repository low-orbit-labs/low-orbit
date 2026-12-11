import os
import pathlib
import re
import shutil
import subprocess
import tempfile

import PySide6.QtCore

import harness.diffs
import harness.files

# The names a review's conflicts are marked with, for what's current, what was before, and the session's.
LABELS = ["Current", "Before", "Session"]
CONFLICT = re.compile(rb"^<<<<<<< ", re.MULTILINE)
# git, as run on your repository: the session's paths are only paths, and nothing in the repository can make it run a
# program to watch files.
GIT = ["git", "--literal-pathspecs", "-c", "core.fsmonitor=false", "-c", "safe.bareRepository=explicit"]


def git(folder, *arguments, given=None):
    return subprocess.run(
        [*GIT, "-C", str(folder), *arguments],
        input=given,
        capture_output=True,
        check=False,
        timeout=60,
        creationflags=harness.diffs.HIDDEN,
    )


# Stages in folder's index each of paths as entries has it, a path's records as staged gives them, or unstages one it has
# none for. Gives whether it could, as it can't while the index is busy.
def restage(folder, paths, entries):
    removed = b"".join(os.fsencode(path) + b"\0" for path in paths if path not in entries)
    given = b"".join(entries[path] for path in paths if path in entries)
    done = not removed or git(folder, "update-index", "-z", "--force-remove", "--stdin", given=removed).returncode == 0
    return done and (not given or git(folder, "update-index", "-z", "--index-info", given=given).returncode == 0)


# What a worktree has staged for each of paths, as git ls-files -s gives it, one record ending in NUL for each stage.
def staged(folder, paths):
    entries = {}
    for record in git(folder, "ls-files", "-s", "-z", "--", *paths).stdout.split(b"\0"):
        if b"\t" in record:
            path = os.fsdecode(record.split(b"\t", 1)[1])
            entries[path] = entries.get(path, b"") + record + b"\0"
    return entries


# Deletes a review worktree, and has the repository it's of forget it.
def drop(worktree):
    common = git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
    shutil.rmtree(worktree, ignore_errors=True)
    if common.returncode == 0:
        found = f"--git-dir={os.fsdecode(common.stdout).strip()}"
        subprocess.run(
            [*GIT, found, "worktree", "prune"],
            capture_output=True,
            check=False,
            timeout=60,
            creationflags=harness.diffs.HIDDEN,
        )


# Deletes the review worktrees in a session's folder, its subagents' too, as the session is deleted.
def forget(folder):
    for worktree in [*folder.glob("review/*/"), *folder.glob("subagents/*/review/*/")]:
        drop(worktree)


# What's current, with what the session changed of it since base merged in, as (what it makes, whether it's clean): with
# conflict markers where both changed the same lines; a file one side has and the other doesn't is merged as empty. A
# file that isn't text can't be merged, so it's the session's, and not clean.
def merged(current, base, theirs):
    if current == theirs or base == theirs:
        return current, True
    if current == base:
        return theirs, True
    if any(side is not None and b"\0" in side[:8192] for side in (current, base, theirs)):
        return theirs, False
    with tempfile.TemporaryDirectory() as made:
        names = []
        for name, side in zip(("current", "base", "theirs"), (current, base, theirs), strict=True):
            (pathlib.Path(made) / name).write_bytes(side or b"")
            names.append(name)
        labels = [option for label in LABELS for option in ("-L", label)]
        done = harness.diffs.alone(made, "merge-file", "-p", *labels, *names)
    if done.returncode < 0 or done.returncode > 127:
        return theirs, False
    return done.stdout, done.returncode == 0


# Whether a file still has the conflict markers merged gave it.
def marked(held):
    return held is not None and CONFLICT.search(held) is not None


def read(path):
    try:
        return path.read_bytes() if path.is_file() and not path.is_symlink() else None
    except OSError:
        return None


# A session's changes to stage, in a worktree holding only the files it changed. Staging there stages in the repository,
# and changes to its files and the workspace's follow each other. It's made again each time it's opened.
class Review(PySide6.QtCore.QObject):
    def __init__(self, parent=None):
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
        self._watcher = PySide6.QtCore.QFileSystemWatcher(self)
        self._timer = PySide6.QtCore.QTimer(self, singleShot=True, interval=300)
        self._watcher.directoryChanged.connect(lambda _: self._timer.start())
        self._timer.timeout.connect(self._stage)
        self._follower = PySide6.QtCore.QTimer(self, interval=1000)
        self._follower.timeout.connect(self._follow)
        if (app := PySide6.QtCore.QCoreApplication.instance()) is not None:
            app.aboutToQuit.connect(self.close)

    # Makes the worktree in folder, the session's, for paths, relative to the workspace, that the session changed, from its
    # patch, rebased onto what's current: each file starts as the repository has it staged, or as the workspace has it
    # if it isn't, and what the patch changes of it is merged in, with conflict markers where both changed the same lines.
    # Changes are the session's, as its turns keep them. Gives its folder, or None if it can't be made. The one made
    # before is made again. The workspace's files are reached only through files.
    def make(self, folder, patch, changes, workspace, paths, name, files):
        self.close()
        found = git(workspace, "rev-parse", "--show-toplevel", "--show-prefix")
        lines = os.fsdecode(found.stdout).split("\n")
        if found.returncode != 0 or len(lines) < 2:
            return None
        root, prefix = pathlib.Path(lines[0]), lines[1]
        given = [prefix + path for path in paths]
        before = {path: change["before"] for path, change in changes.items()}
        try:
            after = harness.diffs.patched(patch.read_bytes(), before)
        except OSError:
            after = None
        # One that doesn't apply, as when it was changed by hand, gives way to the changes it was made from.
        if after is None:
            after = {path: harness.diffs.data(change.get("after")) for path, change in changes.items()}
        for old in folder.glob("*/"):
            drop(old)
        git(root, "worktree", "prune")
        # It starts from HEAD; in a repository with no commit yet, from an empty one, which no branch has.
        base = os.fsdecode(git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}").stdout).strip()
        if not base:
            empty = os.fsdecode(git(root, "hash-object", "-t", "tree", "-w", "--stdin", given=b"").stdout).strip()
            identity = ["-c", "user.name=Low-Orbit", "-c", "user.email=low-orbit@localhost"]
            made = git(root, *identity, "commit-tree", empty, "-m", "Nothing committed yet")
            base = os.fsdecode(made.stdout).strip() if made.returncode == 0 else ""
        worktree = folder / (re.sub(r"[^\w .-]+", "", name).strip() or "Session")
        folder.mkdir(parents=True, exist_ok=True)
        if not base or git(root, "worktree", "add", "--no-checkout", "--detach", str(worktree), base).returncode != 0:
            return None
        # It has what its commit has, with every other file left out of its working tree, and git told not to look for
        # them.
        git(worktree, "read-tree", base)
        kept = {os.fsencode(path) for path in given}
        listed = git(worktree, "ls-files", "-z").stdout.split(b"\0")
        others = b"".join(path + b"\0" for path in listed if path and path not in kept)
        git(worktree, "update-index", "-z", "--skip-worktree", "--stdin", given=others)
        # The session's files are staged as the repository has them staged.
        self._repository = staged(root, given)
        restage(worktree, given, self._repository)
        self._tools = files
        self._held = {}
        for path, inner in zip(paths, given, strict=True):
            there = self._theirs(path)
            current = git(root, "cat-file", "blob", f":0:{inner}")
            current = current.stdout if current.returncode == 0 else there
            mine, clean = merged(current, harness.diffs.data(before.get(path)), after.get(path))
            target = worktree / inner
            if mine is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(mine)
                if os.access(workspace / path, os.X_OK):
                    target.chmod(0o755)
            # What each side last held, and what a change in the worktree is carried to the workspace from: what it
            # holds, or with conflicts, the session's, which the workspace has, until they're resolved.
            self._held[inner] = (mine, there, mine if clean else after.get(path))
        self._folder, self._root, self._workspace = worktree, root, workspace
        self._files, self._paths = list(paths), given
        self._staged = staged(worktree, given)
        self._watcher.addPath(os.fsdecode(git(worktree, "rev-parse", "--absolute-git-dir").stdout.strip()))
        self._follower.start()
        return worktree

    # Stages in the repository what changed in the worktree since last time, file by file, so what was staged elsewhere
    # stays; but a file staged in the repository from outside since is left for _follow to take in, as the repository's
    # staging wins. With the index busy, it's tried again soon.
    def _stage(self):
        if self._folder is None:
            return
        now = staged(self._folder, self._paths)
        theirs = staged(self._root, self._paths)
        changed = [
            path
            for path in self._paths
            if now.get(path) != self._staged.get(path) and theirs.get(path) == self._repository.get(path)
        ]
        if not changed:
            return
        if not restage(self._root, changed, now):
            self._timer.start(500)
            return
        for path in changed:
            self._staged[path] = self._repository[path] = now.get(path)

    # What the workspace's file at path holds, as bytes, or None if it's not there, or can't be read.
    def _theirs(self, path):
        try:
            return self._tools.data(path)
        except harness.files.ToolError:
            return None

    # Keeps the worktree following what's staged in the repository, and it and the workspace following each other: a
    # change made on one side since they were last seen is merged into the other, but for one that would conflict there;
    # changed on both, the workspace's is kept. One in a file that still has conflict markers isn't carried to the
    # workspace until they're resolved.
    def _follow(self):
        if self._folder is None:
            return
        # What's staged of a file in the repository from outside is staged the same in the worktree, as staged there
        # already, so neither undoes the other's.
        theirs = staged(self._root, self._paths)
        outside = [path for path in self._paths if theirs.get(path) != self._repository.get(path)]
        if outside and restage(self._folder, outside, theirs):
            for path in outside:
                self._staged[path] = self._repository[path] = theirs.get(path)
        for path, inner in zip(self._files, self._paths, strict=True):
            mine = self._folder / inner
            here, there = read(mine), self._theirs(path)
            held_here, held_there, carried = self._held[inner]
            try:
                if there != held_there:
                    result, clean = merged(here, held_there, there)
                    if clean and result != here:
                        if result is None:
                            mine.unlink(missing_ok=True)
                        else:
                            mine.parent.mkdir(parents=True, exist_ok=True)
                            mine.write_bytes(result)
                        here = result
                    carried = here if clean and not marked(here) else carried
                elif here != held_here and not marked(here):
                    result, clean = merged(there, carried, here)
                    if clean and result != there:
                        if result is None:
                            self._tools.delete(path)
                        else:
                            self._tools.write(path, result)
                        there = result
                    carried = here
            except OSError, harness.files.ToolError:
                continue
            self._held[inner] = (here, there, carried)

    # Stops following and staging; the worktree is kept, in the session's folder, until the session is deleted.
    def close(self):
        self._timer.stop()
        self._follower.stop()
        if paths := self._watcher.directories():
            self._watcher.removePaths(paths)
        self._folder = None
