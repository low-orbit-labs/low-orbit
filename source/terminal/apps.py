import os
import pathlib
import shlex
import shutil
import sys
import urllib.parse

import PySide6.QtCore

import gui.settings
import shell.shell
import terminal.shells

# The editors looked for, in this order, as (name, the commands it may be installed as). With no editor set, the first
# one found is used.
EDITORS = (("Zed", ("zed", "zeditor")), ("VS Code", ("code",)))
# The harnesses looked for, as {desktop app's command: name}. With none set, Low-Orbit's own is used.
HARNESSES = {"claude-desktop": "Claude", "chatgpt": "Codex", "grok-build": "Grok Build"}
# Harnesses that take a folder only as a link, as {program's name, lowercased: link}, where {} is the folder's
# percent-encoded path. The rest take the folder itself.
LINKS = {"claude-desktop": "claude://code/new?folder={}", "chatgpt": "codex://threads/new?path={}"}


def start(program: list[str], folder: pathlib.Path) -> bool:
    return bool(program[0]) and PySide6.QtCore.QProcess.startDetached(program[0], program[1:], str(folder))[0]


# A setting's program as its full path when it's a bare name found on PATH, like code. Otherwise as it's set.
def resolve_program(program: str) -> str:
    if program and pathlib.Path(program).name == program:
        return shutil.which(program) or program
    return program


# The shell that tabs run and the apps that /editor and /harness open: the ones the settings name, or else the ones
# found installed.
class Apps(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings: gui.settings.Settings, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._settings = settings

    # The shell the settings name, if there's an integration for it. Otherwise zsh, or on Windows Git's bash.
    @PySide6.QtCore.Property(str, notify=changed)
    def shell(self) -> str:
        program = resolve_program(str(self._settings.get("shell", "")))
        return (
            program
            if shell.shell.get_kind(program) in terminal.shells.KINDS
            else resolve_program(shell.shell.find_default())
        )

    @PySide6.QtCore.Property(list, notify=changed)
    def shells(self) -> list[dict]:
        found = [shutil.which(name) for name in terminal.shells.KINDS]
        # On Windows, the bash on PATH may be the one that starts Linux, so Git's is offered instead.
        if sys.platform == "win32":
            found = [
                resolve_program(shell.shell.find_default()),
                *(path for path in found if shell.shell.get_kind(path or "") != "bash"),
            ]
        choices = [{"id": path, "name": f"{pathlib.Path(path).name} — {path}"} for path in found if path]
        if self.shell not in [choice["id"] for choice in choices]:
            choices.append({"id": self.shell, "name": self.shell})
        return choices

    @PySide6.QtCore.Slot(str)
    def set_shell(self, program: str):
        if shell.shell.get_kind(program) in terminal.shells.KINDS:
            self._settings.set("shell", program)
        self.changed.emit()

    @PySide6.QtCore.Property(str, notify=changed)
    def editor(self) -> str:
        return resolve_program(str(self._settings.get("editor", "")))

    # The choices on the Settings page: the editors found installed, plus the one set if it isn't among them.
    @PySide6.QtCore.Property(list, notify=changed)
    def editors(self) -> list[dict]:
        found = [(name, shutil.which(command)) for name, commands in EDITORS for command in commands]
        choices = [{"id": "", "name": "Automatic"}] + [
            {"id": path, "name": f"{name} — {path}"} for name, path in found if path
        ]
        if self.editor not in [choice["id"] for choice in choices]:
            choices.append({"id": self.editor, "name": self.editor})
        return choices

    @PySide6.QtCore.Slot(str)
    def set_editor(self, editor: str):
        self._settings.set("editor", editor or None)
        self.changed.emit()

    @PySide6.QtCore.Property(str, notify=changed)
    def harness(self) -> str:
        harness = str(self._settings.get("harness_app", ""))
        return "" if harness == "low-orbit" else resolve_program(harness)

    @property
    def harness_name(self) -> str:
        name = pathlib.Path(self.harness).name
        return HARNESSES.get(name.lower(), name) if self.harness else "Low-Orbit"

    @PySide6.QtCore.Property(list, notify=changed)
    def harnesses(self) -> list[dict]:
        found = [(name, shutil.which(command)) for command, name in HARNESSES.items()]
        choices = [{"id": "", "name": "Low-Orbit"}] + [
            {"id": path, "name": f"{name} — {path}"} for name, path in found if path
        ]
        if self.harness not in [choice["id"] for choice in choices]:
            choices.append({"id": self.harness, "name": self.harness})
        return choices

    @PySide6.QtCore.Slot(str)
    def set_harness(self, harness: str):
        self._settings.set("harness_app", harness or None)
        self.changed.emit()

    # A program picked in a file dialog, as its path.
    @PySide6.QtCore.Slot(PySide6.QtCore.QUrl, result=str)
    def get_path(self, url: PySide6.QtCore.QUrl) -> str:
        return url.toLocalFile()

    def open_editor(self, path: pathlib.Path) -> bool:
        # A file that isn't there yet is made when the editor saves it.
        if not path.parent.is_dir():
            return False
        found = (shutil.which(command) for _, commands in EDITORS for command in commands)
        program = self.editor or next((candidate for candidate in found if candidate), "")
        return start([program, str(path)], path if path.is_dir() else path.parent)

    # Claude asks each time whether to trust a folder its link gives it.
    def open_harness(self, folder: pathlib.Path) -> bool:
        if not folder.is_dir():
            return False
        folder = folder.resolve()
        if self.harness:
            link = LINKS.get(pathlib.Path(self.harness).name.lower())
            argument = link.format(urllib.parse.quote(str(folder), safe="")) if link else str(folder)
            return start([self.harness, argument], folder)
        # A built terminal has none of the harness's code, so it starts the installed harness. -P keeps the folder it
        # starts in off the module path.
        if "__compiled__" in globals():
            return start(["lo-harness", str(folder)], folder)
        return start([sys.executable, "-P", "-m", "harness.main", str(folder)], folder)

    # Low-Orbit's harness on a folder on another machine, logged in to with ssh's arguments.
    def open_remote_harness(self, arguments: list[str], folder: pathlib.Path) -> bool:
        given = ["--ssh", shlex.join(arguments), os.path.normpath(folder)]
        if "__compiled__" in globals():
            return start(["lo-harness", *given], pathlib.Path.home())
        return start([sys.executable, "-P", "-m", "harness.main", *given], pathlib.Path.home())
