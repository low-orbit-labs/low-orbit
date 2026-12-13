import base64
import itertools
import os
import pathlib
import re

import PySide6.QtCore
import PySide6.QtGui

import ai.attachments
import gui.fonts
import gui.markdown
import gui.theme
import harness.saved_sessions
import harness.workspace_files

# A file or folder included in a message, as @[its path in the workspace].
INCLUDE = re.compile(r"@\[([^\]\n]*)\]")
# An @ being typed, at the start or after a space, up to the cursor: @[ and a path, which can have spaces, or @ and one
# without.
TYPING = re.compile(r"(?:^|(?<=\s))@(?:\[([^\]\n]*)|([^\s\[\]]*))$")
# The most workspace files listed for completing, files listed for an included folder, and matches shown.
LISTED = 20_000
FOLDER_FILES = 2_000
SHOWN = 50


# The files and folders a message includes, each a harness.saved_sessions.Attachment, as a turn keeps them. Also returns
# why any couldn't be included.
def collect_included(
    files: harness.workspace_files.WorkspaceFiles, text: str
) -> tuple[list[harness.saved_sessions.Attachment], list[str]]:
    included = []
    problems = []
    for path in dict.fromkeys(match.group(1).strip() for match in INCLUDE.finditer(text)):
        if not path:
            continue
        try:
            found, size = files.get_kind(path)
            if found == "folder":
                listed = list(itertools.islice(files.walk(path), FOLDER_FILES))
                kind, data = "text/plain", ("\n".join(listed) or "(It has no files.)").encode()
                path = path.rstrip("/") + "/"
            elif size > ai.attachments.FILE_LIMIT:
                raise ai.attachments.AttachmentError(f"{path} is too big to include.")
            else:
                kind, data = ai.attachments.prepare_file(path, files.read_data(path))
        except harness.workspace_files.ToolError as error:
            problems.append(str(error))
            continue
        except ai.attachments.AttachmentError as error:
            problems.append(str(error).replace("attach", "include"))
            continue
        included.append(harness.saved_sessions.Attachment(path, kind, base64.b64encode(data).decode()))
    return included, problems


# A turn's included files as a message's attachments, in the form that answer in ai.backends.router takes.
def make_attachments(included: list[harness.saved_sessions.Attachment]) -> list[dict]:
    return [{"name": item.name, "type": item.type, "data": base64.b64decode(item.data)} for item in included]


def has_path(files: harness.workspace_files.WorkspaceFiles, path: str) -> bool:
    try:
        files.get_kind(path.strip())
    except harness.workspace_files.ToolError:
        return False
    return True


# Colors the input as Markdown, and each @[path] in it green if the workspace has it, or red if it doesn't.
class IncludeHighlighter(gui.markdown.MarkdownHighlighter):
    def __init__(
        self,
        theme: gui.theme.Theme,
        files: harness.workspace_files.WorkspaceFiles,
        parent: PySide6.QtCore.QObject | None = None,
        fonts: gui.fonts.Fonts | None = None,
    ):
        super().__init__(theme, parent, fonts)
        self._files = files

    def highlight_input(self, text: str, document: str):
        super().highlight_input(text, document)
        for match in INCLUDE.finditer(text):
            style = self.make_code_format()
            style.setForeground(self._theme.get_color("green" if has_path(self._files, match.group(1)) else "red"))
            self.setFormat(match.start(), match.end() - match.start(), style)


# Completes an @ being typed with the workspace's files: first the paths that start with what's typed, then those
# whose name does, then those that contain it. Picking a folder goes into it, and picking it again includes it.
class IncludeCompleter(PySide6.QtCore.QObject):
    ghost_changed = PySide6.QtCore.Signal()
    options_changed = PySide6.QtCore.Signal()
    replace = PySide6.QtCore.Signal(str, int)

    def __init__(self, files: harness.workspace_files.WorkspaceFiles, parent: PySide6.QtCore.QObject | None = None):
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
            self._paths = self._list_paths()
        self._show([] if self._dismissed is not None else self._match_paths(self._typing[1]))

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
        start = self._typing[0]
        text = self._text[:start] + inserted + self._text[self._cursor :]
        self.replace.emit(text, start + len(inserted))

    def _list_paths(self) -> list[str]:
        files = list(itertools.islice(self._files.walk("."), LISTED))
        folders = {
            str(parent) + "/" for path in files for parent in pathlib.PurePath(path).parents if str(parent) != "."
        }
        return [*sorted(folders), *files]

    def _match_paths(self, typed: str) -> list[str]:
        folded = typed.casefold()
        if not folded:
            return [path for path in self._paths if path.rstrip("/").count("/") == 0][:SHOWN]

        def rank(path: str) -> tuple[int, int, str]:
            lowered = path.casefold()
            name = pathlib.PurePath(path).name.casefold()
            order = 0 if lowered.startswith(folded) else 1 if name.startswith(folded) else 2
            return order, path.rstrip("/").count("/"), lowered

        found = [path for path in self._paths if folded in path.casefold()]
        return sorted(found, key=rank)[:SHOWN]

    def _show(self, matches: list[str]):
        if matches != self._matches:
            self._matches = matches
            self.options_changed.emit()
