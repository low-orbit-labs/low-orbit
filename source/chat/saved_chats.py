import contextlib
import dataclasses
import hashlib
import pathlib
import re

import PySide6.QtCore

import ai.attachments
import gui.saved_items
import gui.status
import places

FOLDER = places.DATA / "chats"
# An attachment's id, which is also its file's name in its chat's folder: the hash of its data and its kind's suffix.
ATTACHMENT_ID = re.compile(r"[0-9a-f]{64}\.[a-z]+")


# A file sent with a message. SavedChats keeps its data by its id.
@dataclasses.dataclass(frozen=True)
class Attachment:
    name: str
    type: str
    id: str


# A message and its reply. Its web_searches are those made for the reply, each {query, at}, where at is the place in
# the reply where the search was made.
@dataclasses.dataclass
class Turn:
    message: str = ""
    reply: str = ""
    error: str | None = None
    duration: str = ""
    model: str = ""
    tokens: int = 0
    web_searches: list[dict] = dataclasses.field(default_factory=list)
    attachments: list[Attachment] = dataclasses.field(default_factory=list)
    truncated: bool = False


# A chat as it's saved. renamed is whether its name came from /rename. search is whether its replies can search the
# web, or None in a chat that doesn't say.
@dataclasses.dataclass
class Chat:
    name: str = ""
    renamed: bool = False
    title: str | None = None
    instructions: str | None = None
    choice: dict = dataclasses.field(default_factory=dict)
    assistant_choice: dict = dataclasses.field(default_factory=dict)
    tokens: int = 0
    search: bool | None = None
    summary: dict | None = None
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
            if not isinstance(turn.web_searches, list):
                turn.web_searches = []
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
        search = data.get("search")
        chat = cls(
            name=data["name"],
            renamed=bool(data.get("renamed")),
            title=data.get("title"),
            instructions=data.get("instructions"),
            choice=data.get("choice") or {},
            assistant_choice=data.get("assistant_choice") or {},
            tokens=tokens,
            search=search if isinstance(search, bool) else None,
            summary=data.get("summary"),
            turns=turns,
        )
        return chat

    # The chat as the data its file holds.
    def dump(self) -> dict:
        return dataclasses.asdict(self)

    @property
    def attachments(self) -> list[Attachment]:
        attachments = [attachment for turn in self.turns for attachment in turn.attachments]
        return attachments

    # The text the chat is searched by: its name, messages, replies and attachments' names, casefolded.
    @property
    def searchable_text(self) -> str:
        texts = [self.name]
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
        # Each saved chat's attachments' ids, by its path. _held is the data of attachments not written yet, by id,
        # like those of an incognito chat.
        self._uses = {}
        self._held = {}
        super().__init__(FOLDER, parent)
        self.changed.connect(self.rows_changed)

    def _validate(self, data) -> bool:
        return super()._validate(data) and isinstance(data.get("turns"), list)

    def _on_loaded_or_saved(self, path: pathlib.Path, data: dict):
        chat = Chat.parse(data)
        self._uses[path] = {attachment.id for attachment in chat.attachments}

    def _on_deleted(self, path: pathlib.Path):
        self._forget_attachments(path, self._uses.pop(path, set()))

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

    # Holds an attachment's data in memory, and returns the id it's kept by.
    def hold_attachment(self, data: bytes, kind: str) -> str:
        key = hashlib.sha256(data).hexdigest() + ai.attachments.SUFFIXES[kind]
        self._held.setdefault(key, data)
        return key

    # An attachment's data by its id, or None if it's gone. It comes from what's held, or from any saved chat that has
    # it, which is how a fork gets those of the chat it was forked from.
    def read_attachment(self, key: str) -> bytes | None:
        if key in self._held:
            return self._held[key]
        for path in [path for path, keys in self._uses.items() if key in keys]:
            with contextlib.suppress(OSError):
                return (path.with_suffix("") / key).read_bytes()
        return None

    # A chat's attachments are written to its folder first, and those it no longer has are deleted from it after.
    def save_chat(self, path: pathlib.Path, chat: Chat, pin: bool = False):
        folder = path.with_suffix("")
        used = {attachment.id for attachment in chat.attachments if ATTACHMENT_ID.fullmatch(attachment.id)}
        for key in used:
            file = folder / key
            if not file.exists() and (data := self.read_attachment(key)) is not None:
                folder.mkdir(parents=True, exist_ok=True)
                written = file.with_name(file.name + ".new")
                written.write_bytes(data)
                written.replace(file)
        unused = self._uses.get(path, set()) - used
        self.save(path, chat.dump(), pin)
        self._forget_attachments(path, unused)

    # Handles a button in a list of the chats. delete_all takes no target, and deletes all but the pinned.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name: str, target: str):
        if name != "delete_all":
            super().act(name, target)
            return
        for path in [path for path in self._names if path not in self._pinned]:
            self.delete(path)
            self.deleted_by_user.emit(PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString())

    # Deletes these attachments from the folder of the chat at path, and the folder once it's empty.
    def _forget_attachments(self, path: pathlib.Path, keys: set[str]):
        folder = path.with_suffix("")
        for key in keys:
            if ATTACHMENT_ID.fullmatch(key):
                (folder / key).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            folder.rmdir()
