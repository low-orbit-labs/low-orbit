import contextlib
import copy
import hashlib
import re
import secrets

import PySide6.QtCore

import ai.attachments
import gui.saved
import gui.status
import places

FOLDER = places.DATA / "chats"
# An attachment's id, which is also its file's name in its chat's folder: the hash of its data and its kind's suffix.
ATTACHMENT_ID = re.compile(r"[0-9a-f]{64}\.[a-z]+")


# The attachments of a chat's turns, as {name, type, id}.
def attachments(chat):
    turns = [turn for turn in chat["turns"] if isinstance(turn, dict)]
    found = [attachment for turn in turns for attachment in turn.get("attachments") or []]
    return [
        attachment for attachment in found if isinstance(attachment, dict) and isinstance(attachment.get("id"), str)
    ]


# The text a chat is searched by: its name, messages, replies and attachments' names, casefolded.
def searchable(chat):
    turns = [turn for turn in chat["turns"] if isinstance(turn, dict)]
    texts = [chat["name"], *(str(turn.get(key, "")) for turn in turns for key in ("message", "reply"))]
    texts += [str(attachment.get("name", "")) for attachment in attachments(chat)]
    return "\n".join(texts).casefold()


# The saved chats, kept as gui.saved keeps them. A chat's attachments are in a folder beside its file, with the same
# name. An attachment in several chats is in each one's folder.
class Chats(gui.saved.Saved):
    # Repeats changed for rows, because a property can't be notified by a signal inherited from the base class.
    rows_changed = PySide6.QtCore.Signal()

    def __init__(self, parent=None):
        # Each saved chat's searchable text and its attachments' ids, by its path. _held is the data of attachments not
        # written yet, by id. Those of incognito chats never are.
        self._texts = {}
        self._uses = {}
        self._held = {}
        # Incognito chats, like forks, kept by their target for the new tab that opens each. They're never saved.
        self._kept = {}
        super().__init__(FOLDER, parent)
        self.changed.connect(self.rows_changed)

    def valid(self, chat):
        return super().valid(chat) and isinstance(chat.get("turns"), list)

    def loaded(self, path, chat):
        self._texts[path] = searchable(chat)
        self._uses[path] = {attachment["id"] for attachment in attachments(chat)}

    def forgotten(self, path):
        self._texts.pop(path, None)
        self._forget(path, self._uses.pop(path, set()))

    # The saved chats as rows for a list, like the start screen's: the pinned first, then the rest, both with the last
    # changed first. The last row deletes all but the pinned.
    @PySide6.QtCore.Property(list, notify=rows_changed)
    def rows(self):
        return self.find("")

    # The rows of the saved chats that have every word of the query, ignoring case, without the row that deletes them
    # all. With no words, all the rows.
    @PySide6.QtCore.Slot(str, result=list)
    def find(self, query):
        words = query.casefold().split()
        # Codicons' comment.
        rows = [
            self.row(path, "\uea6b", "muted")
            for path in self.paths()
            if all(word in self._texts[path] for word in words)
        ]
        if words:
            return rows or [gui.status.row("note", "No chats match.", style="muted")]
        if len(self._pinned) < len(self._names):
            text = "Delete all but the pinned" if self._pinned else "Delete all"
            question = "Delete every chat that isn't pinned?" if self._pinned else "Delete every chat?"
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            rows.append(gui.status.row("item", text, "\uea81", "red", action="delete_all", confirm=confirm))
        return rows

    # Keeps an incognito chat for a new tab to open, and returns the target that opens it. Its attachments' data is
    # held, so it keeps them if the chat it was forked from is deleted.
    def keep(self, chat):
        for attachment in attachments(chat):
            if (data := self.attachment(attachment["id"])) is not None:
                self._held.setdefault(attachment["id"], data)
        target = PySide6.QtCore.QUrl(f"incognito:{secrets.token_hex(4)}")
        # A deep copy, so the fork shares nothing with the chat it was forked from.
        self._kept[target.toString()] = copy.deepcopy(chat)
        return target

    # The incognito chat kept for target, or None for a new one. Only the first tab to open it gets it.
    def take(self, target):
        return self._kept.pop(target.toString(), None)

    # Holds an attachment's data in memory, and returns the id it's kept by.
    def hold(self, data, kind):
        key = hashlib.sha256(data).hexdigest() + ai.attachments.SUFFIXES[kind]
        self._held.setdefault(key, data)
        return key

    # An attachment's data by its id, or None if it's gone. It comes from what's held, or from any saved chat that has
    # it, which is how a fork gets those of the chat it was forked from.
    def attachment(self, key):
        if key in self._held:
            return self._held[key]
        for path in [path for path, keys in self._uses.items() if key in keys]:
            with contextlib.suppress(OSError):
                return (path.with_suffix("") / key).read_bytes()
        return None

    # A chat's attachments are written to its folder first, and those it no longer has are deleted from it after.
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
        unused = self._uses.get(path, set()) - used
        super().save(path, chat, pin)
        self._forget(path, unused)

    # Handles a button in a list of the chats. delete_all takes no target, and deletes all but the pinned.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name, target):
        if name != "delete_all":
            super().act(name, target)
            return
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
