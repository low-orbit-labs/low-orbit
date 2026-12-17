from dataclasses import dataclass
from typing import Self
from gui.dialogues import Attachment, DialogueTurn, SavedDialogues, WebSearch

import dataclasses

import gui.dialogues
import places

CHATS_FOLDER = places.DATA / "chats"


@dataclass
class ChatTurn(DialogueTurn):
    message: str = ""
    reply: str = ""
    error: str | None = None
    duration: str = ""
    num_tokens: int = 0
    web_searches: list[WebSearch] = dataclasses.field(default_factory=list)
    attached: list[Attachment] = dataclasses.field(default_factory=list)
    truncated: bool = False

    @property
    def attachments(self) -> list[Attachment]:
        return self.attached

    @property
    def searchable_text(self) -> str:
        return f"{self.message}\n{self.reply}"

    @classmethod
    def parse(cls, saved: dict) -> Self:
        known = {field.name: saved[field.name] for field in dataclasses.fields(cls) if field.name in saved}
        turn = cls(**known)
        turn.web_searches = gui.dialogues.parse_web_searches(turn.web_searches)
        turn.attached = gui.dialogues.parse_attachments(turn.attached)
        return turn


class SavedChats(SavedDialogues[ChatTurn]):
    TURN = ChatTurn
    ICON = "\uea6b"
    NOT_FOUND = "No chats match."
    NONE_SAVED = "No chats are saved yet."
    DELETE_EVERY = "Delete every chat?"
    DELETE_UNPINNED = "Delete every chat that isn't pinned?"
