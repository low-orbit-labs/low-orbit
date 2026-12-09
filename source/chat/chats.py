import contextlib
import copy
import hashlib
import json
import os
import pathlib
import re
import secrets
import time

import PySide6.QtCore

import ai.attachments
import gui.status

FOLDER = pathlib.Path.home() / ".local" / "share" / "low-orbit" / "chats"
# An attachment's id, which its file in its chat's folder is named: a hash of what's in it, and its kind's suffix.
ATTACHMENT_ID = re.compile(r"[0-9a-f]{64}\.[a-z]+")
# A saved chat's buttons in a list of them: Codicons' pin, and trash, which asks first. A pinned one has no pin, since its
# icon unpins it.
PIN = {"name": "pin", "icon": "", "tip": "Pin"}
UNPIN = {"name": "unpin", "tip": "Unpin"}
DELETE = {"name": "delete", "icon": "", "tip": "Delete"}


# The attachments of a chat's turns, as {name, type, id}.
def attachments(chat):
    turns = [turn for turn in chat["turns"] if isinstance(turn, dict)]
    found = [attachment for turn in turns for attachment in turn.get("attachments") or []]
    return [
        attachment for attachment in found if isinstance(attachment, dict) and isinstance(attachment.get("id"), str)
    ]


# What a chat is found by: its name, messages, replies and attachments' names, folded for case.
def searchable(chat):
    turns = [turn for turn in chat["turns"] if isinstance(turn, dict)]
    texts = [chat["name"], *(str(turn.get(key, "")) for turn in turns for key in ("message", "reply"))]
    texts += [str(attachment.get("name", "")) for attachment in attachments(chat)]
    return "\n".join(texts).casefold()


# The saved chats, each a JSON file in FOLDER: its name, whether it was renamed and whether it's pinned, its instructions,
# and its turns. A chat's attachments are in a folder of its own beside it, named as it is; one in several chats is in
# each one's folder.
class Chats(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    # A chat was deleted from a list of them, by its target, so a tab showing it closes.
    deleted = PySide6.QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Each saved chat's name by its file, the last changed first, and the files of those pinned.
        self._names = {}
        self._pinned = set()
        self._texts = {}
        # The ids of the attachments each saved chat has, and the data of those not written yet, like those of
        # incognito chats, which never are.
        self._uses = {}
        self._held = {}
        # Incognito chats, which are never saved, kept in memory for the new tab that opens each, like a fork's, by
        # their target.
        self._kept = {}
        for path in sorted(FOLDER.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True):
            if (chat := self.load(path)) is not None:
                self._names[path] = chat["name"]
                self._texts[path] = searchable(chat)
                self._uses[path] = {attachment["id"] for attachment in attachments(chat)}
                if chat.get("pinned"):
                    self._pinned.add(path)

    # The saved chats as rows for a list, like the start screen's, as status.py's popup_row makes them, with the target to
    # open each with and its buttons: the pinned first, then the rest, each the last changed first. The last row deletes
    # all but those pinned.
    @PySide6.QtCore.Property(list, notify=changed)
    def rows(self):
        return self.find("")

    # The rows of the saved chats with every word of the query in them, ignoring case, but none to delete them all; or
    # with no words, rows.
    @PySide6.QtCore.Slot(str, result=list)
    def find(self, query):
        def row(path):
            pinned = path in self._pinned
            target = PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString()
            # Codicons' pinned and comment.
            icon = "" if pinned else ""
            style = "accent2" if pinned else "muted"
            name = self._names[path]
            delete = DELETE | {"confirm": {"text": f"Delete “{name}”?", "button": "Delete"}}
            buttons = [delete] if pinned else [PIN, delete]
            unpin = UNPIN if pinned else None
            return gui.status.popup_row("item", name, icon, style, target=target, buttons=buttons, icon_button=unpin)

        words = query.casefold().split()
        paths = sorted(self._names, key=lambda path: path not in self._pinned)
        rows = [row(path) for path in paths if all(word in self._texts[path] for word in words)]
        if words:
            return rows or [gui.status.popup_row("note", "No chats match.", style="muted")]
        if len(self._pinned) < len(self._names):
            text = "Delete all but the pinned" if self._pinned else "Delete all"
            question = "Delete every chat that isn't pinned?" if self._pinned else "Delete every chat?"
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            rows.append(gui.status.popup_row("item", text, "", "red", action="delete_all", confirm=confirm))
        return rows

    # Where a new chat is saved: named for when it started, and a little more in case two start in the same second.
    def new_path(self):
        return FOLDER / f"{time.strftime('%Y-%m-%d-%H%M%S')}-{secrets.token_hex(2)}.json"

    # The chat saved at path, or None if it isn't there or can't be read.
    def load(self, path):
        try:
            chat = json.loads(path.read_text())
        except OSError, ValueError:
            return None
        valid = isinstance(chat, dict) and isinstance(chat.get("name"), str) and isinstance(chat.get("turns"), list)
        return chat if valid else None

    # Keeps an incognito chat for a new tab to open, and gives the target that opens it. Its attachments are held, so
    # it keeps them if the chat it was forked from is deleted.
    def keep(self, chat):
        for attachment in attachments(chat):
            if (data := self.attachment(attachment["id"])) is not None:
                self._held.setdefault(attachment["id"], data)
        target = PySide6.QtCore.QUrl(f"incognito:{secrets.token_hex(4)}")
        # A copy, as saving it would make, so the chat forked from shares nothing with it.
        self._kept[target.toString()] = copy.deepcopy(chat)
        return target

    # The incognito chat kept for target, which only the first tab to open it gets; None for a new one.
    def take(self, target):
        return self._kept.pop(target.toString(), None)

    # Keeps an attachment's data, as a chat that has it is saved, and gives the id it's kept by.
    def hold(self, data, kind):
        key = hashlib.sha256(data).hexdigest() + ai.attachments.SUFFIXES[kind]
        self._held.setdefault(key, data)
        return key

    # An attachment's data by its id, from what's held or from a saved chat that has it, as a fork's are from the chat
    # it was forked from; or None if it's gone.
    def attachment(self, key):
        if key in self._held:
            return self._held[key]
        for path in [path for path, keys in self._uses.items() if key in keys]:
            with contextlib.suppress(OSError):
                return (path.with_suffix("") / key).read_bytes()
        return None

    # A chat can be pinned as it's saved, like one pinned while it was empty, which isn't saved. Its attachments are
    # written to its folder first, and those it no longer has are deleted from it after.
    def save(self, path, chat, pin=False):
        folder = path.with_suffix("")
        used = {attachment["id"] for attachment in attachments(chat) if ATTACHMENT_ID.fullmatch(attachment["id"])}
        for key in used:
            file = folder / key
            if not file.exists() and (data := self.attachment(key)) is not None:
                folder.mkdir(parents=True, exist_ok=True)
                written = file.with_name(file.name + ".new")
                written.write_bytes(data)
                written.replace(file)
        if pin:
            self._pinned.add(path)
        self._write(path, chat)
        self._names = {path: chat["name"]} | {other: name for other, name in self._names.items() if other != path}
        self._texts[path] = searchable(chat)
        self._forget(path, self._uses.get(path, set()) - used)
        self._uses[path] = used
        self.changed.emit()

    # Deletes a chat without a word, as when it has no turns left, with its attachments; a tab showing it stays.
    def delete(self, path):
        path.unlink(missing_ok=True)
        self._pinned.discard(path)
        self._texts.pop(path, None)
        self._forget(path, self._uses.pop(path, set()))
        if self._names.pop(path, None) is not None:
            self.changed.emit()

    def pinned(self, path):
        return path in self._pinned

    # What a list of the chats asks for: a chat's button, by its name and the chat's target, or deleting all but those
    # pinned, with no target.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name, target):
        path = pathlib.Path(PySide6.QtCore.QUrl(target).toLocalFile())
        if name in ("pin", "unpin") and (chat := self.load(path)) is not None:
            if name == "pin":
                self._pinned.add(path)
            else:
                self._pinned.discard(path)
            # Pinning isn't a change to the chat, so it keeps its place among the others.
            changed = path.stat().st_mtime
            self._write(path, chat)
            os.utime(path, (changed, changed))
            self.changed.emit()
        elif name == "delete":
            self.delete(path)
            self.deleted.emit(target)
        elif name == "delete_all":
            for path in [path for path in self._names if path not in self._pinned]:
                self.delete(path)
                self.deleted.emit(PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString())

    # Deletes these attachments from the folder of the chat at path, and the folder once it's empty.
    def _forget(self, path, keys):
        folder = path.with_suffix("")
        for key in keys:
            if ATTACHMENT_ID.fullmatch(key):
                (folder / key).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            folder.rmdir()

    def _write(self, path, chat):
        path.parent.mkdir(parents=True, exist_ok=True)
        written = path.with_name(path.name + ".new")
        written.write_text(json.dumps(chat | {"pinned": path in self._pinned}, indent=1, ensure_ascii=False))
        written.replace(path)
