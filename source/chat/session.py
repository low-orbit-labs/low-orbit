import html
import pathlib
import re
import time

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQuick

import ai.attachments
import ai.llm
import gui.code
import gui.history
import gui.latex
import gui.markdown
import gui.response_blocks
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
}
# What the assistant is told, to name a chat from how it starts, and to compact one that has grown long.
NAMING = (
    "You name chats. Given how one starts, reply with only a short title for it, of two to five words, with no quotes "
    "and no ending punctuation."
)
SUMMARIZING = (
    "You compact chats. Summarize the conversation you're given so it can go on without it: keep every fact, decision, "
    "name, number, piece of code and open question that later replies may need. Write it as notes."
)
# A chat is compacted before its next message once the last reply's tokens reach this much of the model's context
# window, or of CONTEXT when its provider doesn't say how big that is.
COMPACT_AT = 0.8
CONTEXT = 128_000
# Shown above the first message after the chat was compacted, and while it's compacted before that message is sent.
DIVIDER = "Compacted conversation"
COMPACTING = "Compacting conversation…"
# A reply's buttons besides copy: Codicons' refresh, discard and repo-forked.
BUTTONS = {
    "retry": {"name": "retry", "icon": "", "tip": "Retry"},
    "rewind": {"name": "rewind", "icon": "", "tip": "Rewind to here"},
    "fork": {"name": "fork", "icon": "", "tip": "Fork from here"},
}
# A message's button besides copy, which rewinds to before it, taking it back to change.
MESSAGE_BUTTONS = [{"name": "rewind_message", "icon": BUTTONS["rewind"]["icon"], "tip": "Rewind this message"}]
# Codicons' search, which starts the line a search shows in, in a reply.
SEARCH_ICON = ""
# Codicons' eye-closed, for a chat that's never saved.
INCOGNITO_ICON = ""
# A turn's error while its reply comes, so a chat saved then, like when the app quits, shows that it never came.
CUT_OFF = "The reply was cut off."
# Shows in a muted line at the end of a reply that stopped at its length limit.
TRUNCATED = "The reply hit its length limit."


# A notice as rich text, kept as it's laid out, line by line.
def notice_html(text):
    lines = "<br>".join(html.escape(line) for line in text.split("\n"))
    return f'<div style="white-space: pre-wrap">{lines}</div>'


# Attachments, as {name, type, id}, as chips for a block or the input, each as {name, icon}.
def chips(attachments):
    return [{"name": attachment["name"], "icon": ai.attachments.icon(attachment["type"])} for attachment in attachments]


# A tab's chat: turns of your message and its reply, as {message, reply, error, duration, model, tokens, searches,
# truncated}, where a reply that failed has its error instead, tokens are those it used, or 0 if that isn't known, as
# when it was stopped, searches are the web searches it made, each as {query, at}, its query and where in the reply it
# was made, which show there, and truncated is whether it stopped at its length limit. Once it's compacted, the turns
# before its summary's are sent only as the summary's text. It's saved whenever it changes, once it has a turn, unless
# the tab is incognito: then its chats are never saved, nor listed with those that are, nor opened again when the app
# starts, and its forks are incognito too.
class Session(PySide6.QtCore.QObject):
    # A chat doesn't end by itself, but every app's tabs listen for it.
    ended = PySide6.QtCore.Signal()
    fill = PySide6.QtCore.Signal(str)
    # Asks for a new tab that opens the target, like a fork's file.
    open = PySide6.QtCore.Signal(PySide6.QtCore.QUrl)
    # Asks the status bar to open what one of its segments does, by its action, like the saved chats for /resume, and
    # to search them for the query, if it's given one.
    popup = PySide6.QtCore.Signal(str, str)
    busy_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    target_changed = PySide6.QtCore.Signal()
    incognito_changed = PySide6.QtCore.Signal()
    search_changed = PySide6.QtCore.Signal()
    badges_changed = PySide6.QtCore.Signal()
    attachments_changed = PySide6.QtCore.Signal()
    # Asks the tab to let you pick files to attach, as /attach does with no file.
    pick_files = PySide6.QtCore.Signal()
    # When a reply ends, as a command's exit status would: 0 if it came, 1 if it failed.
    finished = PySide6.QtCore.Signal(int)

    # An incognito tab opens the chat kept for it, like a fork's, if it's given one.
    def __init__(self, chats, path, theme, fonts, providers, parent=None, incognito=False, kept=None):
        super().__init__(parent)
        self._chats = chats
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
        self._highlighter = gui.markdown.Highlighter(theme, self)
        # The tab's own model, which the status bar's picker changes and the chat saves; None for what was saved while
        # the chat is opened, when it's being picked from what was saved.
        self._saved_choice = None
        # The tokens the chat used before it was opened, which its total counts from.
        self._tokens_before = 0
        self._choice = providers.tab_choice(self)
        self._choice.changed.connect(self._follow_choice)
        self._assistant_choice = providers.tab_choice(self, assistant=True)
        self._assistant_choice.changed.connect(self._follow_choice)
        # Whether its replies can search the web, which /search turns on or off. It's saved with the chat, and kept
        # when the tab starts a new one.
        self._search = providers.search
        self._status = Status(self, chats, self)
        self._llm = ai.llm.LLM(self._choice, INSTRUCTIONS, self, cache=True)
        self._llm.streamed.connect(self._take_piece)
        self._llm.answered.connect(lambda reply: self._end(reply, None))
        self._llm.failed.connect(lambda error: self._end("", error))
        self._llm.tokens_changed.connect(self._show_usage)
        self._llm.spent.connect(self._take_tokens)
        self._llm.searched.connect(self._take_search)
        self._llm.truncated.connect(self._take_truncation)
        # The assistant's work: naming the chat, and compacting it.
        self._namer = ai.llm.LLM(self._assistant_choice, NAMING, self)
        self._namer.answered.connect(self._take_title)
        self._compactor = ai.llm.LLM(self._assistant_choice, SUMMARIZING, self)
        self._compactor.answered.connect(self._take_summary)
        self._compactor.failed.connect(self._fail_compacting)
        self._providers = providers
        for assistant in (self._namer, self._compactor):
            assistant.tokens_changed.connect(self._show_usage)
        # While it's compacted, how many turns are, and the row of the /compact that asked, if one did.
        self._compacting = None
        # The row of the /compact that compacted it last, which shows the divider in place of the next message.
        self._divider_row = None
        # The turn whose reply is coming, what has come of it, whether it's searching, and when it was asked for, by
        # time.monotonic.
        self._replying = None
        self._reply = ""
        self._searching = False
        self._asked = 0.0
        # Messages sent while a reply comes wait for it, in order, each as its text, its attachments and its block's row.
        self._queue = []
        # The attachments for the next message, as {name, type, id}, the id Chats holds their data by.
        self._pending = []
        # The reply shows as it comes, but not each piece, since each showing converts all of it from Markdown.
        self._show_timer = PySide6.QtCore.QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._unshown = False
        # Ticks the duration while a reply comes.
        self._clock_timer = PySide6.QtCore.QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)
        theme.changed.connect(self._show_replies)
        fonts.changed.connect(self._show_replies)
        # Once its chat is deleted, as from the list of chats, it's no longer saved, and its tab closes.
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
        return self._replying is not None or self._compacting is not None

    # Replies are prose, which wraps at words.
    @PySide6.QtCore.Property(bool, constant=True)
    def prose(self):
        return True

    # The attachments for the next message, as chips.
    @PySide6.QtCore.Property(list, notify=attachments_changed)
    def attachments(self):
        return chips(self._pending)

    # The name /rename gave it, or else the title the assistant gave it, or else, until then, its first message.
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

    # The file it's saved in, which opens it again; empty until it's saved, so always while it's incognito.
    @PySide6.QtCore.Property(PySide6.QtCore.QUrl, notify=target_changed)
    def target(self):
        return PySide6.QtCore.QUrl.fromLocalFile(str(self._path)) if self._path else PySide6.QtCore.QUrl()

    @PySide6.QtCore.Property(bool, notify=incognito_changed)
    def incognito(self):
        return self._incognito

    # Whether its replies can search the web, which its status bar shows.
    @PySide6.QtCore.Property(bool, notify=search_changed)
    def search(self):
        return self._search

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

    # Its button in an empty tab, which turns it incognito or back.
    @PySide6.QtCore.Property(list, notify=incognito_changed)
    def buttons(self):
        tip = "This chat won't be saved" if self._incognito else "Don't save this chat"
        return [{"name": "incognito", "icon": INCOGNITO_ICON, "tip": tip, "style": "purple" if self._incognito else ""}]

    @PySide6.QtCore.Slot(str)
    def click(self, name):
        if name == "incognito":
            self.toggle_incognito()

    # Turns the tab incognito while it has no chat, as its icon does in an empty tab, or back, which saves the chat it has.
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

    # A message is sent with the attachments waiting for it, and needs no text if it has some.
    @PySide6.QtCore.Slot(str)
    def submit(self, text):
        text = text.strip()
        if not text and not self._pending:
            return
        attachments, self._pending = self._pending, []
        if attachments:
            self.attachments_changed.emit()
        if text:
            self._history.add(text)
        self._queue.append((text, attachments, self._blocks.rowCount()))
        self._append(text, "", -2, attachments)
        if self._replying is None and self._compacting is None:
            self._ask_next()

    # Attaches files to the next message, like those dropped on the tab or picked, saying why for any that can't be.
    @PySide6.QtCore.Slot(list)
    def attach(self, urls):
        for url in urls:
            url = PySide6.QtCore.QUrl(url)
            if not url.isLocalFile():
                self.notice(f"Only files on this computer can be attached, not {url.toString()}", True)
            elif (error := self._attach_file(pathlib.Path(url.toLocalFile()))) is not None:
                self.notice(error, True)

    # Takes a paste that isn't text: files copied, as from a file manager, or an image, like a screenshot. Gives whether
    # it did, so text is pasted as it is.
    @PySide6.QtCore.Slot(result=bool)
    def paste(self):
        copied = PySide6.QtGui.QGuiApplication.clipboard().mimeData()
        files = [url for url in copied.urls() if url.isLocalFile()] if copied.hasUrls() else []
        if files:
            self.attach(files)
            return True
        if not copied.hasImage() or copied.hasText():
            return False
        encoded = PySide6.QtCore.QByteArray()
        output = PySide6.QtCore.QBuffer(encoded)
        output.open(PySide6.QtCore.QIODevice.OpenModeFlag.WriteOnly)
        PySide6.QtGui.QImage(copied.imageData()).save(output, "PNG")
        try:
            self._add_attachment("Pasted image.png", bytes(encoded.data()))
        except ai.attachments.AttachmentError as error:
            self.notice(str(error), True)
        return True

    # Takes an attachment off the next message.
    @PySide6.QtCore.Slot(int)
    def detach(self, index):
        if 0 <= index < len(self._pending):
            del self._pending[index]
            self.attachments_changed.emit()

    # Esc takes back the message whose reply is coming, stopping it, and puts it back in the input to change and send
    # again, with the messages waiting after it. While the chat is compacted instead, it stops that.
    @PySide6.QtCore.Slot()
    def escape(self):
        if self._replying is not None:
            self._rewind(self._replying - 1)
        else:
            self._refill(self._stop())

    # The stop button stops a reply, keeping what came of it, and puts the messages waiting for it back in the input. It
    # gives whether a reply or compacting was going.
    @PySide6.QtCore.Slot(result=bool)
    def kill(self):
        busy = self.busy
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
        elif name == "fork" and (error := self._fork(index)) is not None:
            self.notice(error, True)

    # The chat's own meta-commands, which act at its end, like the buttons on its last reply. Gives whether it could.
    def command(self, name, argument):
        last = len(self._turns) - 1
        if name in ("retry", "rewind", "fork", "export") and not self._turns:
            return False
        elif name == "retry":
            self._retry(last)
        elif name == "rewind":
            self._rewind(last - 1)
        # A fork has only replies that have come, so not one that's still coming.
        elif name == "fork" and self._replying == 0:
            return False
        elif name == "fork":
            return self._fork(last if self._replying is None else self._replying - 1) is None
        elif name == "export":
            if argument:
                path = pathlib.Path.home() / pathlib.Path(argument).expanduser()
            else:
                # In Documents, named for the chat, without overwriting another file.
                folder = pathlib.Path.home() / "Documents"
                folder = folder if folder.is_dir() else pathlib.Path.home()
                stem = re.sub(r'[/\\:*?"<>|]', "-", self.name).strip(". ") or "Chat"
                path = folder / f"{stem}.md"
                number = 2
                while path.exists():
                    path = folder / f"{stem} ({number}).md"
                    number += 1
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
                path.write_text("\n".join(lines) + "\n")
            except OSError:
                return False
        elif name == "compact":
            # Not while a reply comes, nor with nothing new.
            busy = self._replying is not None or self._compacting is not None
            if busy or len(self._turns) <= (self._summary["turns"] if self._summary else 0):
                return False
            # It shows as the divider while it's compacted.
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
            # A chat it has stays saved, as with /clear.
            if self._turns:
                self.clear()
            self.toggle_incognito()
        elif name == "pin" and self._incognito:
            return False
        # Its tab shows that it's pinned, so it says nothing. A chat that isn't saved, as while it's empty, is pinned
        # once it is.
        elif name == "pin" and self._turns:
            self._chats.act("unpin" if self.pinned else "pin", self.target.toString())
        elif name == "pin":
            self._pin = not self._pin
            self.badges_changed.emit()
        # Opens the chat named so, or else the only one with every word, as picking it from the list would; or, if
        # several have them, the list searched for them.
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
            return self._attach_file(pathlib.Path.home() / pathlib.Path(argument).expanduser()) is None
        elif name == "attach":
            self.pick_files.emit()
        return True

    # Shows what went wrong outside of a meta-command, which says nothing, like a dropped file that can't be attached.
    def notice(self, text, failed):
        self._append("", notice_html(text), int(failed))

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
                "attachments": chips(attachments),
            }
        )

    # Attaches the file at path to the next message, or gives why it can't.
    def _attach_file(self, path):
        try:
            if path.stat().st_size > ai.attachments.FILE_LIMIT:
                raise ai.attachments.AttachmentError(f"{path.name} is too big to attach.")
            self._add_attachment(path.name, path.read_bytes())
        except OSError as error:
            return f"Couldn't read {path.name}: {error.strerror}"
        except ai.attachments.AttachmentError as error:
            return str(error)
        return None

    def _add_attachment(self, name, data):
        kind, data = ai.attachments.prepare(name, data)
        self._pending.append({"name": name, "type": kind, "id": self._chats.hold(data, kind)})
        self.attachments_changed.emit()

    # Puts attachments back for the next message, as when the message they were sent with is taken back. Their data is
    # held, so they outlast their chat being deleted, as when it's rewound to nothing.
    def _take_back(self, attachments):
        kept = []
        for attachment in attachments:
            data = self._chats.attachment(attachment["id"])
            if data is not None:
                self._chats.hold(data, attachment["type"])
                kept.append(attachment)
        if kept:
            self._pending = [*kept, *self._pending]
            self.attachments_changed.emit()

    # A new chat in the tab; the one it had stays saved, unless the tab is incognito.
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
        # Whether it's pinned while it isn't saved, as while it's empty; once saved, the saved chats know.
        self._pin = False
        chat = chat or kept or {"name": "", "turns": []}
        self._name = chat["name"] if chat.get("renamed") else None
        self._title = chat.get("title")
        self._divider_row = None
        self._instructions = chat.get("instructions")
        summary = chat.get("summary")
        self._summary = summary if isinstance(summary, dict) and summary.get("text") else None
        # How many turns it had when compacting it last failed, so it isn't tried again before another.
        self._failed_compacting = None
        self._saved_choice = None
        self._choice.restore(chat.get("choice") or {})
        self._assistant_choice.restore(chat.get("assistant_choice") or {})
        self._saved_choice = (self._choice.picked, self._assistant_choice.picked)
        self._search = bool(chat.get("search", self._search))
        self.search_changed.emit()
        empty = {
            "message": "",
            "reply": "",
            "error": None,
            "duration": "",
            "model": "",
            "tokens": 0,
            "searches": [],
            "attachments": [],
            "truncated": False,
        }
        self._turns = [empty | turn for turn in chat["turns"] if isinstance(turn, dict)]
        for turn in self._turns:
            # Searches were once only counted.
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
                    "attachments": chips(turn["attachments"]),
                }
            )
        # A chat saved before totals were counts its replies'.
        saved = chat.get("tokens")
        saved = saved if isinstance(saved, int) else sum(turn["tokens"] for turn in self._turns)
        self._tokens_before = saved - self._spent()
        self.name_changed.emit()
        self.target_changed.emit()
        self._show_usage()

    # Asks for the reply to the first message waiting, which becomes a turn; but first compacts the chat, if it has
    # grown too long.
    def _ask_next(self):
        start = self._summary["turns"] if self._summary else 0
        tokens = next((turn["tokens"] for turn in reversed(self._turns) if turn["tokens"]), 0)
        limit = COMPACT_AT * (self._choice.context() or CONTEXT)
        grown = len(self._turns) > start and tokens >= limit
        if self._providers.auto_compact and grown and len(self._turns) != self._failed_compacting:
            self._compact()
            return
        message, attachments, row = self._queue.pop(0)
        self._turns.append(
            {
                "message": message,
                "reply": "",
                "error": CUT_OFF,
                "duration": "",
                "model": "",
                "tokens": 0,
                "searches": [],
                "attachments": attachments,
                "truncated": False,
            }
        )
        self._rows.append(row)
        self._blocks.update(row, "command_actions", MESSAGE_BUTTONS)
        self._blocks.update(row, "divider", self._divider(len(self._turns) - 1))
        self._ask(len(self._turns) - 1)

    # Asks for the reply to the turn at index, in place of any it had.
    def _ask(self, index):
        turn = self._turns[index]
        turn.update(reply="", error=CUT_OFF, duration="", model="", tokens=0, searches=[], truncated=False)
        if self._summary and index < self._summary["turns"]:
            self._forget_summary()
        self._replying = index
        self._reply = ""
        self._searching = False
        self._unshown = False
        self._asked = time.monotonic()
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
        # The turns before it whose replies came, but for those compacted, which the instructions give the summary of,
        # and its message.
        instructions = self._instructions or INSTRUCTIONS
        start = 0
        if self._summary:
            instructions += f"\n\nThe chat so far was compacted to this summary:\n\n{self._summary['text']}"
            start = self._summary["turns"]

        # A message with the data of its attachments, but for any that are gone.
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
        self._show_soon()

    # Shows the coming reply as it is now, or soon, if it was shown only just now.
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
            # Converting takes longer as the reply grows, so it waits five times as long before the next.
            self._show_timer.start(max(50, round((time.perf_counter() - start) * 5000)))

    # An answer's tokens come just before it does.
    def _take_tokens(self, count):
        if self._replying is not None:
            self._turns[self._replying]["tokens"] += count

    # A search shows in the reply where it was made, while it's made and after.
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

    # A reply is told it stopped at its length limit just before it ends, which shows it.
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
        index = self._replying
        self._replying = None
        self._show_timer.stop()
        self._clock_timer.stop()
        turn = self._turns[index]
        took = gui.response_blocks.duration(time.monotonic() - self._asked)
        turn.update(reply=reply, error=error, duration=took, model="" if error else self._choice.model)
        # The reply it ends with lacks the space it came with at its start, so its searches move up as much.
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

    # Stops the coming reply, keeping what came of it, or the compacting. The messages waiting are taken back, and given.
    def _stop(self):
        waiting = self._unqueue()
        if self._compacting is not None:
            self._compactor.cancel()
            self._end_compacting("It was stopped.", 1)
        if self._replying is not None:
            self._llm.cancel()
            reply = self._reply.strip()
            self._end(reply, None if reply else "It was stopped before it replied.")
        return waiting

    # Takes the messages waiting to be sent out of the queue, with their blocks, and gives them, as Up does in the input
    # before it steps into the history.
    def _unqueue(self):
        waiting = [message for message, _, _ in self._queue]
        if self._queue:
            self._take_back([attachment for _, attachments, _ in self._queue for attachment in attachments])
            # They come after every turn, so only what came after them, like notices, moves up.
            rows = {row for _, _, row in self._queue}
            self._queue = []
            self._blocks.keep([row for row in range(self._blocks.rowCount()) if row not in rows])
        return waiting

    # Asks the assistant to summarize the turns since the last summary, with that summary. Row is the block of the
    # /compact that asked, if one did, which shows it's compacted; or else the message waiting for it does, above it.
    def _compact(self, row=None):
        start = self._summary["turns"] if self._summary else 0
        parts = [f"The summary so far:\n\n{self._summary['text']}"] if self._summary else []
        for turn in self._turns[start:]:
            if not turn["error"] and turn["reply"]:
                parts += [f"The user:\n\n{self._said(turn)}", f"The reply:\n\n{turn['reply']}"]
        self._compacting = (len(self._turns), row)
        if row is not None or self._queue:
            self._blocks.update(self._queue[0][2] if row is None else row, "divider", COMPACTING)
        self.busy_changed.emit()
        self._compactor.ask([{"role": "user", "content": "\n\n---\n\n".join(parts)}])

    def _take_summary(self, summary):
        count = self._compacting[0]
        self._summary = {"text": summary, "turns": count}
        self._divider_row = None
        if count < len(self._rows):
            self._blocks.update(self._rows[count], "divider", DIVIDER)
        self._end_compacting("", 0)
        self._save()
        if self._queue and self._replying is None:
            self._ask_next()

    def _fail_compacting(self, error):
        self._failed_compacting = self._compacting[0]
        self._end_compacting(f"Couldn't compact the chat: {error}", 1)
        if self._queue and self._replying is None:
            self._ask_next()

    # Shows how compacting ended. The block of the /compact that asked becomes the divider once it's done, or else shows
    # why it isn't. One that came by itself says only if it failed, since the message waiting shows the divider.
    def _end_compacting(self, text, status):
        row = self._compacting[1]
        self._compacting = None
        if row is not None and status == 0:
            self._blocks.update(row, "status", 0)
            self._blocks.update(row, "divider", DIVIDER)
            self._divider_row = row
        elif row is not None:
            self._blocks.update(row, "divider", "")
            self._blocks.update(row, "output", notice_html(text))
            self._blocks.update(row, "status", status)
        elif status:
            self.notice(text, True)
        self.busy_changed.emit()

    # A summary no longer stands once a turn it covers is asked again or dropped.
    def _forget_summary(self):
        covered = self._summary["turns"]
        self._summary = None
        if covered < len(self._rows):
            self._blocks.update(self._rows[covered], "divider", "")
        if self._divider_row is not None and self._divider_row < self._blocks.rowCount():
            self._blocks.update(self._divider_row, "divider", "")
        self._divider_row = None

    # Unless a /compact shows the divider already.
    def _divider(self, index):
        return DIVIDER if self._summary and 0 < index == self._summary["turns"] and self._divider_row is None else ""

    def _take_title(self, title):
        title = " ".join(title.split()).strip("\"'.").strip()
        if title and self._turns:
            self._title = title[:60]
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

    # A message as the assistant is told it, which can't see its attachments, but is told their names.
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
        # Taken back before the chat is saved without them, which deletes those no saved chat has.
        self._take_back(self._turns[index + 1]["attachments"])
        self._drop(index + 1)
        self._show_buttons()
        self._save()
        self._refill([message, *waiting])

    # A copy of the chat up to the turn at index, saved and opened in a new tab; or else gives why it couldn't be saved.
    def _fork(self, index):
        turns = self._turns[: index + 1]
        # It counts only the tokens of the replies it has.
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

    # Keeps only the first count turns, and only what showed before the next, like a notice.
    def _drop(self, count):
        if self._summary and count < self._summary["turns"]:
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
            "tokens": self._tokens_before + self._spent(),
            "search": self._search,
            "summary": self._summary if self._summary and self._summary["turns"] <= len(turns) else None,
            "turns": [dict(turn) for turn in turns],
        }

    # Once it has no turns, as after rewinding its first, it's no longer saved, but a new message saves it again.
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
        return [BUTTONS[name] for name in names]

    # Each turn's buttons, which change as turns come and go, like rewind, which only replies before the last have.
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

    # A reply's Markdown as rich text in the theme's colors. Its code is in the block's own font, not the system's
    # monospace one, and on the surface color; long lines of code wrap, like the rest. Its searches show in muted lines
    # of their own where they were made, the last as still being made while it's searching. One that was truncated
    # says so in a muted line at its end. Its LaTeX is typeset as math.
    def _render(self, markdown, searches=(), searching=False, truncated=False):
        # Each search's place is marked by a paragraph of its own, which its line then takes the place of. They're put
        # in from the last, so the places of those before stay where they are.
        lines = {}
        length = len(markdown)
        for number in reversed(range(len(searches))):
            query = searches[number]["query"]
            if searching and number == len(searches) - 1:
                text = f"Searching “{query}”…" if query else "Searching the web…"
            else:
                text = f"Searched “{query}”" if query else "Searched the web"
            mark = f"{number}"
            lines[mark] = f"{SEARCH_ICON} {text}"
            at = min(searches[number]["at"], length)
            markdown = f"{markdown[:at]}\n\n{mark}\n\n{markdown[at:]}"
        markdown, maths = gui.latex.take(markdown)
        document = PySide6.QtGui.QTextDocument()
        document.setMarkdown(markdown)
        surface = self._theme.color("surface")
        blocks = []
        fragments = []
        marked = []
        block = document.begin()
        while block.isValid():
            if block.text() in lines:
                marked.append((block.position(), len(block.text()), lines[block.text()]))
            style = block.blockFormat()
            if style.nonBreakableLines():
                style.setNonBreakableLines(False)
                style.setBackground(surface)
                blocks.append((block.position(), style))
            for item in block:
                fragment = item.fragment()
                style = fragment.charFormat()
                if style.fontFixedPitch() or style.fontFamilies() == ["monospace"]:
                    style.clearProperty(PySide6.QtGui.QTextFormat.Property.FontFamilies)
                    if style.fontFixedPitch():
                        style.setBackground(surface)
                    fragments.append((fragment.position(), fragment.length(), style))
                elif style.isAnchor():
                    style.setForeground(self._theme.color("accent"))
                    fragments.append((fragment.position(), fragment.length(), style))
            block = block.next()
        cursor = PySide6.QtGui.QTextCursor(document)
        for position, style in blocks:
            cursor.setPosition(position)
            cursor.setBlockFormat(style)
        for position, length, style in fragments:
            cursor.setPosition(position)
            cursor.setPosition(position + length, PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(style)
        gui.code.highlight(document, self._theme)
        for frame in document.rootFrame().childFrames():
            if isinstance(frame, PySide6.QtGui.QTextTable):
                style = frame.format()
                style.setBorderBrush(self._theme.color("border"))
                frame.setFormat(style)
        muted = PySide6.QtGui.QTextCharFormat()
        muted.setForeground(self._theme.color("muted"))
        for position, size, line in reversed(marked):
            cursor.setPosition(position)
            cursor.setPosition(position + size, PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(line, muted)
        # It's a paragraph of its own, though the reply may have stopped partway through a list or a piece of code. The
        # empty line a table ends with is taken for it.
        if truncated:
            paragraph = PySide6.QtGui.QTextDocument()
            paragraph.setMarkdown(TRUNCATED)
            style = paragraph.begin().blockFormat()
            cursor.movePosition(PySide6.QtGui.QTextCursor.MoveOperation.End)
            if cursor.block().text():
                cursor.insertBlock(style, muted)
            else:
                cursor.setBlockFormat(style)
            cursor.insertText(TRUNCATED, muted)
        # The document's own font, which the block's replaces.
        text = gui.latex.to_html(document, maths, self._fonts.font, self._theme.color("text"))
        return re.sub(r'<body style="[^"]*">', "<body>", text, count=1)

    # The tokens used since the tab opened, by the model and the assistant.
    def _spent(self):
        return self._llm.tokens + self._namer.tokens + self._compactor.tokens

    def _show_usage(self):
        self._status.right.show(
            gui.status.usage(
                self._choice.model,
                self._choice.effort_used(),
                self._tokens_before + self._spent(),
                self._assistant_choice.summary,
            )
        )


# The chat's status bar: the saved chats on the left, to open one, and the model on the right.
class Status(PySide6.QtCore.QObject):
    chats_changed = PySide6.QtCore.Signal()

    def __init__(self, session, chats, parent=None):
        super().__init__(parent)
        self._session = session
        self._chats = chats
        self._left = gui.status.Segments(self)
        self._right = gui.status.Segments(self)

        # Codicons' comment-discussion; eye-closed while the tab is incognito; and globe while its replies can search
        # the web, muted while the model picked can't.
        def show_left():
            can_search = session.choice.can_search()
            search = [gui.status.segment("\ueb01", "", "accent" if can_search else "muted")] if session.search else []
            incognito = [gui.status.segment(INCOGNITO_ICON, "", "purple")] if session.incognito else []
            self._left.show([gui.status.segment("", "Chats", "muted", "chats"), *incognito, *search])

        show_left()
        session.incognito_changed.connect(show_left)
        session.search_changed.connect(show_left)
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

    # The saved chats found by the query, as Chats finds them, with the tab's own marked current.
    @PySide6.QtCore.Slot(str, result=list)
    def find(self, query):
        mine = self._session.target.toString()
        rows = [row | {"current": row.get("target") == mine} for row in self._chats.find(query)]
        return rows or [gui.status.popup_row("note", "No chats are saved yet.", style="muted")]
