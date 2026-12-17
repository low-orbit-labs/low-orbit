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
from chat.chats import ChatTurn, SavedChats
from chat.status_bar import ChatStatusBar
from gui.dialogues import Attachment, Dialogue, WebSearch
from gui.fonts import Fonts
from gui.history import History
from gui.markdown import MarkdownHighlighter
from gui.meta_commands import MetaCommandError
from gui.response_blocks import ResponseBlocks
from gui.settings import Settings
from gui.theme import Theme

import shutil
import time

import PySide6.QtCore

import ai.attachments
import ai.llm
import ai.markdown
import ai.output_speech
import chat.status_bar
import gui.dialogues
import gui.markdown
import gui.response_blocks
import gui.status

INSTRUCTIONS = (
    "You chat with the user in Low-Orbit Chat, a desktop chat app. Replies are shown as Markdown, and LaTeX between "
    "$ and $, or $$ and $$, is typeset as math, so use them where they help, like for code, lists, tables and equations."
)
METACOMMANDS = {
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
NAMING_INSTRUCTIONS = (
    "You name chats. Given how one starts, reply with only a short title for it, of two to five words, with no quotes "
    "and no ending punctuation."
)
SUMMARIZING_INSTRUCTIONS = (
    "You compact chats. Summarize the conversation you're given so it can go on without it: keep every fact, decision, "
    "name, number, piece of code and open question that later replies may need. Write it as notes."
)
COMPACTED_DIVIDER = "Compacted conversation"
COMPACTING_DIVIDER = "Compacting conversation…"
REPLY_BUTTONS = {
    "retry": {"name": "retry", "icon": "", "tip": "Retry"},
    "rewind": {"name": "rewind", "icon": "", "tip": "Rewind to here"},
    "fork": {"name": "fork", "icon": "", "tip": "Fork from here"},
    "read": {"name": "read", "icon": "\ueb75", "tip": "Read aloud"},
}
STOP_READING_ALOUD_BUTTON = {"name": "read", "icon": "\uead7", "tip": "Stop reading", "shown": True}
REWIND_BUTTON = {
    "name": "rewind_message",
    "icon": REPLY_BUTTONS["rewind"]["icon"],
    "tip": "Rewind this message",
}


class ChatTab(QObject):
    close_requested = PySide6.QtCore.Signal()
    fill_requested = PySide6.QtCore.Signal(str)
    open_requested = PySide6.QtCore.Signal(QUrl)
    popup_requested = PySide6.QtCore.Signal(str, str)
    busy_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    target_changed = PySide6.QtCore.Signal()
    incognito_changed = PySide6.QtCore.Signal()
    search_is_allowed_changed = PySide6.QtCore.Signal()
    voice_changed = PySide6.QtCore.Signal()
    badges_changed = PySide6.QtCore.Signal()
    sent_attachments_changed = PySide6.QtCore.Signal()
    pick_files_requested = PySide6.QtCore.Signal()
    response_finished = PySide6.QtCore.Signal(int)
    error_popup_requested = PySide6.QtCore.Signal(str)

    def __init__(
        self,
        chats: SavedChats,
        path: Path | None,
        settings: Settings,
        theme: Theme,
        fonts: Fonts,
        accounts: BackendAccounts,
        speaker: OutputSpeech,
        parent: QObject | None = None,
        incognito: bool = False,
    ):
        super().__init__(parent)
        self._chats = chats
        self._theme = theme
        self._fonts = fonts
        self._speaker = speaker
        self._incognito = incognito
        # The chat's own settings, over the app's: what the tab picked, like its model, and whether replies can search
        # the web. They're in the chat's settings.toml once it's saved, and only in memory before. A new chat the tab
        # starts keeps them.
        self._settings = settings.override_with(path.parent / gui.dialogues.SETTINGS_FILE if path is not None else None)

        # The chat's turns, which _open_chat sets.
        self._turns = []
        # Messages waiting to be sent, in order, each as (text, attachments, its block's row).
        self._queue = []
        # The index of the turn whose reply is coming, the reply so far, whether it's searching now, and when it was
        # asked for, by time.monotonic.
        self._reply_index = None
        self._reply = ""
        self._searching = False
        self._asked = 0.0
        # The row of the /compact that started the compacting, or None if it started by itself.
        self._compact_row = None
        # The row of the /compact that last compacted the chat. It shows the divider, so the next message doesn't.
        self._divider_row = None
        # Whether replies are read aloud as they come. /voice toggles it.
        self._voice = False
        # True once its chat is deleted from the list of chats. It's then no longer saved, and its tab closes.
        self._deleted = False

        # The tab's own models, which the status bar's picker changes.
        self._picked_backend = accounts.make_tab_picked_backend(self, settings=self._settings)
        self._picked_backend.changed.connect(self._show_usage)
        self._picked_assistant_backend = accounts.make_tab_picked_backend(self, assistant=True, settings=self._settings)
        self._picked_assistant_backend.changed.connect(self._show_usage)

        self._llm = LLM(self._picked_backend, INSTRUCTIONS, self, cache=True)
        self._llm.streamed.connect(self._on_llm_streamed)
        self._llm.answered.connect(lambda reply: self._end_reply(reply, None))
        self._llm.answering_failed.connect(lambda error: self._end_reply("", error))
        self._llm.spent.connect(self._on_llm_spent)
        self._llm.searched.connect(self._on_llm_searched)
        self._llm.truncated.connect(self._on_llm_truncated)

        # The assistant's work: naming the chat, and compacting it.
        self._namer = LLM(self._picked_assistant_backend, NAMING_INSTRUCTIONS, self)
        self._namer.answered.connect(self._on_namer_answered)
        self._compactor = Compactor(
            self._picked_backend, self._picked_assistant_backend, accounts, SUMMARIZING_INSTRUCTIONS, self
        )
        self._compactor.compacting_finished.connect(self._on_compacting_finished)
        self._compactor.compacting_failed.connect(self._on_compacting_failed)

        self._usage = TokenUsage([self._llm, self._namer, self._compactor.summarizer], self)
        self._usage.changed.connect(self._show_usage)

        block_fields = (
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
        self._blocks = ResponseBlocks(block_fields, self)
        self._history = History(self, take_back=lambda: "\n\n".join(filter(None, self._unqueue())))
        self._highlighter = MarkdownHighlighter(theme, self, fonts)
        # The next message's attachments.
        self._pending_attachments = PendingAttachments(self._keep_attachment, self)
        self._pending_attachments.attaching_failed.connect(self.error_popup_requested)
        self._status = ChatStatusBar(self, chats, self)

        # The coming reply isn't shown on every piece, because each showing converts the whole reply from Markdown.
        self._show_timer = QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._unshown = False
        # Ticks the duration while a reply comes.
        self._clock_timer = QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)

        speaker.changed.connect(self._show_buttons)
        speaker.reading_aloud_failed.connect(
            lambda owner, error: owner is self and self.error_popup_requested.emit(error)
        )
        # Searching follows the app's default until /search sets it, so the status bar follows the Settings page.
        accounts.changed.connect(self.search_is_allowed_changed)
        theme.changed.connect(self._show_replies)
        fonts.changed.connect(self._show_replies)
        chats.deleted_by_user.connect(self._on_deleted_by_user)
        # A list's pin button writes the chat's settings.toml, so the tab reads it again before it shows its pin.
        chats.changed.connect(self._settings.reload)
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
    def status(self) -> ChatStatusBar:
        return self._status

    @PySide6.QtCore.Property(str, constant=True)
    def mode(self) -> str:
        return ""  # Chat don't have modes

    @PySide6.QtCore.Property(QObject, constant=True)
    def picked_backend(self) -> PickedBackend:
        return self._picked_backend

    @PySide6.QtCore.Property(QObject, constant=True)
    def picked_assistant_backend(self) -> PickedBackend:
        return self._picked_assistant_backend

    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def busy(self) -> bool:
        return self._reply_index is not None or self._compactor.running

    @PySide6.QtCore.Property(bool, constant=True)
    def prose(self) -> bool:
        return True

    @PySide6.QtCore.Property(QObject, constant=True)
    def attachments(self) -> PendingAttachments:
        return self._pending_attachments

    @PySide6.QtCore.Property(str, notify=name_changed)
    def name(self) -> str:
        if self._name is not None:
            return self._name
        turn = self._turns[0] if self._turns else ChatTurn()
        first = " ".join(turn.message.split()) or next((attachment.name for attachment in turn.attachments), "New chat")
        return first if len(first) <= 30 else first[:29].rstrip() + "…"

    @PySide6.QtCore.Property(QUrl, notify=target_changed)
    def target(self) -> QUrl:
        return QUrl.fromLocalFile(str(self._path)) if self._path else QUrl()

    @PySide6.QtCore.Property(bool, notify=incognito_changed)
    def incognito(self) -> bool:
        return self._incognito

    @PySide6.QtCore.Property(bool, notify=search_is_allowed_changed)
    def search_is_allowed(self) -> bool:
        return self._settings.get("ai.search", True) is True

    @PySide6.QtCore.Property(bool, notify=voice_changed)
    def voice(self) -> bool:
        return self._voice

    # Shows on the tab itself
    @PySide6.QtCore.Property(list, notify=badges_changed)
    def badges(self) -> list[dict]:
        if self._incognito:
            return [{"icon": chat.status_bar.INCOGNITO_ICON, "style": "purple"}]
        return [{"icon": "", "style": "accent2"}] if self.pinned else []

    # Shows in an empty tab
    @PySide6.QtCore.Property(list, notify=incognito_changed)
    def buttons(self) -> list[dict]:
        tip = "This chat won't be saved" if self._incognito else "Don't save this chat"
        return [
            {
                "name": "incognito",
                "icon": chat.status_bar.INCOGNITO_ICON,
                "tip": tip,
                "style": "purple" if self._incognito else "",
            }
        ]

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
        if not text and not self._pending_attachments.items:
            return
        attachments = self._pending_attachments.take()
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
        if self._reply_index is not None:
            self._rewind(self._reply_index - 1)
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
        match name:
            case "retry":
                self._retry(index)
            case "rewind":
                self._rewind(index)
            case "rewind_message":
                self._rewind(index - 1)
            case "fork":
                error = self._fork(index)
                if error:
                    self.error_popup_requested.emit(error)
            case "read":
                error = self._read_aloud(index)
                if error:
                    self.error_popup_requested.emit(error)

    def _on_llm_streamed(self, piece: str):
        self._reply += piece
        self._feed_speaker()
        self._show_soon()

    # An answer's tokens come just before it does.
    def _on_llm_spent(self, count: int):
        if self._reply_index is not None:
            self._turns[self._reply_index].num_tokens += count

    # Records a search at the place in the reply where it was made, so it shows there during the search and after.
    def _on_llm_searched(self, query: str, finished: bool):
        if self._reply_index is None:
            return
        web_searches = self._turns[self._reply_index].web_searches
        if not finished:
            web_searches.append(WebSearch(query, len(self._reply)))
        elif web_searches and query:
            web_searches[-1].query = query
        self._searching = not finished
        self._show_soon()

    # Comes just before the end of a reply that stopped at its length limit, so the reply can show that.
    def _on_llm_truncated(self):
        if self._reply_index is not None:
            self._turns[self._reply_index].truncated = True

    def _on_compacting_finished(self):
        self._divider_row = None
        self._end_compacting("", 0)
        self._save()
        if self._queue:
            self._ask_next()

    def _on_compacting_failed(self, count: int, error: str):
        self._end_compacting(f"Couldn't compact the chat: {error}", 1)
        if self._queue:
            self._ask_next()

    def _on_namer_answered(self, title: str):
        title = ai.llm.clean_title(title)
        if title and self._name is None:
            self._name = title
            self._save()

    def _on_deleted_by_user(self, target: str):
        if self._path is not None and target == self.target.toString():
            self._deleted = True
            self._stop()
            # Later, so the tab isn't closed while the click that deleted its chat is still being handled.
            QTimer.singleShot(0, self.close_requested.emit)

    @property
    def pinned(self) -> bool:
        return not self._incognito and self._settings.get("pinned") is True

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
            gui.dialogues.copy_attachments(folder, self._folder, self._pending_attachments.items)
        elif self._incognito and not self._turns:
            self._name = None
            self._namer.cancel()
        self._incognito = not self._incognito
        self.incognito_changed.emit()
        self._save()

    def run_metacommand(self, name: str, argument: str):

        def compact_chat():
            if self.busy:
                raise MetaCommandError("The meta-command `/compact` can't run while the chat is busy.")
            if len(self._turns) <= self._compactor.summary_cutoff:
                raise MetaCommandError("The meta-command `/compact` has nothing new to compact.")
            self._compact(asked=True)

        def resume_chat(argument: str):
            rows = [row for row in self._chats.find_dialogues(argument) if row.get("target")]
            named = [row for row in rows if row["text"].casefold() == argument.casefold()]
            if named or len(rows) == 1:
                self.open_requested.emit(QUrl((named or rows)[0]["target"]))
            elif rows:
                self.popup_requested.emit("chats", argument)
            else:
                raise MetaCommandError(
                    f"The meta-command `/resume` found no chat matching {ai.markdown.make_code_span(argument)}."
                )

        def read_last_reply():
            replies = [index for index, turn in enumerate(self._turns) if turn.reply and not turn.error]
            if not replies:
                raise MetaCommandError("The meta-command `/read` has no reply to read yet.")
            error = self._read_aloud(replies[-1])
            if error:
                raise MetaCommandError(f"The meta-command `/read` failed. {error}")

        def toggle_voice():
            self._voice = not self._voice
            self.voice_changed.emit()
            if not self._voice and self._speaker.is_reading(self):
                self._speaker.stop()

        match name:
            case "retry":
                if not self._turns:
                    raise MetaCommandError("The meta-command `/retry` has nothing to retry yet.")
                self._retry(len(self._turns) - 1)
            case "rewind":
                if not self._turns:
                    raise MetaCommandError("The meta-command `/rewind` has nothing to rewind yet.")
                self._rewind(len(self._turns) - 2)
            case "fork":
                if not self._turns:
                    raise MetaCommandError("The meta-command `/fork` has nothing to fork yet.")
                if self._reply_index == 0:  # Cannot fork while the first reply is still happening
                    raise MetaCommandError("The meta-command `/fork` has to wait for the first reply.")
                last_finished = len(self._turns) - 1 if self._reply_index is None else self._reply_index - 1
                error = self._fork(last_finished)
                if error:
                    raise MetaCommandError(f"The meta-command `/fork` failed. {error}")
            case "compact":
                compact_chat()
            case "search":
                self._settings.set("ai.search", not self.search_is_allowed)
                self.search_is_allowed_changed.emit()
            case "incognito":
                if self._incognito:
                    self.toggle_incognito()
                elif self._turns:
                    self.open_requested.emit(QUrl("incognito:"))
                else:
                    self.toggle_incognito()
            case "pin":
                if self._incognito:
                    raise MetaCommandError("The meta-command `/pin` can't pin an incognito chat.")
                self._settings.set("pinned", None if self.pinned else True)
                self._chats.changed.emit()
            case "resume":
                if argument:
                    resume_chat(argument)
                else:
                    self.popup_requested.emit("chats", "")
            case "attach":
                if argument:
                    path = Path.home() / Path(argument).expanduser()
                    error = self._pending_attachments.add_file(path)
                    if error:
                        raise MetaCommandError(f"The meta-command `/attach` failed. {error}")
                else:
                    self.pick_files_requested.emit()
            case "read":
                if self._speaker.is_reading(self):
                    self._speaker.stop()
                else:
                    read_last_reply()
            case "voice":
                if not self._voice:
                    problem = self._speaker.find_voice_problem()
                    if problem:
                        raise MetaCommandError(f"The meta-command `/voice` failed. {problem}")
                toggle_voice()

    def set_name(self, name: str):
        self._name = name
        self._save()

    # Takes a file out of every message that has it, and deletes it, unless a message still to be sent has it.
    def delete_attachment(self, file_name: str):
        for turn, row in zip(self._turns, self._rows):
            kept = [attachment for attachment in turn.attachments if attachment.file_name != file_name]
            if len(kept) < len(turn.attachments):
                turn.attached = kept
                self._blocks.update(row, "attachments", ai.attachments.make_chips(kept))
        self._save()
        queued = [attachment for _, attachments, _ in self._queue for attachment in attachments]
        if all(attachment.file_name != file_name for attachment in [*self._pending_attachments.items, *queued]):
            (self._folder / gui.dialogues.ATTACHMENTS_FOLDER / file_name).unlink(missing_ok=True)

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
        divider: str = "",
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
                "divider": divider,
                "attachments": ai.attachments.make_chips(attachments),
            }
        )

    # Keeps a file for the next message, in the chat's folder.
    def _keep_attachment(self, name: str, mime_type: str, data: bytes) -> Attachment:
        return gui.dialogues.keep_attachment(self._folder, name, mime_type, data)

    # A chat that was never saved, like an incognito one, leaves no folder behind, even when the app quits.
    def _remove_unsaved_folder(self):
        if self._path is None:
            shutil.rmtree(self._folder, ignore_errors=True)

    # Shows the chat saved at path, or a new one if there's none or it can't be read.
    def _open_chat(self, path: Path | None):
        opened = self._chats.load(path) if path is not None else None
        self._path = path if opened is not None else None
        # Where the chat is saved, or will be. The files given with its messages are kept there from the start.
        self._folder = (self._path or self._chats.make_path()).parent
        # A new chat's settings stay in memory until it's saved, and the file of the chat the tab had stays as it is. It
        # isn't pinned, even if that chat was.
        if opened is None:
            opened = Dialogue()
            self._settings.move_to(None)
            self._settings.set("pinned", None)
        # The name from /name or from the assistant, or None while it has neither. A name still coming from the
        # assistant is for the chat the tab showed before.
        self._name = None
        self._namer.cancel()
        self._divider_row = None
        self._compactor.restore(opened.compaction_summary, opened.summary_cutoff)
        self._turns = opened.turns
        # The saved name is kept unless it's only the start of the first message, which the assistant can still name. A
        # new chat has no name yet.
        if opened.name and opened.name != self.name:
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
                    "command_actions": [REWIND_BUTTON],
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
        self._turns.append(ChatTurn(message, attached=attachments))
        self._rows.append(row)
        self._blocks.update(row, "command_actions", [REWIND_BUTTON])
        self._blocks.update(row, "divider", self._get_divider(len(self._turns) - 1))
        self._ask(len(self._turns) - 1)

    # Asks for the reply to the turn at index, replacing any reply it had.
    def _ask(self, index: int):
        previous = self._turns[index]
        # Its error while the reply is coming, so a chat last saved mid-reply, like when the app quits, shows this.
        turn = ChatTurn(previous.message, error="The reply was cut off.", attached=previous.attached)
        self._turns[index] = turn
        if index < self._compactor.summary_cutoff:
            self._forget_summary()
        self._reply_index = index
        self._reply = ""
        self._searching = False
        self._unshown = False
        self._asked = time.monotonic()
        if self._voice and (error := self._speaker.start(self, index)):
            self.error_popup_requested.emit(error)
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
        def build_user_message(asked: ChatTurn) -> dict:
            files = gui.dialogues.read_files(self._folder, asked.attachments)
            content = asked.message or ("" if files else gui.dialogues.NO_FILES)
            return {"role": "user", "content": content, "attachments": files}

        messages = []
        for asked in self._turns[start:index]:
            if not asked.error and asked.reply:
                messages += [build_user_message(asked), {"role": "assistant", "content": asked.reply}]
        self._llm.ask([*messages, build_user_message(turn)], instructions, self.search_is_allowed)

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
        if self._reply_index is not None:
            start = time.perf_counter()
            web_searches = self._turns[self._reply_index].web_searches
            output = self._render(self._reply, web_searches, self._searching)
            self._blocks.update(self._rows[self._reply_index], "output", output)
            self._unshown = False
            # Converting takes longer as the reply grows, so the next showing waits five times as long as this one took.
            self._show_timer.start(max(50, round((time.perf_counter() - start) * 5000)))

    def _make_note(self, turn: ChatTurn) -> str:
        return gui.status.format_count(turn.num_tokens) if turn.num_tokens else ""

    def _show_duration(self):
        took = gui.response_blocks.format_duration(time.monotonic() - self._asked)
        if self._reply_index is not None:
            self._blocks.update(self._rows[self._reply_index], "duration", took)

    # Ends the coming reply with what came, or with an error in its place.
    def _end_reply(self, reply: str, error: str | None):
        if self._reply_index is None:
            return
        self._feed_speaker(ended=True)
        index = self._reply_index
        self._reply_index = None
        self._show_timer.stop()
        self._clock_timer.stop()
        turn = self._turns[index]
        took = gui.response_blocks.format_duration(time.monotonic() - self._asked)
        turn.reply = reply
        turn.error = error
        turn.duration = took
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
        self.response_finished.emit(1 if error else 0)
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
        if self._reply_index is not None:
            self._llm.cancel()
            reply = self._reply.strip()
            self._end_reply(reply, None if reply else "It was stopped before it replied.")
        if self._speaker.is_reading(self):
            self._speaker.stop()
        return waiting

    # The speaker follows the coming reply while it reads it.
    def _feed_speaker(self, ended: bool = False):
        if self._reply_index is not None and self._speaker.is_reading(self, self._reply_index):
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
            self._pending_attachments.put_back(
                [attachment for _, attachments, _ in self._queue for attachment in attachments]
            )
            # Their blocks come after every turn's, so only later blocks, like notices, move up.
            rows = {row for _, _, row in self._queue}
            self._queue = []
            self._blocks.keep([row for row in range(self._blocks.rowCount()) if row not in rows])
        return waiting

    # Asks the assistant to summarize the turns since the last summary, together with that summary. A /compact that
    # asked gets a block of its own, which shows the divider. Compacting that started by itself shows it on the first
    # waiting message, if there is one.
    def _compact(self, asked: bool = False):
        parts = []
        for turn in self._turns[self._compactor.summary_cutoff :]:
            if not turn.error and turn.reply:
                parts += [f"The user:\n\n{self._format_message(turn)}", f"The reply:\n\n{turn.reply}"]
        if asked:
            self._compact_row = self._blocks.rowCount()
            self._append_block("", "", -1, divider=COMPACTING_DIVIDER)
        else:
            self._compact_row = None
            if self._queue:
                self._blocks.update(self._queue[0][2], "divider", COMPACTING_DIVIDER)
        self._compactor.start(len(self._turns), parts)
        self.busy_changed.emit()

    # Shows how compacting ended. The block of the /compact that asked becomes the divider, or shows why it failed.
    # Compacting that started by itself shows only a failure, since the waiting message shows the divider.
    def _end_compacting(self, text: str, status: int):
        row, self._compact_row = self._compact_row, None
        if row is not None and status == 0:
            self._blocks.update(row, "status", 0)
            self._blocks.update(row, "divider", COMPACTED_DIVIDER)
            self._divider_row = row
        elif row is not None:
            self._blocks.update(row, "divider", "")
            self._blocks.update(row, "output", self._render(text))
            self._blocks.update(row, "status", status)
        elif status:
            self.error_popup_requested.emit(text)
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
        return COMPACTED_DIVIDER if 0 < index == self._compactor.summary_cutoff and self._divider_row is None else ""

    # Puts messages back in the input, like those that were waiting, to send again or change.
    def _refill_input(self, messages: list[str]):
        if messages := [message for message in messages if message]:
            self.fill_requested.emit("\n\n".join(messages))

    # A message as text, with the names of its attachments, for the assistant, which can't see them.
    def _format_message(self, turn: ChatTurn) -> str:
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
        self._pending_attachments.put_back(self._turns[index + 1].attachments)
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
            gui.dialogues.copy_attachments(self._folder, path.parent, fork.attachments)
            self._settings.copy_to(path.parent / gui.dialogues.SETTINGS_FILE)
            self._chats.save(path, fork)
        except OSError as error:
            return f"Couldn't save the fork: {error.strerror}"
        self.open_requested.emit(QUrl.fromLocalFile(str(path)))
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
    def _build_chat(self, turns: list[ChatTurn]) -> Dialogue[ChatTurn]:
        summary, cutoff = self._compactor.get_saved_summary(len(turns))
        built = Dialogue(
            name=self.name,
            num_tokens=self._usage.total,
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
        first = self._path is None
        if first:
            self._path = self._folder / gui.dialogues.TURNS_FILE
            self.target_changed.emit()
        try:
            # The chat's settings, only in memory until now, go to its folder with its first save, its pin among them.
            if first:
                self._settings.move_to(self._folder / gui.dialogues.SETTINGS_FILE)
            self._chats.save(self._path, self._build_chat(self._turns))
        except OSError as error:
            self.error_popup_requested.emit(f"Couldn't save the chat: {error.strerror}")

    def _build_buttons(self, index: int) -> list[dict]:
        if index == self._reply_index:
            return []
        if self._turns[index].error:
            names = ["retry"]
        elif index < len(self._turns) - 1:
            names = ["retry", "rewind", "fork"]
        else:
            # Rewinding to the last reply would change nothing.
            names = ["retry", "fork"]
        buttons = [REPLY_BUTTONS[name] for name in names]
        if not self._turns[index].error:
            buttons.append(
                STOP_READING_ALOUD_BUTTON if self._speaker.is_reading(self, index) else REPLY_BUTTONS["read"]
            )
        return buttons

    # Updates each turn's buttons, which change as turns come and go: only replies before the last have rewind.
    def _show_buttons(self):
        for index, row in enumerate(self._rows):
            buttons = self._build_buttons(index)
            if self._blocks.get(row, "output_actions") != buttons:
                self._blocks.update(row, "output_actions", buttons)

    def _render_output(self, turn: ChatTurn) -> str:
        if turn.error:
            return self._render(turn.error)
        return self._render(turn.reply, turn.web_searches, truncated=turn.truncated)

    # Replies are rendered again in a new theme's colors, or with their math in a new font's size.
    def _show_replies(self):
        for index, row in enumerate(self._rows):
            if index != self._reply_index and not self._turns[index].error:
                self._blocks.update(row, "output", self._render_output(self._turns[index]))

    def _render(
        self,
        markdown: str,
        searches: Sequence[WebSearch] = (),
        searching: bool = False,
        truncated: bool = False,
    ) -> str:
        lines = gui.markdown.build_search_lines(searches, searching=searching)
        return gui.markdown.render(markdown, self._theme, self._fonts, lines, truncated)

    def _show_usage(self):
        self._status.right.show(
            gui.status.build_usage(self._picked_backend, self._usage.total, self._picked_assistant_backend)
        )
