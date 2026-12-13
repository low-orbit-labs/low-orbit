import json
import os
import pathlib
import secrets
import time

import PySide6.QtCore

import gui.status

# A saved item's buttons in a list: Codicons' pin, and trash, which asks first. A pinned item has no pin button, since
# clicking its pinned icon unpins it.
PIN = {"name": "pin", "icon": "", "tip": "Pin"}
UNPIN = {"name": "unpin", "tip": "Unpin"}
DELETE = {"name": "delete", "icon": "", "tip": "Delete"}
PINNED_ICON = ""


# What an app saves of its tabs. Each item is a JSON file in folder that pattern matches, with its name and whether
# it's pinned. A subclass keeps more by overriding _validate, _on_loaded_or_saved and _on_deleted.
class SavedItems(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    # The user deleted an item from a list. Carries its target, so a tab showing it closes.
    deleted_by_user = PySide6.QtCore.Signal(str)

    def __init__(self, folder, parent=None, pattern="*.json"):
        super().__init__(parent)
        self.folder = folder
        # Each item's name as {path: name}, the last changed first, and the paths of the pinned items.
        self._names = {}
        self._pinned = set()
        for path in sorted(folder.glob(pattern), key=lambda path: path.stat().st_mtime, reverse=True):
            if (data := self.load(path)) is not None:
                self._names[path] = data["name"]
                if data.get("pinned"):
                    self._pinned.add(path)
                self._on_loaded_or_saved(path, data)

    def _validate(self, data):
        return isinstance(data, dict) and isinstance(data.get("name"), str)

    def _on_loaded_or_saved(self, path, data):
        pass

    def _on_deleted(self, path):
        pass

    # Where a new item is saved, in folder or else the app's. It's named for when it started, plus a few random
    # characters in case two start in the same second.
    def make_path(self, folder=None):
        return (folder or self.folder) / f"{time.strftime('%Y-%m-%d-%H%M%S')}-{secrets.token_hex(2)}.json"

    # The item saved at path, or None if it isn't there, can't be read or isn't valid.
    def load(self, path):
        try:
            data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        return data if self._validate(data) else None

    # pin pins the item as it's saved, for one pinned while it was empty and so not yet saved.
    def save(self, path, data, pin=False):
        if pin:
            self._pinned.add(path)
        self._write(path, data)
        self._names = {path: data["name"]} | {other: name for other, name in self._names.items() if other != path}
        self._on_loaded_or_saved(path, data)
        self.changed.emit()

    # Deletes an item without emitting deleted_by_user, like when it has nothing left, so a tab showing it stays.
    def delete(self, path):
        path.unlink(missing_ok=True)
        self._pinned.discard(path)
        self._on_deleted(path)
        if self._names.pop(path, None) is not None:
            self.changed.emit()

    def is_pinned(self, path):
        return path in self._pinned

    # The items' paths: the pinned first, then the rest, each group with the last changed first.
    @property
    def paths(self):
        return sorted(self._names, key=lambda path: path not in self._pinned)

    def get_name(self, path):
        return self._names[path]

    # An item as a status.py row for a list, like the start screen's, with the target that opens it and its buttons. A
    # pinned item shows the pinned icon in place of its own, and clicking that unpins it.
    def make_row(self, path, icon, style, **extra):
        pinned = path in self._pinned
        name = self._names[path]
        target = PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString()
        delete = DELETE | {"confirm": {"text": f"Delete “{name}”?", "button": "Delete"}}
        icon, style = (PINNED_ICON, "accent2") if pinned else (icon, style)
        buttons = [delete] if pinned else [PIN, delete]
        unpin = UNPIN if pinned else None
        return gui.status.make_row(
            "item", name, icon, style, target=target, buttons=buttons, icon_button=unpin, **extra
        )

    # Handles a button clicked in a list, given the button's name and its item's target.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name, target):
        path = pathlib.Path(PySide6.QtCore.QUrl(target).toLocalFile())
        if name in ("pin", "unpin") and (data := self.load(path)) is not None:
            if name == "pin":
                self._pinned.add(path)
            else:
                self._pinned.discard(path)
            # Pinning doesn't count as a change, so the file keeps its modified time and its place in the list.
            changed = path.stat().st_mtime
            self._write(path, data)
            os.utime(path, (changed, changed))
            self.changed.emit()
        elif name == "delete":
            self.delete(path)
            self.deleted_by_user.emit(target)

    def _write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        written = path.with_name(path.name + ".new")
        written.write_text(
            json.dumps(data | {"pinned": path in self._pinned}, indent=1, ensure_ascii=False), encoding="utf-8"
        )
        written.replace(path)
