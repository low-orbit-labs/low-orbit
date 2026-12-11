import base64
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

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


# What a turn's changes keep of a file, as bytes: its text, or {"data": base64}; or None for one that isn't there.
def data(held):
    if held is None:
        return None
    return base64.b64decode(held["data"]) if isinstance(held, dict) else held.encode("utf-8", "surrogateescape")


# On Windows, a program started from an app with no console gets a console window of its own, unless it's started so.
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# git run in folder, on files of the harness's own, outside any repository, with none of your settings, so none of them
# changes what it gives, nor has it run a program of yours, like an external diff.
def alone(folder, *arguments, given=None):
    environment = os.environ | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(
        ["git", *arguments],
        cwd=folder,
        input=given,
        capture_output=True,
        check=False,
        timeout=60,
        env=environment,
        creationflags=HIDDEN,
    )


# The session's changes, {path: {"before", "after"}} as its turns keep them, as a patch that git apply takes, binary
# files and all, which git makes from the files as they were and are; those outside the workspace, by absolute paths,
# are left out. None if git can't make it.
def patch(changes):
    with tempfile.TemporaryDirectory() as made:
        made = pathlib.Path(made)
        for side in ("a", "b"):
            (made / side).mkdir()
        for path, change in changes.items():
            given = pathlib.PurePath(path)
            if given.is_absolute() or ".." in given.parts:
                continue
            for side, held in (("a", change["before"]), ("b", change.get("after"))):
                if (found := data(held)) is not None:
                    file = made / side / given
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(found)
        options = ["--binary", "--no-renames", "--no-prefix", "--no-color", "--no-ext-diff", "--no-textconv"]
        done = alone(made, "diff", "--no-index", *options, "a", "b")
        return done.stdout if done.returncode in (0, 1) else None


# What a patch, as patch makes it, makes of the files as they were before, {path: as a turn's changes keep it}, as
# {path: bytes, or None for one that isn't there}; None if it doesn't apply to them.
def patched(given, before):
    kept = {path: held for path, held in before.items() if not pathlib.PurePath(path).is_absolute()}
    with tempfile.TemporaryDirectory() as made:
        made = pathlib.Path(made)
        for path, held in kept.items():
            if (found := data(held)) is not None and ".." not in pathlib.PurePath(path).parts:
                file = made / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(found)
        if alone(made, "apply", "--whitespace=nowarn", "-", given=given).returncode != 0:
            return None
        return {path: (made / path).read_bytes() if (made / path).is_file() else None for path in kept}


# A setting's program as its path, when it names one on PATH, like code; else as it's set.
def resolved(program):
    return shutil.which(program) or program if program and pathlib.Path(program).name == program else program


# Two folders of what the session changed, before and now, for an app that compares folders, in folder, the session's,
# in place of those made before; they're kept until the session is deleted. Before is {path: text, None for a file that
# wasn't there, or {"data": base64}}.
def copies(folder, workspace, before, name):
    shutil.rmtree(folder, ignore_errors=True)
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
