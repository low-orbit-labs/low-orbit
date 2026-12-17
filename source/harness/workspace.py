from pathlib import Path
from typing import Final
from PySide6.QtCore import QObject
from gui.settings import Settings
from harness.saved_sessions import SavedSessions

import harness.saved_sessions


# A folder the harness works in, on this machine or another, as the app keeps it: by its key, in a folder of its own in
# the app's data that holds its saved sessions, its agents' memories and a settings.toml over the shared settings.
# Making one claims that folder for it, with its key in WORKSPACE, so another workspace whose path gives the folder the
# same name gets one of its own.
class Workspace:
    def __init__(self, key: str, settings: Settings, parent: QObject | None = None):
        self.key: Final = key
        self.folder: Final = harness.saved_sessions.get_workspace_folder(key)
        self.folder.mkdir(parents=True, exist_ok=True)
        owner = self.folder / harness.saved_sessions.WORKSPACE
        if not owner.exists():
            owner.write_text(key, encoding="utf-8")
        self.sessions: Final = SavedSessions(self.folder / "sessions", settings, parent)

    # Where its agents keep memories for later sessions. The folder is made with the first memory.
    @property
    def memories(self) -> Path:
        return self.folder / "memories"

    # Its settings.toml, which overrides the shared settings in its sessions.
    @property
    def settings_file(self) -> Path:
        return self.folder / "settings.toml"
