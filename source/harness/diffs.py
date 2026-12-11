import base64
import os
import pathlib
import re
import shutil
import tempfile
import time

import PySide6.QtCore

# The apps looked for to show a session's changes in, as their names and the commands they may have, in this order.
DIFF_APPS = (
    ("Zed", ("zed", "zeditor")),
    ("VS Code", ("code",)),
    ("Meld", ("meld",)),
    ("KDiff3", ("kdiff3",)),
)
# What each is given before the folder it's opened on, by its program's name, so it opens a window of its own. Any other
# is given only the folder.
NEW_WINDOW = {"zed": ["--new"], "zeditor": ["--new"], "code": ["--new-window"]}
# Those that can't stage, by their programs' names, which are given two folders to compare instead: the session's files
# as they were before, and as they are now.
COMPARES = {"kdiff3"}
# Where the copies of the files are written, for an app that compares them. Those older than KEPT, in seconds, go.
COPIES = pathlib.Path.home() / ".cache" / "low-orbit" / "changes"
KEPT = 7 * 24 * 60 * 60


# A setting's program as its path, when it names one on PATH, like code; else as it's set.
def resolved(program):
    return shutil.which(program) or program if program and "/" not in program else program


# Two folders of what the session changed, before and now, for an app that compares folders. Before is {path: text, None
# for a file that wasn't there, or {"data": base64}}. Each call makes new folders, so an app showing the last keeps
# them.
def copies(workspace, before, name):
    COPIES.mkdir(parents=True, exist_ok=True)
    for old in COPIES.iterdir():
        if time.time() - old.stat().st_mtime > KEPT:
            shutil.rmtree(old, ignore_errors=True)
    folder = pathlib.Path(tempfile.mkdtemp(dir=COPIES))
    named = re.sub(r"[^\w .-]+", "", name).strip() or "Session"
    sides = (folder / "Before" / named, folder / "Now" / named)
    for side in sides:
        side.mkdir(parents=True)

    def copy(path, data):
        if data is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o444)

    for path, held in sorted(before.items()):
        given = pathlib.PurePath(path)
        if ".." in given.parts:
            continue
        kept = pathlib.PurePath("outside", *given.parts[1:]) if given.is_absolute() else given
        old = base64.b64decode(held["data"]) if isinstance(held, dict) else None if held is None else held.encode()
        current = workspace / path
        copy(sides[0] / kept, old)
        copy(sides[1] / kept, current.read_bytes() if current.is_file() else None)
    return sides


# The app that /git opens a session's changes in: the program the settings name, as a path, or with none, the editor
# set if it's one of the apps, or else the first found installed.
class DiffApps(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings

    @PySide6.QtCore.Property(str, notify=changed)
    def diff_app(self):
        return resolved(str(self._settings.get("diff_app", "")))

    # The choices on the Settings page: those found installed, and the one set, if it's another.
    @PySide6.QtCore.Property(list, notify=changed)
    def diff_apps(self):
        found = [(name, shutil.which(command)) for name, commands in DIFF_APPS for command in commands]
        choices = [{"id": "", "name": "Automatic"}]
        choices += [{"id": path, "name": f"{name} — {path}"} for name, path in found if path]
        if self.diff_app not in [choice["id"] for choice in choices]:
            choices.append({"id": self.diff_app, "name": self.diff_app})
        return choices

    @PySide6.QtCore.Slot(str)
    def set_diff_app(self, program):
        self._settings.set("diff_app", program or None)
        self.changed.emit()

    # A program picked in a file dialog, as its path.
    @PySide6.QtCore.Slot(PySide6.QtCore.QUrl, result=str)
    def path(self, url):
        return url.toLocalFile()

    @property
    def program(self):
        if self.diff_app:
            return self.diff_app
        editor = resolved(str(self._settings.get("editor", "")))
        found = (shutil.which(command) for _, commands in DIFF_APPS for command in commands)
        return editor if os.path.basename(editor) in NEW_WINDOW else next((path for path in found if path), "")

    # Whether the app compares two folders, rather than opening one to stage in.
    @property
    def compares(self):
        return os.path.basename(self.program) in COMPARES

    # Opens the app on the folders, in a window of its own; whether it could be started.
    def open(self, *folders):
        program = self.program
        if not program:
            return False
        arguments = [*NEW_WINDOW.get(os.path.basename(program), []), *map(str, folders)]
        return PySide6.QtCore.QProcess.startDetached(program, arguments, str(folders[-1]))[0]
