import os
import pathlib
import re
import shlex
import shutil
import time

import PySide6.QtCore
import shiboken6

import gui.status
import shell.ssh
import terminal.toolchains


class Status(PySide6.QtCore.QObject):
    entries_changed = PySide6.QtCore.Signal()
    changes_changed = PySide6.QtCore.Signal()
    # A login /ssh's popups ask for, as ssh's arguments and the password, "" for none, for the tab's session to make; or
    # one they give up on, as closing them does. How it goes, which they show, and that it's in, which closes them.
    log_in_asked = PySide6.QtCore.Signal(list, str)
    cancel_asked = PySide6.QtCore.Signal()
    login_changed = PySide6.QtCore.Signal()
    logged_in = PySide6.QtCore.Signal()

    def __init__(self, folder, parent=None):
        super().__init__(parent)
        self._left = gui.status.Segments(self)
        self._right = gui.status.Segments(self)
        self._folder = pathlib.Path(folder)
        # The folders opened in the file explorer's tree, and the folder it starts from, the shell's or one above it.
        self._expanded = set()
        self._top = self._folder
        self._root = None
        self._git = None
        # The repository's changed files by group, as (code, path) with the path from the repository's root.
        self._changes = {}
        self._git_running = False
        self._found = []
        self._versions = {}
        self._asking = set()
        # While the shell is on another machine: its user@host, its folder there and its home, if they're known yet.
        self._remote = None
        # Whether a login is under way, and why the last one failed, if it did.
        self._connecting = False
        self._login_problem = ""

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def left(self):
        return self._left

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def right(self):
        return self._right

    # The file explorer's folders and files, as a tree from the shell's folder or one above it, after ".." to go further
    # up. Their paths, to insert or cd to, are from the shell's folder.
    @PySide6.QtCore.Property(list, notify=entries_changed)
    def entries(self):
        def item(name, path, depth, folder, expanded=None, icon=None):
            relative = os.path.relpath(path, self._folder)
            # A path starting with a dash would be taken as an option.
            argument = shlex.quote(f"./{relative}" if relative.startswith("-") else relative)
            # Codicons' folder and file.
            icon = ("\uea83" if folder else "\uea7b") if icon is None else icon
            style = "cyan" if folder else "muted"
            return gui.status.popup_row(
                "item",
                name,
                icon,
                style,
                current=path == self._folder,
                depth=depth,
                expanded=expanded,
                folder=folder,
                path=str(path),
                insert=argument,
            )

        def add(folder, depth):
            try:
                with os.scandir(folder) as listing:
                    found = sorted(
                        ((entry.is_dir(), entry.name) for entry in listing), key=lambda f: (not f[0], f[1].lower())
                    )
            except OSError as error:
                note = f"Can't read this folder: {error.strerror}"
                rows.append(gui.status.popup_row("note", note, style="red", depth=depth))
                return
            for is_folder, name in found:
                if len(rows) >= limit:
                    return
                path = folder / name
                expanded = path in self._expanded if is_folder else None
                rows.append(item(name, path, depth, is_folder, expanded))
                if expanded:
                    add(path, depth + 1)

        limit = 1000
        top = self._top
        rows = []
        # Codicons' arrow-up. The top folder always shows what's in it.
        if top.parent != top:
            rows.append(item("..", top.parent, 0, True, icon="\ueaa1") | {"up": True})
        rows.append(item(top.name or str(top), top, 0, True, icon=""))
        add(top, 0)
        if len(rows) >= limit:
            rows.append(gui.status.popup_row("note", "…and more", style="muted"))
        return rows

    @PySide6.QtCore.Property(list, notify=changes_changed)
    def changes(self):
        row = gui.status.popup_row
        if self._root is None or not any(self._changes.values()):
            return [row("note", "No changes", style="muted")]
        styles = {"Conflicts": "red", "Staged": "green", "Changes": "yellow", "Untracked": "muted"}
        rows = []
        for group, files in self._changes.items():
            if files:
                rows.append(row("heading", group))
            for code, path in files:
                relative = os.path.relpath(self._root / path, self._folder)
                rows.append(row("item", path, code, styles[group], insert=shlex.quote(relative)))
        return rows

    # The rows for a toolchain's popup: the program that gave its version, like python, and where it leads if it's a link.
    @PySide6.QtCore.Slot(str, result=list)
    def program(self, name):
        def item(path, icon, style):
            return gui.status.popup_row("item", path, icon, style, insert=shlex.quote(path))

        found = next(((entry, command) for each, entry, _, command in self._found if each == name), None)
        if found is None:
            return [gui.status.popup_row("note", "It's no longer found here.", style="muted")]
        entry, command = found
        path = command[0] if os.path.isabs(command[0]) else shutil.which(command[0])
        if path is None:
            return [gui.status.popup_row("note", f"{command[0]} isn't on the PATH.", style="red")]
        rows = [item(path, entry.get("symbol", ""), entry.get("style", "text"))]
        real = os.path.realpath(path)
        if real != path:
            rows.append(item(real, "→", "muted"))
        return rows

    # Starts the file explorer's tree a folder higher, with the folder it started from open.
    @PySide6.QtCore.Slot()
    def up(self):
        if self._top.parent != self._top:
            self._expanded.add(self._top)
            self._top = self._top.parent
            self.entries_changed.emit()

    # Opens or closes a folder in the file explorer's tree.
    @PySide6.QtCore.Slot(str)
    def toggle(self, path):
        self._expanded ^= {pathlib.Path(path)}
        self.entries_changed.emit()

    @PySide6.QtCore.Slot(str)
    def move(self, folder):
        if pathlib.Path(folder) != self._folder:
            self._folder = pathlib.Path(folder)
            self._expanded = set()
            self._top = self._folder
            self.refresh()
            self.entries_changed.emit()
            self.changes_changed.emit()

    # On another machine, the status shows only the machine and the folder there, since the rest would be read from this
    # one. With no host, it's back on this one.
    def show_remote(self, host, folder=None, home=None):
        self._remote = (host, folder, home) if host else None
        self.refresh()

    # The machines still logged in to, for /ssh's popup, each with its arguments, which go on to it without a password,
    # and then a new connection, which the login box makes.
    @PySide6.QtCore.Slot(result=list)
    def connections(self):
        # Font Awesome's globe, and Codicons' add.
        rows = [
            gui.status.popup_row("item", shell.ssh.shown(arguments), "\uf0ac", "yellow", arguments=arguments)
            for arguments in shell.ssh.connections()
        ]
        return [*rows, gui.status.popup_row("item", "New connection", "\uea60", "muted", new=True)]

    @PySide6.QtCore.Slot(list)
    def go_to(self, arguments):
        self.log_in_asked.emit(arguments, "")

    @PySide6.QtCore.Property(bool, notify=login_changed)
    def connecting(self):
        return self._connecting

    @PySide6.QtCore.Property(str, notify=login_changed)
    def login_problem(self):
        return self._login_problem

    def show_login(self, connecting, problem):
        self._connecting, self._login_problem = connecting, problem
        self.login_changed.emit()

    @PySide6.QtCore.Slot()
    def cancel_login(self):
        self.cancel_asked.emit()

    @PySide6.QtCore.Slot()
    def forget_problem(self):
        self.show_login(self._connecting, "")

    # Logs in with the login box's user, server, which may end with :port, and password, which may be empty, for keys.
    # Gives whether it could, which it can't without a server.
    @PySide6.QtCore.Slot(str, str, str, result=bool)
    def log_in(self, user, server, password):
        try:
            arguments = shell.ssh.arguments(user, server)
        except ValueError as error:
            self.show_login(False, str(error))
            return False
        self.log_in_asked.emit(arguments, password)
        return True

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
                    git = root / git.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
                return next((state for name, state in states if (git / name).exists()), "")

            def git_summary(output, state):
                branch = commit = ""
                counts = dict.fromkeys(("=", "$", "!", "+", "?", "↑", "↓"), 0)
                changes = {"Conflicts": [], "Staged": [], "Changes": [], "Untracked": []}
                records = iter(output.split("\0"))
                for line in records:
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
                        path = rest.split(" ", 7 if kind == "1" else 8)[-1]
                        if rest[0] != ".":
                            changes["Staged"].append((rest[0], path))
                        if rest[1] != ".":
                            changes["Changes"].append((rest[1], path))
                        # A renamed or copied file's old path follows as its own record.
                        if kind == "2":
                            next(records, None)
                    elif kind == "u":
                        counts["="] += 1
                        changes["Conflicts"].append(("!", rest.split(" ", 9)[-1]))
                    elif kind == "?":
                        counts["?"] += 1
                        changes["Untracked"].append(("U", rest))
                detached = branch == "(detached)"
                words = [commit if detached else branch]
                words += [f"{mark}{count}" for mark, count in counts.items() if count]
                if state:
                    words.append(state)
                return (("" if detached else ""), " ".join(words)), changes

            root = self._root

            def done(output):
                self._git_running = False
                if root == self._root:
                    self._git, changes = (None, {}) if output is None else git_summary(output, git_state(root))
                    if changes != self._changes:
                        self._changes = changes
                        self.changes_changed.emit()
                    self._publish()

            self._git_running = True
            command = ["git", "--no-optional-locks", "status", "--porcelain=v2", "--branch", "--show-stash", "-z"]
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

        if self._remote is not None:
            self._publish()
            return
        root = repository(self._folder)
        if root != self._root:
            self._root = root
            self._git = None
            self._changes = {}
            self.changes_changed.emit()
        self._found = terminal.toolchains.find(self._folder, root)
        if root is not None and not self._git_running:
            ask_git()
        for name, entry, where, command in self._found:
            ask_version(name, entry, where, command)
        self._publish()

    def _publish(self):
        def directory(folder, root, home):
            if root is not None:
                parts = (root.name, *folder.relative_to(root).parts)
            elif folder.is_relative_to(home):
                parts = ("~", *folder.relative_to(home).parts)
            else:
                parts = folder.parts
            if len(parts) > 3:
                parts = ("…", *parts[-3:])
            return str(pathlib.PurePosixPath(*parts))

        if self._remote is not None:
            host, folder, home = self._remote
            # Font Awesome's globe.
            segments = [gui.status.segment("\uf0ac", host, "yellow")]
            if folder is not None:
                segments.append(gui.status.segment("", directory(folder, None, home or folder), "cyan"))
            self._left.show(segments)
            return
        segments = [gui.status.segment("", directory(self._folder, self._root, pathlib.Path.home()), "cyan", "files")]
        if self._git is not None:
            segments.append(gui.status.segment(*self._git, "purple", "git"))
        for name, entry, where, command in self._found:
            version = self._versions.get((name, where), (0, ""))[1]
            action = f"program:{name}" if command else ""
            segments.append(gui.status.segment(entry.get("symbol", ""), version, entry.get("style", "text"), action))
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
