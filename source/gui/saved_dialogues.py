from pathlib import Path
from typing import Final
from PySide6.QtCore import QObject, QUrl
from gui.settings import Settings

import contextlib
import dataclasses
import hashlib
import json
import os
import re
import secrets
import shutil
import time
import typing

import PySide6.QtCore

import gui.status

# A saved dialogue's buttons in a list: Codicons' pin, and trash, which asks first. A pinned dialogue has no pin button,
# since clicking its pinned icon unpins it.
PIN = {"name": "pin", "icon": "", "tip": "Pin"}
UNPIN = {"name": "unpin", "tip": "Unpin"}
DELETE = {"name": "delete", "icon": "", "tip": "Delete"}
PINNED_ICON = ""

FILE_NAME = "dialogue.json"
# The setting, saved in an app's own table, that deletes the dialogues left unchanged for KEEP_DAYS as they're read.
# Pinned ones are kept.
DELETE_OLD = "delete_old"
KEEP_DAYS = 30
# The folder in a dialogue's own that holds the files attached to its messages.
ATTACHMENTS = "attachments"
# The name of an attachment's file in that folder: the hash of its data and its MIME type's suffix.
ATTACHMENT_FILE_NAME = re.compile(r"[0-9a-f]{64}\.[a-z]+")
# The suffix for each MIME type that prepare_file in ai.attachments gives a file, which are all an attachment can have.
SUFFIXES = {
    "text/plain": ".txt",
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}


@dataclasses.dataclass(frozen=True)
class Attachment:
    name: str
    mime_type: str
    file_name: str


# The attachments that a saved file's data holds, without whatever isn't as expected. One whose file name isn't an
# attachment's is left out too, since the name is used as a path.
def parse_attachments(items) -> list[Attachment]:
    attachments = []
    for item in items if isinstance(items, list) else []:
        names = ("name", "mime_type", "file_name")
        if not isinstance(item, dict) or not all(isinstance(item.get(name), str) for name in names):
            continue
        if ATTACHMENT_FILE_NAME.fullmatch(item["file_name"]):
            attachments.append(Attachment(item["name"], item["mime_type"], item["file_name"]))
    return attachments


# Keeps a file given with a message: writes its data among the attachments in a dialogue's folder, and returns the
# attachment. The dialogue needn't be saved yet, and the folder can be a temporary one.
def keep_attachment(folder: Path, name: str, mime_type: str, data: bytes) -> Attachment:
    file_name = hashlib.sha256(data).hexdigest() + SUFFIXES[mime_type]
    file = folder / ATTACHMENTS / file_name
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        written = file.with_name(file.name + ".new")
        written.write_bytes(data)
        written.replace(file)
    return Attachment(name, mime_type, file_name)


# Attachments as the files a message is sent with, each {name, mime_type, data}. Each is read from the first of the
# dialogues' folders that has it, and left out if none does.
def read_files(folders: list[Path], attachments: list[Attachment]) -> list[dict]:
    files = []
    for attachment in attachments:
        for folder in folders:
            with contextlib.suppress(OSError):
                data = (folder / ATTACHMENTS / attachment.file_name).read_bytes()
                files.append({"name": attachment.name, "mime_type": attachment.mime_type, "data": data})
                break
    return files


# Copies those of the attachments that one dialogue's folder has to another's, as for a fork.
def copy_attachments(source: Path, folder: Path, attachments: list[Attachment]):
    for attachment in attachments:
        file = source / ATTACHMENTS / attachment.file_name
        copy = folder / ATTACHMENTS / attachment.file_name
        if file.is_file() and not copy.exists():
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, copy)


# What an app saves of its tabs. Each dialogue is a JSON file named FILE_NAME, in a folder of its own inside folder,
# with its name and whether it's pinned. A subclass keeps more by overriding _validate, _on_deleted and _delete_old.
class SavedDialogues(QObject):
    changed = PySide6.QtCore.Signal()
    # The user deleted a dialogue from a list. Carries its target, so a tab showing it closes.
    deleted_by_user = PySide6.QtCore.Signal(str)

    def __init__(self, folder: Path, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self.folder: Final = folder
        # Each dialogue's name as {path: name}, the last changed first, and the paths of the pinned dialogues.
        self._names = {}
        self._pinned = set()
        deletes_old = settings.get(DELETE_OLD) is True
        oldest = time.time() - KEEP_DAYS * 24 * 60 * 60
        for path in sorted(folder.glob(f"*/{FILE_NAME}"), key=lambda path: path.stat().st_mtime, reverse=True):
            if (data := self.load(path)) is None:
                continue
            if data.get("pinned"):
                self._pinned.add(path)
            elif deletes_old and path.stat().st_mtime < oldest:
                self._delete_old(path)
                continue
            self._names[path] = data["name"]

    def _validate(self, data) -> bool:
        return isinstance(data, dict) and isinstance(data.get("name"), str)

    def _on_deleted(self, path: Path):
        pass

    # Deletes a dialogue left unchanged for KEEP_DAYS, as it's read, before any tab can be showing it.
    def _delete_old(self, path: Path):
        self.delete(path)

    # Where a new dialogue is saved: in a folder of its own, named for when it started, plus a few random characters in
    # case two start in the same second.
    @typing.final
    def make_path(self) -> Path:
        return self.folder / f"{time.strftime('%Y-%m-%d-%H%M%S')}-{secrets.token_hex(2)}" / FILE_NAME

    # The dialogue saved at path, or None if it isn't there, can't be read or isn't valid.
    @typing.final
    def load(self, path: Path | str) -> dict | None:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        return data if self._validate(data) else None

    # pin pins the dialogue as it's saved, for one pinned while it was empty and so not yet saved.
    @typing.final
    def save(self, path: Path, data: dict, pin: bool = False):
        if pin:
            self._pinned.add(path)
        self.__write(path, data)
        self._names = {path: data["name"]} | {other: name for other, name in self._names.items() if other != path}
        self.changed.emit()

    # Deletes a dialogue without emitting deleted_by_user, like when it has nothing left, so a tab showing it stays.
    @typing.final
    def delete(self, path: Path):
        path.unlink(missing_ok=True)
        self._pinned.discard(path)
        self._on_deleted(path)
        if self._names.pop(path, None) is not None:
            self.changed.emit()

    @typing.final
    def is_pinned(self, path: Path) -> bool:
        return path in self._pinned

    # The dialogues' paths: the pinned first, then the rest, each group with the last changed first.
    @typing.final
    @property
    def paths(self) -> list[Path]:
        return sorted(self._names, key=lambda path: path not in self._pinned)

    @typing.final
    def get_name(self, path: Path) -> str:
        return self._names[path]

    # A dialogue as a status.py row for a list, like the start screen's, with the target that opens it and its buttons.
    # A pinned dialogue shows the pinned icon in place of its own, and clicking that unpins it.
    @typing.final
    def make_row(self, path: Path, icon: str, style: str, **extra) -> dict:
        pinned = path in self._pinned
        name = self._names[path]
        target = QUrl.fromLocalFile(str(path)).toString()
        delete = DELETE | {"confirm": {"text": f"Delete “{name}”?", "button": "Delete"}}
        icon, style = (PINNED_ICON, "accent2") if pinned else (icon, style)
        buttons = [delete] if pinned else [PIN, delete]
        unpin = UNPIN if pinned else None
        return gui.status.make_row(
            "item", name, icon, style, target=target, buttons=buttons, icon_button=unpin, **extra
        )

    # Handles a button clicked in a list, given the button's name and its dialogue's target.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name: str, target: str):
        path = Path(QUrl(target).toLocalFile())
        if name in ("pin", "unpin") and (data := self.load(path)) is not None:
            if name == "pin":
                self._pinned.add(path)
            else:
                self._pinned.discard(path)
            # Pinning doesn't count as a change, so the file keeps its modified time and its place in the list.
            changed = path.stat().st_mtime
            self.__write(path, data)
            os.utime(path, (changed, changed))
            self.changed.emit()
        elif name == "delete":
            self.delete(path)
            self.deleted_by_user.emit(target)

    def __write(self, path: Path, data: dict):
        path.parent.mkdir(parents=True, exist_ok=True)
        written = path.with_name(path.name + ".new")
        written.write_text(
            json.dumps(data | {"pinned": path in self._pinned}, indent=1, ensure_ascii=False), encoding="utf-8"
        )
        written.replace(path)
