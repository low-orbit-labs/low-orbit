import json
import os
import pathlib
import re
import secrets
import time

import PySide6.QtCore

import gui.status

# A saved one's buttons in a list of them: Codicons' pin, and trash, which asks first. A pinned one has no pin, since its
# icon, pinned, unpins it.
PIN = {"name": "pin", "icon": "", "tip": "Pin"}
UNPIN = {"name": "unpin", "tip": "Unpin"}
DELETE = {"name": "delete", "icon": "", "tip": "Delete"}
PINNED_ICON = ""


# Where a conversation is exported as Markdown when no file is given: in Documents, named for it, without overwriting
# another file.
def export_path(name):
    folder = pathlib.Path.home() / "Documents"
    folder = folder if folder.is_dir() else pathlib.Path.home()
    stem = re.sub(r'[/\\:*?"<>|]', "-", name).strip(". ") or "Untitled"
    path = folder / f"{stem}.md"
    number = 2
    while path.exists():
        path = folder / f"{stem} ({number}).md"
        number += 1
    return path


# What an app saves of its tabs: each a JSON file in folder, or as pattern finds them there, with its name and whether
# it's pinned. A subclass adds what it keeps besides by valid, loaded and forgotten.
class Saved(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    # One was deleted from a list of them, by its target, so a tab showing it closes.
    deleted = PySide6.QtCore.Signal(str)

    def __init__(self, folder, parent=None, pattern="*.json"):
        super().__init__(parent)
        self.folder = folder
        # Each one's name by its file, the last changed first, and the files of those pinned.
        self._names = {}
        self._pinned = set()
        for path in sorted(folder.glob(pattern), key=lambda path: path.stat().st_mtime, reverse=True):
            if (data := self.load(path)) is not None:
                self._names[path] = data["name"]
                if data.get("pinned"):
                    self._pinned.add(path)
                self.loaded(path, data)

    def valid(self, data):
        return isinstance(data, dict) and isinstance(data.get("name"), str)

    def loaded(self, path, data):
        pass

    def forgotten(self, path):
        pass

    # Where a new one is saved, in folder or else the app's: named for when it started, and a little more in case two
    # start in the same second.
    def new_path(self, folder=None):
        return (folder or self.folder) / f"{time.strftime('%Y-%m-%d-%H%M%S')}-{secrets.token_hex(2)}.json"

    # The one saved at path, or None if it isn't there or can't be read.
    def load(self, path):
        try:
            data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        return data if self.valid(data) else None

    # One can be pinned as it's saved, like one pinned while it was empty, which isn't saved.
    def save(self, path, data, pin=False):
        if pin:
            self._pinned.add(path)
        self._write(path, data)
        self._names = {path: data["name"]} | {other: name for other, name in self._names.items() if other != path}
        self.loaded(path, data)
        self.changed.emit()

    # Deletes one without a word, as when it has nothing left; a tab showing it stays.
    def delete(self, path):
        path.unlink(missing_ok=True)
        self._pinned.discard(path)
        self.forgotten(path)
        if self._names.pop(path, None) is not None:
            self.changed.emit()

    def pinned(self, path):
        return path in self._pinned

    # The saved ones' files, the pinned first, then the rest, each the last changed first.
    def paths(self):
        return sorted(self._names, key=lambda path: path not in self._pinned)

    def name(self, path):
        return self._names[path]

    # One as a row for a list of them, like the start screen's, as status.py's popup_row makes them, with the target to
    # open it with and its buttons, and its icon, but for a pinned one's, which unpins it.
    def row(self, path, icon, style, **extra):
        pinned = path in self._pinned
        name = self._names[path]
        target = PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString()
        delete = DELETE | {"confirm": {"text": f"Delete “{name}”?", "button": "Delete"}}
        icon, style = (PINNED_ICON, "accent2") if pinned else (icon, style)
        buttons = [delete] if pinned else [PIN, delete]
        unpin = UNPIN if pinned else None
        return gui.status.popup_row(
            "item", name, icon, style, target=target, buttons=buttons, icon_button=unpin, **extra
        )

    # What a list of them asks for: one's button, by its name and the one's target.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name, target):
        path = pathlib.Path(PySide6.QtCore.QUrl(target).toLocalFile())
        if name in ("pin", "unpin") and (data := self.load(path)) is not None:
            if name == "pin":
                self._pinned.add(path)
            else:
                self._pinned.discard(path)
            # Pinning isn't a change to it, so it keeps its place among the others.
            changed = path.stat().st_mtime
            self._write(path, data)
            os.utime(path, (changed, changed))
            self.changed.emit()
        elif name == "delete":
            self.delete(path)
            self.deleted.emit(target)

    def _write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        written = path.with_name(path.name + ".new")
        written.write_text(
            json.dumps(data | {"pinned": path in self._pinned}, indent=1, ensure_ascii=False), encoding="utf-8"
        )
        written.replace(path)
