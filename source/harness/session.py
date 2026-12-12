import base64
import contextlib
import os
import pathlib
import shutil
import time

import PySide6.QtCore
import PySide6.QtQuick

import ai.attachments
import ai.compaction
import ai.llm
import gui.history
import gui.markdown
import gui.response_blocks
import gui.saved
import gui.status
import harness.agent
import harness.artifacts
import harness.calls
import harness.commands
import harness.conversation
import harness.diffs
import harness.files
import harness.includes
import harness.memories
import harness.prompts
import harness.queue
import harness.review
import harness.sandbox
import harness.sessions
import harness.status
import harness.subagents
import harness.tools
import harness.transcript
import harness.view
import shell.ssh

# The harness's own meta-commands, besides those every app has.
COMMANDS = {
    "retry": ("/retry", "Ask again for the last reply"),
    "rewind": ("/rewind", "Take back your last message to change it"),
    "resume": ("/resume [words]", "Pick a saved session of this folder to open, or open the one with these words"),
    "attach": ("/attach [file]", "Attach a file to your next message, or pick files to attach"),
    "fork": ("/fork", "Open a copy of the session in a new tab"),
    "compact": ("/compact", "Summarize the session so far, so less of it is sent"),
    "export": ("/export [file]", "Save the session as Markdown"),
    "btw": ("/btw <question>", "Ask a quick side question about the session, which isn't kept in it"),
    "search": ("/search", "Turn web search on or off in the tab"),
    "confine": ("/confine", "Let the agent's file tools reach files outside the folder, or confine them to it again"),
    "add-dir": ("/add-dir [folder]", "Let the agent work in another folder too, or pick one to add"),
    "sandbox": ("/sandbox", "Turn the sandbox for the agent's commands off or on in the tab"),
    "pin": ("/pin", "Pin the session, or unpin it"),
    "git": ("/git", "Open what the session changed in your diff app"),
}
# How much the agent may do without asking, in the order Switch mode cycles through. Chat only reads, and Dangerous
# never asks.
MODES = {
    "auto": {"name": "Auto", "style": "yellow"},
    "ask": {"name": "Ask", "style": "green"},
    "chat": {"name": "Chat", "style": "blue"},
    "dangerous": {"name": "Dangerous", "style": "red"},
}


# The harness's defaults. The mode new tabs start in is set only in the settings file. Which model checks commands is
# set on the AI page. problem is why commands can't be sandboxed, or "".
class Defaults(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings

    @PySide6.QtCore.Property(str, notify=changed)
    def permissions(self):
        mode = self._settings.get("harness.permissions", "auto")
        return mode if mode in MODES else "auto"

    # Which of a tab's models checks commands in Auto mode: assistant or main.
    @PySide6.QtCore.Property(str, notify=changed)
    def checker(self):
        return "main" if self._settings.get("harness.checker") == "main" else "assistant"

    @PySide6.QtCore.Slot(str)
    def set_checker(self, model):
        self._settings.set("harness.checker", model)
        self.changed.emit()

    @PySide6.QtCore.Property(str, constant=True)
    def problem(self):
        return harness.sandbox.available() or ""


# A tab's agent, which works through its conversation's turns.
class Session(PySide6.QtCore.QObject):
    ended = PySide6.QtCore.Signal()
    fill = PySide6.QtCore.Signal(str)
    open = PySide6.QtCore.Signal(PySide6.QtCore.QUrl)
    popup = PySide6.QtCore.Signal(str, str)
    question = PySide6.QtCore.Signal(object)
    attachments_changed = PySide6.QtCore.Signal()
    # Asks the tab to let the user pick files to attach, as /attach with no file does.
    pick_files = PySide6.QtCore.Signal()
    # Asks the tab to let the user pick a folder, as /add-dir with no folder does. The argument is the dialog's title.
    pick_folder = PySide6.QtCore.Signal(str)
    busy_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    target_changed = PySide6.QtCore.Signal()
    mode_changed = PySide6.QtCore.Signal()
    subagents_changed = PySide6.QtCore.Signal()
    # A call started or stopped waiting to be allowed.
    waiting_changed = PySide6.QtCore.Signal()
    # A call started waiting to be allowed, in this session or one of its subagents. The argument is that session.
    needs_you = PySide6.QtCore.Signal(PySide6.QtCore.QObject)
    finished = PySide6.QtCore.Signal(int)
    search_changed = PySide6.QtCore.Signal()
    outside_changed = PySide6.QtCore.Signal()
    sandbox_changed = PySide6.QtCore.Signal()
    folders_changed = PySide6.QtCore.Signal()
    badges_changed = PySide6.QtCore.Signal()
    btw_changed = PySide6.QtCore.Signal()

    # subagent is the dict _new_subagent makes. A subagent isn't saved, and its tab has no input. host is a connected
    # shell.ssh.Host, for a workspace on another machine.
    def __init__(
        self, sessions, workspace, path, settings, theme, fonts, accounts, parent=None, subagent=None, host=None
    ):
        super().__init__(parent)
        self._subagent = subagent
        self.kept = subagent is not None
        self._sessions = sessions
        self._host = subagent["host"] if subagent else host
        self._workspace = pathlib.Path(workspace) if self._host else pathlib.Path(workspace).resolve()
        # The settings.toml in the workspace's own folder overrides the shared settings. A subagent uses its parent's.
        if not subagent:
            settings = settings.with_overrides(harness.sessions.workspace_folder(self.key) / "settings.toml")
        self._settings = settings
        self._theme = theme
        self._fonts = fonts
        # Set by _open: the scratchpad, the artifacts folder, the file the session is or will be saved in, and the
        # session's folder.
        self._scratch = None
        self._artifacts = None
        self._own_path = None
        self._folder = None
        # The workspace's memories, kept on this machine even for a workspace on another. _remembered is what the agent
        # is told of them, read once when the session first asks the agent, or None before that.
        self._memories = harness.sessions.memories(self.key)
        self._remembered = None
        if self._host is None:
            self._policy = harness.sandbox.policy(self._workspace, settings)
            self._files = harness.files.local(self._policy)
        else:
            self._policy = harness.sandbox.remote(self._workspace, self._host.home, settings)
            self._files = harness.files.RemoteFiles(self._policy, self._host)
        self._mode = subagent["mode"] if subagent else Defaults(settings).permissions
        self._conversation = harness.conversation.Conversation()
        self._view = harness.view.View(
            self._conversation,
            self._files,
            theme,
            fonts,
            lambda: self._queue.start,
            lambda step: self._commands.output(step),
            self,
        )
        self._history = gui.history.History(self, take_back=lambda: "\n\n".join(self._unqueue()))
        self._highlighter = harness.includes.Highlighter(theme, self._files, self, fonts)
        self._completer = harness.includes.Completer(self._files, self)
        # The files attached to the next message, as a turn keeps them.
        self._pending = ai.attachments.Pending(
            lambda name, kind, data: {"name": name, "type": kind, "data": base64.b64encode(data).decode()}, self
        )
        self._pending.changed.connect(self.attachments_changed)
        self._pending.failed.connect(lambda error: self.notice(error, True))
        self._choice = subagent["choice"] if subagent else accounts.tab_choice(self, settings=settings)
        self._assistant_choice = (
            subagent["assistant"] if subagent else accounts.tab_choice(self, assistant=True, settings=settings)
        )
        self._tools = [
            *harness.tools.TOOLS,
            *harness.memories.TOOLS,
            harness.artifacts.TOOL,
            *([] if subagent else [harness.tools.TASK]),
        ]
        self._agent = harness.agent.Agent(self._choice, "", self._tools, self)
        self._calls = harness.calls.Calls(
            self._checker, self._mode, self._run, self._check_request, self._working_in_background, self
        )
        self._calls.changed.connect(self._view.show)
        self._calls.waiting_changed.connect(self.waiting_changed)
        asked = False

        def ask():
            nonlocal asked
            if self._calls.asking and not asked:
                self.needs_you.emit(self)
            asked = self._calls.asking

        self._calls.waiting_changed.connect(ask)
        self._calls.done.connect(self._give)
        self._subagents = harness.subagents.Subagents(self._new_subagent, self)
        self._subagents.changed.connect(self.subagents_changed)
        self._subagents.finished.connect(self._calls.finish)
        self._subagents.ended.connect(self._view.show)
        self._subagents.ended.connect(lambda step: self._save())
        self._subagents.told.connect(self._tell)
        self._agent.streamed.connect(self._take_piece)
        self._agent.answered.connect(self._take_answer)
        self._agent.called.connect(self._take_calls)
        self._agent.finished.connect(lambda: self._end(None))
        self._agent.failed.connect(self._end)
        self._agent.searched.connect(self._take_search)
        self._agent.truncated.connect(self._conversation.truncate)
        self._agent.spent.connect(self._conversation.spend)
        self._namer = ai.llm.LLM(self._assistant_choice, harness.prompts.NAMING, self)
        self._namer.answered.connect(self._take_title)
        self._commands = harness.commands.Commands(
            self._workspace,
            self._host,
            self._policy,
            theme,
            self._assistant_choice,
            harness.sessions.workspace_folder(self.key),
            self,
        )
        self._commands.printed.connect(self._view.show_soon)
        self._commands.finished.connect(self._calls.finish)
        self._commands.ended.connect(self._view.show)
        self._commands.applied.connect(self._save_applied)
        self._commands.told.connect(self._tell)
        self._queue = harness.queue.Queue(
            self._view.blocks,
            self._assistant_choice,
            lambda: self._conversation.turn,
            self,
        )
        self._compactor = ai.compaction.Compactor(
            self._choice, self._assistant_choice, accounts, harness.prompts.SUMMARIZING, self
        )
        self._compactor.finished.connect(self._take_summary)
        self._compactor.failed.connect(self._fail_compacting)
        # /btw questions go to the tab's model with the agent's instructions and tools, so the provider's cache of the
        # conversation is used. _btw is the last question and its answer so far, as {question, answer, asking, failed},
        # and is never part of the session.
        self._btw = None
        self._btw_answerer = ai.llm.LLM(self._choice, "", self, cache=True)
        self._btw_answerer.streamed.connect(lambda piece: self._show_btw(answer=self._btw["answer"] + piece))
        self._btw_answerer.answered.connect(lambda answer: self._show_btw(answer=answer, asking=False))
        self._btw_answerer.failed.connect(lambda error: self._show_btw(answer=error, asking=False, failed=True))
        models = [
            self._agent,
            self._namer,
            self._commands.labeler,
            self._queue.judge,
            self._calls.checker,
            self._compactor,
            self._btw_answerer,
        ]
        self._usage = ai.llm.Usage(models, self)
        self._usage.changed.connect(self._show_usage)
        self._accounts = accounts
        # The index of the turn whose message waits for the compacting to end, or None.
        self._waiting = None
        self._choice.changed.connect(self._show_usage)
        self._assistant_choice.changed.connect(self._show_usage)
        # When the turn being worked on was asked.
        self._asked = 0.0
        # How many messages the agent was started with. The turn's own messages follow them.
        self._started_with = 0
        # The harness's notes waiting to go to the agent, each {text, included}.
        self._notes = []
        theme.changed.connect(self.btw_changed)
        fonts.changed.connect(self.btw_changed)
        self._deleted = False
        sessions.deleted.connect(self._follow_deletion)
        # Whether the agent can search the web, which /search turns on or off. It's saved with the session, and kept
        # when the tab starts a new one.
        self._search = accounts.search
        # Whether the file tools reach files outside the workspace too, which /confine turns on or off. It's saved with
        # the session; a new one starts without it.
        self._outside = False
        # The folders /add-dir added, which commands and the file tools reach like the workspace. They're saved with the
        # session, and a new session starts without them.
        self._added = []
        # The worktree where /git shows the session's changes to stage, while it's open.
        self._review = harness.review.Review(self)
        # Whether to pin the session once it's saved, as when /pin comes before the first message.
        self._pin = False
        sessions.changed.connect(self.badges_changed)
        self.target_changed.connect(self.badges_changed)
        self._status = harness.status.Status(self, sessions, self._commands, self._subagents, self)
        self._open(path)
        if subagent:
            self._name = subagent["name"]
            self._reach(subagent.get("outside", False))
            self._commands.unsandboxed = subagent.get("unsandboxed", False)
            if self._host is None:
                self._add_folders(subagent.get("added", []))
            harness.subagents.SUBAGENTS[subagent["key"]] = self
        else:
            sessions.visit(self.key)

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def blocks(self):
        return self._view.blocks

    # Completes @ with the workspace's files and folders.
    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def completion(self):
        return self._completer

    # The files attached to the next message, as chips.
    @PySide6.QtCore.Property(list, notify=attachments_changed)
    def attachments(self):
        return ai.attachments.chips(self._pending.items)

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def history(self):
        return self._history

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def status(self):
        return self._status

    # How much the agent may do without asking, which the input box shows.
    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode(self):
        return MODES[self._mode]["name"]

    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode_style(self):
        return MODES[self._mode]["style"]

    @PySide6.QtCore.Slot()
    def toggle_mode(self):
        modes = list(MODES)
        self.set_permissions(modes[(modes.index(self._mode) + 1) % len(modes)])

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def choice(self):
        return self._choice

    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def assistant_choice(self):
        return self._assistant_choice

    # Whether the input box shows the button that stops the agent.
    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def stoppable(self):
        return self.busy and not self._subagent

    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def busy(self):
        return self._conversation.replying is not None or self._compactor.running

    @PySide6.QtCore.Property(bool, constant=True)
    def prose(self):
        return True

    @PySide6.QtCore.Property(str, notify=name_changed)
    def name(self):
        if self._name is not None:
            return self._name
        if self._title:
            return self._title
        if not self._conversation.turns:
            return self._workspace.name or str(self._workspace)
        first = " ".join(self._conversation.turns[0]["message"].split())
        return first if len(first) <= 30 else first[:29].rstrip() + "…"

    @PySide6.QtCore.Property(bool, notify=search_changed)
    def search(self):
        return self._search

    @property
    def outside(self):
        return self._outside

    @property
    def unsandboxed(self):
        return self._commands.unsandboxed

    @property
    def added(self):
        return list(self._added)

    # The /btw question asked last, and its answer so far as rich text, for its popup.
    @property
    def btw(self):
        if self._btw is None:
            return {}
        answer = self._btw["answer"] if self._btw["answer"].strip() or self._btw["asking"] else "It gave no answer."
        text = gui.markdown.render(answer, self._theme, self._fonts) if answer else ""
        return self._btw | {"text": text}

    def _show_btw(self, **changes):
        self._btw.update(changes)
        self.btw_changed.emit()

    # The /btw popup closed, so the answer, if it's still coming, isn't wanted.
    def close_btw(self):
        self._btw_answerer.cancel()

    # Sets the added folders, which the sandbox and the file tools then reach. The tab's zsh, if idle, restarts with
    # them.
    def _add_folders(self, folders):
        self._added = list(folders)
        self._policy = harness.sandbox.policy(
            self._workspace, self._settings, self._added, self._scratch, self._artifacts
        )
        self._files.policy = self._policy
        self._commands.set_policy(self._policy)
        self.folders_changed.emit()

    # Adds a folder for the agent to work in, given relative to the workspace or with ~. Returns why it can't be added,
    # or None.
    def _add_folder(self, given):
        folder = (self._workspace / pathlib.Path(given).expanduser()).resolve()
        if not folder.is_dir():
            return f"{given} isn't a folder."
        if problem := harness.sandbox.unusable(folder):
            return problem
        if folder.is_relative_to(self._workspace) or self._workspace.is_relative_to(folder):
            return f"{folder} is the workspace, or in it, or holds it."
        if any(folder.is_relative_to(other) or other.is_relative_to(folder) for other in self._added):
            return f"{folder} is added already, or in one added, or holds one."
        if harness.sessions.FOLDER.resolve().is_relative_to(folder):
            return f"{folder} holds the app's own files, so it can't be added."
        self._add_folders([*self._added, folder])
        self._save()
        return None

    @PySide6.QtCore.Slot(PySide6.QtCore.QUrl)
    def picked_folder(self, folder):
        if (problem := self._add_folder(folder.toLocalFile())) is not None:
            self.notice(problem, True)

    def remove_folder(self, folder):
        self._add_folders([added for added in self._added if str(added) != folder])
        self._save()

    def _reach(self, outside):
        self._outside = self._files.outside = outside
        self.outside_changed.emit()

    @property
    def pinned(self):
        return self._pin or (self._path is not None and self._sessions.pinned(self._path))

    # The tab shows Codicons' pinned icon while the session is pinned.
    @PySide6.QtCore.Property(list, notify=badges_changed)
    def badges(self):
        return [{"icon": "\ueba0", "style": "accent2"}] if self.pinned else []

    @PySide6.QtCore.Property(PySide6.QtCore.QUrl, notify=target_changed)
    def target(self):
        if self._subagent:
            return PySide6.QtCore.QUrl(f"subagent:{self._subagent['key']}")
        return PySide6.QtCore.QUrl.fromLocalFile(str(self._path)) if self._path else PySide6.QtCore.QUrl()

    # The workspace's name, after the host's if it's on another machine. The title bar shows it for the current tab.
    @PySide6.QtCore.Property(str, constant=True)
    def location(self):
        name = pathlib.PurePath(self._workspace).name or str(self._workspace)
        return f"{self._host.name}:{name}" if self._host is not None else name

    # A subagent's transcript has no input box.
    @PySide6.QtCore.Property(bool, constant=True)
    def read_only(self):
        return self._subagent is not None

    # Whether a call waits to be allowed, which the list of subagents on the parent's status bar shows.
    @property
    def waiting(self):
        return self._calls.asking

    @property
    def subagents(self):
        return self._subagents.all

    # For the list of subagents: the tokens used in all, and when the last message was asked, by time.monotonic.
    @property
    def tokens(self):
        return self._usage.total

    @property
    def asked(self):
        return self._asked

    # A new tab opened from this one opens the same folder.
    @PySide6.QtCore.Property(PySide6.QtCore.QUrl, constant=True)
    def new_tab_target(self):
        if self._host is not None:
            return PySide6.QtCore.QUrl(self.key)
        return PySide6.QtCore.QUrl.fromLocalFile(str(self._workspace))

    @property
    def workspace(self):
        return self._workspace

    # The files in the workspace the session changed, for its git segment; none on another machine.
    @property
    def changed_files(self):
        if self._host is not None:
            return []
        changes = self._conversation.changes()
        return sorted(
            path
            for path, change in changes.items()
            if change["before"] != change.get("after") and not os.path.isabs(path)
        )

    # What the workspace's sessions are saved under: its folder, or its shell.ssh target if it's on another machine.
    @property
    def key(self):
        if self._host is not None:
            return shell.ssh.target(self._host.arguments, self._workspace)
        return str(self._workspace)

    @property
    def permissions(self):
        return self._mode

    @property
    def problem(self):
        return self._commands.problem

    @property
    def running_commands(self):
        return [run.step for run in self._commands.running]

    def set_permissions(self, mode):
        if mode in MODES:
            self._mode = mode
            self.mode_changed.emit()
            self._commands.renew()
            self._calls.set_mode(mode)

    @PySide6.QtCore.Slot(PySide6.QtQuick.QQuickTextDocument)
    def highlight(self, document):
        self._highlighter.setDocument(document.textDocument())

    @PySide6.QtCore.Slot(int, int)
    def resize(self, columns, lines):
        self._commands.resize(columns, lines)

    @PySide6.QtCore.Slot(str)
    # Sends a message with its attached files and the files it includes with @[path], which are read now. If an include
    # can't be read, the message isn't sent: it goes back in the input, with a notice saying why.
    def submit(self, text):
        text = text.strip()
        if not text and not self._pending.items:
            return
        if text:
            self._history.add(text)
        included, problems = harness.includes.collect(self._files, text)
        if problems:
            self.notice("\n".join(problems), True)
            self.fill.emit(text)
            return
        attached = self._pending.take()
        chips = ai.attachments.chips([*attached, *included])
        # A message sent while the agent works waits in the queue. It can go to the agent at once, if the assistant
        # judges so or the user chooses.
        if self.busy:
            self._queue.add(text, attached, included, harness.view.block(text, status=-2, attachments=chips))
            return
        self._begin(text, self._view.add(harness.view.block(text, attachments=chips)), attached, included)

    # Attaches dropped or picked files to the next message, with a notice for any that can't be attached. They can be
    # anywhere, since the user picked them.
    @PySide6.QtCore.Slot(list)
    def attach(self, urls):
        self._pending.attach(urls)

    # Attaches what was pasted if it's files, like those copied in a file manager, or an image, like a screenshot.
    # Returns whether it did, so that text is pasted as usual.
    @PySide6.QtCore.Slot(result=bool)
    def paste(self):
        return self._pending.paste()

    @PySide6.QtCore.Slot(int)
    def detach(self, index):
        self._pending.detach(index)

    # Esc stops the agent, and puts the messages waiting for it back in the input.
    @PySide6.QtCore.Slot()
    def escape(self):
        self._refill(self._stop())

    # The stop button stops the agent like Esc, and returns whether it was working.
    @PySide6.QtCore.Slot(result=bool)
    def kill(self):
        busy = self.busy
        self._refill(self._stop())
        return busy

    # A block's button was clicked: on a call waiting to be allowed, or on a message, sent or waiting.
    @PySide6.QtCore.Slot(str, int)
    def act(self, name, row):
        if name == "send":
            self._queue.send(row)
        elif name in ("approve", "deny"):
            if (step := self._view.asking(row)) is not None:
                self._calls.answer(step, name == "approve")
        # A call's line was clicked. A subagent's opens its transcript, if the session still holds the subagent. Any
        # other call's details show or hide.
        elif name.startswith(("details:", "transcript:")):
            kind, _, key = name.partition(":")
            step = self._view.call_at(row, key)
            if step is not None and kind == "transcript" and step.get("subagent") in harness.subagents.SUBAGENTS:
                self.open.emit(PySide6.QtCore.QUrl(f"subagent:{step['subagent']}"))
            elif step is not None:
                self._view.toggle(step)
        elif row in self._view.rows and name == "fork":
            if (error := self._fork(self._view.rows.index(row))) is not None:
                self.notice(error, True)
        elif row in self._view.rows:
            index = self._view.rows.index(row)
            self._ask_about_changes("retry" if name == "retry" else "rewind", index)

    # The user answered a question the session asked. name is the question's, and choice is "button" or "other".
    @PySide6.QtCore.Slot(str, str)
    def answer(self, name, choice):
        action, _, index = name.partition(":")
        if index.isdigit() and int(index) < len(self._conversation.turns):
            self._go_back(action, int(index), choice == "button")

    def command(self, name, argument):
        if name in ("retry", "rewind", "fork", "export") and not self._conversation.turns:
            return False
        # A fork holds only turns that have ended, so it leaves out the one being worked on.
        if name == "fork":
            last = (
                len(self._conversation.turns) - 1
                if self._conversation.replying is None
                else self._conversation.replying - 1
            )
            return last >= 0 and self._fork(last) is None
        if name == "git":
            return self._show_changes()
        # A side question, asked on top of everything the agent has been told and has done, even while it works, and
        # answered in a popup. An answer's calls need results before another message, so calls still running get a
        # result that says so.
        if name == "btw":
            if not argument:
                return False
            if self._conversation.replying is None:
                told, messages = self._context(len(self._conversation.turns))
            else:
                told, messages = self._context(self._conversation.replying)[0], self._agent.messages
                if messages and messages[-1]["role"] == "assistant" and messages[-1].get("calls"):
                    results = [
                        {"id": call["id"], "name": call["name"], "content": "It's still running.", "failed": False}
                        for call in messages[-1]["calls"]
                    ]
                    messages.append({"role": "tool", "results": results})
            messages.append({"role": "user", "content": f"{harness.prompts.BTW}\n\n{argument}"})
            self._btw = {"question": argument, "answer": "", "asking": True, "failed": False}
            self.btw_changed.emit()
            self._btw_answerer.ask(messages, told, self._search, self._tools)
            self.popup.emit("btw", "")
            return True
        # A remote workspace has no folders to add.
        if name == "add-dir":
            if self._host is not None:
                return False
            if not argument:
                self.pick_folder.emit("Add a folder")
                return True
            return self._add_folder(argument) is None
        if name == "confine":
            self._reach(not self._outside)
            self._save()
            return True
        # Without bubblewrap, there's no sandbox to turn on.
        if name == "sandbox":
            if self._commands.problem:
                return False
            self._commands.unsandboxed = not self._commands.unsandboxed
            self.sandbox_changed.emit()
            # Setting the mode again restarts the tab's zsh to match, and asks again about calls waiting to be allowed.
            self.set_permissions(self._mode)
            self._save()
            return True
        if name == "search":
            self._search = not self._search
            self.search_changed.emit()
            self._save()
            return True
        # The tab shows the pin, so there's no notice. A session that isn't saved yet, like an empty one, is pinned once
        # it's saved.
        if name == "pin" and self._path is not None:
            self._sessions.act("unpin" if self.pinned else "pin", self.target.toString())
            return True
        if name == "pin":
            self._pin = not self._pin
            self.badges_changed.emit()
            return True
        if name == "export":
            return self._export(argument)
        if name == "compact":
            if self.busy or len(self._conversation.turns) <= self._compactor.covered:
                return False
            self._compact(len(self._conversation.turns), asked=True)
            return True
        if name in ("retry", "rewind"):
            self._ask_about_changes(name, len(self._conversation.turns) - 1)
        elif name == "resume" and argument:
            rows = [row for row in self._sessions.find(self.key, argument) if row.get("target")]
            if len(rows) == 1:
                self.open.emit(PySide6.QtCore.QUrl(rows[0]["target"]))
            elif rows:
                self.popup.emit("sessions", argument)
            else:
                return False
        elif name == "resume":
            self.popup.emit("sessions", "")
        # The file is given relative to the workspace, or with ~. This works only for a workspace on this machine.
        elif name == "attach" and argument:
            if self._host is not None:
                return False
            return self._pending.add_file(self._workspace / pathlib.Path(argument).expanduser()) is None
        elif name == "attach":
            self.pick_files.emit()
        return True

    def notice(self, text, failed):
        self._view.notice(text, failed)

    # Starts a new session in the tab, in the same folder. The old one stays saved.
    def clear(self):
        waiting = self._stop()
        self._commands.end_backgrounds()
        self._subagents.close()
        self._open(None)
        self._refill(waiting)

    def last_output(self):
        return self._conversation.last_output()

    def rename(self, name):
        self._name = name
        self._save()

    def close(self):
        self._stop()
        self._commands.close()
        self._subagents.close()
        self._review.close()

    def _open(self, path):
        saved = self._sessions.load(path) if path is not None else None
        self._path = path if saved is not None else None
        # The session's folder is where it's saved, or will be. It holds the scratchpad and the commands' pending
        # changes, and nothing is made in it until the agent works. Nothing in it is deleted except with the session. A
        # subagent's folder is inside its parent's, and it shares the parent's scratchpad. There's no scratchpad without
        # the sandbox, or on another machine.
        self._own_path = None if self._subagent else self._path or self._sessions.new_path(self.key)
        if self._subagent:
            self._folder = self._subagent["folder"] / "subagents" / self._subagent["key"]
        else:
            self._folder = self._own_path.parent
        self._commands.keep_pending_in(self._folder / "pending")
        self._scratch = None
        if self._subagent:
            self._scratch = self._subagent.get("scratch")
        elif self._host is None and harness.sandbox.available() is None:
            self._scratch = harness.sessions.scratchpad(self._own_path).resolve()
        # Artifacts are kept on this machine even for a workspace on another, since they open in this machine's browser.
        if self._subagent:
            self._artifacts = self._subagent.get("artifacts")
        else:
            self._artifacts = harness.sessions.artifacts(self._own_path).resolve()
        # Reset so the session is given the memories as they are when it starts.
        self._remembered = None
        saved = saved or {"name": "", "turns": []}
        self._name = saved["name"] if saved.get("renamed") else None
        self._search = bool(saved.get("search", self._search))
        self.search_changed.emit()
        self._reach(bool(saved.get("outside", False)))
        self._commands.unsandboxed = bool(saved.get("unsandboxed", False))
        # The folders it added, except those that are gone or can't be worked in anymore.
        if self._host is None:
            folders = [pathlib.Path(folder) for folder in saved.get("added", []) if isinstance(folder, str)]
            self._add_folders(
                [folder for folder in folders if folder.is_dir() and not harness.sandbox.unusable(folder)]
            )
        self.sandbox_changed.emit()
        self._title = saved.get("title")
        self._choice.restore(saved.get("choice") or {})
        self._assistant_choice.restore(saved.get("assistant_choice") or {})
        self._usage.restore(saved.get("tokens") if isinstance(saved.get("tokens"), int) else 0)
        self._conversation.load(saved["turns"])
        self._compactor.restore(saved.get("summary"))
        # The agent must read files again before changing them, since not all it read before is in what it's sent now.
        # The same holds after going back or compacting.
        self._files.seen.clear()
        self._view.open(self._compactor.covered)
        self.name_changed.emit()
        self.target_changed.emit()
        self._show_usage()

    def _begin(self, text, row, attached, included, note=False):
        index = self._conversation.begin(text, attached, included, note)
        self._view.rows.append(row)
        # A session that has grown long is compacted first, and the message waits for that.
        if self._compactor.due(index, self._conversation.turns[index - 1]["context"] if index else 0):
            self._waiting = index
            self._compact(index)
        else:
            self._ask(index)

    # Starts the agent on the turn at index, making the session's scratchpad and artifacts folders first if needed.
    def _ask(self, index):
        for folder in (self._scratch, self._artifacts):
            if folder is not None and not self._subagent:
                with contextlib.suppress(OSError):
                    folder.mkdir(parents=True, exist_ok=True)
        if index < self._compactor.covered:
            self._forget_summary()
        self._conversation.start(index)
        self._asked = time.monotonic()
        self._view.start(index, self._asked)
        self.busy_changed.emit()
        self._save()
        told, messages = self._context(index)
        self._started_with = len(messages)
        self._agent.start(messages, told, self._search)
        # The user's messages still waiting can now be given to the agent.
        self._queue.offer()

    # The instructions and the messages for the turn at index. The messages are the earlier turns' and then the turn's
    # own, if it has one yet. Compacted turns are left out, since the instructions carry their summary.
    def _context(self, index):
        told = harness.prompts.instructions(self._workspace, self._host) + (
            f"\n\n{harness.prompts.CHAT}" if self._mode == "chat" else ""
        )
        if self._subagent:
            told += f"\n\n{harness.prompts.SUBAGENT}"
        if self._outside:
            told += f"\n\n{harness.prompts.OUTSIDE}"
        if not self._commands.sandboxed:
            told += f"\n\n{harness.prompts.UNSANDBOXED}"
        if self._policy.scratch is not None:
            network = "" if self._policy.scratch_network else " It can't reach the network."
            told += f"\n\n{harness.prompts.SCRATCH.format(scratch=self._policy.scratch, network=network)}"
        if self._artifacts is not None:
            if self._policy.artifacts is not None:
                reach = (
                    "The file tools and commands reach them by their paths, scratch commands too: change a page with "
                    "edit_file, and make what it shows, like images, beside it, to link by name."
                )
            else:
                reach = "Only make_artifact reaches them: change a page by making it again, with what it shows in it."
            told += f"\n\n{harness.prompts.ARTIFACTS.format(artifacts=self._artifacts, reach=reach)}"
        if self._added:
            listed = "\n".join(f"- {folder}" for folder in self._added)
            told += (
                "\n\nThese folders are added besides it, and you work in them as in it, by their absolute paths, "
                f"with the file tools and commands:\n{listed}"
            )
        # The memories are listed once, when the session starts. Saving one later then leaves the instructions as the
        # provider cached them.
        if self._remembered is None:
            self._remembered = harness.memories.search(self._memories)
        told += f"\n\n{harness.prompts.MEMORIES}\n\n{self._remembered}"
        told += self._compactor.told("session")
        return told, self._conversation.messages(self._compactor.covered, index)

    def _take_piece(self, piece):
        if (step := self._conversation.say(piece)) is not None:
            self._view.place(step)
            self._view.show_soon(step)

    def _take_search(self, query, finished):
        if (step := self._conversation.search(query, finished)) is not None:
            self._view.place(step)
            self._view.show_soon(step)

    def _take_answer(self, reply):
        if (step := self._conversation.answer(reply["content"])) is not None:
            self._view.show(step)

    def _take_calls(self, calls):
        steps = self._conversation.call(calls)
        for step in steps:
            self._view.place(step)
        if steps:
            self._calls.take(steps)

    # The model that checks commands in Auto mode: the tab's assistant, unless the AI page picks the main model. A
    # subagent uses its parent's.
    def _checker(self):
        if self._subagent:
            return self._subagent["checker"]()
        return self._choice if Defaults(self._settings).checker == "main" else self._assistant_choice

    # What the checker is asked about a command: what the user asked in the turn, what the agent said last, and the
    # command, with where it runs.
    def _check_request(self, step):
        turn = self._conversation.turn
        asked = [] if turn.get("note") else [turn["message"]]
        asked += [s["text"] for s in turn["steps"] if s["kind"] == "message" and s.get("user")]
        if not asked:
            last = next(
                (t for t in reversed(self._conversation.turns[: self._conversation.replying]) if not t.get("note")),
                None,
            )
            asked = [last["message"]] if last is not None else ["(Nothing yet.)"]
        said = harness.transcript.last_text(turn)
        arguments = step["arguments"] or {}
        where = "in the sandbox" if self._commands.sandboxed else "outside the sandbox, as the user"
        if arguments.get("background"):
            where += ", in the background" + (", writing to the folder directly" if arguments.get("direct") else "")
        parts = ["What the user asked:\n\n" + "\n\n".join(asked)]
        if said:
            parts.append(f"What the agent said last:\n\n{said[-2000:]}")
        parts.append(f"The command, which runs {where}:\n\n{str(arguments.get('command', ''))[:8000]}")
        return "\n\n".join(parts)

    # A subagent with the session's current settings. It uses the tab's model, or the assistant's if it's quick.
    def _new_subagent(self, key, name, quick):
        given = {
            "key": key,
            "name": name,
            "choice": self._assistant_choice if quick else self._choice,
            "assistant": self._assistant_choice,
            "checker": self._checker,
            "mode": self._mode,
            "outside": self._outside,
            "unsandboxed": self._commands.unsandboxed,
            "added": self._added,
            "host": self._host,
            "scratch": self._scratch,
            "artifacts": self._artifacts,
            "folder": self._folder,
        }
        subagent = Session(
            self._sessions,
            self._workspace,
            None,
            self._settings,
            self._theme,
            self._fonts,
            self._accounts,
            self,
            subagent=given,
        )
        subagent.needs_you.connect(self.needs_you)
        return subagent

    # Whether all its work is done, including what it left running in the background, which reports back.
    @property
    def settled(self):
        return not (self.busy or self._notes or self._working_in_background())

    def last_error(self):
        return self._conversation.last_error()

    # The files it changed, as {path: {before, after}}.
    def changes(self):
        return self._conversation.changes()

    def _working_in_background(self):
        return self._commands.working or self._subagents.busy

    def _give(self, results):
        if self._conversation.replying is None:
            return
        # Waiting messages marked to send now go with the results, as steps of the turn. Their blocks move up to follow
        # the calls'.
        said = []
        for item, row in self._queue.take_sent():
            self._view.sent(self._conversation.tell(item["text"], item["attached"], item["included"], True), row)
            files = harness.includes.attachments([*item["attached"], *item["included"]])
            said.append(
                {
                    "role": "user",
                    "content": f"{harness.prompts.SENT_WHILE_WORKING}\n\n{item['text']}",
                    "attachments": files,
                }
            )
        for note in self._notes:
            self._view.sent(self._conversation.tell(note["text"], [], note["included"], False), None)
            files = harness.includes.attachments(note["included"])
            said.append({"role": "user", "content": note["text"], "attachments": files})
        self._notes = []
        self._agent.give(results, said)

    def _run(self, step):
        step["state"] = "running"
        self._view.show(step)
        if step["arguments"] is None:
            self._calls.finish(step, "Its arguments weren't valid JSON.", "Its arguments weren't valid JSON.", 1)
            return
        if step["name"] == "run" and step["arguments"].get("background"):
            self._commands.run_background(step, self._conversation.turn)
            return
        if step["name"] in ("command_output", "kill_command"):
            self._commands.look(step)
            return
        if step["name"] == "task":
            self._subagents.start(step, self._conversation.turn)
            return
        if step["name"] == "run":
            self._commands.run(step, self._conversation.turn)
            return
        try:
            if step["name"] in harness.memories.NAMES:
                result = harness.memories.run(self._memories, step["name"], step["arguments"])
            elif step["name"] == harness.artifacts.TOOL["name"]:
                result, made = harness.artifacts.run(self._artifacts, step["arguments"])
                step["artifact"] = str(made)
                # If the file tools reach the artifact, the agent can edit it now without reading it first.
                if self._policy.artifacts is not None:
                    self._files.saw(str(made), step["arguments"]["content"])
            else:
                result = harness.tools.run(self._files, step["name"], step["arguments"])
        except harness.files.ToolError as error:
            self._calls.finish(step, str(error), str(error), 1)
            return
        # Changes in the scratchpad or the artifacts aren't part of the work, so they aren't reviewed or undone.
        if result["changed"] is not None and self._files.own(self._files.relative(result["changed"][0])) is None:
            path, before = result["changed"]
            path = os.path.normpath(self._files.relative(path))
            try:
                after = self._files.contents(path)
            except harness.files.ToolError:
                after = None
            harness.transcript.changed(self._conversation.turn, path, before, after)
        if "diff" in result:
            step["diff"] = result["diff"]
        self._calls.finish(step, result["content"], "", 0)

    # A turn that already ended was saved without what a background command changed since, so it's saved again.
    def _save_applied(self, turn):
        if any(turn is kept for kept in self._conversation.turns):
            self._save()

    # Tells the agent something from the harness: with its next calls' results if it's working, or else in a turn of
    # its own.
    def _tell(self, text, files):
        if self.busy:
            self._notes.append({"text": text, "included": files})
            return
        self._begin(text, self._view.add(harness.view.block()), [], files, note=True)

    # Ends the turn being worked on, with an error if it failed. Calls that didn't run, as when the turn was stopped,
    # get a result saying so, so the conversation can go on from their answer.
    def _end(self, error):
        if self._conversation.replying is None:
            return
        index = self._conversation.replying
        text = self._conversation.text
        batch = self._calls.stop(harness.conversation.STOPPED)
        took = gui.response_blocks.duration(time.monotonic() - self._asked)
        sent = self._agent.messages[self._started_with :]
        turn = self._conversation.end(error, took, self._choice.model, sent, batch)
        # The replies that hold the turn's last steps are shown again now that it has ended.
        self._view.end(index, [*filter(None, [text]), *batch])
        self.busy_changed.emit()
        self._save()
        self.finished.emit(1 if error else 0)
        if index == 0 and not error and self._name is None and not self._title:
            text = self.last_output()[:2000]
            self._namer.ask([{"role": "user", "content": f"The request:\n\n{turn['message']}\n\nThe reply:\n\n{text}"}])
        # Messages still waiting are judged again in the next turn; the harness's notes go with the next results.
        self._queue.hold()
        self._go_on()

    # Stops the agent and the command it's running, keeping what came so far. Returns the messages that were waiting.
    def _stop(self):
        waiting = self._unqueue()
        self._notes = []
        if self._compactor.running:
            count = self._compactor.cancel()
            # The message that waited for the compacting is taken back, with its files.
            if self._waiting is not None:
                turn = self._conversation.turns[self._waiting]
                self._pending.put_back(turn["attached"])
                waiting = [turn["message"], *waiting]
                self._drop(self._waiting)
            self._end_compacting(count, "It was stopped.", 1)
        if self._conversation.replying is not None:
            self._agent.cancel()
            self._commands.stop(harness.conversation.STOPPED)
            self._end(None)
        return waiting

    # Takes the waiting messages out of the queue, with their blocks, and returns their texts. Their attached files are
    # attached again, for the next message.
    def _unqueue(self):
        waiting = self._queue.clear()
        self._pending.put_back([file for item in waiting for file in item["attached"]])
        return [item["text"] for item in waiting]

    def _refill(self, messages):
        if messages := [message for message in messages if message]:
            self.fill.emit("\n\n".join(messages))

    # Opens the session's changes in the diff app the settings choose: as a review worktree, or as before and after
    # folders for an app that can't stage. Returns whether it opened them.
    def _show_changes(self):
        # A changed file that was since put back, or a new one that was since deleted, doesn't count.
        def changed(path, change):
            try:
                return self._files.contents(path) != change["before"]
            except harness.files.ToolError:
                return False

        before = {
            path: change["before"] for path, change in self._conversation.changes().items() if changed(path, change)
        }
        # A diff app can only show files on this machine.
        if not before or self._host is not None:
            return False
        app = harness.diffs.DiffApps(self._settings)
        if app.compares:
            return app.open(*harness.diffs.copies(self._folder / "diff", self._workspace, before, self.name))
        paths = [path for path in before if not os.path.isabs(path)]
        if not paths:
            return False
        changes = self._conversation.changes()
        made = self._review.make(self._folder / "review", changes, self._workspace, paths, self.name, self._files)
        return made is not None and app.open(made)

    # Retrying or rewinding the turn at index drops what came after it. If the turns from index on changed files, or
    # still have work in the background, the user is first asked whether to undo the changes.
    def _ask_about_changes(self, action, index):
        changes = set(self._conversation.changes(index))
        working = False
        for turn in self._conversation.turns[index:]:
            for step in turn["steps"]:
                if (subagent := self._subagents.working_on(step)) is not None:
                    working = True
                    changes |= set(subagent.changes())
                working = working or self._commands.runs(step)
        if not changes and not working:
            self._go_back(action, index, False)
            return
        paths = sorted(changes)
        listed = "\n".join(paths[:8]) + (f"\n… and {len(paths) - 8} more" if len(paths) > 8 else "")
        count = "1 file" if len(paths) == 1 else f"{len(paths)} files"
        text = f"Undo the changes the agent made to {count} since then?\n\n{listed}" if paths else ""
        if working:
            text = text or "Undo the changes the agent made since then?"
            text += "\n\nWhat it still has working in the background is stopped, and what that wrote counts too."
        self.question.emit({"name": f"{action}:{index}", "text": text, "button": "Undo changes", "other": "Keep files"})

    def _go_back(self, action, index, undo):
        waiting = self._stop()
        self._stop_started(self._conversation.turns[index:])
        self._files.seen.clear()
        changes = self._conversation.changes(index)
        skipped = []
        if undo:
            # What it changed outside the workspace is undone too, even with outside mode off now.
            outside, self._files.outside = self._files.outside, True
            for path, change in changes.items():
                try:
                    if self._files.contents(path) != change.get("after"):
                        skipped.append(path)
                    elif change["before"] is None:
                        self._files.delete(path)
                    else:
                        self._files.write(path, change["before"])
                except harness.files.ToolError:
                    skipped.append(path)
            self._files.outside = outside
        # Messages sent while the agent worked on the turn are merged into the turn's own: a retry sends them with it,
        # and a rewind puts them back in the input with it.
        message, attached, included = self._conversation.merged(index)
        if action == "retry":
            self._conversation.turns[index].update(message=message, attached=attached, included=included, changes={})
            self._drop(index + 1)
            self._view.retry(index, message, ai.attachments.chips([*attached, *included]))
            self._ask(index)
            self._refill(waiting)
        else:
            self._drop(index)
            self._save()
            self._pending.put_back(attached)
            self._refill([message, *waiting])
        if skipped:
            self.notice(
                "These files changed since the agent changed them, so they were left alone:\n" + "\n".join(skipped),
                True,
            )

    # Stops the background commands and subagents these turns started, without telling the agent. What they wrote so
    # far counts as the turns' changes, for a rewind to undo or keep.
    def _stop_started(self, turns):
        for turn in turns:
            for step in turn["steps"]:
                self._commands.drop(step)
                self._subagents.drop(step)

    def _drop(self, count):
        if count < self._compactor.covered:
            self._forget_summary()
        if self._waiting is not None and self._waiting >= count:
            self._waiting = None
        if count == 0:
            self._namer.cancel()
            self._title = None
        del self._conversation.turns[count:]
        self._view.drop(count)

    def _take_title(self, title):
        title = ai.llm.title(title)
        if title and self._conversation.turns:
            self._title = title
            self._save()

    def _save(self):
        self.name_changed.emit()
        if self._deleted or self._subagent:
            return
        if not self._conversation.turns:
            if self._path is not None:
                self._sessions.delete(self._path)
                self._path = None
                self.target_changed.emit()
            return
        if self._path is None:
            self._path = self._own_path
            self.target_changed.emit()
        try:
            pin, self._pin = self._pin, False
            self._sessions.save(self._path, self._saved(self._conversation.turns), pin)
        except OSError as error:
            self.notice(f"Couldn't save the session: {error.strerror}", True)
            return

    def _follow_deletion(self, target):
        if self._path is not None and target == self.target.toString():
            self._deleted = True
            self._stop()
            PySide6.QtCore.QTimer.singleShot(0, self.ended.emit)

    # The session as it's saved, with only the given turns.
    def _saved(self, turns):
        return {
            "workspace": self.key,
            "name": self.name,
            "renamed": self._name is not None,
            "title": self._title,
            "choice": self._choice.picked,
            "assistant_choice": self._assistant_choice.picked,
            "tokens": self._usage.total,
            "search": self._search,
            "outside": self._outside,
            "unsandboxed": self._commands.unsandboxed,
            "added": [str(folder) for folder in self._added],
            "summary": self._compactor.saved(len(turns)),
            "turns": self._conversation.saved(turns),
        }

    # Saves a copy of the session up to the turn at index and opens it in a new tab, with a copy of its scratchpad and
    # artifacts, as far as they can be copied. Returns why it couldn't be saved, or None. The workspace isn't copied,
    # so the fork can't undo what the agent changed before it.
    def _fork(self, index):
        turns = [turn | {"changes": {}} for turn in self._conversation.turns[: index + 1]]
        tokens = sum(turn["tokens"] for turn in turns)
        session = self._saved(turns) | {"name": f"{self.name} (fork)", "renamed": True, "tokens": tokens}
        path = self._sessions.new_path(self.key)
        artifacts = harness.sessions.artifacts(path).resolve()
        for step in [step for turn in session["turns"] for step in turn["steps"] if step.get("artifact")]:
            step["artifact"] = str(artifacts / pathlib.Path(step["artifact"]).name)
        try:
            self._sessions.save(path, session)
        except OSError as error:
            return f"Couldn't save the fork: {error.strerror}"
        for folder, target in [(self._scratch, harness.sessions.scratchpad(path)), (self._artifacts, artifacts)]:
            if folder is not None and folder.exists():
                with contextlib.suppress(OSError):
                    shutil.copytree(folder, target, symlinks=True)
        self.open.emit(PySide6.QtCore.QUrl.fromLocalFile(str(path)))
        return None

    # Saves the session as Markdown: in the file given, relative to the workspace, or else in Documents under the
    # session's name, where it overwrites nothing. Returns whether it could.
    def _export(self, argument):
        if argument and self._host is not None:
            return False
        if argument:
            path = self._workspace / pathlib.Path(argument).expanduser()
        else:
            path = gui.saved.export_path(self.name or "Session")
        try:
            path.write_text(
                harness.transcript.exported(self.name, harness.sessions.shown(self.key), self._conversation.turns),
                encoding="utf-8",
            )
        except OSError:
            return False
        return True

    # Asks the assistant to summarize the turns before count that the last summary doesn't cover, together with that
    # summary. asked is whether /compact asked for it.
    def _compact(self, count, asked=False):
        parts = harness.transcript.summarized(self._conversation.turns[self._compactor.covered : count])
        self._view.compacting(count, asked)
        self._compactor.start(count, parts)
        self.busy_changed.emit()

    def _take_summary(self):
        count = self._compactor.covered
        self._files.seen.clear()
        self._end_compacting(count, "", 0)
        self._save()
        self._go_on()

    def _fail_compacting(self, count, error):
        self._end_compacting(count, f"Couldn't compact the session: {error}", 1)
        self._go_on()

    # Goes on with the message that waited for the compacting, or else the first waiting message, or else the harness's
    # notes.
    def _go_on(self):
        waiting, self._waiting = self._waiting, None
        if waiting is not None and waiting < len(self._conversation.turns):
            self._ask(waiting)
        elif self._queue.items and self._conversation.replying is None:
            item, row = self._queue.pop()
            self._begin(item["text"], row, item["attached"], item["included"])
        elif self._notes and self._conversation.replying is None:
            notes, self._notes = self._notes, []
            files = [file for note in notes for file in note["included"]]
            self._begin(
                "\n\n".join(note["text"] for note in notes), self._view.add(harness.view.block()), [], files, note=True
            )

    def _end_compacting(self, count, text, status):
        self._view.end_compacting(count, text, status)
        self.busy_changed.emit()

    # A summary no longer stands once a turn it covers is asked again or dropped.
    def _forget_summary(self):
        self._view.forget_summary(self._compactor.covered)
        self._compactor.forget()

    def _show_usage(self):
        self._status.right.show(gui.status.usage(self._choice, self._usage.total, self._assistant_choice))
