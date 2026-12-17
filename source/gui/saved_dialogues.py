from pathlib import Path
from typing import Final, Self
from PySide6.QtCore import QObject, QUrl
from gui.settings import Settings

import abc
import contextlib
import dataclasses
import hashlib
import itertools
import json
import re
import secrets
import shutil
import time
import tomllib
import typing

import PySide6.QtCore

import ai.attachments
import ai.markdown
import gui.status

# A saved dialogue's buttons in a list: Codicons' pin, and trash, which asks first. A pinned dialogue has no pin button,
# since clicking its pinned icon unpins it.
PIN = {"name": "pin", "icon": "", "tip": "Pin"}
UNPIN = {"name": "unpin", "tip": "Unpin"}
DELETE = {"name": "delete", "icon": "", "tip": "Delete"}
PINNED_ICON = ""

# The files in a dialogue's folder. A tab opens the dialogue by its turns' file.
TURNS = "turns.json"
NAME = "name.txt"
SETTINGS = "settings.toml"
COMPACTION_SUMMARY = "compaction_summary.txt"
TOKENS = "tokens.txt"
# The setting, saved in an app's own table, that deletes the dialogues left unchanged for KEEP_DAYS as they're read.
# Pinned ones are kept.
AUTO_DELETE = "general.auto_delete"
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
# Font Awesome's paperclip, as on the input's attach button, for the status bar's list of the files a dialogue's
# messages have. Each file there has Codicons' trash, which asks first.
ATTACHMENTS_ICON = ""
DELETE_ATTACHMENT = DELETE | {"name": "delete_attachment"}
# What a message with no text is sent as once its files are deleted, since a model takes no empty message.
NO_FILES = "(The files attached to this message were deleted.)"


@dataclasses.dataclass(frozen=True)
class Attachment:
    name: str
    mime_type: str
    file_name: str


# A turn of an app's dialogues, saved as a dict of its fields.
@dataclasses.dataclass
class DialogueTurn:
    # The files given with its messages.
    @property
    @abc.abstractmethod
    def attachments(self) -> list[Attachment]: ...

    @property
    @abc.abstractmethod
    def searchable_text(self) -> str: ...

    @classmethod
    @abc.abstractmethod
    def parse(cls, saved: dict) -> Self: ...


# A tab's dialogue, like a chat, with turns of its app's own DialogueTurn class. Its settings.toml isn't here: a tab
# reads and writes it as its own settings, over the app's. compaction_summary and summary_cutoff are as
# ai.compactor.Compactor keeps them.
@dataclasses.dataclass
class Dialogue[Turn: DialogueTurn]:
    name: str = ""
    turns: list[Turn] = dataclasses.field(default_factory=list)
    compaction_summary: str | None = None
    summary_cutoff: int = 0
    num_tokens: int = 0

    @property
    def attachments(self) -> list[Attachment]:
        attachments = [attachment for turn in self.turns for attachment in turn.attachments]
        return attachments

    # Casefolded, for a search to match words in.
    @property
    def searchable_text(self) -> str:
        texts = [self.name, *(turn.searchable_text for turn in self.turns), *(file.name for file in self.attachments)]
        text = "\n".join(texts).casefold()
        return text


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


# The name of the file that keeps an attachment with this data.
def make_file_name(mime_type: str, data: bytes) -> str:
    return hashlib.sha256(data).hexdigest() + SUFFIXES[mime_type]


# Keeps a file given with a message: writes its data among the attachments in a dialogue's folder, and returns the
# attachment. The dialogue needn't be saved yet.
def keep_attachment(folder: Path, name: str, mime_type: str, data: bytes) -> Attachment:
    file_name = make_file_name(mime_type, data)
    file = folder / ATTACHMENTS / file_name
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        written = file.with_name(file.name + ".new")
        written.write_bytes(data)
        written.replace(file)
    return Attachment(name, mime_type, file_name)


# Attachments as the files a message is sent with, each {name, mime_type, data}, read from a dialogue's folder. One
# that isn't there is left out.
def read_files(folder: Path, attachments: list[Attachment]) -> list[dict]:
    files = []
    for attachment in attachments:
        with contextlib.suppress(OSError):
            data = (folder / ATTACHMENTS / attachment.file_name).read_bytes()
            files.append({"name": attachment.name, "mime_type": attachment.mime_type, "data": data})
    return files


# Copies those of the attachments that one dialogue's folder has to another's, as for a fork.
def copy_attachments(source: Path, folder: Path, attachments: list[Attachment]):
    for attachment in attachments:
        file = source / ATTACHMENTS / attachment.file_name
        copy = folder / ATTACHMENTS / attachment.file_name
        if file.is_file() and not copy.exists():
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, copy)


# The files a dialogue's messages have as rows for the status bar's list, each file once, with a button that deletes it
# from them.
def make_attachment_rows(attachments: list[Attachment]) -> list[dict]:
    distinct = {}
    for attachment in attachments:
        distinct.setdefault(attachment.file_name, attachment)
    rows = []
    for attachment in distinct.values():
        confirm = {
            "text": f"Delete {ai.markdown.make_code_span(attachment.name)}? The model won't see it anymore.",
            "button": "Delete",
        }
        icon = ai.attachments.get_icon(attachment.mime_type)
        delete = DELETE_ATTACHMENT | {"confirm": confirm}
        rows.append(
            gui.status.make_row("item", attachment.name, icon, "muted", target=attachment.file_name, buttons=[delete])
        )
    return rows


# The text of a file, or None if it can't be read.
def read_text(file: Path) -> str | None:
    try:
        return file.read_text(encoding="utf-8")
    except OSError:
        return None


# Gives a file this text, or removes it for None. Returns whether that changed the file.
def update_file(file: Path, text: str | None) -> bool:
    if read_text(file) == text:
        return False
    if text is None:
        file.unlink()
    else:
        written = file.with_name(file.name + ".new")
        written.write_text(text, encoding="utf-8")
        written.replace(file)
    return True


# What an app saves of its tabs. Each dialogue has a folder of its own inside folder, with a file each for its turns,
# name, settings, compaction summary and token count. Only the user and the cleanup of old dialogues delete one: a
# dialogue with no turns left is still a dialogue.
class SavedDialogues[Turn: DialogueTurn](QObject):
    changed = PySide6.QtCore.Signal()
    # The user deleted a dialogue from a list. Carries its target, so a tab showing it closes.
    deleted_by_user = PySide6.QtCore.Signal(str)
    # Each app's own: its turns' class, the icon on its dialogues' rows, and what its lists say when no dialogue has the
    # words searched for, when none is saved, and to ask before deleting them all, or all but the pinned.
    TURN: type[Turn]
    ICON: str
    NOT_FOUND: str
    NONE_SAVED: str
    DELETE_EVERY: str
    DELETE_UNPINNED: str

    def __init__(self, folder: Path, settings: Settings, parent: QObject | None = None):

        # Whether the settings.toml in a dialogue's folder pins it. One that isn't there or isn't TOML doesn't.
        def is_pinned_in_file(path: Path) -> bool:
            try:
                saved = tomllib.loads((path.parent / SETTINGS).read_text(encoding="utf-8"))
            except OSError, ValueError:
                return False
            return saved.get("pinned") is True

        super().__init__(parent)
        self.folder: Final = folder
        self.__settings = settings
        # Each dialogue's name as {path: name}, the last changed first, and the paths of the pinned dialogues. A
        # dialogue's path is its turns' file, which is written only when its turns change.
        self.__names = {}
        self.__pinned = set()
        auto_delete = settings.get(AUTO_DELETE) is True
        oldest = time.time() - KEEP_DAYS * 24 * 60 * 60
        for path in sorted(folder.glob(f"*/{TURNS}"), key=lambda path: path.stat().st_mtime, reverse=True):
            if (name := read_text(path.parent / NAME)) is None:
                continue
            if is_pinned_in_file(path):
                self.__pinned.add(path)
            elif auto_delete and path.stat().st_mtime < oldest:
                self.__delete(path)
                continue
            self.__names[path] = name.strip()

    # Handles a button clicked in a list, given the button's name and its dialogue's target.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name: str, target: str):
        path = Path(QUrl(target).toLocalFile())
        if name in ("pin", "unpin") and path in self.__names:
            if name == "pin":
                self.__pinned.add(path)
            else:
                self.__pinned.discard(path)
            self.__write_pinned(path)
            self.changed.emit()
        elif name == "delete" and path in self.__names:
            self.deleted_by_user.emit(target)
            self.__delete(path)

    # Deletes every dialogue that isn't pinned, as the last row of a list does.
    @PySide6.QtCore.Slot()
    def delete_all(self):
        unpinned = [path for path in self.paths if path not in self.__pinned]
        for path in unpinned:
            self.deleted_by_user.emit(QUrl.fromLocalFile(str(path)).toString())
            self.__delete(path)

    # The dialogues as rows for a list, like the start screen's. The last row deletes all but the pinned.
    @PySide6.QtCore.Property(list, notify=changed)
    def rows(self) -> list[dict]:
        return self.find_dialogues("")

    # The dialogues that have every word of the query, ignoring case, as rows with the targets that open them, the
    # pinned first. current is the target of a tab's own dialogue, whose row is marked. With no words, a last row
    # deletes all but the pinned. Each search reads the dialogues again.
    @PySide6.QtCore.Slot(str, result=list)
    def find_dialogues(self, query: str = "", current: str = "") -> list[dict]:
        words = query.casefold().split()

        def has_words(path: Path) -> bool:
            dialogue = self.load(path)
            text = dialogue.searchable_text if dialogue is not None else ""
            return all(word in text for word in words)

        # A pinned dialogue shows the pinned icon in place of the app's, and clicking that unpins it.
        def make_row(path: Path) -> dict:
            pinned = path in self.__pinned
            name = self.__names[path]
            target = QUrl.fromLocalFile(str(path)).toString()
            delete = DELETE | {"confirm": {"text": f"Delete “{ai.markdown.escape(name)}”?", "button": "Delete"}}
            icon, style = (PINNED_ICON, "accent2") if pinned else (self.ICON, "muted")
            buttons = [delete] if pinned else [PIN, delete]
            unpin = UNPIN if pinned else None
            row = gui.status.make_row(
                "item", name, icon, style, target=target, buttons=buttons, icon_button=unpin, current=target == current
            )
            return row

        rows = [make_row(path) for path in self.paths if not words or has_words(path)]
        if not rows:
            return [gui.status.make_row("note", self.NOT_FOUND if words else self.NONE_SAVED, style="muted")]
        if not words and len(self.__pinned) < len(self.__names):
            question = self.DELETE_UNPINNED if self.__pinned else self.DELETE_EVERY
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            rows.append(
                gui.status.make_row("item", "Delete all", "\uea81", "red", action="delete_all", confirm=confirm)
            )
        return rows

    # The dialogues' paths: the pinned first, then the rest, each group with the last changed first.
    @typing.final
    @property
    def paths(self) -> list[Path]:
        return sorted(self.__names, key=lambda path: path not in self.__pinned)

    # Where a new dialogue is saved: in a folder of its own, named for when it started, plus a few random characters in
    # case two start in the same second.
    @typing.final
    def make_path(self) -> Path:
        return self.folder / f"{time.strftime('%Y-%m-%d-%H%M%S')}-{secrets.token_hex(2)}" / TURNS

    # The dialogue saved at path, or None if its turns or its name can't be read. A saved turn that isn't a dict is
    # left out.
    @typing.final
    def load(self, path: Path) -> Dialogue[Turn] | None:
        name = read_text(path.parent / NAME)
        try:
            turns = json.loads(path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        if name is None or not isinstance(turns, list):
            return None
        tokens = (read_text(path.parent / TOKENS) or "").strip()
        compacted = itertools.takewhile(lambda turn: isinstance(turn, dict) and turn.get("compacted") is True, turns)
        dialogue = Dialogue(
            name=name.strip(),
            turns=[self.TURN.parse(turn) for turn in turns if isinstance(turn, dict)],
            compaction_summary=read_text(path.parent / COMPACTION_SUMMARY),
            summary_cutoff=len(list(compacted)),
            num_tokens=int(tokens) if tokens.isdigit() else 0,
        )
        return dialogue

    # pin pins the dialogue as it's saved, for one pinned while it was empty and so not yet saved. Only a change to its
    # turns moves it to the top of the list. Its attachments are to be in its folder already.
    @typing.final
    def save(self, path: Path, dialogue: Dialogue[Turn], pin: bool = False):
        if pin:
            self.__pinned.add(path)
        if self.__write(path, dialogue) or path not in self.__names:
            self.__names.pop(path, None)
            self.__names = {path: dialogue.name} | self.__names
        else:
            self.__names[path] = dialogue.name
        self.changed.emit()

    @typing.final
    def is_pinned(self, path: Path) -> bool:
        return path in self.__pinned

    @typing.final
    def get_name(self, path: Path) -> str:
        return self.__names[path]

    def _remove_folder(self, folder: Path):
        shutil.rmtree(folder, ignore_errors=True)

    # Writes those of the dialogue's files that changed. Returns whether its turns did. The turns its summary covers are
    # marked compacted.
    def __write(self, path: Path, dialogue: Dialogue[Turn]) -> bool:
        path.parent.mkdir(parents=True, exist_ok=True)
        update_file(path.parent / NAME, dialogue.name)
        self.__write_pinned(path)
        update_file(path.parent / COMPACTION_SUMMARY, dialogue.compaction_summary)
        update_file(path.parent / TOKENS, str(dialogue.num_tokens))
        turns = [
            ({"compacted": True} if index < dialogue.summary_cutoff else {}) | dataclasses.asdict(turn)
            for index, turn in enumerate(dialogue.turns)
        ]
        changed = update_file(path, json.dumps(turns, indent=1, ensure_ascii=False))
        return changed

    # Writes whether the dialogue is pinned in its settings.toml, keeping what its tab wrote there.
    def __write_pinned(self, path: Path):
        self.__settings.override_with(path.parent / SETTINGS).set("pinned", path in self.__pinned or None)

    # A dialogue goes with its folder. One opened from elsewhere isn't in a folder of its own here, so only its files go.
    def __delete(self, path: Path):
        if path.parent.parent == self.folder:
            self._remove_folder(path.parent)
        else:
            for file in [path, *(path.parent / name for name in (NAME, SETTINGS, COMPACTION_SUMMARY, TOKENS))]:
                file.unlink(missing_ok=True)
        self.__pinned.discard(path)
        if self.__names.pop(path, None) is not None:
            self.changed.emit()
