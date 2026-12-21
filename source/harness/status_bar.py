from dataclasses import dataclass
from PySide6.QtCore import QObject, QProcess, QUrl
from gui.meta_commands import MetacommandError
from gui.status import Segments
from harness.command_runner import CommandRunner
from harness.sessions import SavedSessions
from harness.subagents import Subagents

import contextlib
import time

import PySide6.QtCore
import shiboken6

import gui.dialogues
import gui.response_blocks
import gui.status
import harness.subagents
import harness.tools
import harness.workspace

# Codicons' unlock, on the status bar while outside mode is on.
OUTSIDE_ICON = "\ueb74"
# Codicons' folder, on the status bar while folders are added, and Codicons' close, on the button that removes one.
FOLDER_ICON = "\uea83"
REMOVE_FOLDER_BUTTON = {"name": "remove_folder", "icon": "\uea76", "tip": "Remove"}
# Octicons' git branch, as on the terminal's git segment, for git's status of the files the session changed.
GIT_ICON = "\uf418"
# Codicons' source control, for the row in the git segment's list that does what /git does.
REVIEW_ICON = "\uea68"
# Codicons' warning, for a sandbox that can't run, or is off.
WARNING_ICON = "\uea6c"


# The harness's status bar: the session's state on the left, and the model on the right.
class HarnessStatusBar(QObject):
    sessions_changed = PySide6.QtCore.Signal()
    left_changed = PySide6.QtCore.Signal()
    # What's running changed, or a second passed while something runs. The lists of commands and subagents follow it.
    running_changed = PySide6.QtCore.Signal()

    def __init__(
        self,
        session,
        sessions: SavedSessions,
        commands: CommandRunner,
        subagents: Subagents,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._session = session
        self._sessions = sessions
        self._commands = commands
        self._subagents = subagents
        self._left = Segments(self)
        self._right = Segments(self)
        self._git_status = _GitStatus(session, self)
        commands.changed.connect(self._show_left)
        subagents.changed.connect(self._show_left)
        session.reach_changed.connect(self._show_left)
        session.sent_attachments_changed.connect(self._show_left)
        session.picked_backend.changed.connect(self._show_left)
        self._git_status.changed.connect(self._show_left)
        sessions.changed.connect(self.sessions_changed)
        session.target_changed.connect(self.sessions_changed)
        self._show_left()

    @PySide6.QtCore.Property(QObject, constant=True)
    def left(self) -> Segments:
        return self._left

    @PySide6.QtCore.Property(QObject, constant=True)
    def right(self) -> Segments:
        return self._right

    @PySide6.QtCore.Property(QObject, constant=True)
    def git_status(self) -> _GitStatus:
        return self._git_status

    # The status bar calls this every second, which keeps the times in the lists of what's running current.
    @PySide6.QtCore.Slot()
    def refresh(self):
        if self._commands.running or self._subagents.working:
            self.running_changed.emit()
        self._git_status.refresh()

    @PySide6.QtCore.Property(list, notify=left_changed)
    def sandbox(self) -> list[dict]:
        if self._commands.problem:
            text = self._commands.problem
        elif self._commands.unsandboxed:
            text = (
                "The sandbox is off in this tab: commands run as you, though they still can't read secrets, and in "
                "Auto mode the checker is very suspicious of them. /sandbox turns it on."
            )
        else:
            text = "Commands run in a sandbox."
        rows = [gui.status.make_row("note", text)]
        return rows

    # The added folders, each with a button that removes it.
    @PySide6.QtCore.Property(list, notify=left_changed)
    def folders(self) -> list[dict]:
        rows = [
            gui.status.make_row(
                "item",
                harness.workspace.describe_folder(folder),
                FOLDER_ICON,
                "accent",
                target=str(folder),
                buttons=[REMOVE_FOLDER_BUTTON],
            )
            for folder in self._session.added
        ]
        return rows

    # The files the user gave with messages, each with a button that deletes it from them.
    @PySide6.QtCore.Property(list, notify=left_changed)
    def attachments(self) -> list[dict]:
        rows = gui.dialogues.make_attachment_rows(self._session.sent_attachments)
        return rows

    # The running commands, each under the name the assistant gave it, or as typed until it has one, with a button
    # that kills it.
    @PySide6.QtCore.Property(list, notify=running_changed)
    def commands(self) -> list[dict]:
        running = self._commands.running
        if not running:
            rows = [gui.status.make_row("note", "No command is running.", style="muted")]
            return rows
        kill = {"name": "kill", "icon": "\uead7", "tip": "Kill"}
        rows = []
        for run in running:
            step = run.step
            typed = " ".join(step.arguments["command"].split())  # ty: ignore
            name = step.label or (typed if len(typed) <= 60 else typed[:59] + "…")
            took = gui.response_blocks.format_duration(time.monotonic() - run.started)
            row = gui.status.make_row(
                "item", name, harness.tools.TERMINAL_ICON, "green", target=step.id, buttons=[kill], detail=took
            )
            rows.append(row)
        return rows

    # The working subagents, each by its name, marked while it waits for the user, with a button that stops it.
    # Picking one opens its transcript.
    @PySide6.QtCore.Property(list, notify=running_changed)
    def subagents(self) -> list[dict]:
        working = self._subagents.working
        if not working:
            rows = [gui.status.make_row("note", "No subagent is working.", style="muted")]
            return rows
        stop = {"name": "stop_subagent", "icon": "\uead7", "tip": "Stop"}
        rows = []
        for subagent in working:
            text = f"{subagent.name} (waiting for you)" if subagent.asking else subagent.name
            style = "yellow" if subagent.asking else "cyan"
            target = subagent.target.toString()
            took = gui.response_blocks.format_duration(time.monotonic() - subagent.asked)
            detail = f"{took} · {gui.status.format_count(subagent.tokens)} tokens"
            row = gui.status.make_row(
                "item", text, harness.tools.SUBAGENT_ICON, style, target=target, buttons=[stop], detail=detail
            )
            rows.append(row)
        return rows

    # The commands' list is opening, so the assistant names those running.
    @PySide6.QtCore.Slot()
    def name_commands(self):
        self._commands.name_running()

    @PySide6.QtCore.Property(list, notify=sessions_changed)
    def sessions(self) -> list[dict]:
        sessions = self.find_sessions("")
        return sessions

    @PySide6.QtCore.Slot(str, result=list)
    def find_sessions(self, query: str) -> list[dict]:
        sessions = self._sessions.find_dialogues(query, self._session.target.toString())
        return sessions

    @PySide6.QtCore.Slot()
    def delete_all_sessions(self):
        self._sessions.delete_all()

    @PySide6.QtCore.Slot(str, str)
    def click_row_button(self, name: str, target: str):
        match name:
            case "remove_folder":
                self._session.remove_folder(target)
            case "kill":
                self._commands.kill(target)
            case "delete_attachment":
                self._session.delete_attachment(target)
            case "stop_subagent":
                subagent = harness.subagents.SUBAGENTS.get(QUrl(target).path())
                if subagent is not None:
                    subagent.stop()
            case _:
                self._sessions.click_row_button(name, target)

    def _show_left(self):
        segments = [gui.status.make_segment("\uea82", "Sessions", "muted", "sessions")]

        # Codicons' globe while the agent can search the web, muted while the model picked can't.
        if self._session.search_is_allowed:
            style = "blue" if self._session.picked_backend.can_search else "muted"
            search_segment = gui.status.make_segment("\ueb01", "", style)
            segments.append(search_segment)

        if self._session.outside:
            outside_segment = gui.status.make_segment(OUTSIDE_ICON, "", "yellow")
            segments.append(outside_segment)

        if self._commands.problem:
            sandbox_segment = gui.status.make_segment(WARNING_ICON, "Not sandboxed", "red", "sandbox")
            segments.append(sandbox_segment)
        elif self._commands.unsandboxed:
            sandbox_segment = gui.status.make_segment(WARNING_ICON, "", "red", "sandbox")
            segments.append(sandbox_segment)

        # Added folders show as an icon, with a count when there's more than one, since clicking it lists them.
        folder_count = len(self._session.added)
        if folder_count:
            count_text = str(folder_count) if folder_count > 1 else ""
            folder_segment = gui.status.make_segment(FOLDER_ICON, count_text, "accent", "folders")
            segments.append(folder_segment)

        # The same for the files the user gave with messages, with the paperclip.
        file_count = len({attachment.file_name for attachment in self._session.sent_attachments})
        if file_count:
            count_text = str(file_count) if file_count > 1 else ""
            attachment_segment = gui.status.make_segment(
                gui.dialogues.ATTACHMENTS_ICON, count_text, "accent3", "attachments"
            )
            segments.append(attachment_segment)

        # The same for running commands.
        command_count = len(self._commands.running)
        if command_count:
            count_text = str(command_count) if command_count > 1 else ""
            command_segment = gui.status.make_segment(harness.tools.TERMINAL_ICON, count_text, "green", "commands")
            segments.append(command_segment)

        # The same for working subagents, in yellow while one waits for the user to allow a call.
        working = self._subagents.working
        if working:
            count_text = str(len(working)) if len(working) > 1 else ""
            style = "yellow" if any(subagent.asking for subagent in working) else "cyan"
            subagent_segment = gui.status.make_segment(harness.tools.SUBAGENT_ICON, count_text, style, "subagents")
            segments.append(subagent_segment)

        git_summary = self._git_status.summary
        if git_summary:
            git_segment = gui.status.make_segment(GIT_ICON, git_summary, "purple", "git")
            segments.append(git_segment)

        self._left.show(segments)
        self.left_changed.emit()
        self.running_changed.emit()


# Git's status of the files the session changed, like the terminal's git segment but for those files only, and without
# the branch.
class _GitStatus(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, session, parent: QObject | None = None):
        super().__init__(parent)
        self._session = session
        self._changed_files = []
        self._git_running = False

    # Picking a file puts it in the input as an @ include.
    @PySide6.QtCore.Property(list, notify=changed)
    def changes(self) -> list[dict]:
        if not self._changed_files:
            rows = [gui.status.make_row("note", "No changes", style="muted")]
            return rows
        styles = {"Conflicts": "red", "Staged": "green", "Changes": "yellow", "Untracked": "muted"}
        paths = self._session.changed_files
        # The first row does what /git does.
        rows = [gui.status.make_row("item", "Review and stage", REVIEW_ICON, "purple", review=True)]
        for group, style in styles.items():
            files = [file for file in self._changed_files if file.group == group]
            if files:
                rows.append(gui.status.make_row("heading", group))
            for file in files:
                path = next((path for path in paths if file.path == path or file.path.endswith(f"/{path}")), file.path)
                insert = f"@[{path}]" if " " in path else f"@{path}"
                rows.append(gui.status.make_row("item", path, file.code, style, insert=insert))
        return rows

    # Opens the session's changes to review and stage, as /git does. If it can't, nothing happens.
    @PySide6.QtCore.Slot()
    def review_changes(self):
        with contextlib.suppress(MetacommandError):
            self._session.run_metacommand("git", "")

    @property
    def summary(self) -> str:
        marks = (("=", "Conflicts"), ("!", "Changes"), ("+", "Staged"), ("?", "Untracked"))
        words = []
        for mark, group in marks:
            count = sum(file.group == group for file in self._changed_files)
            if count:
                words.append(f"{mark}{count}")
        summary = " ".join(words)
        return summary

    def refresh(self):

        def parse_git_status(output: str) -> list[_ChangedFile]:

            def add_tracked_file(fields: str, field_count: int):
                staged, changed = fields[0], fields[1]
                path = fields.split(" ", field_count)[-1]
                if staged != ".":
                    changed_files.append(_ChangedFile("Staged", staged, path))
                if changed != ".":
                    changed_files.append(_ChangedFile("Changes", changed, path))

            changed_files = []
            records = iter(output.split("\0"))
            for record in records:
                kind, _, rest = record.partition(" ")
                match kind:
                    case "1":
                        add_tracked_file(rest, 7)
                    case "2":
                        add_tracked_file(rest, 8)
                        # A renamed or copied file's old path follows as its own record.
                        next(records, None)
                    case "u":
                        changed_files.append(_ChangedFile("Conflicts", "!", rest.split(" ", 9)[-1]))
                    case "?":
                        changed_files.append(_ChangedFile("Untracked", "U", rest))
            return changed_files

        def update_changed_files(changed_files: list[_ChangedFile]):
            if changed_files != self._changed_files:
                self._changed_files = changed_files
                self.changed.emit()

        if self._git_running:
            return
        paths = self._session.changed_files
        if not paths:
            update_changed_files([])
            return
        process = QProcess(self)
        process.setWorkingDirectory(str(self._session.workspace))

        # Neither does anything once the tab has closed, which deletes the process with the status bar.
        def on_process_finished(code: int, status: QProcess.ExitStatus):
            if not shiboken6.isValid(process) or not shiboken6.isValid(self):
                return
            self._git_running = False
            output = process.readAllStandardOutput().data().decode(errors="replace")
            process.deleteLater()
            succeeded = status == QProcess.ExitStatus.NormalExit and code == 0
            changed_files = parse_git_status(output) if succeeded else []
            update_changed_files(changed_files)

        def on_process_failed(error: QProcess.ProcessError):
            valid = shiboken6.isValid(process) and shiboken6.isValid(self)
            if valid and error == QProcess.ProcessError.FailedToStart:
                self._git_running = False
                process.deleteLater()
                update_changed_files([])

        process.finished.connect(on_process_finished)
        process.errorOccurred.connect(on_process_failed)
        self._git_running = True
        # The options keep git from reading a repository the agent could have made, and from running a program that a
        # repository's settings name.
        safe = ["-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false", "--no-optional-locks"]
        safe.append("--literal-pathspecs")
        process.start("git", [*safe, "status", "--porcelain=v2", "-z", "--untracked-files=all", "--", *paths])


# A path is relative to the repository's root, which may be above the workspace.
@dataclass
class _ChangedFile:
    group: str
    code: str
    path: str
