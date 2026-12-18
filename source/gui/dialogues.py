from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Self, final
from PySide6.QtCore import QObject, QUrl
from gui.settings import Settings

import contextlib
import dataclasses
import hashlib
import itertools
import json
import re
import secrets
import shutil
import tempfile
import time
import tomllib

import PySide6.QtCore

import ai.attachments
import ai.markdown
import gui.status

# A saved dialogue's buttons in a list: Codicons' pin, and trash, which asks first. A pinned dialogue has no pin button,
# since clicking its pinned icon unpins it.
PIN_BUTTON = {"name": "pin", "icon": "", "tip": "Pin"}
UNPIN_BUTTON = {"name": "unpin", "tip": "Unpin"}
DELETE_BUTTON = {"name": "delete", "icon": "", "tip": "Delete"}
PINNED_ICON = ""

# The files in a dialogue's folder. A tab opens the dialogue by its turns' file.
TURNS_FILE = "turns.json"
NAME_FILE = "name.txt"
SETTINGS_FILE = "settings.toml"
COMPACTION_SUMMARY_FILE = "compaction_summary.txt"
TOKENS_FILE = "tokens.txt"
# The setting, saved in an app's own table, that deletes the dialogues left unchanged for KEEP_DAYS as they're read.
# Pinned ones are kept.
AUTO_DELETE = "general.auto_delete"
KEEP_DAYS = 30
# The folder in a dialogue's own that holds the files attached to its messages.
ATTACHMENTS_FOLDER = "attachments"
# The name of an attachment's file in that folder: the hash of its data and its MIME type's suffix.
ATTACHMENT_FILE_NAME = re.compile(r"[0-9a-f]{64}\.[a-z]+")
# The suffix for each MIME type that prepare_file in ai.attachments gives a file, which are all an attachment can have.
FILE_SUFFIXES = {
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
DELETE_ATTACHMENT_BUTTON = DELETE_BUTTON | {"name": "delete_attachment"}
# What a message with no text is sent as once its files are deleted, since a model takes no empty message.
NO_FILES = "(The files attached to this message were deleted.)"


@dataclass(frozen=True)
class Attachment:
    name: str
    mime_type: str
    file_name: str


@dataclass
class WebSearch:
    query: str
    at: int


@dataclass
class DialogueTurn:
    @property
    @abstractmethod
    def attachments(self) -> list[Attachment]: ...

    @property
    @abstractmethod
    def searchable_text(self) -> str: ...

    @classmethod
    @abstractmethod
    def parse(cls, saved: dict) -> Self: ...


@dataclass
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


# The web searches that a saved file's data holds, without whatever isn't as expected.
def parse_web_searches(items) -> list[WebSearch]:
    searches = [
        WebSearch(item["query"], item["at"])
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict) and isinstance(item.get("query"), str) and isinstance(item.get("at"), int)
    ]
    return searches


# The name of the file that keeps an attachment with this data.
def make_file_name(mime_type: str, data: bytes) -> str:
    return hashlib.sha256(data).hexdigest() + FILE_SUFFIXES[mime_type]


# Keeps a file given with a message: writes its data among the attachments in a dialogue's folder, and returns the
# attachment. The dialogue needn't be saved yet.
def keep_attachment(folder: Path, name: str, mime_type: str, data: bytes) -> Attachment:
    file_name = make_file_name(mime_type, data)
    file = folder / ATTACHMENTS_FOLDER / file_name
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
            data = (folder / ATTACHMENTS_FOLDER / attachment.file_name).read_bytes()
            files.append({"name": attachment.name, "mime_type": attachment.mime_type, "data": data})
    return files


# Copies those of the attachments that one dialogue's folder has to another's, as for a fork.
def copy_attachments(source: Path, folder: Path, attachments: list[Attachment]):
    for attachment in attachments:
        file = source / ATTACHMENTS_FOLDER / attachment.file_name
        copy = folder / ATTACHMENTS_FOLDER / attachment.file_name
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
        delete = DELETE_ATTACHMENT_BUTTON | {"confirm": confirm}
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


# Whether a dialogue is pinned, as its settings.toml has it. One that isn't there or isn't TOML doesn't pin it. Its tab
# reads and writes the pin as one of its own settings, and a list's pin button writes it there too.
def is_pinned(path: Path) -> bool:
    try:
        saved = tomllib.loads((path.parent / SETTINGS_FILE).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return False
    return saved.get("pinned") is True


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

        # Deletes the dialogues left unchanged for KEEP_DAYS, except the pinned ones.
        def delete_outdated():
            oldest = time.time() - KEEP_DAYS * 24 * 60 * 60
            outdated = [path for path in self.paths if not is_pinned(path) and path.stat().st_mtime < oldest]
            for path in outdated:
                self.__delete(path)

        super().__init__(parent)
        self.folder: Final = folder
        self.__settings = settings
        if settings.get(AUTO_DELETE) is True:
            delete_outdated()

    # Handles a button clicked in a list, given the button's name and its dialogue's target. A pin goes in the
    # dialogue's settings.toml, keeping what its tab wrote there.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name: str, target: str):
        path = Path(QUrl(target).toLocalFile())
        if path not in self.paths:
            return
        if name in ("pin", "unpin"):
            self.__settings.override_with(path.parent / SETTINGS_FILE).set("pinned", True if name == "pin" else None)
            self.changed.emit()
        elif name == "delete":
            self.deleted_by_user.emit(target)
            self.__delete(path)

    # Deletes every dialogue that isn't pinned, as the last row of a list does.
    @PySide6.QtCore.Slot()
    def delete_all(self):
        unpinned = [path for path in self.paths if not is_pinned(path)]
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
            pinned = path in pinned_paths
            name = (read_text(path.parent / NAME_FILE) or "").strip()
            target = QUrl.fromLocalFile(str(path)).toString()
            delete = DELETE_BUTTON | {"confirm": {"text": f"Delete “{ai.markdown.escape(name)}”?", "button": "Delete"}}
            icon, style = (PINNED_ICON, "accent2") if pinned else (self.ICON, "muted")
            buttons = [delete] if pinned else [PIN_BUTTON, delete]
            unpin = UNPIN_BUTTON if pinned else None
            row = gui.status.make_row(
                "item", name, icon, style, target=target, buttons=buttons, icon_button=unpin, current=target == current
            )
            return row

        paths = self.paths
        pinned_paths = {path for path in paths if is_pinned(path)}
        rows = [make_row(path) for path in paths if not words or has_words(path)]
        if not rows:
            return [gui.status.make_row("note", self.NOT_FOUND if words else self.NONE_SAVED, style="muted")]
        if not words and len(pinned_paths) < len(paths):
            question = self.DELETE_UNPINNED if pinned_paths else self.DELETE_EVERY
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            rows.append(
                gui.status.make_row("item", "Delete all", "\uea81", "red", action="delete_all", confirm=confirm)
            )
        return rows

    # The dialogues' turns' files, which are written only when their turns change: the pinned first, then the rest,
    # each group with the last changed first. One whose name isn't there is left out.
    @final
    @property
    def paths(self) -> list[Path]:
        found = [path for path in self.folder.glob(f"*/{TURNS_FILE}") if (path.parent / NAME_FILE).is_file()]
        latest = sorted(found, key=lambda path: path.stat().st_mtime, reverse=True)
        paths = sorted(latest, key=lambda path: not is_pinned(path))
        return paths

    # A new dialogue's folder: among the saved ones, named for when it starts plus a few random characters in case two
    # start in the same second, or for one that isn't kept, like an incognito chat, in a private folder in tmp.
    @final
    def make_dialogue_folder(self, incognito: bool = False) -> Path:
        if incognito:
            return Path(tempfile.mkdtemp(prefix="low-orbit-")) / "dialogue"
        else:
            return self.folder / f"{time.strftime('%Y-%m-%d-%H%M%S')}-{secrets.token_hex(2)}"

    # The dialogue saved at path, or None if its turns or its name can't be read. A saved turn that isn't a dict is
    # left out.
    @final
    def load(self, path: Path) -> Dialogue[Turn] | None:
        name = read_text(path.parent / NAME_FILE)
        try:
            turns = json.loads(path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        if name is None or not isinstance(turns, list):
            return None
        tokens = (read_text(path.parent / TOKENS_FILE) or "").strip()
        compacted = itertools.takewhile(lambda turn: isinstance(turn, dict) and turn.get("compacted") is True, turns)
        dialogue = Dialogue(
            name=name.strip(),
            turns=[self.TURN.parse(turn) for turn in turns if isinstance(turn, dict)],
            compaction_summary=read_text(path.parent / COMPACTION_SUMMARY_FILE),
            summary_cutoff=len(list(compacted)),
            num_tokens=int(tokens) if tokens.isdigit() else 0,
        )
        return dialogue

    # Its attachments are to be in its folder already. Only a change to its turns moves it to the top of the lists.
    @final
    def save(self, path: Path, dialogue: Dialogue[Turn]):
        self.__write(path, dialogue)
        self.changed.emit()

    # Writes those of the dialogue's files that changed. The turns its summary covers are marked compacted.
    def __write(self, path: Path, dialogue: Dialogue[Turn]):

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

        path.parent.mkdir(parents=True, exist_ok=True)
        update_file(path.parent / NAME_FILE, dialogue.name)
        update_file(path.parent / COMPACTION_SUMMARY_FILE, dialogue.compaction_summary)
        update_file(path.parent / TOKENS_FILE, str(dialogue.num_tokens))
        turns = [
            ({"compacted": True} if index < dialogue.summary_cutoff else {}) | dataclasses.asdict(turn)
            for index, turn in enumerate(dialogue.turns)
        ]
        update_file(path, json.dumps(turns, indent=1, ensure_ascii=False))

    # A dialogue goes with its folder, even a folder in it that can't be read or written, like the work folder a harness
    # command's overlay leaves.
    def __delete(self, path: Path):
        for top, folders, _ in path.parent.walk():
            for name in folders:
                with contextlib.suppress(OSError):
                    (top / name).chmod(0o700)
        shutil.rmtree(path.parent, ignore_errors=True)
        self.changed.emit()
