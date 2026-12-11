import base64
import itertools
import os
import pathlib
import re

import PySide6.QtCore
import PySide6.QtGui

import ai.attachments
import gui.markdown
import harness.files

# A file or folder included in a message, as @[its path in the workspace].
INCLUDE = re.compile(r"@\[([^\]\n]*)\]")
# An @ being typed, at the start or after a space, up to the cursor: @[ and a path, which can have spaces, or @ and one
# without.
TYPING = re.compile(r"(?:^|(?<=\s))@(?:\[([^\]\n]*)|([^\s\[\]]*))$")
# The most of the workspace listed for completing, and of a folder's files included.
LISTED = 20_000
FOLDER_FILES = 2_000
SHOWN = 50


# The files and folders a message includes, each as {name, type, data}, its data as base64, as a turn keeps them; and why
# any can't be.
def collect(files, text):
    included = []
    problems = []
    for path in dict.fromkeys(match.group(1).strip() for match in INCLUDE.finditer(text)):
        if not path:
            continue
        try:
            found, size = files.kind(path)
            if found == "folder":
                listed = list(itertools.islice(files.walk(path), FOLDER_FILES))
                kind, data = "text/plain", ("\n".join(listed) or "(It has no files.)").encode()
                path = path.rstrip("/") + "/"
            elif size > ai.attachments.FILE_LIMIT:
                raise ai.attachments.AttachmentError(f"{path} is too big to include.")
            else:
                kind, data = ai.attachments.prepare(path, files.data(path))
        except harness.files.ToolError as error:
            problems.append(str(error))
            continue
        except ai.attachments.AttachmentError as error:
            problems.append(str(error).replace("attach", "include"))
            continue
        included.append({"name": path, "type": kind, "data": base64.b64encode(data).decode()})
    return included, problems


# A turn's included files as a message's attachments, as answer in ai.backends.router takes them.
def attachments(included):
    return [{"name": item["name"], "type": item["type"], "data": base64.b64decode(item["data"])} for item in included]


# A turn's included files as chips on its message.
def exists(files, path):
    try:
        files.kind(path.strip())
    except harness.files.ToolError:
        return False
    return True


# Colors the input as Markdown, and each @[path] in it green if the workspace has it, or red if it doesn't.
class Highlighter(gui.markdown.Highlighter):
    def __init__(self, theme, files, parent=None):
        super().__init__(theme, parent)
        self._files = files

    def highlight_input(self, text, document):
        super().highlight_input(text, document)
        for match in INCLUDE.finditer(text):
            style = PySide6.QtGui.QTextCharFormat()
            style.setForeground(self._theme.color("green" if exists(self._files, match.group(1)) else "red"))
            self.setFormat(match.start(), match.end() - match.start(), style)


# Completes an @ being typed with the workspace's files: those starting with it first, then by name, then any that have
# it. A folder picked is gone into; picked again, it's included.
class Completer(PySide6.QtCore.QObject):
    ghost_changed = PySide6.QtCore.Signal()
    options_changed = PySide6.QtCore.Signal()
    replace = PySide6.QtCore.Signal(str, int)

    def __init__(self, files, parent=None):
        super().__init__(parent)
        self._files = files
        self._text = ""
        self._cursor = 0
        # Where the @ being typed starts, and what's typed after it.
        self._typing = None
        self._paths = None
        self._matches = []
        # The text the list was dismissed for, as by Escape, which hides it until the text changes.
        self._dismissed = None

    @PySide6.QtCore.Property(str, notify=ghost_changed)
    def ghost(self):
        return ""

    @PySide6.QtCore.Property(list, notify=options_changed)
    def options(self):
        return [{"word": path, "description": "folder" if path.endswith("/") else ""} for path in self._matches]

    @PySide6.QtCore.Slot(str, int)
    def changed(self, text, cursor):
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
            self._paths = self._list()
        self._show([] if self._dismissed is not None else self._match(self._typing[1]))

    @PySide6.QtCore.Slot()
    def tab(self):
        if len(self._matches) == 1:
            self.pick(0)
        elif self._matches and self._typing is not None:
            shared = os.path.commonprefix(self._matches)
            if len(shared) > len(self._typing[1]):
                self._put(f"@{shared}" if " " not in shared else f"@[{shared}")

    @PySide6.QtCore.Slot(int)
    def pick(self, index):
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
    def _put(self, inserted):
        start = self._typing[0]
        text = self._text[:start] + inserted + self._text[self._cursor :]
        self.replace.emit(text, start + len(inserted))

    def _list(self):
        files = list(itertools.islice(self._files.walk("."), LISTED))
        folders = {
            str(parent) + "/" for path in files for parent in pathlib.PurePath(path).parents if str(parent) != "."
        }
        return [*sorted(folders), *files]

    def _match(self, typed):
        folded = typed.casefold()
        if not folded:
            return [path for path in self._paths if path.rstrip("/").count("/") == 0][:SHOWN]

        def rank(path):
            lowered = path.casefold()
            name = pathlib.PurePath(path).name.casefold()
            order = 0 if lowered.startswith(folded) else 1 if name.startswith(folded) else 2
            return order, path.rstrip("/").count("/"), lowered

        found = [path for path in self._paths if folded in path.casefold()]
        return sorted(found, key=rank)[:SHOWN]

    def _show(self, matches):
        if matches != self._matches:
            self._matches = matches
            self.options_changed.emit()
