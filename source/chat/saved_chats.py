from pathlib import Path
from PySide6.QtCore import QObject, QUrl
from ai.picked_backend import PickedModel
from gui.markdown import WebSearch
from gui.saved_dialogues import Attachment, SavedDialogues
from gui.settings import Settings

import dataclasses
import shutil

import PySide6.QtCore

import gui.saved_dialogues
import gui.status
import places

FOLDER = places.DATA / "chats"


# A message and its reply. Its web_searches are those made for the reply.
@dataclasses.dataclass
class Turn:
    message: str = ""
    reply: str = ""
    error: str | None = None
    duration: str = ""
    model: str = ""
    num_tokens: int = 0
    web_searches: list[WebSearch] = dataclasses.field(default_factory=list)
    attachments: list[Attachment] = dataclasses.field(default_factory=list)
    truncated: bool = False


@dataclasses.dataclass
class Chat:
    name: str | None = None
    instructions: str | None = None
    picked_model: PickedModel = dataclasses.field(default_factory=PickedModel)
    picked_assistant: PickedModel = dataclasses.field(default_factory=PickedModel)
    num_tokens: int = 0
    search_is_allowed: bool | None = None
    compaction_summary: dict | None = None
    turns: list[Turn] = dataclasses.field(default_factory=list)

    # The chat that a saved file's data holds. The file may have been changed by hand, so whatever in its turns isn't
    # as expected is left out.
    @classmethod
    def parse(cls, data: dict) -> Chat:
        turns = []
        for saved in data["turns"]:
            if not isinstance(saved, dict):
                continue
            known = {field.name: saved[field.name] for field in dataclasses.fields(Turn) if field.name in saved}
            turn = Turn(**known)
            items = turn.web_searches if isinstance(turn.web_searches, list) else []
            turn.web_searches = []
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("query"), str) and isinstance(item.get("at"), int):
                    turn.web_searches.append(WebSearch(item["query"], item["at"]))
            turn.attachments = gui.saved_dialogues.parse_attachments(turn.attachments)
            turns.append(turn)
        num_tokens = data.get("num_tokens")
        search_is_allowed = data.get("search_is_allowed")
        chat = cls(
            name=data["name"],
            instructions=data.get("instructions"),
            picked_model=PickedModel.parse(data.get("picked_model")),
            picked_assistant=PickedModel.parse(data.get("picked_assistant")),
            num_tokens=num_tokens if isinstance(num_tokens, int) else 0,
            search_is_allowed=search_is_allowed if isinstance(search_is_allowed, bool) else None,
            compaction_summary=data.get("compaction_summary"),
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
        texts = [self.name or ""]
        for turn in self.turns:
            texts += [turn.message, turn.reply]
        texts += [attachment.name for attachment in self.attachments]
        text = "\n".join(texts).casefold()
        return text


# The saved chats, kept as gui.saved_dialogues keeps them: each in a folder of its own, which also holds the files
# attached to its messages. An attachment in several chats is in each one's folder.
class SavedChats(SavedDialogues):
    # Repeats changed for rows, because a property can't be notified by a signal inherited from the base class.
    rows_changed = PySide6.QtCore.Signal()
    deletes_old_changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(FOLDER, settings, parent)
        self._settings = settings
        self.changed.connect(self.rows_changed)

    def _validate(self, data) -> bool:
        return super()._validate(data) and isinstance(data.get("turns"), list)

    # A chat's folder goes with it. A file opened from elsewhere isn't in a chat's folder, so nothing more goes.
    def _on_deleted(self, path: Path):
        if path.parent.parent == self.folder:
            shutil.rmtree(path.parent, ignore_errors=True)

    # Whether chats left unchanged for 30 days are deleted as the chat starts, for the Settings page.
    @PySide6.QtCore.Property(bool, notify=deletes_old_changed)
    def deletes_old(self) -> bool:
        return self._settings.get(gui.saved_dialogues.DELETE_OLD) is True

    @PySide6.QtCore.Slot(bool)
    def set_deletes_old(self, deletes_old: bool):
        self._settings.set(gui.saved_dialogues.DELETE_OLD, deletes_old, own=True)
        self.deletes_old_changed.emit()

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

        def has_words(path: Path) -> bool:
            chat = self.load_chat(path)
            text = chat.searchable_text if chat is not None else ""
            return all(word in text for word in words)

        # Codicons' comment.
        rows = [self.make_row(path, "", "muted") for path in self.paths if not words or has_words(path)]
        if words:
            return rows or [gui.status.make_row("note", "No chats match.", style="muted")]
        if len(self._pinned) < len(self._names):
            question = "Delete every chat that isn't pinned?" if self._pinned else "Delete every chat?"
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            rows.append(gui.status.make_row("item", "Delete all", "", "red", action="delete_all", confirm=confirm))
        return rows

    # The chat saved at path, or None if it isn't there, can't be read or isn't valid.
    def load_chat(self, path: Path) -> Chat | None:
        data = self.load(path)
        return Chat.parse(data) if data is not None else None

    # The chat's attachments are to be in its folder already. Those there that it no longer has are deleted.
    def save_chat(self, path: Path, chat: Chat, pin: bool = False):
        self.save(path, chat.dump(), pin)
        used = {attachment.file_name for attachment in chat.attachments}
        folder = path.parent / gui.saved_dialogues.ATTACHMENTS
        if folder.is_dir():
            for file in folder.iterdir():
                if file.name not in used:
                    file.unlink()

    # Deletes every chat that isn't pinned, as the last row of a list does.
    @PySide6.QtCore.Slot()
    def delete_all(self):
        unpinned = [path for path in self.paths if not self.is_pinned(path)]
        for path in unpinned:
            self.delete(path)
            self.deleted_by_user.emit(QUrl.fromLocalFile(str(path)).toString())
