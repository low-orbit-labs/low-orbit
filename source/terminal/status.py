import pathlib
import re
import time

import PySide6.QtCore
import shiboken6

import gui.status
import terminal.toolchains


class Status(PySide6.QtCore.QObject):
    def __init__(self, folder, parent=None):
        super().__init__(parent)
        self._left = gui.status.Segments(self)
        self._right = gui.status.Segments(self)
        self._folder = pathlib.Path(folder)
        self._root = None
        self._git = None
        self._git_running = False
        self._found = []
        self._versions = {}
        self._asking = set()

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def left(self):
        return self._left

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def right(self):
        return self._right

    @PySide6.QtCore.Slot(str)
    def move(self, folder):
        if pathlib.Path(folder) != self._folder:
            self._folder = pathlib.Path(folder)
            self.refresh()

    @PySide6.QtCore.Slot()
    def refresh(self):
        def repository(folder):
            return next((place for place in (folder, *folder.parents) if (place / ".git").exists()), None)

        def ask_git():
            def git_state(root):
                states = (
                    ("rebase-merge", "REBASING"),
                    ("rebase-apply", "REBASING"),
                    ("MERGE_HEAD", "MERGING"),
                    ("CHERRY_PICK_HEAD", "CHERRY-PICKING"),
                    ("REVERT_HEAD", "REVERTING"),
                    ("BISECT_LOG", "BISECTING"),
                )
                git = root / ".git"
                if git.is_file():
                    git = root / git.read_text().removeprefix("gitdir:").strip()
                return next((state for name, state in states if (git / name).exists()), "")

            def git_summary(output, state):
                branch = commit = ""
                counts = dict.fromkeys(("=", "$", "!", "+", "?", "↑", "↓"), 0)
                for line in output.splitlines():
                    kind, _, rest = line.partition(" ")
                    if kind == "#":
                        key, _, value = rest.partition(" ")
                        if key == "branch.oid":
                            commit = value[:7]
                        elif key == "branch.head":
                            branch = value
                        elif key == "branch.ab":
                            ahead, behind = value.split()
                            counts["↑"], counts["↓"] = int(ahead), -int(behind)
                        elif key == "stash":
                            counts["$"] = int(value)
                    elif kind in ("1", "2"):
                        counts["+"] += rest[0] != "."
                        counts["!"] += rest[1] != "."
                    elif kind == "u":
                        counts["="] += 1
                    elif kind == "?":
                        counts["?"] += 1
                detached = branch == "(detached)"
                words = [commit if detached else branch]
                words += [f"{mark}{count}" for mark, count in counts.items() if count]
                if state:
                    words.append(state)
                return ("" if detached else ""), " ".join(words)

            root = self._root

            def done(output):
                self._git_running = False
                if root == self._root:
                    self._git = None if output is None else git_summary(output, git_state(root))
                    self._publish()

            self._git_running = True
            command = ["git", "--no-optional-locks", "status", "--porcelain=v2", "--branch", "--show-stash"]
            _run(command, self._folder, done, self)

        def ask_version(name, entry, where, command):
            def version(output, pattern):
                if output is None:
                    return ""
                try:
                    match = re.search(pattern or r"\d+(?:\.\d+)+", output)
                except re.error:
                    return ""
                if match is None:
                    return ""
                return match.group(1) if match.groups() else match.group(0)

            key = (name, where)
            asked = self._versions.get(key)
            if command is None or key in self._asking or (asked and time.monotonic() - asked[0] < 3):
                return

            def done(output):
                self._asking.discard(key)
                self._versions[key] = (time.monotonic(), version(output, entry.get("pattern")))
                self._publish()

            self._asking.add(key)
            _run(command, where, done, self)

        root = repository(self._folder)
        if root != self._root:
            self._root = root
            self._git = None
        self._found = terminal.toolchains.find(self._folder, root)
        if root is not None and not self._git_running:
            ask_git()
        for name, entry, where, command in self._found:
            ask_version(name, entry, where, command)
        self._publish()

    def _publish(self):
        def directory(folder, root):
            home = pathlib.Path.home()
            if root is not None:
                parts = (root.name, *folder.relative_to(root).parts)
            elif folder.is_relative_to(home):
                parts = ("~", *folder.relative_to(home).parts)
            else:
                parts = folder.parts
            if len(parts) > 3:
                parts = ("…", *parts[-3:])
            return str(pathlib.PurePosixPath(*parts))

        segments = [gui.status.segment("", directory(self._folder, self._root), "cyan")]
        if self._git is not None:
            segments.append(gui.status.segment(*self._git, "purple"))
        for name, entry, where, _command in self._found:
            version = self._versions.get((name, where), (0, ""))[1]
            segments.append(gui.status.segment(entry.get("symbol", ""), version, entry.get("style", "text")))
        self._left.show(segments)


def _run(command, folder, done, parent):
    process = PySide6.QtCore.QProcess(parent)
    process.setWorkingDirectory(str(folder))
    process.setProcessChannelMode(PySide6.QtCore.QProcess.ProcessChannelMode.MergedChannels)
    timer = PySide6.QtCore.QTimer(process)
    timer.setSingleShot(True)
    timer.timeout.connect(process.kill)

    def finish(code, status):
        succeeded = status == PySide6.QtCore.QProcess.ExitStatus.NormalExit and code == 0
        output = process.readAll().data().decode(errors="replace")
        process.deleteLater()
        if shiboken6.isValid(parent):
            done(output if succeeded else None)

    def fail(error):
        if error == PySide6.QtCore.QProcess.ProcessError.FailedToStart:
            process.deleteLater()
            if shiboken6.isValid(parent):
                done(None)

    process.finished.connect(finish)
    process.errorOccurred.connect(fail)
    process.start(command[0], command[1:])
    timer.start(5000)
