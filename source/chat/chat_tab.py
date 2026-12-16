from collections.abc import Sequence
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QObject, QTimer, QUrl
from PySide6.QtQuick import QQuickTextDocument
from ai.attachments import PendingAttachments
from ai.backend_accounts import BackendAccounts
from ai.compactor import Compactor
from ai.llm import LLM, TokenUsage
from ai.output_speech import OutputSpeech
from ai.picked_backend import PickedBackend
from chat.saved_chats import Chat, SavedChats, Turn
from gui.fonts import Fonts
from gui.history import History
from gui.markdown import MarkdownHighlighter, WebSearch
from gui.meta_commands import MetaCommandError, MetaCommandInputError
from gui.response_blocks import ResponseBlocks
from gui.saved_dialogues import Attachment
from gui.status import Segments
from gui.theme import Theme

import shutil
import time

import PySide6.QtCore

import ai.attachments
import ai.llm
import ai.markdown
import ai.output_speech
import gui.markdown
import gui.response_blocks
import gui.saved_dialogues
import gui.status

INSTRUCTIONS = (
    "You're the assistant in Low-Orbit Chat, a desktop chat app. Replies are shown as Markdown, and LaTeX between $ "
    "and $, or $$ and $$, is typeset as math, so use them where they help, like for code, lists, tables and equations."
)
# The chat's own meta-commands, besides those every app has.
COMMANDS = {
    "retry": ("/retry", "Ask again for the last reply"),
    "rewind": ("/rewind", "Take back your last message to change it"),
    "fork": ("/fork", "Open a copy of the chat in a new tab"),
    "compact": ("/compact", "Summarize the chat so far, so less of it is sent"),
    "search": ("/search", "Turn web search on or off in the tab"),
    "incognito": ("/incognito", "Start a chat that's never saved, or save the incognito one"),
    "pin": ("/pin", "Pin the chat, or unpin it"),
    "resume": ("/resume [words]", "Pick a saved chat to open, or open the one with these words"),
    "attach": ("/attach [file]", "Attach a file to your next message, or pick files to attach"),
    "read": ("/read", "Read the last reply aloud, or stop reading"),
    "voice": ("/voice", "Read replies aloud in the tab as they come, or stop"),
}
# The assistant's instructions for naming a chat and for compacting one.
NAMING = (
    "You name chats. Given how one starts, reply with only a short title for it, of two to five words, with no quotes "
    "and no ending punctuation."
)
SUMMARIZING = (
    "You compact chats. Summarize the conversation you're given so it can go on without it: keep every fact, decision, "
    "name, number, piece of code and open question that later replies may need. Write it as notes."
)
# The divider above the first message after the chat was compacted, and what it says while the chat is being compacted.
DIVIDER = "Compacted conversation"
COMPACTING = "Compacting conversation…"
# A reply's buttons besides copy, with Codicons' refresh, discard, repo-forked and unmute. While the reply is read
# aloud, debug-stop replaces unmute and shows without hovering.
BUTTONS = {
    "retry": {"name": "retry", "icon": "", "tip": "Retry"},
    "rewind": {"name": "rewind", "icon": "", "tip": "Rewind to here"},
    "fork": {"name": "fork", "icon": "", "tip": "Fork from here"},
    "read": {"name": "read", "icon": "\ueb75", "tip": "Read aloud"},
}
READING_BUTTON = {"name": "read", "icon": "\uead7", "tip": "Stop reading", "shown": True}
# Codicons' unmute, in the status bar while replies are read aloud as they come.
VOICE_ICON = "\ueb75"
# A message's button besides copy. It rewinds to before the message and puts the message back in the input.
MESSAGE_BUTTONS = [{"name": "rewind_message", "icon": BUTTONS["rewind"]["icon"], "tip": "Rewind this message"}]
# Codicons' eye-closed, for a chat that's never saved.
INCOGNITO_ICON = ""
# A turn's error while its reply is coming, so a chat last saved mid-reply, like when the app quits, shows this.
CUT_OFF = "The reply was cut off."


# A tab's chat, which is saved whenever it changes, unless the tab is incognito.
class ChatTab(QObject):
    # Every app's tabs close on this. A chat emits it only when its saved chat is deleted.
    ended = PySide6.QtCore.Signal()
    fill = PySide6.QtCore.Signal(str)
    # Asks for a new tab that opens the target, like a fork's file.
    open = PySide6.QtCore.Signal(QUrl)
    # Asks the status bar to open the popup of the segment with this action, like "chats" for /resume, and to search it
    # for the query, if there is one.
    popup = PySide6.QtCore.Signal(str, str)
    busy_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    target_changed = PySide6.QtCore.Signal()
    incognito_changed = PySide6.QtCore.Signal()
    search_is_allowed_changed = PySide6.QtCore.Signal()
    voice_changed = PySide6.QtCore.Signal()
    badges_changed = PySide6.QtCore.Signal()
    # The files the chat's messages have may have changed, as when it's saved.
    sent_attachments_changed = PySide6.QtCore.Signal()
    # Asks the tab to let the user pick files to attach, as /attach with no file does.
    pick_files = PySide6.QtCore.Signal()
    # Emitted when a reply ends, with 0 if it came or 1 if it failed, like a command's exit status.
    finished = PySide6.QtCore.Signal(int)

    # Every tab shares the speaker.
    def __init__(
        self,
        chats: SavedChats,
        speaker: OutputSpeech,
        path: Path | None,
        theme: Theme,
        fonts: Fonts,
        accounts: BackendAccounts,
        parent: QObject | None = None,
        incognito: bool = False,
    ):
        super().__init__(parent)
        self._chats = chats
        self._speaker = speaker
        # Whether replies are read aloud as they come. /voice toggles it.
        self._voice = False
        speaker.changed.connect(self._show_buttons)
        speaker.failed.connect(lambda owner, error: owner is self and self.show_notice(error))
        self._incognito = incognito
        self._theme = theme
        self._fonts = fonts
        fields = (
            "command",
            "output",
            "status",
            "duration",
            "command_actions",
            "output_actions",
            "output_note",
            "divider",
            "attachments",
        )
        self._blocks = ResponseBlocks(fields, self)
        self._history = History(self, take_back=lambda: "\n\n".join(filter(None, self._unqueue())))
        self._highlighter = MarkdownHighlighter(theme, self, fonts)
        # The tab's own model, which the status bar's picker changes and the chat saves. _saved_picked_models is what
        # was last saved, or None while a chat is being opened, so restoring what it picked doesn't save it again.
        self._saved_picked_models = None
        self._picked_backend = accounts.make_tab_picked_backend(self)
        self._picked_backend.changed.connect(self._on_picked_backend_changed)
        self._picked_assistant_backend = accounts.make_tab_picked_backend(self, assistant=True)
        self._picked_assistant_backend.changed.connect(self._on_picked_backend_changed)
        # Whether replies can search the web. /search toggles it. It's saved with the chat, and kept when the tab starts
        # a new one.
        self._search_is_allowed = accounts.search_is_allowed
        # The chat's turns, which _open_chat sets.
        self._turns = []
        self._status = ChatStatus(self, chats, self)
        self._llm = LLM(self._picked_backend, INSTRUCTIONS, self, cache=True)
        self._llm.streamed.connect(self._on_llm_streamed)
        self._llm.answered.connect(lambda reply: self._end_reply(reply, None))
        self._llm.failed.connect(lambda error: self._end_reply("", error))
        self._llm.spent.connect(self._on_llm_spent)
        self._llm.searched.connect(self._on_llm_searched)
        self._llm.truncated.connect(self._on_llm_truncated)
        # The assistant's work: naming the chat, and compacting it.
        self._namer = LLM(self._picked_assistant_backend, NAMING, self)
        self._namer.answered.connect(self._on_namer_answered)
        self._compactor = Compactor(self._picked_backend, self._picked_assistant_backend, accounts, SUMMARIZING, self)
        self._compactor.finished.connect(self._on_compactor_finished)
        self._compactor.failed.connect(self._on_compactor_failed)
        self._usage = TokenUsage([self._llm, self._namer, self._compactor.summarizer], self)
        self._usage.changed.connect(self._show_usage)
        # The row of the /compact that started the compacting, or None if it started by itself.
        self._compact_row = None
        # The row of the /compact that last compacted the chat. It shows the divider, so the next message doesn't.
        self._divider_row = None
        # The index of the turn whose reply is coming, the reply so far, whether it's searching now, and when it was
        # asked for, by time.monotonic.
        self._replying = None
        self._reply = ""
        self._searching = False
        self._asked = 0.0
        # Messages waiting to be sent, in order, each as (text, attachments, its block's row).
        self._queue = []
        # The next message's attachments.
        self._pending = PendingAttachments(self._keep_attachment, self)
        self._pending.failed.connect(self.show_notice)
        # The coming reply isn't shown on every piece, because each showing converts the whole reply from Markdown.
        self._show_timer = QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._unshown = False
        # Ticks the duration while a reply comes.
        self._clock_timer = QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)
        theme.changed.connect(self._show_replies)
        fonts.changed.connect(self._show_replies)
        # True once its chat is deleted from the list of chats. It's then no longer saved, and its tab closes.
        self._deleted = False
        chats.deleted_by_user.connect(self._on_deleted_by_user)
        chats.changed.connect(self.badges_changed)
        self.target_changed.connect(self.badges_changed)
        self.incognito_changed.connect(self.badges_changed)
        if (app := QCoreApplication.instance()) is not None:
            app.aboutToQuit.connect(self._remove_unsaved_folder)
        self._open_chat(path)
        self._show_usage()

    @PySide6.QtCore.Property(QObject, constant=True)
    def blocks(self) -> ResponseBlocks:
        return self._blocks

    @PySide6.QtCore.Property(QObject, constant=True)
    def history(self) -> History:
        return self._history

    @PySide6.QtCore.Property(QObject, constant=True)
    def status(self) -> ChatStatus:
        return self._status

    # A chat has no modes; a reply that's coming shows by its stop button and duration instead.
    @PySide6.QtCore.Property(str, constant=True)
    def mode(self) -> str:
        return ""

    @PySide6.QtCore.Property(QObject, constant=True)
    def picked_backend(self) -> PickedBackend:
        return self._picked_backend

    @PySide6.QtCore.Property(QObject, constant=True)
    def picked_assistant_backend(self) -> PickedBackend:
        return self._picked_assistant_backend

    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def busy(self) -> bool:
        return self._replying is not None or self._compactor.running

    # Replies are prose, which wraps at words.
    @PySide6.QtCore.Property(bool, constant=True)
    def prose(self) -> bool:
        return True

    # The attachments for the next message.
    @PySide6.QtCore.Property(QObject, constant=True)
    def attachments(self) -> PendingAttachments:
        return self._pending

    # The name from /name or from the assistant, or else the start of the first message, or its first file's name. A
    # first message whose files were deleted can have neither.
    @PySide6.QtCore.Property(str, notify=name_changed)
    def name(self) -> str:
        if self._name is not None:
            return self._name
        turn = self._turns[0] if self._turns else Turn()
        first = " ".join(turn.message.split()) or next((attachment.name for attachment in turn.attachments), "New chat")
        return first if len(first) <= 30 else first[:29].rstrip() + "…"

    # The file the chat is saved in, which opens it again. Empty until it's saved, so always empty while incognito.
    @PySide6.QtCore.Property(QUrl, notify=target_changed)
    def target(self) -> QUrl:
        return QUrl.fromLocalFile(str(self._path)) if self._path else QUrl()

    @PySide6.QtCore.Property(bool, notify=incognito_changed)
    def incognito(self) -> bool:
        return self._incognito

    # Whether replies can search the web.
    @PySide6.QtCore.Property(bool, notify=search_is_allowed_changed)
    def search_is_allowed(self) -> bool:
        return self._search_is_allowed

    # Whether replies are read aloud as they come.
    @PySide6.QtCore.Property(bool, notify=voice_changed)
    def voice(self) -> bool:
        return self._voice

    # The icons on its tab: eye-closed while it's incognito, or Codicons' pinned while its chat is pinned.
    @PySide6.QtCore.Property(list, notify=badges_changed)
    def badges(self) -> list[dict]:
        if self._incognito:
            return [{"icon": INCOGNITO_ICON, "style": "purple"}]
        return [{"icon": "", "style": "accent2"}] if self.pinned else []

    # The button in an empty tab, which turns incognito on or off.
    @PySide6.QtCore.Property(list, notify=incognito_changed)
    def buttons(self) -> list[dict]:
        tip = "This chat won't be saved" if self._incognito else "Don't save this chat"
        return [{"name": "incognito", "icon": INCOGNITO_ICON, "tip": tip, "style": "purple" if self._incognito else ""}]

    @PySide6.QtCore.Slot(str)
    def click(self, name: str):
        if name == "incognito":
            self.toggle_incognito()

    @PySide6.QtCore.Slot(QQuickTextDocument)
    def highlight(self, document: QQuickTextDocument):
        self._highlighter.setDocument(document.textDocument())

    # Sends a message with the attachments waiting for it. With attachments, it needs no text.
    @PySide6.QtCore.Slot(str)
    def submit(self, text: str):
        text = text.strip()
        if not text and not self._pending.items:
            return
        attachments = self._pending.take()
        if text:
            self._history.add(text)
        self._queue.append((text, attachments, self._blocks.rowCount()))
        self._append_block(text, "", -2, attachments)
        if not self.busy:
            self._ask_next()

    # Esc takes back the message whose reply is coming: the reply is dropped, and the message goes back in the input
    # with the messages waiting after it. With no reply coming, it stops the compacting instead.
    @PySide6.QtCore.Slot()
    def escape(self):
        if self._replying is not None:
            self._rewind(self._replying - 1)
        else:
            self._refill_input(self._stop())

    # The stop button and /kill stop the reply, keeping what came of it, put the waiting messages back in the input and
    # stop reading aloud. Returns whether a reply, compacting or reading was going.
    @PySide6.QtCore.Slot(result=bool)
    def kill(self) -> bool:
        busy = self.busy or self._speaker.is_reading(self)
        self._refill_input(self._stop())
        return busy

    # A message's or a reply's button was clicked, on the turn at row.
    @PySide6.QtCore.Slot(str, int)
    def act(self, name: str, row: int):
        index = self._rows.index(row)
        if name == "retry":
            self._retry(index)
        elif name == "rewind":
            self._rewind(index)
        elif name == "rewind_message":
            self._rewind(index - 1)
        elif name in ("fork", "read") and (error := self._fork(index) if name == "fork" else self._read_aloud(index)):
            self.show_notice(error)

    def _on_llm_streamed(self, piece: str):
        self._reply += piece
        self._feed_speaker()
        self._show_soon()

    # An answer's tokens come just before it does.
    def _on_llm_spent(self, count: int):
        if self._replying is not None:
            self._turns[self._replying].num_tokens += count

    # Records a search at the place in the reply where it was made, so it shows there during the search and after.
    def _on_llm_searched(self, query: str, finished: bool):
        if self._replying is None:
            return
        web_searches = self._turns[self._replying].web_searches
        if not finished:
            web_searches.append(WebSearch(query, len(self._reply)))
        elif web_searches and query:
            web_searches[-1].query = query
        self._searching = not finished
        self._show_soon()

    # Comes just before the end of a reply that stopped at its length limit, so the reply can show that.
    def _on_llm_truncated(self):
        if self._replying is not None:
            self._turns[self._replying].truncated = True

    def _on_compactor_finished(self):
        self._divider_row = None
        self._end_compacting("", 0)
        self._save()
        if self._queue:
            self._ask_next()

    def _on_compactor_failed(self, count: int, error: str):
        self._end_compacting(f"Couldn't compact the chat: {error}", 1)
        if self._queue:
            self._ask_next()

    def _on_namer_answered(self, title: str):
        title = ai.llm.clean_title(title)
        if title and self._name is None:
            self._name = title
            self._save()

    # A model picked in the tab, or an assistant's, is saved with the chat.
    def _on_picked_backend_changed(self):
        self._show_usage()
        picked = (self._picked_backend.picked, self._picked_assistant_backend.picked)
        if self._saved_picked_models is not None and picked != self._saved_picked_models:
            self._saved_picked_models = picked
            self._save()

    def _on_deleted_by_user(self, target: str):
        if self._path is not None and target == self.target.toString():
            self._deleted = True
            self._stop()
            # Later, so the tab isn't closed while the click that deleted its chat is still being handled.
            QTimer.singleShot(0, self.ended.emit)

    @property
    def pinned(self) -> bool:
        saved = self._path is not None and self._chats.is_pinned(self._path)
        return not self._incognito and (self._pin or saved)

    # The files the chat's messages have, which the status bar lists.
    @property
    def sent_attachments(self) -> list[Attachment]:
        attachments = [attachment for turn in self._turns for attachment in turn.attachments]
        return attachments

    # The last reply's Markdown, or "" if none has come.
    @property
    def last_output(self) -> str:
        return next((turn.reply for turn in reversed(self._turns) if not turn.error), "")

    # Turns incognito on, which only a tab with no chat can do, or off, which saves the chat it has.
    def toggle_incognito(self):
        if self._turns and not self._incognito:
            return
        # A chat rewound to nothing would be saved again to the same file, so the tab starts a new one, with copies of the
        # files waiting in the input. An incognito one rewound to nothing leaves nothing behind, not even its name or one
        # still coming.
        if self._path is not None:
            folder = self._folder
            self._open_chat(None)
            gui.saved_dialogues.copy_attachments(folder, self._folder, self._pending.items)
        elif self._incognito and not self._turns:
            self._name = None
            self._namer.cancel()
        self._incognito = not self._incognito
        self.incognito_changed.emit()
        self._save()

    # Runs a chat meta-command, which acts at the chat's end like its last reply's buttons. Returns whether it could.
    def run_command(self, name: str, argument: str) -> bool:
        last = len(self._turns) - 1
        if name in ("retry", "rewind", "fork") and not self._turns:
            raise MetaCommandError(f"The meta-command `/{name}` has nothing to {name} yet.")
        elif name == "retry":
            self._retry(last)
        elif name == "rewind":
            self._rewind(last - 1)
        # A fork holds only finished replies, so it stops before one that's still coming.
        elif name == "fork" and self._replying == 0:
            raise MetaCommandError("The meta-command `/fork` has to wait for the first reply.")
        elif name == "fork":
            if (error := self._fork(last if self._replying is None else self._replying - 1)) is not None:
                raise MetaCommandError(f"The meta-command `/fork` failed. {error}")
        elif name == "compact":
            if self.busy:
                raise MetaCommandError("The meta-command `/compact` can't run while the chat is busy.")
            if len(self._turns) <= self._compactor.summary_cutoff:
                raise MetaCommandError("The meta-command `/compact` has nothing new to compact.")
            # The /compact's block shows as the divider while the chat is being compacted.
            row = self._blocks.rowCount()
            self._append_block("", "", -1)
            self._compact(row)
        elif name == "search":
            self._search_is_allowed = not self._search_is_allowed
            self.search_is_allowed_changed.emit()
            self._save()
        elif name == "incognito" and self._incognito:
            self.toggle_incognito()
        # A tab with a chat keeps it, and the incognito chat opens in a new tab.
        elif name == "incognito" and self._turns:
            self.open.emit(QUrl("incognito:"))
        elif name == "incognito":
            self.toggle_incognito()
        elif name == "pin" and self._incognito:
            raise MetaCommandError("The meta-command `/pin` can't pin an incognito chat, since it isn't saved.")
        # The tab's icon shows the pin, so /pin prints nothing. A new chat isn't saved yet, so it's pinned later, once
        # it's saved. One rewound to no turns is still saved.
        elif name == "pin" and self._path is not None:
            self._chats.act("unpin" if self.pinned else "pin", self.target.toString())
        elif name == "pin":
            self._pin = not self._pin
            self.badges_changed.emit()
        # Opens the chat with exactly this name, or else the only chat that has every word. If several have them, opens
        # the list searched for the words.
        elif name == "resume" and argument:
            rows = [row for row in self._chats.find_chats(argument) if row.get("target")]
            named = [row for row in rows if row["text"].casefold() == argument.casefold()]
            if named or len(rows) == 1:
                self.open.emit(QUrl((named or rows)[0]["target"]))
            elif rows:
                self.popup.emit("chats", argument)
            else:
                raise MetaCommandInputError(
                    f"The meta-command `/resume` found no chat matching {ai.markdown.make_code_span(argument)}."
                )
        elif name == "resume":
            self.popup.emit("chats", "")
        elif name == "attach" and argument:
            if (error := self._pending.add_file(Path.home() / Path(argument).expanduser())) is not None:
                raise MetaCommandError(f"The meta-command `/attach` failed. {error}")
        elif name == "attach":
            self.pick_files.emit()
        elif name == "read" and self._speaker.is_reading(self):
            self._speaker.stop()
        elif name == "read":
            replies = [index for index, turn in enumerate(self._turns) if turn.reply and not turn.error]
            if not replies:
                raise MetaCommandError("The meta-command `/read` has no reply to read yet.")
            if error := self._read_aloud(replies[-1]):
                raise MetaCommandError(f"The meta-command `/read` failed. {error}")
        # Turning voice on while a reply is coming reads that reply from its start. It can't be turned on while the
        # picked voice can't be used, like without its provider's key.
        elif name == "voice" and not self._voice and (problem := self._speaker.find_voice_problem()):
            raise MetaCommandError(f"The meta-command `/voice` failed. {problem}")
        elif name == "voice":
            self._voice = not self._voice
            self.voice_changed.emit()
            if not self._voice and self._speaker.is_reading(self):
                self._speaker.stop()
            elif self._voice and self._replying is not None and not self._speaker.start(self, self._replying):
                self._feed_speaker()
        return True

    # Shows what went wrong, like a dropped file that can't be attached. Meta-commands don't use it: they print nothing.
    def show_notice(self, text: str):
        self._append_block("", self._render(text), 1)

    def rename(self, name: str):
        self._name = name
        self._save()

    # Takes a file out of every message that has it, and deletes it, unless a message still to be sent has it.
    def delete_attachment(self, file_name: str):
        for turn, row in zip(self._turns, self._rows):
            kept = [attachment for attachment in turn.attachments if attachment.file_name != file_name]
            if len(kept) < len(turn.attachments):
                turn.attachments = kept
                self._blocks.update(row, "attachments", ai.attachments.make_chips(kept))
        self._save()
        queued = [attachment for _, attachments, _ in self._queue for attachment in attachments]
        if all(attachment.file_name != file_name for attachment in [*self._pending.items, *queued]):
            (self._folder / gui.saved_dialogues.ATTACHMENTS / file_name).unlink(missing_ok=True)

    def close(self):
        self._stop()
        self._remove_unsaved_folder()

    # Adds a block that isn't a turn's, like a notice, or a message waiting to be sent, with its attachments.
    def _append_block(
        self,
        command: str,
        output: str,
        status: int,
        attachments: Sequence[Attachment] = (),
    ):
        self._blocks.append(
            {
                "command": command,
                "output": output,
                "status": status,
                "duration": "",
                "command_actions": [],
                "output_actions": [],
                "output_note": "",
                "divider": "",
                "attachments": ai.attachments.make_chips(attachments),
            }
        )

    # Keeps a file for the next message, in the chat's folder.
    def _keep_attachment(self, name: str, mime_type: str, data: bytes) -> Attachment:
        return gui.saved_dialogues.keep_attachment(self._folder, name, mime_type, data)

    # A chat that was never saved, like an incognito one, leaves no folder behind, even when the app quits.
    def _remove_unsaved_folder(self):
        if self._path is None:
            shutil.rmtree(self._folder, ignore_errors=True)

    # Shows the chat saved at path, or a new one if there's none or it can't be read.
    def _open_chat(self, path: Path | None):
        opened = self._chats.load_chat(path) if path is not None else None
        self._path = path if opened is not None else None
        # Where the chat is saved, or will be. The files given with its messages are kept there from the start.
        self._folder = (self._path or self._chats.make_path()).parent
        # Whether the chat is pinned before it's saved, like while it's empty. Once it's saved, SavedChats knows.
        self._pin = False
        if opened is None:
            opened = Chat()
        # The name from /name or from the assistant, or None while it has neither. A name still coming from the
        # assistant is for the chat the tab showed before.
        self._name = None
        self._namer.cancel()
        self._divider_row = None
        self._compactor.restore(opened.compaction_summary, opened.summary_cutoff)
        self._saved_picked_models = None
        self._picked_backend.restore(opened.picked_model)
        self._picked_assistant_backend.restore(opened.picked_assistant)
        self._saved_picked_models = (self._picked_backend.picked, self._picked_assistant_backend.picked)
        if opened.search_is_allowed is not None:
            self._search_is_allowed = opened.search_is_allowed
        self.search_is_allowed_changed.emit()
        self._turns = opened.turns
        # The saved name is kept unless it's only the start of the first message, which the assistant can still name.
        if opened.name != self.name:
            self._name = opened.name
        # The row of each turn's block, since notices come between them.
        self._rows = []
        self._blocks.keep([])
        for index, turn in enumerate(self._turns):
            self._rows.append(self._blocks.rowCount())
            self._blocks.append(
                {
                    "command": turn.message,
                    "output": self._render_output(turn),
                    "status": 1 if turn.error else 0,
                    "duration": turn.duration,
                    "command_actions": MESSAGE_BUTTONS,
                    "output_actions": self._build_buttons(index),
                    "output_note": self._make_note(turn),
                    "divider": self._get_divider(index),
                    "attachments": ai.attachments.make_chips(turn.attachments),
                }
            )
        self._usage.restore(opened.num_tokens)
        self.name_changed.emit()
        self.target_changed.emit()
        self.sent_attachments_changed.emit()
        self._show_usage()

    # Makes the first waiting message a turn and asks for its reply. If the chat has grown too long, compacts it first.
    def _ask_next(self):
        tokens = next((turn.num_tokens for turn in reversed(self._turns) if turn.num_tokens), 0)
        if self._compactor.is_due(len(self._turns), tokens):
            self._compact()
            return
        message, attachments, row = self._queue.pop(0)
        self._turns.append(Turn(message, attachments=attachments))
        self._rows.append(row)
        self._blocks.update(row, "command_actions", MESSAGE_BUTTONS)
        self._blocks.update(row, "divider", self._get_divider(len(self._turns) - 1))
        self._ask(len(self._turns) - 1)

    # Asks for the reply to the turn at index, replacing any reply it had.
    def _ask(self, index: int):
        previous = self._turns[index]
        turn = Turn(previous.message, error=CUT_OFF, attachments=previous.attachments)
        self._turns[index] = turn
        if index < self._compactor.summary_cutoff:
            self._forget_summary()
        self._replying = index
        self._reply = ""
        self._searching = False
        self._unshown = False
        self._asked = time.monotonic()
        if self._voice and (error := self._speaker.start(self, index)):
            self.show_notice(error)
        row = self._rows[index]
        for field, value in (
            ("output", ""),
            ("status", -1),
            ("duration", ""),
            ("output_actions", []),
            ("output_note", ""),
        ):
            self._blocks.update(row, field, value)
        self.busy_changed.emit()
        self._clock_timer.start()
        self._save()
        # Sends the earlier turns whose replies came, then this turn's message. Compacted turns are left out, since the
        # instructions carry their summary.
        instructions = INSTRUCTIONS + self._compactor.format_summary("chat")
        start = self._compactor.summary_cutoff

        # A turn's message with its attachments' data, without any that are gone.
        def build_user_message(asked: Turn) -> dict:
            files = gui.saved_dialogues.read_files(self._folder, asked.attachments)
            content = asked.message or ("" if files else gui.saved_dialogues.NO_FILES)
            return {"role": "user", "content": content, "attachments": files}

        messages = []
        for asked in self._turns[start:index]:
            if not asked.error and asked.reply:
                messages += [build_user_message(asked), {"role": "assistant", "content": asked.reply}]
        self._llm.ask([*messages, build_user_message(turn)], instructions, self._search_is_allowed)

    # Shows the coming reply now, or soon if it was just shown.
    def _show_soon(self):
        if self._show_timer.isActive():
            self._unshown = True
        else:
            self._show_coming()

    def _show_unshown(self):
        if self._unshown:
            self._show_coming()

    def _show_coming(self):
        if self._replying is not None:
            start = time.perf_counter()
            web_searches = self._turns[self._replying].web_searches
            output = self._render(self._reply, web_searches, self._searching)
            self._blocks.update(self._rows[self._replying], "output", output)
            self._unshown = False
            # Converting takes longer as the reply grows, so the next showing waits five times as long as this one took.
            self._show_timer.start(max(50, round((time.perf_counter() - start) * 5000)))

    def _make_note(self, turn: Turn) -> str:
        return gui.status.format_count(turn.num_tokens) if turn.num_tokens else ""

    def _show_duration(self):
        took = gui.response_blocks.format_duration(time.monotonic() - self._asked)
        if self._replying is not None:
            self._blocks.update(self._rows[self._replying], "duration", took)

    # Ends the coming reply with what came, or with an error in its place.
    def _end_reply(self, reply: str, error: str | None):
        if self._replying is None:
            return
        self._feed_speaker(ended=True)
        index = self._replying
        self._replying = None
        self._show_timer.stop()
        self._clock_timer.stop()
        turn = self._turns[index]
        took = gui.response_blocks.format_duration(time.monotonic() - self._asked)
        turn.reply = reply
        turn.error = error
        turn.duration = took
        turn.model = "" if error else self._picked_backend.model
        # The final reply lacks the leading whitespace the coming one had, so its searches' places move back by as much.
        self._searching = False
        lead = len(self._reply) - len(self._reply.lstrip())
        for search in turn.web_searches:
            search.at = max(0, min(len(reply), search.at - lead))
        row = self._rows[index]
        self._blocks.update(row, "output", self._render_output(turn))
        self._blocks.update(row, "status", 1 if error else 0)
        self._blocks.update(row, "duration", took)
        self._blocks.update(row, "output_note", self._make_note(turn))
        self._show_buttons()
        self.busy_changed.emit()
        self._save()
        self.finished.emit(1 if error else 0)
        # The assistant names the chat once its first reply has come, unless it has a name already.
        if index == 0 and not error and self._name is None:
            first = f"The first message:\n\n{self._format_message(turn)}\n\nThe reply:\n\n{turn.reply[:2000]}"
            self._namer.ask([{"role": "user", "content": first}])
        if self._queue:
            self._ask_next()

    # Stops the coming reply, keeping what came of it, and any compacting or reading aloud. Returns the waiting
    # messages, which it takes out of the queue.
    def _stop(self) -> list[str]:
        waiting = self._unqueue()
        if self._compactor.running:
            self._compactor.cancel()
            self._end_compacting("It was stopped.", 1)
        if self._replying is not None:
            self._llm.cancel()
            reply = self._reply.strip()
            self._end_reply(reply, None if reply else "It was stopped before it replied.")
        if self._speaker.is_reading(self):
            self._speaker.stop()
        return waiting

    # The speaker follows the coming reply while it reads it.
    def _feed_speaker(self, ended: bool = False):
        if self._replying is not None and self._speaker.is_reading(self, self._replying):
            self._speaker.follow(self._reply, complete=ended)
            if ended:
                self._speaker.end()

    # Reads the reply of the turn at index aloud, or stops if it's being read. Returns why it couldn't, or "".
    def _read_aloud(self, index: int) -> str:
        if self._speaker.is_reading(self, index):
            self._speaker.stop()
            return ""
        error = self._speaker.start(self, index)
        if not error:
            self._speaker.add(ai.output_speech.split_pieces(self._turns[index].reply))
            self._speaker.end()
        return error

    # Takes the waiting messages out of the queue, with their blocks, and returns their texts. Up in the input does this
    # before it steps into the history.
    def _unqueue(self) -> list[str]:
        waiting = [message for message, _, _ in self._queue]
        if self._queue:
            self._pending.put_back([attachment for _, attachments, _ in self._queue for attachment in attachments])
            # Their blocks come after every turn's, so only later blocks, like notices, move up.
            rows = {row for _, _, row in self._queue}
            self._queue = []
            self._blocks.keep([row for row in range(self._blocks.rowCount()) if row not in rows])
        return waiting

    # Asks the assistant to summarize the turns since the last summary, together with that summary. row is the block of
    # the /compact that asked, which shows the divider. Without one, the first waiting message shows it.
    def _compact(self, row: int | None = None):
        parts = []
        for turn in self._turns[self._compactor.summary_cutoff :]:
            if not turn.error and turn.reply:
                parts += [f"The user:\n\n{self._format_message(turn)}", f"The reply:\n\n{turn.reply}"]
        self._compact_row = row
        if row is not None or self._queue:
            self._blocks.update(self._queue[0][2] if row is None else row, "divider", COMPACTING)
        self._compactor.start(len(self._turns), parts)
        self.busy_changed.emit()

    # Shows how compacting ended. The block of the /compact that asked becomes the divider, or shows why it failed.
    # Compacting that started by itself shows only a failure, since the waiting message shows the divider.
    def _end_compacting(self, text: str, status: int):
        row, self._compact_row = self._compact_row, None
        if row is not None and status == 0:
            self._blocks.update(row, "status", 0)
            self._blocks.update(row, "divider", DIVIDER)
            self._divider_row = row
        elif row is not None:
            self._blocks.update(row, "divider", "")
            self._blocks.update(row, "output", self._render(text))
            self._blocks.update(row, "status", status)
        elif status:
            self.show_notice(text)
        self.busy_changed.emit()

    # A summary no longer stands once a turn it covers is asked again or dropped.
    def _forget_summary(self):
        cutoff = self._compactor.summary_cutoff
        self._compactor.forget()
        if cutoff < len(self._rows):
            self._blocks.update(self._rows[cutoff], "divider", "")
        if self._divider_row is not None and self._divider_row < self._blocks.rowCount():
            self._blocks.update(self._divider_row, "divider", "")
        self._divider_row = None

    # The first turn after the summary shows the divider, unless a /compact's block shows it already.
    def _get_divider(self, index: int) -> str:
        return DIVIDER if 0 < index == self._compactor.summary_cutoff and self._divider_row is None else ""

    # Puts messages back in the input, like those that were waiting, to send again or change.
    def _refill_input(self, messages: list[str]):
        if messages := [message for message in messages if message]:
            self.fill.emit("\n\n".join(messages))

    # A message as text, with the names of its attachments, for the assistant, which can't see them.
    def _format_message(self, turn: Turn) -> str:
        names = ", ".join(attachment.name for attachment in turn.attachments)
        return f"{turn.message}\n\n(Attached: {names})".strip() if names else turn.message

    def _retry(self, index: int):
        waiting = self._stop()
        self._drop_turns(index + 1)
        self._ask(index)
        self._refill_input(waiting)

    # Goes back to just after the turn at index, putting the message that came next back in the input to change.
    def _rewind(self, index: int):
        waiting = self._stop()
        message = self._turns[index + 1].message
        self._pending.put_back(self._turns[index + 1].attachments)
        self._drop_turns(index + 1)
        self._show_buttons()
        self._save()
        self._refill_input([message, *waiting])

    # Saves a copy of the chat up to the turn at index as a chat of its own, and opens it in a new tab. A fork is always
    # saved, even an incognito chat's. Returns why it couldn't be saved, or None.
    def _fork(self, index: int) -> str | None:
        turns = self._turns[: index + 1]
        fork = self._build_chat(turns)
        fork.name = f"{self.name} (Fork)"
        # The fork counts only the tokens of the replies it has.
        fork.num_tokens = sum(turn.num_tokens for turn in turns)
        path = self._chats.make_path()
        try:
            gui.saved_dialogues.copy_attachments(self._folder, path.parent, fork.attachments)
            self._chats.save_chat(path, fork)
        except OSError as error:
            return f"Couldn't save the fork: {error.strerror}"
        self.open.emit(QUrl.fromLocalFile(str(path)))
        return None

    # Keeps only the first count turns, and only the blocks before the next turn's, like a notice.
    def _drop_turns(self, count: int):
        if count < self._compactor.summary_cutoff:
            self._forget_summary()
        if count < len(self._turns) and self._divider_row is not None and self._divider_row >= self._rows[count]:
            self._divider_row = None
        if count < len(self._turns):
            self._blocks.keep(range(self._rows[count]))
            del self._turns[count:]
            del self._rows[count:]

    # The chat as it's saved, with only the given turns.
    def _build_chat(self, turns: list[Turn]) -> Chat:
        summary, cutoff = self._compactor.get_saved_summary(len(turns))
        built = Chat(
            name=self.name,
            picked_model=self._picked_backend.picked,
            picked_assistant=self._picked_assistant_backend.picked,
            num_tokens=self._usage.total,
            search_is_allowed=self._search_is_allowed,
            compaction_summary=summary,
            summary_cutoff=cutoff,
            turns=list(turns),
        )
        return built

    # A chat is first saved with its first turn. Rewinding all its turns leaves it saved, with none.
    def _save(self):
        self.name_changed.emit()
        self.sent_attachments_changed.emit()
        if self._deleted or self._incognito or (self._path is None and not self._turns):
            return
        if self._path is None:
            self._path = self._folder / gui.saved_dialogues.TURNS
            self.target_changed.emit()
        pin, self._pin = self._pin, False
        try:
            self._chats.save_chat(self._path, self._build_chat(self._turns), pin)
        except OSError as error:
            self.show_notice(f"Couldn't save the chat: {error.strerror}")

    def _build_buttons(self, index: int) -> list[dict]:
        if index == self._replying:
            return []
        if self._turns[index].error:
            names = ["retry"]
        elif index < len(self._turns) - 1:
            names = ["retry", "rewind", "fork"]
        else:
            # Rewinding to the last reply would change nothing.
            names = ["retry", "fork"]
        buttons = [BUTTONS[name] for name in names]
        if not self._turns[index].error:
            buttons.append(READING_BUTTON if self._speaker.is_reading(self, index) else BUTTONS["read"])
        return buttons

    # Updates each turn's buttons, which change as turns come and go: only replies before the last have rewind.
    def _show_buttons(self):
        for index, row in enumerate(self._rows):
            buttons = self._build_buttons(index)
            if self._blocks.get(row, "output_actions") != buttons:
                self._blocks.update(row, "output_actions", buttons)

    def _render_output(self, turn: Turn) -> str:
        if turn.error:
            return self._render(turn.error)
        return self._render(turn.reply, turn.web_searches, truncated=turn.truncated)

    # Replies are rendered again in a new theme's colors, or with their math in a new font's size.
    def _show_replies(self):
        for index, row in enumerate(self._rows):
            if index != self._replying and not self._turns[index].error:
                self._blocks.update(row, "output", self._render_output(self._turns[index]))

    def _render(
        self,
        markdown: str,
        searches: Sequence[WebSearch] = (),
        searching: bool = False,
        truncated: bool = False,
    ) -> str:
        return gui.markdown.render(markdown, self._theme, self._fonts, searches, searching, truncated)

    def _show_usage(self):
        self._status.right.show(
            gui.status.build_usage(self._picked_backend, self._usage.total, self._picked_assistant_backend)
        )


# The chat's status bar: the saved chats on the left, to open one, and the model on the right.
class ChatStatus(QObject):
    attachments_changed = PySide6.QtCore.Signal()

    def __init__(self, session: ChatTab, chats: SavedChats, parent: QObject | None = None):
        super().__init__(parent)
        self._session = session
        self._chats = chats
        self._left = Segments(self)
        self._right = Segments(self)

        # Codicons' comment-discussion for the saved chats. Then eye-closed while the tab is incognito, globe while
        # replies can search the web (muted if the picked model can't), the paperclip while messages have files, with
        # their count when there's more than one, since clicking it lists them, and unmute while replies are read
        # aloud, which a click stops.
        def show_left():
            can_search = session.picked_backend.can_search
            search = (
                [gui.status.make_segment("\ueb01", "", "blue" if can_search else "muted")]
                if session.search_is_allowed
                else []
            )
            incognito = [gui.status.make_segment(INCOGNITO_ICON, "", "purple")] if session.incognito else []
            count = len(gui.saved_dialogues.make_attachment_rows(session.sent_attachments))
            icon = gui.saved_dialogues.ATTACHMENTS_ICON
            files = [gui.status.make_segment(icon, str(count) if count > 1 else "", "accent3", "attachments")]
            voice = [gui.status.make_segment(VOICE_ICON, "", "green", "/voice")] if session.voice else []
            self._left.show(
                [
                    gui.status.make_segment("", "Chats", "muted", "chats"),
                    *incognito,
                    *search,
                    *(files if count else []),
                    *voice,
                ]
            )

        show_left()
        session.sent_attachments_changed.connect(show_left)
        session.sent_attachments_changed.connect(self.attachments_changed)
        session.incognito_changed.connect(show_left)
        session.search_is_allowed_changed.connect(show_left)
        session.voice_changed.connect(show_left)
        session.picked_backend.changed.connect(show_left)

    @PySide6.QtCore.Property(QObject, constant=True)
    def left(self) -> Segments:
        return self._left

    @PySide6.QtCore.Property(QObject, constant=True)
    def right(self) -> Segments:
        return self._right

    # The files the chat's messages have, each with a button that deletes it from them.
    @PySide6.QtCore.Property(list, notify=attachments_changed)
    def attachments(self) -> list[dict]:
        return gui.saved_dialogues.make_attachment_rows(self._session.sent_attachments)

    # The status bar asks every second, but nothing here changes by itself.
    @PySide6.QtCore.Slot()
    def refresh(self):
        pass

    @PySide6.QtCore.Slot(str)
    def delete_attachment(self, file_name: str):
        self._session.delete_attachment(file_name)

    # The saved chats that match the query, with the tab's own marked current.
    @PySide6.QtCore.Slot(str, result=list)
    def find_chats(self, query: str) -> list[dict]:
        mine = self._session.target.toString()
        rows = [row | {"current": row.get("target") == mine} for row in self._chats.find_chats(query)]
        return rows or [gui.status.make_row("note", "No chats are saved yet.", style="muted")]
