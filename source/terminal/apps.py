from pathlib import Path
from PySide6.QtCore import QObject, QProcess, QUrl
from gui.meta_commands import MetacommandError
from gui.settings import Settings

import os
import shlex
import shutil
import sys
import urllib.parse

import PySide6.QtCore

import ai.markdown
import shell.shell
import terminal.shells

# The editors looked for, in this order, as (name, the commands it may be installed as). With no editor set, the first
# one found is used.
EDITORS = (("Zed", ("zed", "zeditor")), ("VS Code", ("code",)))
# The harnesses looked for, as {desktop app's command: name}. With none set, Low-Orbit's own is used.
HARNESSES = {"claude-desktop": "Claude", "chatgpt": "Codex", "grok-build": "Grok Build"}
# Harnesses that take a folder only as a link, as {program's name, lowercased: link}, where {} is the folder's
# percent-encoded path. The rest take the folder itself.
HARNESS_LINKS = {"claude-desktop": "claude://code/new?folder={}", "chatgpt": "codex://threads/new?path={}"}


def start(metacommand: str, program: list[str], folder: Path):
    if not QProcess.startDetached(program[0], program[1:], str(folder))[0]:
        name = ai.markdown.make_code_span(Path(program[0]).name)
        raise MetacommandError(f"The meta-command `/{metacommand}` couldn't start {name}.")


# A setting's program as its full path when it's a bare name found on PATH, like code. Otherwise as it's set.
def resolve_program(program: str) -> str:
    if program and Path(program).name == program:
        return shutil.which(program) or program
    return program


# The shell that tabs run and the apps that /editor and /harness open: the ones the settings name, or else the ones
# found installed.
class Apps(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings

    # The shell the settings name, if there's an integration for it. Otherwise zsh, or on Windows Git's bash.
    @PySide6.QtCore.Property(str, notify=changed)
    def shell(self) -> str:
        program = resolve_program(str(self._settings.get("apps.shell", "")))
        return (
            program
            if shell.shell.get_kind(program) in terminal.shells.SHELL_KINDS
            else resolve_program(shell.shell.find_default())
        )

    @PySide6.QtCore.Property(list, notify=changed)
    def shells(self) -> list[dict]:
        found = [shutil.which(name) for name in terminal.shells.SHELL_KINDS]
        # On Windows, the bash on PATH may be the one that starts Linux, so Git's is offered instead.
        if sys.platform == "win32":
            found = [
                resolve_program(shell.shell.find_default()),
                *(path for path in found if shell.shell.get_kind(path or "") != "bash"),
            ]
        options = [{"id": path, "name": f"{Path(path).name} — {path}"} for path in found if path]
        if self.shell not in [option["id"] for option in options]:
            options.append({"id": self.shell, "name": self.shell})  # ty: ignore
        return options

    @PySide6.QtCore.Slot(str)
    def set_shell(self, program: str):
        if shell.shell.get_kind(program) in terminal.shells.SHELL_KINDS:
            self._settings.set("apps.shell", program)
        self.changed.emit()

    @PySide6.QtCore.Property(str, notify=changed)
    def editor(self) -> str:
        return resolve_program(str(self._settings.get("apps.editor", "")))

    # The options on the Settings page: the editors found installed, plus the one set if it isn't among them.
    @PySide6.QtCore.Property(list, notify=changed)
    def editors(self) -> list[dict]:
        found = [(name, shutil.which(command)) for name, commands in EDITORS for command in commands]
        options = [{"id": "", "name": "Automatic"}] + [
            {"id": path, "name": f"{name} — {path}"} for name, path in found if path
        ]
        if self.editor not in [option["id"] for option in options]:
            options.append({"id": self.editor, "name": self.editor})  # ty: ignore
        return options

    @PySide6.QtCore.Slot(str)
    def set_editor(self, editor: str):
        self._settings.set("apps.editor", editor or None)
        self.changed.emit()

    @PySide6.QtCore.Property(str, notify=changed)
    def harness(self) -> str:
        harness = str(self._settings.get("apps.harness", ""))
        return "" if harness == "low-orbit" else resolve_program(harness)

    @PySide6.QtCore.Property(list, notify=changed)
    def harnesses(self) -> list[dict]:
        found = [(name, shutil.which(command)) for command, name in HARNESSES.items()]
        options = [{"id": "", "name": "Low-Orbit"}] + [
            {"id": path, "name": f"{name} — {path}"} for name, path in found if path
        ]
        if self.harness not in [option["id"] for option in options]:
            options.append({"id": self.harness, "name": self.harness})  # ty: ignore
        return options

    @PySide6.QtCore.Slot(str)
    def set_harness(self, harness: str):
        self._settings.set("apps.harness", harness or None)
        self.changed.emit()

    # A program picked in a file dialog, as its path.
    @PySide6.QtCore.Slot(QUrl, result=str)
    def get_path(self, url: QUrl) -> str:
        return url.toLocalFile()

    @property
    def harness_name(self) -> str:
        name = Path(self.harness).name  # ty: ignore
        return HARNESSES.get(name.lower(), name) if self.harness else "Low-Orbit"

    def open_editor(self, path: Path):
        # A file that isn't there yet is made when the editor saves it.
        if not path.parent.is_dir():
            raise MetacommandError(
                f"The meta-command `/editor` found no folder at {ai.markdown.make_code_span(str(path.parent))}."
            )
        found = (shutil.which(command) for _, commands in EDITORS for command in commands)
        program = self.editor or next((candidate for candidate in found if candidate), "")
        if not program:
            raise MetacommandError(
                "The meta-command `/editor` needs an editor, and none is set or installed. Pick one under Settings, in "
                "the gear menu."
            )
        start("editor", [program, str(path)], path if path.is_dir() else path.parent)  # ty: ignore

    # Claude asks each time whether to trust a folder its link gives it.
    def open_harness(self, folder: Path):
        if not folder.is_dir():
            raise MetacommandError(
                f"The meta-command `/harness` found no folder at {ai.markdown.make_code_span(str(folder))}."
            )
        folder = folder.resolve()
        if self.harness:
            link = HARNESS_LINKS.get(Path(self.harness).name.lower())  # ty: ignore
            argument = link.format(urllib.parse.quote(str(folder), safe="")) if link else str(folder)
            start("harness", [self.harness, argument], folder)  # ty: ignore
        # A built terminal has none of the harness's code, so it starts the installed harness. -P keeps the folder it
        # starts in off the module path.
        elif "__compiled__" in globals():
            start("harness", ["lo-harness", str(folder)], folder)
        else:
            start("harness", [sys.executable, "-P", "-m", "harness.main", str(folder)], folder)

    # Low-Orbit's harness on a folder on another machine, logged in to with ssh's arguments.
    def open_remote_harness(self, arguments: list[str], folder: Path):
        given = ["--ssh", shlex.join(arguments), os.path.normpath(folder)]
        if "__compiled__" in globals():
            start("harness", ["lo-harness", *given], Path.home())
        else:
            start("harness", [sys.executable, "-P", "-m", "harness.main", *given], Path.home())
