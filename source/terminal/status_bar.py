from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from PySide6.QtCore import QObject, QProcess, QTimer
from gui.status import Segments
from terminal.toolchains import Toolchain

import os
import re
import shlex
import shutil
import time

import PySide6.QtCore
import shiboken6

import gui.status
import terminal.toolchains

FOLDER_ICON = "\uf07c"


class TerminalStatusBar(QObject):
    def __init__(self, folder: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._left = Segments(self)
        self._right = Segments(self)
        self._folder = Path(folder)
        self._tree = _FileTree(self._folder, self)
        self._git_status = _GitStatus(self)
        self._toolchains = _Toolchains(self)
        self._remote_host = ""
        self._remote_folder = None
        self._remote_home = None
        self._git_status.changed.connect(self._show_left)
        self._toolchains.changed.connect(self._show_left)

    @PySide6.QtCore.Property(QObject, constant=True)
    def left(self) -> Segments:
        return self._left

    @PySide6.QtCore.Property(QObject, constant=True)
    def right(self) -> Segments:
        return self._right

    @PySide6.QtCore.Property(QObject, constant=True)
    def tree(self) -> _FileTree:
        return self._tree

    @PySide6.QtCore.Property(QObject, constant=True)
    def git_status(self) -> _GitStatus:
        return self._git_status

    @PySide6.QtCore.Property(QObject, constant=True)
    def toolchains(self) -> _Toolchains:
        return self._toolchains

    @PySide6.QtCore.Slot(str)
    def move(self, folder: str):
        path = Path(folder)
        if path != self._folder:
            self._folder = path
            self._tree.move(path)
            self.refresh()
            self._show_left()

    @PySide6.QtCore.Slot()
    def refresh(self):
        if self._remote_host:
            return
        self._git_status.refresh(self._folder)
        self._toolchains.refresh(self._folder, self._git_status.root)

    def show_remote(self, host: str, folder: Path | None = None, home: Path | None = None):
        self._remote_host = host
        self._remote_folder = folder
        self._remote_home = home
        self.refresh()
        self._show_left()

    def _show_left(self):

        def format_directory(folder: Path, root: Path | None, home: Path) -> str:
            if root is not None:
                parts = (root.name, *folder.relative_to(root).parts)
            elif folder.is_relative_to(home):
                parts = ("~", *folder.relative_to(home).parts)
            else:
                parts = folder.parts
            if len(parts) > 3:
                parts = ("…", *parts[-3:])
            directory = str(PurePosixPath(*parts))
            return directory

        if self._remote_host:
            segments = [gui.status.make_segment("\uf0ac", self._remote_host, "yellow")]

            if self._remote_folder is not None:
                home = self._remote_home or self._remote_folder
                directory = format_directory(self._remote_folder, None, home)
                folder_segment = gui.status.make_segment(FOLDER_ICON, directory, "cyan")
                segments.append(folder_segment)

            self._left.show(segments)
            return

        directory = format_directory(self._folder, self._git_status.root, Path.home())
        segments = [gui.status.make_segment(FOLDER_ICON, directory, "cyan", "files")]

        summary_segment = self._git_status.summary_segment
        if summary_segment is not None:
            segments.append(summary_segment)

        segments += self._toolchains.segments
        self._left.show(segments)


class _FileTree(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, folder: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._folder = folder
        self._top_folder = folder
        self._expanded_folders = set()

    @PySide6.QtCore.Property(list, notify=changed)
    def entries(self) -> list[dict]:

        def make_item(
            name: str,
            path: Path,
            depth: int,
            folder: bool,
            expanded: bool | None = None,
            icon: str | None = None,
        ) -> dict:
            relative = os.path.relpath(path, self._folder)
            icon = ("\uea83" if folder else "\uea7b") if icon is None else icon
            style = "cyan" if folder else "muted"
            row = gui.status.make_row(
                "item",
                name,
                icon,
                style,
                current=path == self._folder,
                depth=depth,
                expanded=expanded,
                folder=folder,
                path=str(path),
                insert=shlex.quote(relative),
            )
            return row

        def add_folder(folder: Path, depth: int):
            try:
                with os.scandir(folder) as listing:
                    found = sorted(
                        ((entry.is_dir(), entry.name) for entry in listing), key=lambda f: (not f[0], f[1].lower())
                    )
            except OSError as error:
                note = f"Can't read this folder: {error.strerror}"
                rows.append(gui.status.make_row("note", note, style="red", depth=depth))
                return

            for is_folder, name in found:
                if len(rows) >= limit:
                    return
                path = folder / name
                expanded = path in self._expanded_folders if is_folder else None
                rows.append(make_item(name, path, depth=depth, folder=is_folder, expanded=expanded))
                if expanded:
                    add_folder(path, depth + 1)

        limit = 1000
        top = self._top_folder
        rows = []
        if top.parent != top:
            rows.append(make_item("..", top.parent, depth=0, folder=True, icon="\ueaa1") | {"up": True})
        rows.append(make_item(top.name or str(top), top, depth=0, folder=True, icon=""))
        add_folder(top, 0)
        if len(rows) >= limit:
            rows.append(gui.status.make_row("note", "…and more", style="muted"))
        return rows

    @PySide6.QtCore.Slot()
    def go_up(self):
        if self._top_folder.parent != self._top_folder:
            self._expanded_folders.add(self._top_folder)
            self._top_folder = self._top_folder.parent
            self.changed.emit()

    @PySide6.QtCore.Slot(str)
    def toggle_folder(self, path: str):
        self._expanded_folders ^= {Path(path)}
        self.changed.emit()

    def move(self, folder: Path):
        self._folder = folder
        self._top_folder = folder
        self._expanded_folders = set()
        self.changed.emit()


class _GitStatus(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._folder = None
        self._root = None
        self._summary_segment = None
        self._changed_files = []
        self._git_running = False

    @PySide6.QtCore.Property(list, notify=changed)
    def changes(self) -> list[dict]:
        if self._root is None or not self._changed_files:
            rows = [gui.status.make_row("note", "No changes", style="muted")]
            return rows
        styles = {"Conflicts": "red", "Staged": "green", "Changes": "yellow", "Untracked": "muted"}
        rows = []
        for group, style in styles.items():
            files = [file for file in self._changed_files if file.group == group]
            if files:
                rows.append(gui.status.make_row("heading", group))
            for file in files:
                relative = os.path.relpath(self._root / file.path, self._folder)
                rows.append(gui.status.make_row("item", file.path, file.code, style, insert=shlex.quote(relative)))
        return rows

    @property
    def root(self) -> Path | None:
        return self._root

    @property
    def summary_segment(self) -> dict[str, str] | None:
        return self._summary_segment

    def refresh(self, folder: Path):

        def find_root() -> Path | None:
            places = (folder, *folder.parents)
            root = next((place for place in places if (place / ".git").exists()), None)
            return root

        def read_git_state(root: Path) -> str:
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
            state = next((state for name, state in states if (git / name).exists()), "")
            return state

        def parse_git_status(output: str, state: str) -> tuple[dict[str, str], list[_ChangedFile]]:

            def add_tracked_file(fields: str, field_count: int):
                staged, changed = fields[0], fields[1]
                path = fields.split(" ", field_count)[-1]
                if staged != ".":
                    counts["+"] += 1
                    changed_files.append(_ChangedFile("Staged", staged, path))
                if changed != ".":
                    counts["!"] += 1
                    changed_files.append(_ChangedFile("Changes", changed, path))

            branch = commit = ""
            counts = dict.fromkeys(("=", "$", "!", "+", "?", "↑", "↓"), 0)
            changed_files = []
            records = iter(output.split("\0"))
            for record in records:
                kind, _, rest = record.partition(" ")
                match kind:
                    case "#":
                        key, _, value = rest.partition(" ")
                        match key:
                            case "branch.oid":
                                commit = value[:7]
                            case "branch.head":
                                branch = value
                            case "branch.ab":
                                ahead, behind = value.split()
                                counts["↑"], counts["↓"] = int(ahead), -int(behind)
                            case "stash":
                                counts["$"] = int(value)
                    case "1":
                        add_tracked_file(rest, 7)
                    case "2":
                        add_tracked_file(rest, 8)
                        # A renamed or copied file's old path follows as its own record.
                        next(records, None)
                    case "u":
                        counts["="] += 1
                        changed_files.append(_ChangedFile("Conflicts", "!", rest.split(" ", 9)[-1]))
                    case "?":
                        counts["?"] += 1
                        changed_files.append(_ChangedFile("Untracked", "U", rest))
            detached = branch == "(detached)"
            words = [commit if detached else branch]
            words += [f"{mark}{count}" for mark, count in counts.items() if count]
            if state:
                words.append(state)
            icon = "\uf417" if detached else "\uf418"
            summary = " ".join(words)
            summary_segment = gui.status.make_segment(icon, summary, "purple", "git")
            return summary_segment, changed_files

        def on_git_finished(output: str | None):
            self._git_running = False
            if root != self._root:
                return
            summary_segment, changed_files = None, []
            if output is not None:
                summary_segment, changed_files = parse_git_status(output, read_git_state(root))  # ty: ignore
            if (summary_segment, changed_files) != (self._summary_segment, self._changed_files):
                self._summary_segment = summary_segment
                self._changed_files = changed_files
                self.changed.emit()

        self._folder = folder
        root = find_root()
        if root != self._root:
            self._root = root
            self._summary_segment = None
            self._changed_files = []
            self.changed.emit()
        if root is None or self._git_running:
            return
        self._git_running = True
        command = ["git", "--no-optional-locks", "status", "--porcelain=v2", "--branch", "--show-stash", "-z"]
        _run_process(command, folder, on_git_finished, self)


@dataclass
class _ChangedFile:
    group: str
    code: str
    path: str


class _Toolchains(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._found_toolchains = []
        self._versions = {}
        self._version_times = {}
        self._pending_versions = set()

    @PySide6.QtCore.Slot(str, result=list)
    def describe_program(self, name: str) -> list[dict]:

        def make_item(path: str, icon: str, style: str) -> dict:
            row = gui.status.make_row("item", path, icon, style, insert=shlex.quote(path))
            return row

        toolchain = next((each for each in self._found_toolchains if each.name == name), None)
        if toolchain is None or toolchain.command is None:
            rows = [gui.status.make_row("note", "It's no longer found here.", style="muted")]
            return rows
        command = toolchain.command
        path = command[0] if os.path.isabs(command[0]) else shutil.which(command[0])
        if path is None:
            rows = [gui.status.make_row("note", f"{command[0]} isn't on the PATH.", style="red")]
            return rows
        rows = [make_item(path, toolchain.symbol, toolchain.style)]
        real = os.path.realpath(path)
        if real != path:
            rows.append(make_item(real, "→", "muted"))
        return rows

    @property
    def segments(self) -> list[dict[str, str]]:
        segments = []
        for toolchain in self._found_toolchains:
            version = self._versions.get((toolchain.name, toolchain.folder), "")
            action = f"program:{toolchain.name}" if toolchain.command else ""
            segment = gui.status.make_segment(toolchain.symbol, version, toolchain.style, action)
            segments.append(segment)
        return segments

    def refresh(self, folder: Path, root: Path | None):

        def ask_version(toolchain: Toolchain):

            def parse_version(output: str | None, pattern: str | None) -> str:
                if output is None:
                    return ""
                try:
                    match = re.search(pattern or r"\d+(?:\.\d+)+", output)
                except re.error:
                    return ""
                if match is None:
                    return ""
                version = match.group(1) if match.groups() else match.group(0)
                return version

            def on_version_finished(output: str | None):
                self._pending_versions.discard(key)
                self._versions[key] = parse_version(output, toolchain.pattern)
                self._version_times[key] = time.monotonic()
                self.changed.emit()

            key = (toolchain.name, toolchain.folder)
            asked_at = self._version_times.get(key)
            recent = asked_at is not None and time.monotonic() - asked_at < 3
            if toolchain.command is None or key in self._pending_versions or recent:
                return
            self._pending_versions.add(key)
            _run_process(toolchain.command, toolchain.folder, on_version_finished, self)

        found_toolchains = terminal.toolchains.find_toolchains(folder, root)
        if found_toolchains != self._found_toolchains:
            self._found_toolchains = found_toolchains
            self.changed.emit()
        for toolchain in found_toolchains:
            ask_version(toolchain)


def _run_process(
    command: Sequence[str],
    folder: Path,
    done: Callable[[str | None], None],
    parent: QObject,
):
    process = QProcess(parent)
    process.setWorkingDirectory(str(folder))
    process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
    timer = QTimer(process)
    timer.setSingleShot(True)
    timer.timeout.connect(process.kill)

    def on_process_finished(code: int, status: QProcess.ExitStatus):
        succeeded = status == QProcess.ExitStatus.NormalExit and code == 0
        output = process.readAll().data().decode(errors="replace")
        process.deleteLater()
        if shiboken6.isValid(parent):
            result = output if succeeded else None
            done(result)

    def on_process_failed(error: QProcess.ProcessError):
        if error == QProcess.ProcessError.FailedToStart:
            process.deleteLater()
            if shiboken6.isValid(parent):
                done(None)

    process.finished.connect(on_process_finished)
    process.errorOccurred.connect(on_process_failed)
    process.start(command[0], command[1:])
    timer.start(5000)
