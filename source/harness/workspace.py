from pathlib import Path, PurePath
from typing import Final
from PySide6.QtCore import QObject, QUrl
from gui.settings import Settings
from harness.sessions import SavedSessions
from shell.ssh import SshHost

import re

import gui.dialogues
import places
import shell.ssh

# Holds a folder for each workspace, named for its path.
WORKSPACES_FOLDER = places.DATA / "harness"
WORKSPACE_FILE = "workspace.txt"


def describe_folder(folder: PurePath | str) -> str:
    # A folder on another machine shows as host:folder.
    if (remote := shell.ssh.parse_target(str(folder))) is not None:
        arguments, folder = remote
        return f"{SshHost(arguments).name}:{folder}"
    folder = Path(folder)
    home = Path.home()
    if folder == home:
        return "~"
    return "~/" + str(folder.relative_to(home)) if folder.is_relative_to(home) else str(folder)


# The key a workspace's sessions are saved under, from the target a tab opens it by. For a workspace on another
# machine, the key is what shell.ssh.make_target writes, which can differ from the target's text.
def get_key(target: QUrl) -> str:
    if target.isLocalFile():
        return target.toLocalFile()
    found = shell.ssh.parse_target(target.toString(QUrl.ComponentFormattingOption.FullyEncoded))
    return shell.ssh.make_target(*found) if found is not None else target.toString()


# The workspace of the session saved at path, as its workspace's folder has it, or None if it's not in one.
def read_workspace(path: Path) -> str | None:
    return gui.dialogues.read_text(path.parent.parent.parent / WORKSPACE_FILE)


# A folder the harness works in, on this machine or another, as the app keeps it: by its key, in a folder of its own in
# WORKSPACES_FOLDER that holds its saved sessions, with a folder per session for its scratchpad and layers, its agents'
# memories and a settings.toml over the shared settings. Making one claims that folder for it, with its key in
# WORKSPACE_FILE, so another workspace whose path gives the folder the same name gets one of its own.
class Workspace:
    def __init__(self, key: str, settings: Settings, parent: QObject | None = None):

        # The folder is named for the workspace's path, and for the host too if the workspace is on another machine,
        # with a number after that if another workspace's folder has the name.
        def find_folder() -> Path:
            described = describe_folder(key) if shell.ssh.parse_target(key) is not None else key
            name = re.sub(r"[^\w.@]+", "-", described).strip("-") or "root"
            folder, number = WORKSPACES_FOLDER / name, 1
            while (owner := gui.dialogues.read_text(folder / WORKSPACE_FILE)) is not None and owner != key:
                number += 1
                folder = WORKSPACES_FOLDER / f"{name}-{number}"
            return folder

        self.key: Final = key
        self.folder: Final = find_folder()
        self.folder.mkdir(parents=True, exist_ok=True)
        key_file = self.folder / WORKSPACE_FILE
        if not key_file.exists():
            key_file.write_text(key, encoding="utf-8")
        self.sessions: Final = SavedSessions(self.folder / "sessions", settings, parent)

    # Where its agents keep memories for later sessions. The folder is made with the first memory.
    @property
    def memories(self) -> Path:
        return self.folder / "memories"

    # Its settings.toml, which overrides the shared settings in its sessions.
    @property
    def settings_file(self) -> Path:
        return self.folder / "settings.toml"
