from pathlib import Path
from PySide6.QtCore import QObject, QUrl
from gui.settings import Settings
from harness.sessions import SavedSessions
from harness.workspace import Workspace

import contextlib
import json

import PySide6.QtCore

import gui.status
import harness.sandbox
import harness.workspace
import places
import shell.ssh

# The folders worked in, most recent first, for the start screen.
RECENT_FILE = places.STATE / "harness-folders.json"
RECENT_COUNT = 12
# The saved sessions each folder had open in tabs when the harness last quit, as {folder: [path]}. Opening the harness
# on the folder opens them again.
TABS_FILE = places.STATE / "harness-tabs.json"


# Read each time, since another window may have changed the file.
def read_recent_folders() -> list[str]:
    try:
        recent = json.loads(RECENT_FILE.read_text())
    except OSError, ValueError:
        return []
    folders = [folder for folder in recent if isinstance(folder, str)] if isinstance(recent, list) else []
    return folders


def read_kept_tabs() -> dict:
    try:
        kept = json.loads(TABS_FILE.read_text())
    except OSError, ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


# The saved sessions a folder had open, as targets, if their files still exist.
def find_reopened(folder: str) -> list[QUrl]:
    paths = read_kept_tabs().get(folder)
    paths = [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []
    return [QUrl.fromLocalFile(path) for path in paths if Path(path).is_file()]


# The folders worked in last, for the start screen, and the workspaces opened. Every tab in a workspace shares its
# Workspace, so what one changes in its saved sessions shows in the others.
class RecentWorkspaces(QObject):
    folders_changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        # The folders this window had tabs in.
        self._visited = set()
        self._workspaces = {}

    # The saved sessions of the workspace at target, for the start screen, which has a workspace's target instead of its
    # key.
    @PySide6.QtCore.Slot(QUrl, result=QObject)
    def get_sessions_at(self, target: QUrl) -> SavedSessions:
        return self.get_workspace(harness.workspace.get_key(target)).sessions

    # The recent folders as rows for the start screen: those on this machine that can still be worked in, and all those
    # on other machines.
    @PySide6.QtCore.Property(list, notify=folders_changed)
    def folders(self) -> list[dict]:
        rows = []
        for folder in read_recent_folders():
            # A folder on another machine, which the start screen logs in to first.
            if shell.ssh.parse_target(folder) is not None:
                # Font Awesome's globe.
                rows.append(
                    gui.status.make_row(
                        "item",
                        harness.workspace.describe_folder(folder),
                        "\uf0ac",
                        "yellow",
                        target=folder,
                        remote=True,
                    )
                )
            elif Path(folder).is_dir() and not harness.sandbox.find_workspace_problem(folder):
                target = QUrl.fromLocalFile(folder).toString()
                # Codicons' folder.
                rows.append(
                    gui.status.make_row("item", harness.workspace.describe_folder(folder), "", "accent", target=target)
                )
        return rows

    # Why a picked folder can't be worked in, or "".
    @PySide6.QtCore.Slot(QUrl, result=str)
    def find_workspace_problem(self, folder: QUrl) -> str:
        return harness.sandbox.find_workspace_problem(folder.toLocalFile()) or ""

    # The workspace with key, made when first asked for, which claims its folder and reads its saved sessions.
    def get_workspace(self, key: str) -> Workspace:
        if key not in self._workspaces:
            self._workspaces[key] = Workspace(key, self._settings, self)
        return self._workspaces[key]

    def visit(self, folder: str):
        folder = str(folder)
        self._visited.add(folder)
        recent = [folder, *(other for other in read_recent_folders() if other != folder)][:RECENT_COUNT]
        with contextlib.suppress(OSError):
            RECENT_FILE.parent.mkdir(parents=True, exist_ok=True)
            RECENT_FILE.write_text(json.dumps(recent))
        self.folders_changed.emit()

    # tabs is the saved sessions open at quit, as {folder: [path]}. It replaces what was kept for every folder this
    # window had tabs in, so a folder whose tabs were all closed reopens none. Other windows' folders are left alone.
    def keep_tabs(self, tabs: dict[str, list[str]]):
        kept = {folder: paths for folder, paths in read_kept_tabs().items() if folder not in self._visited}
        with contextlib.suppress(OSError):
            TABS_FILE.parent.mkdir(parents=True, exist_ok=True)
            TABS_FILE.write_text(json.dumps(kept | tabs))
