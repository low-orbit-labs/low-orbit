import html
import pathlib
import time

import PySide6.QtCore
import PySide6.QtQuick

import ai.attachments
import ai.compaction
import ai.llm
import ai.outputspeech
import gui.history
import gui.markdown
import gui.response_blocks
import gui.saved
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
    "export": ("/export [file]", "Save the chat as Markdown"),
    "compact": ("/compact", "Summarize the chat so far, so less of it is sent"),
    "search": ("/search", "Turn web search on or off in the tab"),
    "incognito": ("/incognito", "Start a chat in the tab that's never saved, or save the incognito one"),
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


# A new turn, with defaults for the fields not given.
def new_turn(**fields):
    turn = {"message": "", "reply": "", "error": None, "duration": "", "model": "", "tokens": 0}
    return turn | {"searches": [], "attachments": [], "truncated": False} | fields


# A tab's chat. Its turns are dicts as new_turn makes them. A turn's searches are each {query, at}, where at is the
# place in the reply where the search was made. The chat is saved whenever it changes, unless the tab is incognito.
class Session(PySide6.QtCore.QObject):
    # Every app's tabs close on this. A chat emits it only when its saved chat is deleted.
    ended = PySide6.QtCore.Signal()
    fill = PySide6.QtCore.Signal(str)
    # Asks for a new tab that opens the target, like a fork's file.
    open = PySide6.QtCore.Signal(PySide6.QtCore.QUrl)
    # Asks the status bar to open the popup of the segment with this action, like "chats" for /resume, and to search it
    # for the query, if there is one.
    popup = PySide6.QtCore.Signal(str, str)
    busy_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    target_changed = PySide6.QtCore.Signal()
    incognito_changed = PySide6.QtCore.Signal()
    search_changed = PySide6.QtCore.Signal()
    voice_changed = PySide6.QtCore.Signal()
    badges_changed = PySide6.QtCore.Signal()
    attachments_changed = PySide6.QtCore.Signal()
    # Asks the tab to let the user pick files to attach, as /attach with no file does.
    pick_files = PySide6.QtCore.Signal()
    # Emitted when a reply ends, with 0 if it came or 1 if it failed, like a command's exit status.
    finished = PySide6.QtCore.Signal(int)

    # kept is the chat an incognito tab opens, like a fork, or None for a new one. Every tab shares the speaker.
    def __init__(self, chats, speaker, path, theme, fonts, accounts, parent=None, incognito=False, kept=None):
        super().__init__(parent)
        self._chats = chats
        self._speaker = speaker
        # Whether replies are read aloud as they come. /voice toggles it.
        self._voice = False
        speaker.changed.connect(self._show_buttons)
        speaker.failed.connect(lambda owner, error: owner is self and self.notice(error, True))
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
        self._blocks = gui.response_blocks.ResponseBlocks(fields, self)
        self._history = gui.history.History(self, take_back=lambda: "\n\n".join(filter(None, self._unqueue())))
        self._highlighter = gui.markdown.Highlighter(theme, self, fonts)
        # The tab's own model, which the status bar's picker changes and the chat saves. _saved_choice is the choice
        # last saved, or None while a chat is being opened, so restoring its choice doesn't save it again.
        self._saved_choice = None
        self._choice = accounts.tab_choice(self)
        self._choice.changed.connect(self._follow_choice)
        self._assistant_choice = accounts.tab_choice(self, assistant=True)
        self._assistant_choice.changed.connect(self._follow_choice)
        # Whether replies can search the web. /search toggles it. It's saved with the chat, and kept when the tab starts
        # a new one.
        self._search = accounts.search
        self._status = Status(self, chats, self)
        self._llm = ai.llm.LLM(self._choice, INSTRUCTIONS, self, cache=True)
        self._llm.streamed.connect(self._take_piece)
        self._llm.answered.connect(lambda reply: self._end(reply, None))
        self._llm.failed.connect(lambda error: self._end("", error))
        self._llm.spent.connect(self._take_tokens)
        self._llm.searched.connect(self._take_search)
        self._llm.truncated.connect(self._take_truncation)
        # The assistant's work: naming the chat, and compacting it.
        self._namer = ai.llm.LLM(self._assistant_choice, NAMING, self)
        self._namer.answered.connect(self._take_title)
        self._compactor = ai.compaction.Compactor(self._choice, self._assistant_choice, accounts, SUMMARIZING, self)
        self._compactor.finished.connect(self._take_summary)
        self._compactor.failed.connect(self._fail_compacting)
        self._usage = ai.llm.Usage([self._llm, self._namer, self._compactor], self)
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
        # The next message's attachments, each {name, type, id}. Chats holds their data by the id.
        self._pending = ai.attachments.Pending(
            lambda name, kind, data: {"name": name, "type": kind, "id": self._chats.hold(data, kind)}, self
        )
        self._pending.changed.connect(self.attachments_changed)
        self._pending.failed.connect(lambda error: self.notice(error, True))
        # The coming reply isn't shown on every piece, because each showing converts the whole reply from Markdown.
        self._show_timer = PySide6.QtCore.QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._unshown = False
        # Ticks the duration while a reply comes.
        self._clock_timer = PySide6.QtCore.QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)
        theme.changed.connect(self._show_replies)
        fonts.changed.connect(self._show_replies)
        # True once its chat is deleted from the list of chats. It's then no longer saved, and its tab closes.
        self._deleted = False
        chats.deleted.connect(self._follow_deletion)
        chats.changed.connect(self.badges_changed)
        self.target_changed.connect(self.badges_changed)
        self.incognito_changed.connect(self.badges_changed)
        self._open(path, kept)
        self._show_usage()

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def blocks(self):
        return self._blocks

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def history(self):
        return self._history

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def status(self):
        return self._status

    # A chat has no modes; a reply that's coming shows by its stop button and duration instead.
    @PySide6.QtCore.Property(str, constant=True)
    def mode(self):
        return ""

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def choice(self):
        return self._choice

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def assistant_choice(self):
        return self._assistant_choice

    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def busy(self):
        return self._replying is not None or self._compactor.running

    # Replies are prose, which wraps at words.
    @PySide6.QtCore.Property(bool, constant=True)
    def prose(self):
        return True

    # The attachments for the next message, as chips.
    @PySide6.QtCore.Property(list, notify=attachments_changed)
    def attachments(self):
        return ai.attachments.chips(self._pending.items)

    # The name from /rename, or else the assistant's title, or else the start of the first message.
    @PySide6.QtCore.Property(str, notify=name_changed)
    def name(self):
        if self._name is not None:
            return self._name
        if self._title:
            return self._title
        if not self._turns:
            return "New chat"
        first = " ".join(self._turns[0]["message"].split())
        if not first and self._turns[0]["attachments"]:
            first = self._turns[0]["attachments"][0]["name"]
        return first if len(first) <= 30 else first[:29].rstrip() + "…"

    # The file the chat is saved in, which opens it again. Empty until it's saved, so always empty while incognito.
    @PySide6.QtCore.Property(PySide6.QtCore.QUrl, notify=target_changed)
    def target(self):
        return PySide6.QtCore.QUrl.fromLocalFile(str(self._path)) if self._path else PySide6.QtCore.QUrl()

    @PySide6.QtCore.Property(bool, notify=incognito_changed)
    def incognito(self):
        return self._incognito

    # Whether replies can search the web.
    @PySide6.QtCore.Property(bool, notify=search_changed)
    def search(self):
        return self._search

    # Whether replies are read aloud as they come.
    @PySide6.QtCore.Property(bool, notify=voice_changed)
    def voice(self):
        return self._voice

    @property
    def pinned(self):
        saved = self._path is not None and self._chats.pinned(self._path)
        return not self._incognito and (self._pin or saved)

    # The icons on its tab: eye-closed while it's incognito, or Codicons' pinned while its chat is pinned.
    @PySide6.QtCore.Property(list, notify=badges_changed)
    def badges(self):
        if self._incognito:
            return [{"icon": INCOGNITO_ICON, "style": "purple"}]
        return [{"icon": "", "style": "accent2"}] if self.pinned else []

    # The button in an empty tab, which turns incognito on or off.
    @PySide6.QtCore.Property(list, notify=incognito_changed)
    def buttons(self):
        tip = "This chat won't be saved" if self._incognito else "Don't save this chat"
        return [{"name": "incognito", "icon": INCOGNITO_ICON, "tip": tip, "style": "purple" if self._incognito else ""}]

    @PySide6.QtCore.Slot(str)
    def click(self, name):
        if name == "incognito":
            self.toggle_incognito()

    # Turns incognito on, which only a tab with no chat can do, or off, which saves the chat it has.
    def toggle_incognito(self):
        if self._turns and not self._incognito:
            return
        # A chat rewound to nothing is saved again to the same file, so the tab starts a new one.
        if self._path is not None:
            self.clear()
        self._incognito = not self._incognito
        self.incognito_changed.emit()
        self._save()

    @PySide6.QtCore.Slot(PySide6.QtQuick.QQuickTextDocument)
    def highlight(self, document):
        self._highlighter.setDocument(document.textDocument())

    # Sends a message with the attachments waiting for it. With attachments, it needs no text.
    @PySide6.QtCore.Slot(str)
    def submit(self, text):
        text = text.strip()
        if not text and not self._pending.items:
            return
        attachments = self._pending.take()
        if text:
            self._history.add(text)
        self._queue.append((text, attachments, self._blocks.rowCount()))
        self._append(text, "", -2, attachments)
        if not self.busy:
            self._ask_next()

    # Attaches files to the next message, like those dropped on the tab or picked, with a notice for any that can't be.
    @PySide6.QtCore.Slot(list)
    def attach(self, urls):
        self._pending.attach(urls)

    # Attaches a paste that isn't text: copied files, or an image, like a screenshot. Returns False for text, which the
    # input then pastes as usual.
    @PySide6.QtCore.Slot(result=bool)
    def paste(self):
        return self._pending.paste()

    # Takes an attachment off the next message.
    @PySide6.QtCore.Slot(int)
    def detach(self, index):
        self._pending.detach(index)

    # Esc takes back the message whose reply is coming: the reply is dropped, and the message goes back in the input
    # with the messages waiting after it. With no reply coming, it stops the compacting instead.
    @PySide6.QtCore.Slot()
    def escape(self):
        if self._replying is not None:
            self._rewind(self._replying - 1)
        else:
            self._refill(self._stop())

    # The stop button and /kill stop the reply, keeping what came of it, put the waiting messages back in the input and
    # stop reading aloud. Returns whether a reply, compacting or reading was going.
    @PySide6.QtCore.Slot(result=bool)
    def kill(self):
        busy = self.busy or self._speaker.reading(self)
        self._refill(self._stop())
        return busy

    # A message's or a reply's button was clicked, on the turn at row.
    @PySide6.QtCore.Slot(str, int)
    def act(self, name, row):
        index = self._rows.index(row)
        if name == "retry":
            self._retry(index)
        elif name == "rewind":
            self._rewind(index)
        elif name == "rewind_message":
            self._rewind(index - 1)
        elif name in ("fork", "read") and (error := self._fork(index) if name == "fork" else self._read(index)):
            self.notice(error, True)

    # Runs a chat meta-command, which acts at the chat's end like its last reply's buttons. Returns whether it could.
    def command(self, name, argument):
        last = len(self._turns) - 1
        if name in ("retry", "rewind", "fork", "export") and not self._turns:
            return False
        elif name == "retry":
            self._retry(last)
        elif name == "rewind":
            self._rewind(last - 1)
        # A fork holds only finished replies, so it stops before one that's still coming.
        elif name == "fork" and self._replying == 0:
            return False
        elif name == "fork":
            return self._fork(last if self._replying is None else self._replying - 1) is None
        elif name == "export":
            if argument:
                path = pathlib.Path.home() / pathlib.Path(argument).expanduser()
            else:
                path = gui.saved.export_path(self.name or "Chat")
            lines = [f"# {self.name}"]
            for turn in self._turns:
                if not turn["error"]:
                    lines += [
                        "",
                        "## You",
                        "",
                        self._said(turn),
                        "",
                        f"## {turn['model'] or 'Reply'}",
                        "",
                        turn["reply"],
                    ]
            try:
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            except OSError:
                return False
        elif name == "compact":
            # Not while busy, nor with no turns since the last summary.
            if self.busy or len(self._turns) <= self._compactor.covered:
                return False
            # The /compact's block shows as the divider while the chat is being compacted.
            row = self._blocks.rowCount()
            self._append("", "", -1)
            self._compact(row)
        elif name == "search":
            self._search = not self._search
            self.search_changed.emit()
            self._save()
        elif name == "incognito" and self._incognito:
            self.toggle_incognito()
        elif name == "incognito":
            # The chat the tab has stays saved, as with /clear.
            if self._turns:
                self.clear()
            self.toggle_incognito()
        elif name == "pin" and self._incognito:
            return False
        # The tab's icon shows the pin, so /pin prints nothing. An empty chat isn't saved yet, so it's pinned later,
        # once it's saved.
        elif name == "pin" and self._turns:
            self._chats.act("unpin" if self.pinned else "pin", self.target.toString())
        elif name == "pin":
            self._pin = not self._pin
            self.badges_changed.emit()
        # Opens the chat with exactly this name, or else the only chat that has every word. If several have them, opens
        # the list searched for the words.
        elif name == "resume" and argument:
            rows = [row for row in self._chats.find(argument) if row.get("target")]
            named = [row for row in rows if row["text"].casefold() == argument.casefold()]
            if named or len(rows) == 1:
                self.open.emit(PySide6.QtCore.QUrl((named or rows)[0]["target"]))
            elif rows:
                self.popup.emit("chats", argument)
            else:
                return False
        elif name == "resume":
            self.popup.emit("chats", "")
        elif name == "attach" and argument:
            return self._pending.add_file(pathlib.Path.home() / pathlib.Path(argument).expanduser()) is None
        elif name == "attach":
            self.pick_files.emit()
        elif name == "read" and self._speaker.reading(self):
            self._speaker.stop()
        elif name == "read":
            replies = [index for index, turn in enumerate(self._turns) if turn["reply"] and not turn["error"]]
            return bool(replies) and not self._read(replies[-1])
        # Turning voice on while a reply is coming reads that reply from its start. It can't be turned on while the
        # picked voice can't be used, like without its provider's key.
        elif name == "voice" and not self._voice and self._speaker.problem():
            return False
        elif name == "voice":
            self._voice = not self._voice
            self.voice_changed.emit()
            if not self._voice and self._speaker.reading(self):
                self._speaker.stop()
            elif self._voice and self._replying is not None and not self._speaker.start(self, self._replying):
                self._feed()
        return True

    # Shows what went wrong, like a dropped file that can't be attached. Meta-commands don't use it: they print nothing.
    def notice(self, text, failed):
        self._append("", gui.response_blocks.notice(text), int(failed))

    # Adds a block that isn't a turn's, like a notice, or a message waiting to be sent, with its attachments.
    def _append(self, command, output, status, attachments=()):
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
                "attachments": ai.attachments.chips(attachments),
            }
        )

    # Puts attachments back for the next message. Their data is held, so they outlast their chat being deleted.
    def _take_back(self, attachments):
        kept = []
        for attachment in attachments:
            data = self._chats.attachment(attachment["id"])
            if data is not None:
                self._chats.hold(data, attachment["type"])
                kept.append(attachment)
        self._pending.put_back(kept)

    # Starts a new chat in the tab. The old one stays saved, unless the tab is incognito.
    def clear(self):
        waiting = self._stop()
        self._open(None)
        self._refill(waiting)

    # The last reply's Markdown, or "" if none has come.
    def last_output(self):
        return next((turn["reply"] for turn in reversed(self._turns) if not turn["error"]), "")

    def rename(self, name):
        self._name = name
        self._save()

    def close(self):
        self._stop()

    # Shows the chat saved at path, or the incognito chat kept, or a new one if there's neither or it can't be read.
    def _open(self, path, kept=None):
        chat = self._chats.load(path) if path is not None else None
        self._path = path if chat is not None else None
        # Whether the chat is pinned before it's saved, like while it's empty. Once it's saved, Chats knows.
        self._pin = False
        chat = chat or kept or {"name": "", "turns": []}
        self._name = chat["name"] if chat.get("renamed") else None
        self._title = chat.get("title")
        self._divider_row = None
        self._instructions = chat.get("instructions")
        self._compactor.restore(chat.get("summary"))
        self._saved_choice = None
        self._choice.restore(chat.get("choice") or {})
        self._assistant_choice.restore(chat.get("assistant_choice") or {})
        self._saved_choice = (self._choice.picked, self._assistant_choice.picked)
        self._search = bool(chat.get("search", self._search))
        self.search_changed.emit()
        self._turns = [new_turn(**turn) for turn in chat["turns"] if isinstance(turn, dict)]
        for turn in self._turns:
            # Older chats saved only a count of searches.
            if not isinstance(turn["searches"], list):
                turn["searches"] = []
            attachments = turn["attachments"] if isinstance(turn["attachments"], list) else []
            turn["attachments"] = [
                attachment
                for attachment in attachments
                if isinstance(attachment, dict)
                and all(isinstance(attachment.get(key), str) for key in ("name", "type", "id"))
            ]
        # The row of each turn's block, since notices come between them.
        self._rows = []
        self._blocks.keep([])
        for index, turn in enumerate(self._turns):
            self._rows.append(self._blocks.rowCount())
            self._blocks.append(
                {
                    "command": turn["message"],
                    "output": self._output(turn),
                    "status": 1 if turn["error"] else 0,
                    "duration": turn["duration"],
                    "command_actions": MESSAGE_BUTTONS,
                    "output_actions": self._buttons(index),
                    "output_note": self._note(turn),
                    "divider": self._divider(index),
                    "attachments": ai.attachments.chips(turn["attachments"]),
                }
            )
        # A chat saved before totals were kept gets the sum of its replies' tokens.
        saved = chat.get("tokens")
        saved = saved if isinstance(saved, int) else sum(turn["tokens"] for turn in self._turns)
        self._usage.restore(saved)
        self.name_changed.emit()
        self.target_changed.emit()
        self._show_usage()

    # Makes the first waiting message a turn and asks for its reply. If the chat has grown too long, compacts it first.
    def _ask_next(self):
        tokens = next((turn["tokens"] for turn in reversed(self._turns) if turn["tokens"]), 0)
        if self._compactor.due(len(self._turns), tokens):
            self._compact()
            return
        message, attachments, row = self._queue.pop(0)
        self._turns.append(new_turn(message=message, attachments=attachments))
        self._rows.append(row)
        self._blocks.update(row, "command_actions", MESSAGE_BUTTONS)
        self._blocks.update(row, "divider", self._divider(len(self._turns) - 1))
        self._ask(len(self._turns) - 1)

    # Asks for the reply to the turn at index, replacing any reply it had.
    def _ask(self, index):
        turn = self._turns[index]
        turn.update(reply="", error=CUT_OFF, duration="", model="", tokens=0, searches=[], truncated=False)
        if index < self._compactor.covered:
            self._forget_summary()
        self._replying = index
        self._reply = ""
        self._searching = False
        self._unshown = False
        self._asked = time.monotonic()
        if self._voice and (error := self._speaker.start(self, index)):
            self.notice(error, True)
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
        instructions = (self._instructions or INSTRUCTIONS) + self._compactor.told("chat")
        start = self._compactor.covered

        # A turn's message with its attachments' data, without any that are gone.
        def asked(earlier):
            files = []
            for attachment in earlier["attachments"]:
                if (data := self._chats.attachment(attachment["id"])) is not None:
                    files.append({"name": attachment["name"], "type": attachment["type"], "data": data})
            return {"role": "user", "content": earlier["message"], "attachments": files}

        messages = []
        for earlier in self._turns[start:index]:
            if not earlier["error"] and earlier["reply"]:
                messages += [asked(earlier), {"role": "assistant", "content": earlier["reply"]}]
        self._llm.ask([*messages, asked(turn)], instructions, self._search)

    def _take_piece(self, piece):
        self._reply += piece
        self._feed()
        self._show_soon()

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
            searches = self._turns[self._replying]["searches"]
            output = self._render(self._reply, searches, self._searching)
            self._blocks.update(self._rows[self._replying], "output", output)
            self._unshown = False
            # Converting takes longer as the reply grows, so the next showing waits five times as long as this one took.
            self._show_timer.start(max(50, round((time.perf_counter() - start) * 5000)))

    # An answer's tokens come just before it does.
    def _take_tokens(self, count):
        if self._replying is not None:
            self._turns[self._replying]["tokens"] += count

    # Records a search at the place in the reply where it was made, so it shows there during the search and after.
    def _take_search(self, query, finished):
        if self._replying is None:
            return
        searches = self._turns[self._replying]["searches"]
        if not finished:
            searches.append({"query": query, "at": len(self._reply)})
        elif searches and query:
            searches[-1]["query"] = query
        self._searching = not finished
        self._show_soon()

    # Comes just before the end of a reply that stopped at its length limit, so the reply can show that.
    def _take_truncation(self):
        if self._replying is not None:
            self._turns[self._replying]["truncated"] = True

    def _note(self, turn):
        return gui.status.count(turn["tokens"]) if turn["tokens"] else ""

    def _show_duration(self):
        took = gui.response_blocks.duration(time.monotonic() - self._asked)
        if self._replying is not None:
            self._blocks.update(self._rows[self._replying], "duration", took)

    # Ends the coming reply with what came, or with an error in its place.
    def _end(self, reply, error):
        if self._replying is None:
            return
        self._feed(ended=True)
        index = self._replying
        self._replying = None
        self._show_timer.stop()
        self._clock_timer.stop()
        turn = self._turns[index]
        took = gui.response_blocks.duration(time.monotonic() - self._asked)
        turn.update(reply=reply, error=error, duration=took, model="" if error else self._choice.model)
        # The final reply lacks the leading whitespace the coming one had, so its searches' places move back by as much.
        self._searching = False
        lead = len(self._reply) - len(self._reply.lstrip())
        for search in turn["searches"]:
            search["at"] = max(0, min(len(reply), search["at"] - lead))
        row = self._rows[index]
        self._blocks.update(row, "output", self._output(turn))
        self._blocks.update(row, "status", 1 if error else 0)
        self._blocks.update(row, "duration", took)
        self._blocks.update(row, "output_note", self._note(turn))
        self._show_buttons()
        self.busy_changed.emit()
        self._save()
        self.finished.emit(1 if error else 0)
        # The assistant names the chat once its first reply has come, unless it was renamed.
        if index == 0 and not error and self._name is None and not self._title:
            first = f"The first message:\n\n{self._said(turn)}\n\nThe reply:\n\n{turn['reply'][:2000]}"
            self._namer.ask([{"role": "user", "content": first}])
        if self._queue:
            self._ask_next()

    # Stops the coming reply, keeping what came of it, and any compacting or reading aloud. Returns the waiting
    # messages, which it takes out of the queue.
    def _stop(self):
        waiting = self._unqueue()
        if self._compactor.running:
            self._compactor.cancel()
            self._end_compacting("It was stopped.", 1)
        if self._replying is not None:
            self._llm.cancel()
            reply = self._reply.strip()
            self._end(reply, None if reply else "It was stopped before it replied.")
        if self._speaker.reading(self):
            self._speaker.stop()
        return waiting

    # The speaker follows the coming reply while it reads it.
    def _feed(self, ended=False):
        if self._replying is not None and self._speaker.reading(self, self._replying):
            self._speaker.follow(self._reply, complete=ended)
            if ended:
                self._speaker.end()

    # Reads the reply of the turn at index aloud, or stops if it's being read. Returns why it couldn't, or "".
    def _read(self, index):
        if self._speaker.reading(self, index):
            self._speaker.stop()
            return ""
        error = self._speaker.start(self, index)
        if not error:
            self._speaker.add(ai.outputspeech.pieces(self._turns[index]["reply"]))
            self._speaker.end()
        return error

    # Takes the waiting messages out of the queue, with their blocks, and returns their texts. Up in the input does this
    # before it steps into the history.
    def _unqueue(self):
        waiting = [message for message, _, _ in self._queue]
        if self._queue:
            self._take_back([attachment for _, attachments, _ in self._queue for attachment in attachments])
            # Their blocks come after every turn's, so only later blocks, like notices, move up.
            rows = {row for _, _, row in self._queue}
            self._queue = []
            self._blocks.keep([row for row in range(self._blocks.rowCount()) if row not in rows])
        return waiting

    # Asks the assistant to summarize the turns since the last summary, together with that summary. row is the block of
    # the /compact that asked, which shows the divider. Without one, the first waiting message shows it.
    def _compact(self, row=None):
        parts = []
        for turn in self._turns[self._compactor.covered :]:
            if not turn["error"] and turn["reply"]:
                parts += [f"The user:\n\n{self._said(turn)}", f"The reply:\n\n{turn['reply']}"]
        self._compact_row = row
        if row is not None or self._queue:
            self._blocks.update(self._queue[0][2] if row is None else row, "divider", COMPACTING)
        self._compactor.start(len(self._turns), parts)
        self.busy_changed.emit()

    def _take_summary(self):
        count = self._compactor.covered
        self._divider_row = None
        if count < len(self._rows):
            self._blocks.update(self._rows[count], "divider", DIVIDER)
        self._end_compacting("", 0)
        self._save()
        if self._queue and self._replying is None:
            self._ask_next()

    def _fail_compacting(self, count, error):
        self._end_compacting(f"Couldn't compact the chat: {error}", 1)
        if self._queue and self._replying is None:
            self._ask_next()

    # Shows how compacting ended. The block of the /compact that asked becomes the divider, or shows why it failed.
    # Compacting that started by itself shows only a failure, since the waiting message shows the divider.
    def _end_compacting(self, text, status):
        row, self._compact_row = self._compact_row, None
        if row is not None and status == 0:
            self._blocks.update(row, "status", 0)
            self._blocks.update(row, "divider", DIVIDER)
            self._divider_row = row
        elif row is not None:
            self._blocks.update(row, "divider", "")
            self._blocks.update(row, "output", gui.response_blocks.notice(text))
            self._blocks.update(row, "status", status)
        elif status:
            self.notice(text, True)
        self.busy_changed.emit()

    # A summary no longer stands once a turn it covers is asked again or dropped.
    def _forget_summary(self):
        covered = self._compactor.covered
        self._compactor.forget()
        if covered < len(self._rows):
            self._blocks.update(self._rows[covered], "divider", "")
        if self._divider_row is not None and self._divider_row < self._blocks.rowCount():
            self._blocks.update(self._divider_row, "divider", "")
        self._divider_row = None

    # The first turn after the summary shows the divider, unless a /compact's block shows it already.
    def _divider(self, index):
        return DIVIDER if 0 < index == self._compactor.covered and self._divider_row is None else ""

    def _take_title(self, title):
        title = ai.llm.title(title)
        if title and self._turns:
            self._title = title
            self._save()

    # A model picked in the tab, or an assistant's, is saved with the chat.
    def _follow_choice(self):
        self._show_usage()
        picked = (self._choice.picked, self._assistant_choice.picked)
        if self._saved_choice is not None and picked != self._saved_choice:
            self._saved_choice = picked
            self._save()

    # Puts messages back in the input, like those that were waiting, to send again or change.
    def _refill(self, messages):
        if messages := [message for message in messages if message]:
            self.fill.emit("\n\n".join(messages))

    # A message as text, with the names of its attachments, for the assistant, which can't see them.
    def _said(self, turn):
        names = ", ".join(attachment["name"] for attachment in turn["attachments"])
        return f"{turn['message']}\n\n(Attached: {names})".strip() if names else turn["message"]

    def _retry(self, index):
        waiting = self._stop()
        self._drop(index + 1)
        self._ask(index)
        self._refill(waiting)

    # Goes back to just after the turn at index, putting the message that came next back in the input to change.
    def _rewind(self, index):
        waiting = self._stop()
        message = self._turns[index + 1]["message"]
        # Taken back first, because saving the chat without them deletes their files.
        self._take_back(self._turns[index + 1]["attachments"])
        self._drop(index + 1)
        self._show_buttons()
        self._save()
        self._refill([message, *waiting])

    # Opens a copy of the chat up to the turn at index in a new tab. Returns why it couldn't be saved, or None.
    def _fork(self, index):
        turns = self._turns[: index + 1]
        # The fork counts only the tokens of the replies it has.
        tokens = sum(turn["tokens"] for turn in turns)
        chat = self._saved(turns) | {"name": f"{self.name} (fork)", "renamed": True, "tokens": tokens}
        if self._incognito:
            self.open.emit(self._chats.keep(chat))
            return None
        path = self._chats.new_path()
        try:
            self._chats.save(path, chat)
        except OSError as error:
            return f"Couldn't save the fork: {error.strerror}"
        self.open.emit(PySide6.QtCore.QUrl.fromLocalFile(str(path)))
        return None

    # Keeps only the first count turns, and only the blocks before the next turn's, like a notice.
    def _drop(self, count):
        if count < self._compactor.covered:
            self._forget_summary()
        if count < len(self._turns) and self._divider_row is not None and self._divider_row >= self._rows[count]:
            self._divider_row = None
        if count == 0:
            # A title on its way for the first message no longer fits.
            self._namer.cancel()
            self._title = None
        if count < len(self._turns):
            self._blocks.keep(range(self._rows[count]))
            del self._turns[count:]
            del self._rows[count:]

    def _saved(self, turns):
        return {
            "name": self.name,
            "renamed": self._name is not None,
            "title": self._title,
            "instructions": self._instructions,
            "choice": self._choice.picked,
            "assistant_choice": self._assistant_choice.picked,
            "tokens": self._usage.total,
            "search": self._search,
            "summary": self._compactor.saved(len(turns)),
            "turns": [dict(turn) for turn in turns],
        }

    # A chat with no turns, like after rewinding its first, has its file deleted. A new message saves it again.
    def _save(self):
        self.name_changed.emit()
        if self._deleted or self._incognito:
            return
        if not self._turns:
            if self._path is not None:
                self._pin = self.pinned
                self._chats.delete(self._path)
            return
        if self._path is None:
            self._path = self._chats.new_path()
            self.target_changed.emit()
        pin, self._pin = self._pin, False
        try:
            self._chats.save(self._path, self._saved(self._turns), pin)
        except OSError as error:
            self.notice(f"Couldn't save the chat: {error.strerror}", True)

    def _follow_deletion(self, target):
        if self._path is not None and target == self.target.toString():
            self._deleted = True
            self._stop()
            # Later, so the tab isn't closed while the click that deleted its chat is still being handled.
            PySide6.QtCore.QTimer.singleShot(0, self.ended.emit)

    def _buttons(self, index):
        if index == self._replying:
            return []
        if self._turns[index]["error"]:
            names = ["retry"]
        elif index < len(self._turns) - 1:
            names = ["retry", "rewind", "fork"]
        else:
            # Rewinding to the last reply would change nothing.
            names = ["retry", "fork"]
        buttons = [BUTTONS[name] for name in names]
        if not self._turns[index]["error"]:
            buttons.append(READING_BUTTON if self._speaker.reading(self, index) else BUTTONS["read"])
        return buttons

    # Updates each turn's buttons, which change as turns come and go: only replies before the last have rewind.
    def _show_buttons(self):
        for index, row in enumerate(self._rows):
            buttons = self._buttons(index)
            if self._blocks.get(row, "output_actions") != buttons:
                self._blocks.update(row, "output_actions", buttons)

    def _output(self, turn):
        if turn["error"]:
            return html.escape(turn["error"])
        return self._render(turn["reply"], turn["searches"], truncated=turn["truncated"])

    # Replies are rendered again in a new theme's colors, or with their math in a new font's size.
    def _show_replies(self):
        for index, row in enumerate(self._rows):
            if index != self._replying and not self._turns[index]["error"]:
                self._blocks.update(row, "output", self._output(self._turns[index]))

    def _render(self, markdown, searches=(), searching=False, truncated=False):
        return gui.markdown.render(markdown, self._theme, self._fonts, searches, searching, truncated)

    def _show_usage(self):
        self._status.right.show(gui.status.usage(self._choice, self._usage.total, self._assistant_choice))


# The chat's status bar: the saved chats on the left, to open one, and the model on the right.
class Status(PySide6.QtCore.QObject):
    chats_changed = PySide6.QtCore.Signal()

    def __init__(self, session, chats, parent=None):
        super().__init__(parent)
        self._session = session
        self._chats = chats
        self._left = gui.status.Segments(self)
        self._right = gui.status.Segments(self)

        # Codicons' comment-discussion for the saved chats. Then eye-closed while the tab is incognito, globe while
        # replies can search the web (muted if the picked model can't), and unmute while replies are read aloud, which
        # a click stops.
        def show_left():
            can_search = session.choice.can_search()
            search = [gui.status.segment("\ueb01", "", "blue" if can_search else "muted")] if session.search else []
            incognito = [gui.status.segment(INCOGNITO_ICON, "", "purple")] if session.incognito else []
            voice = [gui.status.segment(VOICE_ICON, "", "green", "/voice")] if session.voice else []
            self._left.show([gui.status.segment("", "Chats", "muted", "chats"), *incognito, *search, *voice])

        show_left()
        session.incognito_changed.connect(show_left)
        session.search_changed.connect(show_left)
        session.voice_changed.connect(show_left)
        session.choice.changed.connect(show_left)
        chats.changed.connect(self.chats_changed)
        session.target_changed.connect(self.chats_changed)

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def left(self):
        return self._left

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def right(self):
        return self._right

    # A button in the list of chats was clicked, like pinning one, or deleting all.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name, target):
        self._chats.act(name, target)

    # The status bar asks every second, but nothing here changes by itself.
    @PySide6.QtCore.Slot()
    def refresh(self):
        pass

    # The saved chats, with the tab's own marked current.
    @PySide6.QtCore.Property(list, notify=chats_changed)
    def chats(self):
        return self.find("")

    # The saved chats that match the query, with the tab's own marked current.
    @PySide6.QtCore.Slot(str, result=list)
    def find(self, query):
        mine = self._session.target.toString()
        rows = [row | {"current": row.get("target") == mine} for row in self._chats.find(query)]
        return rows or [gui.status.row("note", "No chats are saved yet.", style="muted")]
