import contextlib
import dataclasses
import hashlib
import pathlib
import re
import shutil

import PySide6.QtCore

import ai.attachments
import gui.saved_items
import gui.status
import places
from gui.markdown import WebSearch

FOLDER = places.DATA / "chats"
# An attachment's id, which is also its file's name in its chat's folder: the hash of its data and its kind's suffix.
ATTACHMENT_ID = re.compile(r"[0-9a-f]{64}\.[a-z]+")


# A file sent with a message. It holds its data in _data while that isn't in its chat's folder, like before the chat
# is saved or in an incognito chat. _data isn't saved with the chat.
@dataclasses.dataclass(frozen=True)
class Attachment:
    name: str
    type: str
    id: str
    _data: bytes | None = dataclasses.field(default=None, compare=False, repr=False)


# An attachment that holds its data.
def make_attachment(name: str, kind: str, data: bytes) -> Attachment:
    key = hashlib.sha256(data).hexdigest() + ai.attachments.SUFFIXES[kind]
    return Attachment(name, kind, key, data)


# A message and its reply. Its web_searches are those made for the reply.
@dataclasses.dataclass
class Turn:
    message: str = ""
    reply: str = ""
    error: str | None = None
    duration: str = ""
    model: str = ""
    tokens: int = 0
    web_searches: list[WebSearch] = dataclasses.field(default_factory=list)
    attachments: list[Attachment] = dataclasses.field(default_factory=list)
    truncated: bool = False


@dataclasses.dataclass
class Chat:
    name: str | None = None
    instructions: str | None = None
    choice: dict = dataclasses.field(default_factory=dict)
    assistant_choice: dict = dataclasses.field(default_factory=dict)
    tokens: int = 0
    search_is_allowed: bool | None = None
    compaction_summary: dict | None = None
    turns: list[Turn] = dataclasses.field(default_factory=list)

    # The chat that a saved file's data holds. The file may come from an older version or have been changed by hand, so
    # whatever in its turns isn't as expected is left out.
    @classmethod
    def parse(cls, data: dict) -> Chat:
        turns = []
        for saved in data["turns"]:
            if not isinstance(saved, dict):
                continue
            # Older chats called them searches, and the oldest saved only a count of them.
            if "web_searches" not in saved and "searches" in saved:
                saved = saved | {"web_searches": saved["searches"]}
            known = {field.name: saved[field.name] for field in dataclasses.fields(Turn) if field.name in saved}
            turn = Turn(**known)
            items = turn.web_searches if isinstance(turn.web_searches, list) else []
            turn.web_searches = []
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("query"), str) and isinstance(item.get("at"), int):
                    turn.web_searches.append(WebSearch(item["query"], item["at"]))
            items = turn.attachments if isinstance(turn.attachments, list) else []
            turn.attachments = []
            for item in items:
                if isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ("name", "type", "id")):
                    turn.attachments.append(Attachment(item["name"], item["type"], item["id"]))
            turns.append(turn)
        # A chat saved before totals were kept gets the sum of its replies' tokens.
        tokens = data.get("tokens")
        if not isinstance(tokens, int):
            tokens = sum(turn.tokens for turn in turns)
        # Older chats called them search and summary.
        search_is_allowed = data.get("search_is_allowed", data.get("search"))
        chat = cls(
            name=data["name"],
            instructions=data.get("instructions"),
            choice=data.get("choice") or {},
            assistant_choice=data.get("assistant_choice") or {},
            tokens=tokens,
            search_is_allowed=search_is_allowed if isinstance(search_is_allowed, bool) else None,
            compaction_summary=data.get("compaction_summary", data.get("summary")),
            turns=turns,
        )
        return chat

    # The chat as the data its file holds, which leaves out its attachments' data.
    def dump(self) -> dict:
        data = dataclasses.asdict(self)
        for turn in data["turns"]:
            for attachment in turn["attachments"]:
                del attachment["_data"]
        return data

    @property
    def attachments(self) -> list[Attachment]:
        attachments = [attachment for turn in self.turns for attachment in turn.attachments]
        return attachments

    # The text the chat is searched by: its name, messages, replies and attachments' names, casefolded.
    @property
    def searchable_text(self) -> str:
        texts = [self.name or ""]
        for turn in self.turns:
            texts += [turn.message, turn.reply]
        texts += [attachment.name for attachment in self.attachments]
        text = "\n".join(texts).casefold()
        return text


# The saved chats, kept as gui.saved_items keeps them. A chat's attachments are in a folder beside its file, with the
# same name. An attachment in several chats is in each one's folder.
class SavedChats(gui.saved_items.SavedItems):
    # Repeats changed for rows, because a property can't be notified by a signal inherited from the base class.
    rows_changed = PySide6.QtCore.Signal()

    def __init__(self, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(FOLDER, parent)
        self.changed.connect(self.rows_changed)

    def _validate(self, data) -> bool:
        return super()._validate(data) and isinstance(data.get("turns"), list)

    def _on_deleted(self, path: pathlib.Path):
        shutil.rmtree(path.with_suffix(""), ignore_errors=True)

    # The saved chats as rows for a list, like the start screen's: the pinned first, then the rest, both with the last
    # changed first. The last row deletes all but the pinned.
    @PySide6.QtCore.Property(list, notify=rows_changed)
    def rows(self) -> list[dict]:
        return self.find_chats("")

    # The rows of the saved chats that have every word of the query, ignoring case, without the row that deletes them
    # all. With no words, all the rows. Each search reads the chats again.
    @PySide6.QtCore.Slot(str, result=list)
    def find_chats(self, query: str) -> list[dict]:
        words = query.casefold().split()

        def has_words(path: pathlib.Path) -> bool:
            chat = self.load_chat(path)
            text = chat.searchable_text if chat is not None else ""
            return all(word in text for word in words)

        # Codicons' comment.
        rows = [self.make_row(path, "", "muted") for path in self.paths if not words or has_words(path)]
        if words:
            return rows or [gui.status.make_row("note", "No chats match.", style="muted")]
        if len(self._pinned) < len(self._names):
            text = "Delete all but the pinned" if self._pinned else "Delete all"
            question = "Delete every chat that isn't pinned?" if self._pinned else "Delete every chat?"
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            rows.append(gui.status.make_row("item", text, "", "red", action="delete_all", confirm=confirm))
        return rows

    # The chat saved at path, or None if it isn't there, can't be read or isn't valid.
    def load_chat(self, path: pathlib.Path) -> Chat | None:
        data = self.load(path)
        return Chat.parse(data) if data is not None else None

    # An attachment's data, or None if it's gone: what it holds, or else its file in the folder of the chat at path.
    def read_attachment(self, path: pathlib.Path | None, attachment: Attachment) -> bytes | None:
        if attachment._data is not None:
            return attachment._data
        if path is not None:
            with contextlib.suppress(OSError):
                return (path.with_suffix("") / attachment.id).read_bytes()
        return None

    # Gives the chat at path copies of the attachments of the chat at source, as a fork has.
    def copy_attachments(self, source: pathlib.Path, path: pathlib.Path):
        folder = source.with_suffix("")
        if folder.is_dir():
            shutil.copytree(folder, path.with_suffix(""))

    # A chat's attachments are written to its folder first, and those it no longer has are deleted from it after.
    def save_chat(self, path: pathlib.Path, chat: Chat, pin: bool = False):
        folder = path.with_suffix("")
        used = set()
        for attachment in chat.attachments:
            if not ATTACHMENT_ID.fullmatch(attachment.id):
                continue
            used.add(attachment.id)
            file = folder / attachment.id
            if not file.exists() and attachment._data is not None:
                folder.mkdir(parents=True, exist_ok=True)
                written = file.with_name(file.name + ".new")
                written.write_bytes(attachment._data)
                written.replace(file)
        self.save(path, chat.dump(), pin)
        if folder.is_dir():
            for file in folder.iterdir():
                if file.name not in used:
                    file.unlink()
            if not used:
                folder.rmdir()

    # Handles a button in a list of the chats. delete_all takes no target, and deletes all but the pinned.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name: str, target: str):
        if name != "delete_all":
            super().act(name, target)
            return
        for path in [path for path in self._names if path not in self._pinned]:
            self.delete(path)
            self.deleted_by_user.emit(PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString())
