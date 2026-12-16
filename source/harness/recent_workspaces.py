from pathlib import Path
from PySide6.QtCore import QObject, QUrl
from gui.settings import Settings
from harness.saved_sessions import SavedSessions

import contextlib
import json

import PySide6.QtCore

import gui.saved_dialogues
import gui.status
import harness.sandbox
import harness.saved_sessions
import places
import shell.ssh

# The folders worked in, most recent first, for the start screen.
RECENT = places.STATE / "harness-folders.json"
RECENT_COUNT = 12
# The saved sessions each folder had open in tabs when the harness last quit, as {folder: [path]}. Opening the harness
# on the folder opens them again.
TABS = places.STATE / "harness-tabs.json"


def read_kept_tabs() -> dict:
    try:
        kept = json.loads(TABS.read_text())
    except OSError, ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


# The saved sessions a folder had open, as targets, if their files still exist.
def find_reopened(folder: str) -> list[QUrl]:
    paths = read_kept_tabs().get(folder)
    paths = [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []
    return [QUrl.fromLocalFile(path) for path in paths if Path(path).is_file()]


# The folders worked in last, for the start screen, and each workspace's saved sessions. Every tab in a workspace shares
# its SavedSessions, so what one changes shows in the others.
class RecentWorkspaces(QObject):
    folders_changed = PySide6.QtCore.Signal()
    auto_delete_changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        try:
            recent = json.loads(RECENT.read_text())
        except OSError, ValueError:
            recent = []
        self._recent = [folder for folder in recent if isinstance(folder, str)] if isinstance(recent, list) else []
        # The folders this window had tabs in.
        self._visited = set()
        self._sessions = {}

    # get_sessions for the start screen, which has a workspace's target instead of its key.
    @PySide6.QtCore.Slot(QUrl, result=QObject)
    def get_sessions_at(self, target: QUrl) -> SavedSessions:
        return self.get_sessions(harness.saved_sessions.get_key(target))

    # Whether sessions left unchanged for 30 days are deleted as their workspace's are first read, for the Settings
    # page.
    @PySide6.QtCore.Property(bool, notify=auto_delete_changed)
    def auto_delete(self) -> bool:
        return self._settings.get(gui.saved_dialogues.AUTO_DELETE) is True

    @PySide6.QtCore.Slot(bool)
    def set_auto_delete(self, auto_delete: bool):
        self._settings.set(gui.saved_dialogues.AUTO_DELETE, auto_delete, own=True)
        self.auto_delete_changed.emit()

    # The recent folders as rows for the start screen: those on this machine that can still be worked in, and all those
    # on other machines.
    @PySide6.QtCore.Property(list, notify=folders_changed)
    def folders(self) -> list[dict]:
        rows = []
        for folder in self._recent:
            # A folder on another machine, which the start screen logs in to first.
            if shell.ssh.parse_target(folder) is not None:
                # Font Awesome's globe.
                rows.append(
                    gui.status.make_row(
                        "item",
                        harness.saved_sessions.describe_folder(folder),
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
                    gui.status.make_row(
                        "item", harness.saved_sessions.describe_folder(folder), "", "accent", target=target
                    )
                )
        return rows

    # Why a picked folder can't be worked in, or "".
    @PySide6.QtCore.Slot(QUrl, result=str)
    def find_workspace_problem(self, folder: QUrl) -> str:
        return harness.sandbox.find_workspace_problem(folder.toLocalFile()) or ""

    # The saved sessions of the workspace with key, which are read when first asked for.
    def get_sessions(self, key: str) -> SavedSessions:
        if key not in self._sessions:
            self._sessions[key] = SavedSessions(key, self._settings, self)
        return self._sessions[key]

    def visit(self, folder: str):
        folder = str(folder)
        self._visited.add(folder)
        self._recent = [folder, *(other for other in self._recent if other != folder)][:RECENT_COUNT]
        with contextlib.suppress(OSError):
            RECENT.parent.mkdir(parents=True, exist_ok=True)
            RECENT.write_text(json.dumps(self._recent))
        self.folders_changed.emit()

    # tabs is the saved sessions open at quit, as {folder: [path]}. It replaces what was kept for every folder this
    # window had tabs in, so a folder whose tabs were all closed reopens none. Other windows' folders are left alone.
    def keep_tabs(self, tabs: dict[str, list[str]]):
        kept = {folder: paths for folder, paths in read_kept_tabs().items() if folder not in self._visited}
        with contextlib.suppress(OSError):
            TABS.parent.mkdir(parents=True, exist_ok=True)
            TABS.write_text(json.dumps(kept | tabs))
