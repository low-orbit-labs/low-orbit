from pathlib import Path, PurePath
from subprocess import CompletedProcess
from PySide6.QtCore import QObject, QProcess, QUrl
from gui.settings import Settings

import base64
import os
import re
import shutil
import subprocess

import PySide6.QtCore

# The apps that can show a session's changes, as (name, possible commands), looked for in this order.
DIFF_APPS = (
    ("Zed", ("zed", "zeditor")),
    ("VS Code", ("code",)),
    ("Meld", ("meld",)),
    ("KDiff3", ("kdiff3",)),
)
# The arguments that make a program open a window of its own, given before the folder. Other programs get only the
# folder.
NEW_WINDOW_ARGUMENTS = {"zed": ["--new"], "zeditor": ["--new"], "code": ["--new-window"]}
# Programs that can't stage. They're given two folders to compare instead: the session's files as they were before, and
# as they are now.
COMPARE_ONLY_APPS = {"kdiff3"}


# The bytes of a file as a turn's changes keep it, which is its text or {"data": base64}. None means it isn't there.
def get_data(held: str | dict | None) -> bytes | None:
    if held is None:
        return None
    return base64.b64decode(held["data"]) if isinstance(held, dict) else held.encode("utf-8", "surrogateescape")


# On Windows, a program started from an app with no console opens a console window unless it's started with this flag.
NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# Runs git in folder on the harness's own files, outside any repository. None of the user's settings apply, so they
# can't change its output or make it run a program, like an external diff.
def run_alone(folder: str | Path, *arguments: str, given: bytes | None = None) -> CompletedProcess[bytes]:
    environment = os.environ | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(
        ["git", *arguments],
        cwd=folder,
        input=given,
        capture_output=True,
        check=False,
        timeout=60,
        env=environment,
        creationflags=NO_WINDOW_FLAG,
    )


# A setting's program as a full path, if it's a bare name found on PATH, like code. Otherwise as it's set.
def resolve_program(program: str) -> str:
    return shutil.which(program) or program if program and Path(program).name == program else program


# Makes two folders of the files the session changed, as they were before and as they are now, for an app that compares
# folders. They go in folder, the session's, replacing those made before, and stay until the session is deleted. before
# is {path: text, None for a file that wasn't there, or {"data": base64}}.
def make_copies(folder: Path, workspace: Path, before: dict, name: str) -> tuple[Path, Path]:
    shutil.rmtree(folder, ignore_errors=True)
    named = re.sub(r"[^\w .-]+", "", name).strip() or "Session"
    sides = (folder / "Before" / named, folder / "Now" / named)
    for side in sides:
        side.mkdir(parents=True)

    def copy(path: Path, data: bytes | None):
        if data is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o444)

    for path, held in sorted(before.items()):
        given = PurePath(path)
        if ".." in given.parts:
            continue
        kept = PurePath("outside", *given.parts[1:]) if given.is_absolute() else given
        old = base64.b64decode(held["data"]) if isinstance(held, dict) else None if held is None else held.encode()
        current = workspace / path
        copy(sides[0] / kept, old)
        copy(sides[1] / kept, current.read_bytes() if current.is_file() else None)
    return sides


# The app that /git opens a session's changes in: the program named in the settings, or else the editor that's set if
# it's one of the apps, or else the first app found installed.
class DiffApps(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings

    @PySide6.QtCore.Property(str, notify=changed)
    def diff_app(self) -> str:
        return resolve_program(str(self._settings.get("apps.diff", "")))

    # The options on the Settings page: the apps found installed, plus the program that's set if it isn't one of them.
    @PySide6.QtCore.Property(list, notify=changed)
    def diff_apps(self) -> list[dict]:
        found = [(name, shutil.which(command)) for name, commands in DIFF_APPS for command in commands]
        options = [{"id": "", "name": "Automatic"}]
        options += [{"id": path, "name": f"{name} — {path}"} for name, path in found if path]
        if self.diff_app not in [option["id"] for option in options]:
            options.append({"id": self.diff_app, "name": self.diff_app})  # ty: ignore
        return options

    @PySide6.QtCore.Slot(str)
    def set_diff_app(self, program: str):
        self._settings.set("apps.diff", program or None)
        self.changed.emit()

    # A program picked in a file dialog, as its path.
    @PySide6.QtCore.Slot(QUrl, result=str)
    def get_path(self, url: QUrl) -> str:
        return url.toLocalFile()

    @property
    def program(self) -> str:
        if self.diff_app:
            return self.diff_app  # ty: ignore
        editor = resolve_program(str(self._settings.get("apps.editor", "")))
        found = (shutil.which(command) for _, commands in DIFF_APPS for command in commands)
        return (
            editor if os.path.basename(editor) in NEW_WINDOW_ARGUMENTS else next((path for path in found if path), "")
        )

    # Whether the app compares two folders, rather than opening one to stage in.
    @property
    def compares(self) -> bool:
        return os.path.basename(self.program) in COMPARE_ONLY_APPS

    # Opens the app on the folders, in a window of its own. Returns whether it could be started.
    def open(self, *folders: Path) -> bool:
        program = self.program
        if not program:
            return False
        arguments = [*NEW_WINDOW_ARGUMENTS.get(os.path.basename(program), []), *map(str, folders)]
        return QProcess.startDetached(program, arguments, str(folders[-1]))[0]
