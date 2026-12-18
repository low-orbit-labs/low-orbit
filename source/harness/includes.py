from collections.abc import Callable
from pathlib import PurePath
from PySide6.QtCore import QObject
from ai.attachments import AttachmentError
from gui.dialogues import Attachment
from gui.fonts import Fonts
from gui.markdown import MarkdownHighlighter
from gui.theme import Theme
from harness.workspace_files import ToolError, WorkspaceFiles

import itertools
import os
import re

import PySide6.QtCore

import ai.attachments
import ai.markdown

# A file or folder included in a message, as @[its path in the workspace].
INCLUDE = re.compile(r"@\[([^\]\n]*)\]")
# An @ being typed, at the start or after a space, up to the cursor: @[ and a path, which can have spaces, or @ and one
# without.
TYPING = re.compile(r"(?:^|(?<=\s))@(?:\[([^\]\n]*)|([^\s\[\]]*))$")
# The most workspace files listed for completing, files listed for an included folder, and matches shown.
LISTED_LIMIT = 20_000
FOLDER_FILES_LIMIT = 2_000
SHOWN_LIMIT = 50


# The files and folders a message includes, as a turn keeps them. keep(name, mime_type, data) keeps each one's data and
# returns its Attachment. Also returns why any couldn't be included.
def collect_included(
    files: WorkspaceFiles, text: str, keep: Callable[[str, str, bytes], Attachment]
) -> tuple[list[Attachment], list[str]]:
    included = []
    problems = []
    for path in dict.fromkeys(match.group(1).strip() for match in INCLUDE.finditer(text)):
        if not path:
            continue
        try:
            found, size = files.get_kind(path)
            if found == "folder":
                listed = list(itertools.islice(files.walk(path), FOLDER_FILES_LIMIT))
                mime_type, data = "text/plain", ("\n".join(listed) or "(It has no files.)").encode()
                path = path.rstrip("/") + "/"
            elif size > ai.attachments.FILE_LIMIT:
                raise AttachmentError(f"The file {ai.markdown.make_code_span(path)} is too big to include.")
            else:
                mime_type, data = ai.attachments.prepare_file(path, files.read_data(path))  # ty: ignore
        # A tool's error is plain text, written for the agent. An attachment's is Markdown already.
        except ToolError as error:
            problems.append(ai.markdown.escape(str(error)))
            continue
        except AttachmentError as error:
            problems.append(str(error))
            continue
        included.append(keep(path, mime_type, data))
    return included, problems


# Colors the input as Markdown, and each @[path] in it green if the workspace has it, or red if it doesn't.
class IncludeHighlighter(MarkdownHighlighter):
    def __init__(
        self,
        theme: Theme,
        files: WorkspaceFiles,
        parent: QObject | None = None,
        fonts: Fonts | None = None,
    ):
        super().__init__(theme, parent, fonts)
        self._files = files

    def highlight_input(self, text: str, document: str):

        def has_path(path: str) -> bool:
            try:
                self._files.get_kind(path.strip())
            except ToolError:
                return False
            return True

        super().highlight_input(text, document)
        for match in INCLUDE.finditer(text):
            style = self.make_code_format()
            style.setForeground(self._theme.get_color("green" if has_path(match.group(1)) else "red"))
            self.setFormat(match.start(), match.end() - match.start(), style)


# Completes an @ being typed with the workspace's files: first the paths that start with what's typed, then those
# whose name does, then those that contain it. Picking a folder goes into it, and picking it again includes it.
class IncludeCompleter(QObject):
    ghost_changed = PySide6.QtCore.Signal()
    options_changed = PySide6.QtCore.Signal()
    replace_requested = PySide6.QtCore.Signal(str, int)

    def __init__(self, files: WorkspaceFiles, parent: QObject | None = None):
        super().__init__(parent)
        self._files = files
        self._text = ""
        self._cursor = 0
        # (where the @ being typed starts, what's typed after it), or None.
        self._typing = None
        self._paths = None
        self._matches = []
        # The text for which the list was dismissed, as by Escape. The list stays hidden until the text changes.
        self._dismissed = None

    @PySide6.QtCore.Property(str, notify=ghost_changed)
    def ghost(self) -> str:
        return ""

    @PySide6.QtCore.Property(list, notify=options_changed)
    def options(self) -> list[dict]:
        return [{"word": path, "description": "folder" if path.endswith("/") else ""} for path in self._matches]

    @PySide6.QtCore.Slot(str, int)
    def on_input_changed(self, text: str, cursor: int):

        def list_paths() -> list[str]:
            files = list(itertools.islice(self._files.walk("."), LISTED_LIMIT))
            folders = {str(parent) + "/" for path in files for parent in PurePath(path).parents if str(parent) != "."}
            return [*sorted(folders), *files]

        def match_paths(typed: str) -> list[str]:
            folded = typed.casefold()
            if not folded:
                return [path for path in self._paths if path.rstrip("/").count("/") == 0][:SHOWN_LIMIT]  # ty: ignore

            def rank(path: str) -> tuple[int, int, str]:
                lowered = path.casefold()
                name = PurePath(path).name.casefold()
                order = 0 if lowered.startswith(folded) else 1 if name.startswith(folded) else 2
                return order, path.rstrip("/").count("/"), lowered

            found = [path for path in self._paths if folded in path.casefold()]  # ty: ignore
            return sorted(found, key=rank)[:SHOWN_LIMIT]

        self._text, self._cursor = text, cursor
        if text != self._dismissed:
            self._dismissed = None
        match = TYPING.search(text[:cursor])
        if match is None:
            self._typing = None
            self._paths = None
            self._show([])
            return
        self._typing = (match.start(), match.group(1) if match.group(1) is not None else match.group(2))
        if self._paths is None:
            self._paths = list_paths()
        self._show([] if self._dismissed is not None else match_paths(self._typing[1]))

    @PySide6.QtCore.Slot()
    def on_tab_pressed(self):
        if len(self._matches) == 1:
            self.pick(0)
        elif self._matches and self._typing is not None:
            shared = os.path.commonprefix(self._matches)
            if len(shared) > len(self._typing[1]):
                self._put(f"@{shared}" if " " not in shared else f"@[{shared}")

    @PySide6.QtCore.Slot(int)
    def pick(self, index: int):
        if self._typing is None or not 0 <= index < len(self._matches):
            return
        path = self._matches[index]
        if path.endswith("/") and path != self._typing[1]:
            self._put(f"@{path}" if " " not in path else f"@[{path}")
        else:
            self._put(f"@[{path}] ")

    @PySide6.QtCore.Slot()
    def dismiss(self):
        self._dismissed = self._text
        self._show([])

    # Puts what's picked in place of the @ being typed, with the cursor after it.
    def _put(self, inserted: str):
        start = self._typing[0]  # ty: ignore
        text = self._text[:start] + inserted + self._text[self._cursor :]
        self.replace_requested.emit(text, start + len(inserted))

    def _show(self, matches: list[str]):
        if matches != self._matches:
            self._matches = matches
            self.options_changed.emit()
