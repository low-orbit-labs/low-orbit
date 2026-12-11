import time

import PySide6.QtCore
import shiboken6

import gui.response_blocks
import gui.status
import harness.sessions
import harness.subagents
import harness.transcript

# Codicons' unlock, on the status bar while outside mode is on.
OUTSIDE_ICON = "\ueb74"
# Codicons' folder, on the status bar while folders are added, and close, which removes one.
FOLDER_ICON = "\uea83"
REMOVE_FOLDER = {"name": "remove_folder", "icon": "\uea76", "tip": "Remove"}
# Octicons' git branch, as the terminal's git segment has, for the files the session changed as git has them.
GIT_ICON = "\uf418"
# Codicons' source control, for the git segment's list's row that does what /git does.
REVIEW_ICON = "\uea68"
# Codicons' warning, for a sandbox that can't run, or is off.
WARNING_ICON = ""


# The harness's status bar: its saved sessions, whether commands are sandboxed, and the command running, on the left;
# the model on the right.
class Status(PySide6.QtCore.QObject):
    sessions_changed = PySide6.QtCore.Signal()
    left_changed = PySide6.QtCore.Signal()
    changes_changed = PySide6.QtCore.Signal()
    # What's running changed, or a second passed while something is, for the lists of commands and subagents.
    running_changed = PySide6.QtCore.Signal()
    btw_changed = PySide6.QtCore.Signal()

    def __init__(self, session, sessions, commands, subagents, parent=None):
        super().__init__(parent)
        self._session = session
        self._sessions = sessions
        self._commands = commands
        self._subagents = subagents
        self._left = gui.status.Segments(self)
        self._right = gui.status.Segments(self)
        commands.changed.connect(self._show_left)
        subagents.changed.connect(self._show_left)
        session.search_changed.connect(self._show_left)
        session.outside_changed.connect(self._show_left)
        session.sandbox_changed.connect(self._show_left)
        session.folders_changed.connect(self._show_left)
        session.choice.changed.connect(self._show_left)
        sessions.changed.connect(self.sessions_changed)
        session.target_changed.connect(self.sessions_changed)
        session.btw_changed.connect(self.btw_changed)
        # The files the session changed as git has them, like the terminal's git segment, but for those files only, and
        # without the branch: the segment's text, and the files by how git has them, for its list.
        self._git = ""
        self._git_files = {}
        self._git_running = False
        self._show_left()

    def _show_left(self):
        segments = [gui.status.segment("", "Sessions", "muted", "sessions")]
        # Codicons' globe while the agent can search the web, muted while the model picked can't.
        if self._session.search:
            style = "blue" if self._session.choice.can_search() else "muted"
            segments.append(gui.status.segment("\ueb01", "", style))
        if self._session.outside:
            segments.append(gui.status.segment(OUTSIDE_ICON, "", "yellow"))
        if self._commands.problem:
            segments.append(gui.status.segment(WARNING_ICON, "Not sandboxed", "red", "sandbox"))
        elif self._commands.unsandboxed:
            segments.append(gui.status.segment(WARNING_ICON, "", "red", "sandbox"))
        # The folders added, with how many when there's more than one, since clicking it lists them.
        if added := self._session.added:
            segments.append(
                gui.status.segment(FOLDER_ICON, str(len(added)) if len(added) > 1 else "", "accent", "folders")
            )
        # Only its icon, and how many there are when there's more than one, since clicking it lists them.
        if running := self._commands.running:
            segments.append(
                gui.status.segment(
                    harness.transcript.TERMINAL_ICON, str(len(running)) if len(running) > 1 else "", "green", "commands"
                )
            )
        # The same for subagents working, in yellow while one waits for you to allow a call.
        if working := self._subagents.working:
            count = str(len(working)) if len(working) > 1 else ""
            style = "yellow" if any(subagent.waiting for subagent in working) else "cyan"
            segments.append(gui.status.segment(harness.transcript.SUBAGENT_ICON, count, style, "subagents"))
        if self._git:
            segments.append(gui.status.segment(GIT_ICON, self._git, "purple", "git"))
        self._left.show(segments)
        self.left_changed.emit()
        self.running_changed.emit()

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def left(self):
        return self._left

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def right(self):
        return self._right

    # The status bar asks every second, which the times in the lists of what's running follow.
    @PySide6.QtCore.Slot()
    def refresh(self):
        if self._commands.running or self._subagents.working:
            self.running_changed.emit()
        self._ask_git()

    # Asks git how the session's files stand. It reads no repository the agent could have made, and runs no program a
    # repository's settings name.
    def _ask_git(self):
        def take(output):
            counts = dict.fromkeys(("=", "!", "+", "?"), 0)
            files = {"Conflicts": [], "Staged": [], "Changes": [], "Untracked": []}
            records = iter((output or "").split("\0"))
            for record in records:
                kind, _, rest = record.partition(" ")
                if kind in ("1", "2"):
                    path = rest.split(" ", 7 if kind == "1" else 8)[-1]
                    counts["+"] += rest[0] != "."
                    counts["!"] += rest[1] != "."
                    if rest[0] != ".":
                        files["Staged"].append((rest[0], path))
                    if rest[1] != ".":
                        files["Changes"].append((rest[1], path))
                    # A renamed or copied file's old path follows as its own record.
                    if kind == "2":
                        next(records, None)
                elif kind == "u":
                    counts["="] += 1
                    files["Conflicts"].append(("!", rest.split(" ", 9)[-1]))
                elif kind == "?":
                    counts["?"] += 1
                    files["Untracked"].append(("U", rest))
            text = " ".join(f"{mark}{count}" for mark, count in counts.items() if count)
            if files != self._git_files:
                self._git_files = files
                self.changes_changed.emit()
            if text != self._git:
                self._git = text
                self._show_left()

        if self._git_running:
            return
        paths = self._session.changed_files
        if not paths:
            take(None)
            return
        process = PySide6.QtCore.QProcess(self)
        process.setWorkingDirectory(str(self._session.workspace))

        # Neither is done once the tab has closed, which deletes the process with the status bar.
        def finish(code, status):
            if not shiboken6.isValid(process) or not shiboken6.isValid(self):
                return
            self._git_running = False
            output = process.readAllStandardOutput().data().decode(errors="replace")
            process.deleteLater()
            take(output if status == PySide6.QtCore.QProcess.ExitStatus.NormalExit and code == 0 else None)

        def fail(error):
            valid = shiboken6.isValid(process) and shiboken6.isValid(self)
            if valid and error == PySide6.QtCore.QProcess.ProcessError.FailedToStart:
                self._git_running = False
                process.deleteLater()
                take(None)

        process.finished.connect(finish)
        process.errorOccurred.connect(fail)
        self._git_running = True
        safe = ["-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false", "--no-optional-locks"]
        safe.append("--literal-pathspecs")
        process.start("git", [*safe, "status", "--porcelain=v2", "-z", "--untracked-files=all", "--", *paths])

    # The files the session changed, grouped as git status groups them, for the git segment's list; one picked is put in
    # the input, as an @ include. git gives paths from the repository's top, which may be above the workspace.
    @PySide6.QtCore.Property(list, notify=changes_changed)
    def changes(self):
        row = gui.status.popup_row
        styles = {"Conflicts": "red", "Staged": "green", "Changes": "yellow", "Untracked": "muted"}
        paths = self._session.changed_files
        rows = []
        for group, files in self._git_files.items():
            if files:
                rows.append(row("heading", group))
            for code, given in files:
                path = next((path for path in paths if given == path or given.endswith(f"/{path}")), given)
                rows.append(row("item", path, code, styles[group], insert=f"@[{path}]" if " " in path else f"@{path}"))
        if not rows:
            return [row("note", "No changes", style="muted")]
        # First, what /git does.
        return [row("item", "Review and stage", REVIEW_ICON, "purple", review=True), *rows]

    # Opens the session's changes to review and stage, as /git does.
    @PySide6.QtCore.Slot()
    def review(self):
        self._session.command("git", "")

    @PySide6.QtCore.Property(list, notify=left_changed)
    def sandbox(self):
        if self._commands.problem:
            text = self._commands.problem
        elif self._commands.unsandboxed:
            text = (
                "The sandbox is off in this tab: commands run as you, though they still can't read secrets, and in Auto "
                "mode the checker is very suspicious of them. /sandbox turns it on."
            )
        else:
            text = "Commands run in a sandbox."
        return [gui.status.popup_row("note", text)]

    # The folders added, each with a button that removes it.
    @PySide6.QtCore.Property(list, notify=left_changed)
    def folders(self):
        return [
            gui.status.popup_row(
                "item",
                harness.sessions.shown(folder),
                FOLDER_ICON,
                "accent",
                target=str(folder),
                buttons=[REMOVE_FOLDER],
            )
            for folder in self._session.added
        ]

    # The commands running, each by the name the assistant gave it, or else as typed until it has, with a button that
    # kills it.
    @PySide6.QtCore.Property(list, notify=running_changed)
    def commands(self):
        running = self._commands.running
        if not running:
            return [gui.status.popup_row("note", "No command is running.", style="muted")]
        kill = {"name": "kill", "icon": "\uead7", "tip": "Kill"}
        rows = []
        for step in running:
            typed = " ".join(step["arguments"]["command"].split())
            name = step.get("label") or (typed if len(typed) <= 60 else typed[:59] + "…")
            took = gui.response_blocks.duration(time.monotonic() - step["started"])
            row = gui.status.popup_row(
                "item", name, harness.transcript.TERMINAL_ICON, "green", target=step["id"], buttons=[kill], detail=took
            )
            rows.append(row)
        return rows

    # The subagents working, each by its name, and marked while it waits for you, with a button that stops it; picked,
    # one's transcript opens.
    @PySide6.QtCore.Property(list, notify=running_changed)
    def subagents(self):
        working = self._subagents.working
        if not working:
            return [gui.status.popup_row("note", "No subagent is working.", style="muted")]
        stop = {"name": "stop_subagent", "icon": "\uead7", "tip": "Stop"}
        rows = []
        for subagent in working:
            text = f"{subagent.name} (waiting for you)" if subagent.waiting else subagent.name
            style = "yellow" if subagent.waiting else "cyan"
            target = subagent.target.toString()
            took = gui.response_blocks.duration(time.monotonic() - subagent.asked)
            detail = f"{took} · {gui.status.count(subagent.tokens)} tokens"
            row = gui.status.popup_row(
                "item", text, harness.transcript.SUBAGENT_ICON, style, target=target, buttons=[stop], detail=detail
            )
            rows.append(row)
        return rows

    # The commands' list is opening, so the assistant names those running.
    @PySide6.QtCore.Slot()
    def name_commands(self):
        self._commands.name()

    # The /btw question asked last, as {question, text, asking, failed}, with its answer so far as rich text.
    @PySide6.QtCore.Property(dict, notify=btw_changed)
    def btw(self):
        return self._session.btw

    @PySide6.QtCore.Slot()
    def close_btw(self):
        self._session.close_btw()

    @PySide6.QtCore.Property(list, notify=sessions_changed)
    def sessions(self):
        return self.find("")

    @PySide6.QtCore.Slot(str, result=list)
    def find(self, query):
        return self._sessions.find(self._session.key, query, self._session.target.toString())

    @PySide6.QtCore.Slot(str, str)
    def act(self, name, target):
        if name == "remove_folder":
            self._session.remove_folder(target)
        elif name == "kill":
            self._commands.kill(target)
        elif name == "stop_subagent":
            subagent = harness.subagents.SUBAGENTS.get(PySide6.QtCore.QUrl(target).path())
            if subagent is not None:
                subagent.kill()
        else:
            self._sessions.act(name, target)
