import os
import pathlib
import re
import shutil
import subprocess
import tempfile

import PySide6.QtCore

import harness.files

# Where each tab's review worktree is made, in a folder named for its session, which a window shows as its title.
ROOT = pathlib.Path.home() / ".cache" / "low-orbit" / "review"
# git, as run on your repository: the session's paths are only paths, and nothing in the repository can make it run a
# program to watch files.
GIT = ["git", "--literal-pathspecs", "-c", "core.fsmonitor=false", "-c", "safe.bareRepository=explicit"]


def git(folder, *arguments, given=None):
    return subprocess.run(
        [*GIT, "-C", str(folder), *arguments], input=given, capture_output=True, check=False, timeout=60
    )


# What a worktree has staged for each of paths, as git ls-files -s gives it, one record ending in NUL for each stage.
def staged(folder, paths):
    entries = {}
    for record in git(folder, "ls-files", "-s", "-z", "--", *paths).stdout.split(b"\0"):
        if b"\t" in record:
            path = os.fsdecode(record.split(b"\t", 1)[1])
            entries[path] = entries.get(path, b"") + record + b"\0"
    return entries


# Whether the app that made a review folder still runs, by the process id it left there; one from an app that ended
# without deleting it, as when it crashed, is deleted.
def alive(folder):
    try:
        os.kill(int((folder / "owner").read_text()), 0)
    except PermissionError:
        return True
    except OSError, ValueError:
        return False
    return True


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
        self._held = {}
        self._watcher = PySide6.QtCore.QFileSystemWatcher(self)
        self._timer = PySide6.QtCore.QTimer(self, singleShot=True, interval=300)
        self._watcher.directoryChanged.connect(lambda _: self._timer.start())
        self._timer.timeout.connect(self._stage)
        self._follower = PySide6.QtCore.QTimer(self, interval=1000)
        self._follower.timeout.connect(self._follow)
        if (app := PySide6.QtCore.QCoreApplication.instance()) is not None:
            app.aboutToQuit.connect(self.close)

    # Makes the worktree for paths, relative to the workspace, and gives its folder, or None if it can't. The
    # workspace's files are reached only through files.
    def make(self, workspace, paths, name, files):
        self.close()
        found = git(workspace, "rev-parse", "--show-toplevel", "--show-prefix")
        lines = os.fsdecode(found.stdout).split("\n")
        if found.returncode != 0 or len(lines) < 2:
            return None
        root, prefix = pathlib.Path(lines[0]), lines[1]
        given = [prefix + path for path in paths]
        ROOT.mkdir(parents=True, exist_ok=True)
        for old in ROOT.iterdir():
            if not alive(old):
                shutil.rmtree(old, ignore_errors=True)
        git(root, "worktree", "prune")
        # It starts from HEAD; in a repository with no commit yet, from an empty one, which no branch has.
        base = os.fsdecode(git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}").stdout).strip()
        if not base:
            empty = os.fsdecode(git(root, "hash-object", "-t", "tree", "-w", "--stdin", given=b"").stdout).strip()
            identity = ["-c", "user.name=Low-Orbit", "-c", "user.email=low-orbit@localhost"]
            made = git(root, *identity, "commit-tree", empty, "-m", "Nothing committed yet")
            base = os.fsdecode(made.stdout).strip() if made.returncode == 0 else ""
        made = pathlib.Path(tempfile.mkdtemp(dir=ROOT))
        (made / "owner").write_text(str(os.getpid()))
        folder = made / (re.sub(r"[^\w .-]+", "", name).strip() or "Session")
        if not base or git(root, "worktree", "add", "--no-checkout", "--detach", str(folder), base).returncode != 0:
            shutil.rmtree(made, ignore_errors=True)
            return None
        # It has what its commit has, with every other file left out of its working tree, and git told not to look for
        # them.
        git(folder, "read-tree", base)
        kept = {os.fsencode(path) for path in given}
        listed = git(folder, "ls-files", "-z").stdout.split(b"\0")
        others = b"".join(path + b"\0" for path in listed if path and path not in kept)
        git(folder, "update-index", "-z", "--skip-worktree", "--stdin", given=others)
        # The session's files are staged as the repository has them staged, and are as they are now.
        entries = staged(root, given)
        git(folder, "update-index", "-z", "--index-info", given=b"".join(entries.values()))
        missing = b"".join(os.fsencode(path) + b"\0" for path in given if path not in entries)
        git(folder, "update-index", "-z", "--force-remove", "--stdin", given=missing)
        self._tools = files
        self._held = {}
        for path, inner in zip(paths, given, strict=True):
            self._held[inner] = self._theirs(path)
            if self._held[inner] is None:
                continue
            target = folder / inner
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self._held[inner])
            if os.access(workspace / path, os.X_OK):
                target.chmod(0o755)
        self._folder, self._root, self._workspace = folder, root, workspace
        self._files, self._paths = list(paths), given
        self._staged = staged(folder, given)
        self._watcher.addPath(os.fsdecode(git(folder, "rev-parse", "--absolute-git-dir").stdout.strip()))
        self._follower.start()
        return folder

    # Stages in the repository what changed in the worktree since last time, file by file, so what was staged elsewhere
    # stays. With the index busy, it's tried again soon.
    def _stage(self):
        if self._folder is None:
            return
        now = staged(self._folder, self._paths)
        changed = [path for path in self._paths if now.get(path) != self._staged.get(path)]
        if not changed:
            return
        removed = b"".join(os.fsencode(path) + b"\0" for path in changed if path not in now)
        entries = b"".join(now[path] for path in changed if path in now)
        done = (
            not removed
            or git(self._root, "update-index", "-z", "--force-remove", "--stdin", given=removed).returncode == 0
        )
        if done and entries:
            done = git(self._root, "update-index", "-z", "--index-info", given=entries).returncode == 0
        if done:
            self._staged = now
        else:
            self._timer.start(500)

    # What the workspace's file at path holds, as bytes, or None if it's not there, or can't be read.
    def _theirs(self, path):
        try:
            return self._tools.data(path)
        except harness.files.ToolError:
            return None

    # Keeps each file the same in the worktree and the workspace: one changed on one side since they were last the same
    # is changed the same on the other; changed on both, the workspace's is kept.
    def _follow(self):
        if self._folder is None:
            return
        for path, inner in zip(self._files, self._paths, strict=True):
            mine = self._folder / inner
            here, there, held = read(mine), self._theirs(path), self._held.get(inner)
            if here == there:
                self._held[inner] = here
                continue
            try:
                if there == held and here is None:
                    self._tools.delete(path)
                elif there == held:
                    self._tools.write(path, here)
                elif there is None:
                    if mine.is_file() or mine.is_symlink():
                        mine.unlink()
                else:
                    mine.parent.mkdir(parents=True, exist_ok=True)
                    mine.write_bytes(there)
            except OSError, harness.files.ToolError:
                continue
            self._held[inner] = here if there == held else there

    def close(self):
        self._timer.stop()
        self._follower.stop()
        if paths := self._watcher.directories():
            self._watcher.removePaths(paths)
        if self._folder is not None:
            git(self._root, "worktree", "remove", "--force", str(self._folder))
            shutil.rmtree(self._folder.parent, ignore_errors=True)
            git(self._root, "worktree", "prune")
        self._folder = None
