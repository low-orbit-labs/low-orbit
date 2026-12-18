from pathlib import Path, PurePath
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQuick import QQuickTextDocument
from ai.attachments import PendingAttachments
from ai.backend_accounts import BackendAccounts
from ai.compactor import Compactor
from ai.llm import LLM, TokenUsage
from ai.picked_backend import PickedBackend
from gui.dialogues import Attachment, Dialogue
from gui.fonts import Fonts
from gui.history import History
from gui.meta_commands import MetacommandError
from gui.response_blocks import ResponseBlocks
from gui.settings import Settings
from gui.theme import Theme
from harness.agent import Agent
from harness.command_runner import CommandRunner
from harness.conversation import Conversation
from harness.conversation_view import ConversationView
from harness.diffs import DiffApps
from harness.includes import IncludeCompleter, IncludeHighlighter
from harness.message_queue import MessageQueue
from harness.recent_workspaces import RecentWorkspaces
from harness.review import Review
from harness.sessions import MessageStep, SessionTurn, ToolCallStep
from harness.status_bar import HarnessStatusBar
from harness.subagents import Subagents
from harness.tool_calls import ToolCalls
from harness.workspace_files import RemoteFiles, ToolError
from shell.ssh import SshHost

import contextlib
import copy
import dataclasses
import os
import shutil
import time

import PySide6.QtCore

import ai.attachments
import ai.llm
import ai.markdown
import gui.dialogues
import gui.markdown
import gui.response_blocks
import gui.status
import harness.artifacts
import harness.conversation
import harness.conversation_view
import harness.diffs
import harness.includes
import harness.memories
import harness.prompts
import harness.sandbox
import harness.sessions
import harness.subagents
import harness.tools
import harness.transcript
import harness.workspace
import harness.workspace_files
import shell.ssh

# The harness's own meta-commands, besides those every app has.
METACOMMANDS = {
    "retry": ("/retry", "Ask again for the last reply"),
    "rewind": ("/rewind", "Take back your last message to change it"),
    "resume": ("/resume [words]", "Pick a saved session of this folder to open, or open the one with these words"),
    "attach": ("/attach [file]", "Attach a file to your next message, or pick files to attach"),
    "fork": ("/fork", "Open a copy of the session in a new tab"),
    "compact": ("/compact", "Summarize the session so far, so less of it is sent"),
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
PERMISSION_MODES = {
    "auto": {"name": "Auto", "style": "yellow"},
    "ask": {"name": "Ask", "style": "green"},
    "chat": {"name": "Chat", "style": "blue"},
    "dangerous": {"name": "Dangerous", "style": "red"},
}


# The harness's defaults. The mode new tabs start in is set only in the settings file. Which model checks commands is
# set on the Settings page. problem is why commands can't be sandboxed, or "".
class HarnessDefaults(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings

    @PySide6.QtCore.Property(str, notify=changed)
    def permissions(self) -> str:
        mode = self._settings.get("harness.permissions", "auto")
        return mode if mode in PERMISSION_MODES else "auto"

    # Which of a tab's models checks commands in Auto mode: assistant or main.
    @PySide6.QtCore.Property(str, notify=changed)
    def checker(self) -> str:
        return "main" if self._settings.get("ai.checker") == "main" else "assistant"

    @PySide6.QtCore.Slot(str)
    def set_checker(self, model: str):
        self._settings.set("ai.checker", model, own=True)
        self.changed.emit()

    @PySide6.QtCore.Property(str, constant=True)
    def problem(self) -> str:
        return harness.sandbox.find_sandbox_problem() or ""


# A tab's agent, which works through its conversation's turns.
class HarnessTab(QObject):
    close_requested = PySide6.QtCore.Signal()
    fill_requested = PySide6.QtCore.Signal(str)
    open_requested = PySide6.QtCore.Signal(QUrl)
    popup_requested = PySide6.QtCore.Signal(str, str)
    answer_requested = PySide6.QtCore.Signal(object)
    # Asks the tab to let the user pick files to attach, as /attach with no file does.
    pick_files_requested = PySide6.QtCore.Signal()
    # Asks the tab to let the user pick a folder, as /add-dir with no folder does. The argument is the dialog's title.
    pick_folder_requested = PySide6.QtCore.Signal(str)
    busy_changed = PySide6.QtCore.Signal()
    name_changed = PySide6.QtCore.Signal()
    target_changed = PySide6.QtCore.Signal()
    mode_changed = PySide6.QtCore.Signal()
    # A call started or stopped waiting to be allowed.
    asking_changed = PySide6.QtCore.Signal()
    # A call started waiting to be allowed, in this session or one of its subagents. The argument is that session.
    permission_requested = PySide6.QtCore.Signal(QObject)
    response_finished = PySide6.QtCore.Signal(int)
    # Why something went wrong, as Markdown, which the tab shows in a popup.
    error_popup_requested = PySide6.QtCore.Signal(str)
    # What the agent reaches changed: the web, files outside the workspace, the added folders, or the sandbox.
    reach_changed = PySide6.QtCore.Signal()
    badges_changed = PySide6.QtCore.Signal()
    btw_changed = PySide6.QtCore.Signal()
    # The files the user gave with messages may have changed, as when the session is saved.
    sent_attachments_changed = PySide6.QtCore.Signal()

    # subagent is the dict _make_subagent makes. A subagent isn't saved, and its tab has no input. host is a connected
    # shell.ssh.SshHost, for a workspace on another machine.
    def __init__(
        self,
        recent_workspaces: RecentWorkspaces,
        workspace: PurePath,
        path: Path | None,
        settings: Settings,
        theme: Theme,
        fonts: Fonts,
        accounts: BackendAccounts,
        parent: QObject | None = None,
        subagent: dict | None = None,
        host: SshHost | None = None,
    ):

        def open_session():
            saved = self._sessions.load(path) if path is not None else None
            # The session's folder is where it's saved, or will be. It holds the scratchpad and the commands' pending
            # changes, and nothing is made in it until the agent works. Nothing in it is deleted except with the
            # session. A subagent's folder is inside its parent's, and it shares the parent's scratchpad. There's no
            # scratchpad without the sandbox, or on another machine.
            if self._subagent:
                self._session_folder = self._subagent["folder"] / "subagents" / self._subagent["key"]
            elif saved is not None:
                self._session_folder = path.parent
            else:
                self._session_folder = self._sessions.make_dialogue_folder()
            self._commands.keep_pending_in(self._session_folder / "pending")
            self._scratch = None
            if self._subagent:
                self._scratch = self._subagent.get("scratch")
            elif self._host is None and harness.sandbox.find_sandbox_problem() is None:
                self._scratch = (self._session_folder / harness.sessions.SCRATCH_FOLDER).resolve()
            # Artifacts are kept on this machine even for a workspace on another, since they open in this machine's
            # browser.
            if self._subagent:
                self._artifacts = self._subagent.get("artifacts")
            else:
                self._artifacts = (self._session_folder / harness.sessions.ARTIFACTS_FOLDER).resolve()
            # Reset so the session is given the memories as they are when it starts.
            self._remembered = None
            # A session that can't be read starts anew, its settings only in memory until it's saved. It isn't pinned,
            # even if the one that couldn't be read was.
            if saved is None:
                saved = Dialogue()
                self._settings.move_to(None)
                self._settings.set("pinned", None)
            # The name from /name or from the assistant, or None while it has neither.
            self._name = None
            self._commands.unsandboxed = self._settings.get("unsandboxed") is True
            # The folders it added, except those that are gone or can't be worked in anymore.
            if self._host is None:
                added = self._settings.get("added")
                folders = (
                    [Path(folder) for folder in added if isinstance(folder, str)] if isinstance(added, list) else []
                )
                self._add_folders(
                    [
                        folder
                        for folder in folders
                        if folder.is_dir() and not harness.sandbox.find_workspace_problem(folder)
                    ]
                )
            self._reach(self._settings.get("outside") is True)
            self._usage.restore(saved.num_tokens)
            self._conversation.load(saved.turns)
            # The saved name is kept unless it's only the start of the first message, which the assistant can still
            # name. A new session has no name yet.
            if saved.name and saved.name != self.name:
                self._name = saved.name
            self._compactor.restore(saved.compaction_summary, saved.summary_cutoff)
            # The agent must read files again before changing them, since not all it read before is in what it's sent
            # now. The same holds after going back or compacting.
            self._files.seen.clear()
            self._view.open(self._compactor.summary_cutoff)
            self.name_changed.emit()
            self.target_changed.emit()
            self.sent_attachments_changed.emit()
            self._show_usage()

        super().__init__(parent)
        self._subagent = subagent
        self.kept = subagent is not None
        self._host = subagent["host"] if subagent else host
        self._workspace = Path(workspace) if self._host else Path(workspace).resolve()
        self._recent_workspaces = recent_workspaces
        own = recent_workspaces.get_workspace(self.key)
        self._sessions = own.sessions
        # The settings.toml in the workspace's own folder overrides the shared settings, and the session's own overrides
        # both: what was picked or turned on in it, like its model or /confine. Those are in its folder once it's saved,
        # and only in memory before. A subagent's are only in memory, over its parent's.
        if not subagent:
            settings = settings.override_with(own.settings_file)
        self._settings = settings.override_with(path.parent / gui.dialogues.SETTINGS_FILE if path is not None else None)
        self._theme = theme
        self._fonts = fonts
        # Set by open_session: the scratchpad, the artifacts folder and the session's folder.
        self._scratch = None
        self._artifacts = None
        self._session_folder = None
        # The workspace's memories, kept on this machine even for a workspace on another. _remembered is what the agent
        # is told of them, read once when the session first asks the agent, or None before that.
        self._memories = own.memories
        self._remembered = None
        # The files hold the sandbox's policy, which the commands follow too.
        if self._host is None:
            self._files = harness.workspace_files.make_local(
                harness.sandbox.make_policy(self._workspace, self._settings)
            )
        else:
            policy = harness.sandbox.make_remote_policy(self._workspace, self._host.home, self._settings)  # ty: ignore
            self._files = RemoteFiles(policy, self._host)
        self._conversation = Conversation()
        self._view = ConversationView(
            self._conversation,
            self._files,
            theme,
            fonts,
            lambda: self._queue.start,
            lambda step: self._commands.get_output(step),
            self,
        )
        self._history = History(self, take_back=lambda: "\n\n".join(self._unqueue()))
        self._highlighter = IncludeHighlighter(theme, self._files, self, fonts)
        self._completer = IncludeCompleter(self._files, self)
        # The files attached to the next message, as a turn keeps them.
        self._pending_attachments = PendingAttachments(self._keep_attachment, self)
        self._pending_attachments.attaching_failed.connect(self.error_popup_requested)
        self._picked_backend = (
            subagent["picked_backend"] if subagent else accounts.make_tab_picked_backend(self, settings=self._settings)
        )
        self._picked_assistant_backend = (
            subagent["assistant"]
            if subagent
            else accounts.make_tab_picked_backend(self, assistant=True, settings=self._settings)
        )
        # A subagent can't start subagents of its own.
        self._tools = [tool.definition for tool in harness.tools.TOOLS if tool.name != "task" or not subagent]
        self._agent = Agent(self._picked_backend, self._tools, self)
        mode = subagent["mode"] if subagent else HarnessDefaults(self._settings).permissions
        self._calls = ToolCalls(
            self._get_checker,
            mode,  # ty: ignore
            self._run,
            self._check_request,
            self._is_working_in_background,
            self,
        )
        self._calls.changed.connect(self._view.show)
        self._calls.asking_changed.connect(self.asking_changed)
        self._calls.asked.connect(lambda: self.permission_requested.emit(self))
        self._calls.calls_finished.connect(self._on_calls_finished)
        self._subagents = Subagents(self._make_subagent, self)
        self._subagents.call_finished.connect(self._calls.finish)
        self._subagents.subagent_finished.connect(self._view.show)
        self._subagents.subagent_finished.connect(lambda step: self._save())
        self._subagents.told.connect(self._on_told)
        self._agent.streamed.connect(self._on_agent_streamed)
        self._agent.answered.connect(self._on_agent_answered)
        self._agent.called.connect(self._on_agent_called)
        self._agent.turn_finished.connect(lambda: self._end_turn(None))
        self._agent.turn_failed.connect(self._end_turn)
        self._agent.searched.connect(self._on_agent_searched)
        self._agent.truncated.connect(self._conversation.truncate)
        self._agent.tokens_used.connect(self._conversation.record_tokens_used)
        self._title_namer = LLM(self._picked_assistant_backend, harness.prompts.NAMING_INSTRUCTIONS, self)
        self._title_namer.answered.connect(self._on_title_namer_answered)
        self._commands = CommandRunner(
            self._workspace,
            self._host,
            lambda: self._files.policy,
            self._picked_assistant_backend,
            own.folder,
            self,
        )
        self._commands.printed.connect(self._view.show_soon)
        self._commands.call_finished.connect(self._calls.finish)
        self._commands.background_command_finished.connect(self._view.show)
        self._commands.applied.connect(self._on_commands_applied)
        self._commands.told.connect(self._on_told)
        self._queue = MessageQueue(
            self._view.blocks,
            self._picked_assistant_backend,
            lambda: self._conversation.turn,
            self,
        )
        self._compactor = Compactor(
            self._picked_backend,
            self._picked_assistant_backend,
            accounts,
            harness.prompts.SUMMARIZING_INSTRUCTIONS,
            self,
        )
        self._compactor.compacting_finished.connect(self._on_compacting_finished)
        self._compactor.compacting_failed.connect(self._on_compacting_failed)
        # /btw questions go to the tab's model with the agent's instructions and tools, so the provider's cache of the
        # conversation is used. _btw is the last question and its answer so far, as {question, answer, asking, failed},
        # and is never part of the session.
        self._btw = None
        self._btw_answerer = LLM(self._picked_backend, "", self, cache=True)
        self._btw_answerer.streamed.connect(lambda piece: self._show_btw(answer=self._btw["answer"] + piece))  # ty: ignore
        self._btw_answerer.answered.connect(lambda answer: self._show_btw(answer=answer, asking=False))
        self._btw_answerer.answering_failed.connect(
            lambda error: self._show_btw(answer=error, asking=False, failed=True)
        )
        models = [
            self._agent,
            self._title_namer,
            self._commands.labeler,
            self._queue.judge,
            self._calls.checker,
            self._compactor.summarizer,
            self._btw_answerer,
        ]
        self._usage = TokenUsage(models, self)
        self._usage.changed.connect(self._show_usage)
        self._accounts = accounts
        # The index of the turn whose message waits for the compacting to end, or None.
        self._waiting = None
        self._picked_backend.changed.connect(self._show_usage)
        self._picked_assistant_backend.changed.connect(self._show_usage)
        # When the turn being worked on was asked.
        self._asked = 0.0
        # How many messages the agent was started with. The turn's own messages follow them.
        self._started_with = 0
        # The harness's notes waiting to go to the agent, each {text, included}.
        self._notes = []
        theme.changed.connect(self.btw_changed)
        fonts.changed.connect(self.btw_changed)
        self._deleted = False
        self._sessions.deleted_by_user.connect(self._on_deleted_by_user)
        # Searching follows the app's default until /search sets it, so the status bar follows the Settings page.
        accounts.changed.connect(self.reach_changed)
        # The worktree where /git shows the session's changes to stage, while it's open.
        self._review = Review(self)
        # A list's pin button writes the session's settings.toml, so the tab reads it again before it shows its pin.
        self._sessions.changed.connect(self._settings.reload)
        self._sessions.changed.connect(self.badges_changed)
        self.target_changed.connect(self.badges_changed)
        self._status = HarnessStatusBar(self, self._sessions, self._commands, self._subagents, self)
        open_session()
        if subagent:
            self._name = subagent["name"]
            self._reach(subagent.get("outside", False))
            self._commands.unsandboxed = subagent.get("unsandboxed", False)
            if self._host is None:
                self._add_folders(subagent.get("added", []))
            harness.subagents.SUBAGENTS[subagent["key"]] = self
        else:
            recent_workspaces.visit(self.key)

    @PySide6.QtCore.Property(QObject, constant=True)
    def blocks(self) -> ResponseBlocks:
        return self._view.blocks

    # Completes @ with the workspace's files and folders.
    @PySide6.QtCore.Property(QObject, constant=True)
    def completion(self) -> IncludeCompleter:
        return self._completer

    # The files attached to the next message. They can be anywhere, since the user picks them.
    @PySide6.QtCore.Property(QObject, constant=True)
    def attachments(self) -> PendingAttachments:
        return self._pending_attachments

    @PySide6.QtCore.Property(QObject, constant=True)
    def history(self) -> History:
        return self._history

    @PySide6.QtCore.Property(QObject, constant=True)
    def status(self) -> HarnessStatusBar:
        return self._status

    # How much the agent may do without asking, which the input box shows.
    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode(self) -> str:
        return PERMISSION_MODES[self._calls.mode]["name"]

    @PySide6.QtCore.Property(str, notify=mode_changed)
    def mode_style(self) -> str:
        return PERMISSION_MODES[self._calls.mode]["style"]

    @PySide6.QtCore.Slot()
    def toggle_mode(self):
        modes = list(PERMISSION_MODES)
        self.set_permissions(modes[(modes.index(self._calls.mode) + 1) % len(modes)])

    @PySide6.QtCore.Property(QObject, constant=True)
    def picked_backend(self) -> PickedBackend:
        return self._picked_backend

    @PySide6.QtCore.Property(QObject, constant=True)
    def picked_assistant_backend(self) -> PickedBackend:
        return self._picked_assistant_backend

    # Whether the input box shows the button that stops the agent.
    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def stoppable(self) -> bool:
        return self.busy and not self._subagent  # ty: ignore

    @PySide6.QtCore.Property(bool, notify=busy_changed)
    def busy(self) -> bool:
        return self._conversation.replying is not None or self._compactor.running

    @PySide6.QtCore.Property(bool, constant=True)
    def prose(self) -> bool:
        return True

    @PySide6.QtCore.Property(str, notify=name_changed)
    def name(self) -> str:
        if self._name is not None:
            return self._name
        if not self._conversation.turns:
            return self._workspace.name or str(self._workspace)
        first = " ".join(self._conversation.turns[0].message.split())
        return first if len(first) <= 30 else first[:29].rstrip() + "…"

    # The /btw question asked last, as {question, answer, text, asking, failed}, for its popup. text is the answer so
    # far as rich text.
    @PySide6.QtCore.Property(dict, notify=btw_changed)
    def btw(self) -> dict:
        if self._btw is None:
            return {}
        answer = self._btw["answer"] if self._btw["answer"].strip() or self._btw["asking"] else "It gave no answer."
        text = gui.markdown.render(answer, self._theme, self._fonts) if answer else ""
        return self._btw | {"text": text}

    # The /btw popup closed, so the answer, if it's still coming, isn't wanted.
    @PySide6.QtCore.Slot()
    def close_btw(self):
        self._btw_answerer.cancel()

    @PySide6.QtCore.Slot(QUrl)
    def on_folder_picked(self, folder: QUrl):
        if (problem := self._add_folder(folder.toLocalFile())) is not None:
            self.error_popup_requested.emit(problem)

    # The tab shows Codicons' pinned icon while the session is pinned.
    @PySide6.QtCore.Property(list, notify=badges_changed)
    def badges(self) -> list[dict]:
        return [{"icon": "\ueba0", "style": "accent2"}] if self._pinned else []

    @PySide6.QtCore.Property(QUrl, notify=target_changed)
    def target(self) -> QUrl:
        if self._subagent:
            return QUrl(f"subagent:{self._subagent['key']}")
        return QUrl.fromLocalFile(str(self._turns_file)) if self._turns_file.exists() else QUrl()

    # The workspace's name, after the host's if it's on another machine. The title bar shows it for the current tab.
    @PySide6.QtCore.Property(str, constant=True)
    def workspace_name(self) -> str:
        name = PurePath(self._workspace).name or str(self._workspace)
        return f"{self._host.name}:{name}" if self._host is not None else name

    # A subagent's transcript has no input box.
    @PySide6.QtCore.Property(bool, constant=True)
    def read_only(self) -> bool:
        return self._subagent is not None

    # A new tab opened from this one opens the same folder.
    @PySide6.QtCore.Property(QUrl, constant=True)
    def new_tab_target(self) -> QUrl:
        if self._host is not None:
            return QUrl(self.key)
        return QUrl.fromLocalFile(str(self._workspace))

    @PySide6.QtCore.Slot(QQuickTextDocument)
    def highlight(self, document: QQuickTextDocument):
        self._highlighter.setDocument(document.textDocument())

    @PySide6.QtCore.Slot(int, int)
    def resize(self, columns: int, lines: int):
        self._commands.resize(columns, lines)

    @PySide6.QtCore.Slot(str)
    # Sends a message with its attached files and the files it includes with @[path], which are read now. If an include
    # can't be read, the message isn't sent: it goes back in the input, with a notice saying why.
    def send_input(self, text: str):
        text = text.strip()
        if not text and not self._pending_attachments.items:
            return
        if text:
            self._history.add(text)
        included, problems = harness.includes.collect_included(self._files, text, self._keep_attachment)
        if problems:
            self.error_popup_requested.emit("\n\n".join(problems))
            self.fill_requested.emit(text)
            return
        attached = self._pending_attachments.take()
        chips = ai.attachments.make_chips([*attached, *included])
        # A message sent while the agent works waits in the queue. It can go to the agent at once, if the assistant
        # judges so or the user picks.
        if self.busy:
            self._queue.add(
                text, attached, included, harness.conversation_view.make_block(text, status=-2, attachments=chips)
            )
            return
        self._begin_turn(
            text, self._view.add(harness.conversation_view.make_block(text, attachments=chips)), attached, included
        )

    # Esc stops the agent, and puts the messages waiting for it back in the input.
    @PySide6.QtCore.Slot()
    def cancel_request(self):
        self._refill_input(self._stop())

    # The stop button stops the agent like Esc, and returns whether it was working.
    @PySide6.QtCore.Slot(result=bool)
    def stop(self) -> bool:
        busy = self.busy
        self._refill_input(self._stop())
        return busy  # ty: ignore

    # The Send now keybinding gives the agent every waiting message, as their buttons do one at a time.
    @PySide6.QtCore.Slot()
    def send_waiting(self):
        self._queue.send_all()

    # A block's button was clicked: on a call waiting to be allowed, or on a message, sent or waiting.
    @PySide6.QtCore.Slot(str, int)
    def click_block_button(self, name: str, row: int):
        if name == "send":
            self._queue.send(row)
        elif name in ("approve", "deny"):
            if (step := self._view.find_asking(row)) is not None:
                self._calls.answer(step, name == "approve")
        # A call's line was clicked. A subagent's opens its transcript, if the session still holds the subagent. Any
        # other call's details show or hide.
        elif name.startswith(("details:", "transcript:")):
            kind, _, key = name.partition(":")
            step = self._view.find_call(row, key)
            if step is not None and kind == "transcript" and step.subagent in harness.subagents.SUBAGENTS:
                self.open_requested.emit(QUrl(f"subagent:{step.subagent}"))
            elif step is not None:
                self._view.toggle_details(step)
        elif row in self._view.rows and name == "fork":
            error = self._fork(self._view.rows.index(row))
            if error:
                self.error_popup_requested.emit(error)
        elif row in self._view.rows:
            index = self._view.rows.index(row)
            self._ask_about_changes("retry" if name == "retry" else "rewind", index)

    # The user answered a question the session asked. name is the question's, and picked is "button" or "other".
    @PySide6.QtCore.Slot(str, str)
    def answer(self, name: str, picked: str):
        action, _, index = name.partition(":")
        if index.isdigit() and int(index) < len(self._conversation.turns):
            self._go_back(action, int(index), picked == "button")

    def _on_agent_streamed(self, piece: str):
        if (step := self._conversation.say(piece)) is not None:
            self._view.place(step)
            self._view.show_soon(step)

    def _on_agent_searched(self, query: str, finished: bool):
        if (step := self._conversation.search(query, finished)) is not None:
            self._view.place(step)
            self._view.show_soon(step)

    def _on_agent_answered(self, content: str):
        if (step := self._conversation.answer(content)) is not None:
            self._view.show(step)

    def _on_agent_called(self, calls: list[dict]):
        steps = self._conversation.call(calls)
        for step in steps:
            self._view.place(step)
        if steps:
            self._calls.take(steps)

    def _on_calls_finished(self, results: list[dict]):
        if self._conversation.replying is None:
            return
        # Waiting messages marked to send now go with the results, as steps of the turn. Their blocks move up to follow
        # the calls'.
        said = []
        sent = self._queue.take_sent()
        for item, row in sent:
            self._view.place_message(
                self._conversation.tell(item["text"], item["attached"], item["included"], True), row
            )
            files = self._read_files([*item["attached"], *item["included"]])
            said.append(
                {
                    "role": "user",
                    "content": f"{harness.prompts.SENT_WHILE_WORKING}\n\n{item['text']}",
                    "attachments": files,
                }
            )
        for note in self._notes:
            self._view.place_message(self._conversation.tell(note["text"], [], note["included"], False), None)
            files = self._read_files(note["included"])
            said.append({"role": "user", "content": note["text"], "attachments": files})
        self._notes = []
        self._agent.give(results, said)
        if sent:
            self.sent_attachments_changed.emit()

    # A turn that already ended was saved without what a background command changed since, so it's saved again.
    def _on_commands_applied(self, turn: SessionTurn):
        if any(turn is kept for kept in self._conversation.turns):
            self._save()

    # Tells the agent something from the harness: with its next calls' results if it's working, or else in a turn of
    # its own. texts are given with it as files, each (name, text).
    def _on_told(self, text: str, texts: list[tuple[str, str]]):
        files = [self._keep_attachment(name, "text/plain", content.encode()) for name, content in texts]
        if self.busy:
            self._notes.append({"text": text, "included": files})
            return
        self._begin_turn(text, self._view.add(harness.conversation_view.make_block()), [], files, note=True)

    def _on_title_namer_answered(self, title: str):
        title = ai.llm.clean_title(title)
        if title and self._name is None:
            self._name = title
            self._save()

    def _on_deleted_by_user(self, target: str):
        if target == self.target.toString():  # ty: ignore
            self._deleted = True
            self._stop()
            self.close_requested.emit()

    def _on_compacting_finished(self):
        count = self._compactor.summary_cutoff
        self._files.seen.clear()
        self._end_compacting(count, "", 0)
        self._save()
        self._go_on()

    # Compacting that started by itself has no block to show why it failed, so a popup does. Stopping it shows none.
    def _on_compacting_failed(self, count: int, error: str):
        text = f"Couldn't compact the session: {error}"
        if not self._view.compacting_asked:
            self.error_popup_requested.emit(text)
        self._end_compacting(count, text, 1)
        self._go_on()

    # Whether the agent can search the web, which /search turns on or off in the session.
    @property
    def search_is_allowed(self) -> bool:
        return self._settings.get("ai.search", True) is True

    # Whether the file tools reach files outside the workspace too, which /confine turns on or off. It's saved with the
    # session; a new one starts without it.
    @property
    def outside(self) -> bool:
        return self._files.outside

    @property
    def unsandboxed(self) -> bool:
        return self._commands.unsandboxed

    # The folders /add-dir added, which commands and the file tools reach like the workspace. They're saved with the
    # session, and a new session starts without them.
    @property
    def added(self) -> list[Path]:
        return list(self._files.policy.added)

    # Whether a call waits to be allowed, which the list of subagents on the parent's status bar shows.
    @property
    def asking(self) -> bool:
        return self._calls.asking

    # For the list of subagents: the tokens used in all, and when the last message was asked, by time.monotonic.
    @property
    def tokens(self) -> int:
        return self._usage.total

    @property
    def asked(self) -> float:
        return self._asked

    @property
    def workspace(self) -> Path:
        return self._workspace

    # The files in the workspace the session changed, for its git segment; none on another machine.
    @property
    def changed_files(self) -> list[str]:
        if self._host is not None:
            return []
        changes = self._conversation.collect_changes()
        return sorted(
            path
            for path, change in changes.items()
            if change["before"] != change.get("after") and not os.path.isabs(path)
        )

    # What the workspace's sessions are saved under: its folder, or its shell.ssh target if it's on another machine.
    @property
    def key(self) -> str:
        if self._host is not None:
            return shell.ssh.make_target(self._host.arguments, self._workspace)
        return str(self._workspace)

    @property
    def last_output(self) -> str:
        return self._conversation.last_output

    # Whether all its work is done, including what it left running in the background, which reports back.
    @property
    def settled(self) -> bool:
        return not (self.busy or self._notes or self._is_working_in_background())

    @property
    def last_error(self) -> str | None:
        return self._conversation.last_error

    # The files the user gave with messages, which the status bar lists.
    @property
    def sent_attachments(self) -> list[Attachment]:
        return self._conversation.attachments

    def remove_folder(self, folder: str):
        self._add_folders([added for added in self.added if str(added) != folder])
        self._settings.set("added", [str(added) for added in self.added] or None)

    def set_permissions(self, mode: str):
        if mode in PERMISSION_MODES:
            self._calls.set_mode(mode)
            self.mode_changed.emit()

    def run_metacommand(self, name: str, argument: str):

        # Opens the session's changes in the diff app the settings pick: as a review worktree, or as before and after
        # folders for an app that can't stage. Raises MetacommandError with why it can't.
        def show_changes():

            # A changed file that was since put back, or a new one that was since deleted, doesn't count.
            def has_changed(path: str, change: dict) -> bool:
                try:
                    return self._files.read_contents(path) != change["before"]
                except ToolError:
                    return False

            # A diff app can only show files on this machine.
            if self._host is not None:
                raise MetacommandError("The meta-command `/git` works only with this machine's files.")
            before = {
                path: change["before"]
                for path, change in self._conversation.collect_changes().items()
                if has_changed(path, change)
            }
            if not before:
                raise MetacommandError(
                    "The meta-command `/git` has nothing to show, since the session hasn't changed any files."
                )
            app = DiffApps(self._settings)
            if not app.program:
                raise MetacommandError(
                    "The meta-command `/git` needs a diff app, and none is set or installed. Pick one under Settings, "
                    "in the gear menu."
                )
            if app.compares:
                folders = harness.diffs.make_copies(self._session_folder / "diff", self._workspace, before, self.name)  # ty: ignore
            else:
                paths = [path for path in before if not os.path.isabs(path)]
                if not paths:
                    raise MetacommandError(
                        "The meta-command `/git` has nothing to show, since the session hasn't changed any files in "
                        "the workspace."
                    )
                changes = self._conversation.collect_changes()
                folders = [
                    self._review.make_worktree(
                        self._session_folder / "review",  # ty: ignore
                        changes,
                        self._workspace,
                        paths,
                        self.name,  # ty: ignore
                        self._files,
                    )
                ]
            if not app.open(*folders):
                program = ai.markdown.make_code_span(os.path.basename(app.program))
                raise MetacommandError(f"The meta-command `/git` couldn't start {program}.")

        # A fork holds only turns that have ended, so it leaves out the one being worked on.
        def fork_session():
            last = (
                len(self._conversation.turns) - 1
                if self._conversation.replying is None
                else self._conversation.replying - 1
            )
            if last < 0:
                raise MetacommandError("The meta-command `/fork` has to wait for the first turn to end.")
            error = self._fork(last)
            if error:
                raise MetacommandError(f"The meta-command `/fork` failed. {error}")

        # A side question, asked on top of everything the agent has been told and has done, even while it works, and
        # answered in a popup. An answer's calls need results before another message, so calls still running get a
        # result that says so.
        def ask_side_question():
            if self._conversation.replying is None:
                told, messages = self._build_context(len(self._conversation.turns))
            else:
                told, messages = self._build_context(self._conversation.replying)[0], self._agent.messages
                if messages and messages[-1]["role"] == "assistant" and messages[-1].get("calls"):
                    results = [
                        {"id": call["id"], "name": call["name"], "content": "It's still running.", "failed": False}
                        for call in messages[-1]["calls"]
                    ]
                    messages.append({"role": "tool", "results": results})
            messages.append({"role": "user", "content": f"{harness.prompts.BTW_INSTRUCTIONS}\n\n{argument}"})
            self._btw = {"question": argument, "answer": "", "asking": True, "failed": False}
            self.btw_changed.emit()
            self._btw_answerer.ask(messages, told, self.search_is_allowed, self._tools)
            self.popup_requested.emit("btw", "")

        def add_dir():
            if self._host is not None:
                raise MetacommandError(
                    "The meta-command `/add-dir` can't add folders to a workspace on another machine."
                )
            if not argument:
                self.pick_folder_requested.emit("Add a folder")
                return
            problem = self._add_folder(argument)
            if problem:
                raise MetacommandError(f"The meta-command `/add-dir` failed. {problem}")

        # Without bubblewrap, there's no sandbox to turn on.
        def toggle_sandbox():
            if self._commands.problem:
                raise MetacommandError(f"The meta-command `/sandbox` failed. {self._commands.problem}")
            self._commands.unsandboxed = not self._commands.unsandboxed
            self._settings.set("unsandboxed", self._commands.unsandboxed or None)
            self.reach_changed.emit()

        def compact_session():
            if self.busy:
                raise MetacommandError("The meta-command `/compact` can't run while the session is busy.")
            if len(self._conversation.turns) <= self._compactor.summary_cutoff:
                raise MetacommandError("The meta-command `/compact` has nothing new to compact.")
            self._compact(len(self._conversation.turns), asked=True)

        # Opens the session with exactly this name, or else the only session that has every word. If several have
        # them, opens the list searched for the words.
        def resume_session():
            rows = [row for row in self._sessions.find_dialogues(argument) if row.get("target")]
            named = [row for row in rows if row["text"].casefold() == argument.casefold()]
            if named or len(rows) == 1:
                self.open_requested.emit(QUrl((named or rows)[0]["target"]))
            elif rows:
                self.popup_requested.emit("sessions", argument)
            else:
                raise MetacommandError(
                    "The meta-command `/resume` found no session of this folder matching "
                    f"{ai.markdown.make_code_span(argument)}."
                )

        # The file is given relative to the workspace, or with ~. This works only for a workspace on this machine.
        def attach_file():
            if self._host is not None:
                raise MetacommandError(
                    "The meta-command `/attach` takes no path with a workspace on another machine: it picks a file "
                    "from this one."
                )
            path = self._workspace / Path(argument).expanduser()
            error = self._pending_attachments.add_file(path)
            if error:
                raise MetacommandError(f"The meta-command `/attach` failed. {error}")

        match name:
            case "fork":
                if not self._conversation.turns:
                    raise MetacommandError("The meta-command `/fork` has nothing to fork yet.")
                fork_session()
            case "git":
                show_changes()
            case "btw":
                ask_side_question()
            case "add-dir":
                add_dir()
            case "confine":
                self._reach(not self._files.outside)
                self._settings.set("outside", self._files.outside or None)
            case "sandbox":
                toggle_sandbox()
            case "search":
                self._settings.set("ai.search", not self.search_is_allowed)
                self.reach_changed.emit()
            # The tab shows the pin, so there's no notice. The pin is one of the session's own settings, which a session
            # that isn't saved yet, like an empty one, keeps in memory until it's saved.
            case "pin":
                self._settings.set("pinned", None if self._pinned else True)
                self._sessions.changed.emit()
            case "compact":
                compact_session()
            case "retry" | "rewind":
                if not self._conversation.turns:
                    raise MetacommandError(f"The meta-command `/{name}` has nothing to {name} yet.")
                self._ask_about_changes(name, len(self._conversation.turns) - 1)
            case "resume":
                if argument:
                    resume_session()
                else:
                    self.popup_requested.emit("sessions", "")
            case "attach":
                if argument:
                    attach_file()
                else:
                    self.pick_files_requested.emit()

    def set_name(self, name: str):
        self._name = name
        self._save()

    # Takes a file out of every message of the user's that has it, and out of what the agent works on, which it would
    # otherwise send again until the turn ends. Its file goes too, unless something else has it: a harness's note, or a
    # message still to be sent.
    def delete_attachment(self, file_name: str):
        if all(file.file_name != file_name for file in self._conversation.attachments):
            return
        self._conversation.delete_attachment(file_name)
        if self._conversation.replying is not None:
            self._agent.drop_file(file_name)
        self._view.show_attachments()
        self._save()
        queued = [file for item in self._queue.items for file in [*item["attached"], *item["included"]]]
        noted = [file for note in self._notes for file in note["included"]]
        kept = [
            *Dialogue(turns=self._conversation.turns).attachments,
            *self._pending_attachments.items,
            *queued,
            *noted,
        ]
        if all(file.file_name != file_name for file in kept):
            (self._session_folder / gui.dialogues.ATTACHMENTS_FOLDER / file_name).unlink(missing_ok=True)  # ty: ignore

    def close(self):
        self._stop()
        self._commands.close()
        self._subagents.close()
        self._review.close()

    # The files it changed, as {path: {before, after}}.
    def collect_changes(self) -> dict[str, dict]:
        return self._conversation.collect_changes()

    @property
    def _pinned(self) -> bool:
        return self._subagent is None and self._settings.get("pinned") is True

    # The session's turns file, which is there once the session is saved.
    @property
    def _turns_file(self) -> Path:
        return self._session_folder / gui.dialogues.TURNS_FILE  # ty: ignore

    def _show_btw(self, **changes):
        self._btw.update(changes)
        self.btw_changed.emit()

    # Sets the added folders, which the sandbox and the file tools then reach.
    def _add_folders(self, folders: list[Path]):
        self._files.policy = harness.sandbox.make_policy(
            self._workspace, self._settings, folders, self._scratch, self._artifacts
        )
        self.reach_changed.emit()

    # Adds a folder for the agent to work in, given relative to the workspace or with ~. Returns why it can't be added,
    # or None.
    def _add_folder(self, given: str) -> str | None:
        folder = (self._workspace / Path(given).expanduser()).resolve()
        if not folder.is_dir():
            return f"The path {ai.markdown.make_code_span(given)} isn't a folder."
        if problem := harness.sandbox.find_workspace_problem(folder):
            return problem
        if folder.is_relative_to(self._workspace) or self._workspace.is_relative_to(folder):
            return f"The folder {ai.markdown.make_code_span(str(folder))} is the workspace, or in it, or holds it."
        if any(folder.is_relative_to(other) or other.is_relative_to(folder) for other in self.added):
            return (
                f"The folder {ai.markdown.make_code_span(str(folder))} is added already, or in one added, or holds one."
            )
        if harness.workspace.WORKSPACES_FOLDER.resolve().is_relative_to(folder):
            return (
                f"The folder {ai.markdown.make_code_span(str(folder))} holds the app's own files, so it can't be added."
            )
        self._add_folders([*self.added, folder])
        self._settings.set("added", [str(added) for added in self.added])
        return None

    def _reach(self, outside: bool):
        self._files.outside = outside
        self.reach_changed.emit()

    def _begin_turn(
        self,
        text: str,
        row: int,
        attached: list[Attachment],
        included: list[Attachment],
        note: bool = False,
    ):
        index = self._conversation.begin_turn(text, attached, included, note)
        self._view.rows.append(row)
        # A session that has grown long is compacted first, and the message waits for that.
        if self._compactor.is_due(index, self._conversation.turns[index - 1].context if index else 0):
            self._waiting = index
            self._compact(index)
        else:
            self._ask(index)

    # Starts the agent on the turn at index, making the session's scratchpad and artifacts folders first if needed.
    def _ask(self, index: int):
        for folder in (self._scratch, self._artifacts):
            if folder is not None and not self._subagent:
                with contextlib.suppress(OSError):
                    folder.mkdir(parents=True, exist_ok=True)
        if index < self._compactor.summary_cutoff:
            self._forget_summary()
        self._conversation.start_turn(index)
        self._asked = time.monotonic()
        self._view.start_turn(index, self._asked)
        self.busy_changed.emit()
        self._save()
        told, messages = self._build_context(index)
        self._started_with = len(messages)
        self._agent.start(messages, told, self.search_is_allowed)
        # The user's messages still waiting can now be given to the agent.
        self._queue.offer()

    # The instructions and the messages for the turn at index. The messages are the earlier turns' and then the turn's
    # own, if it has one yet. Compacted turns are left out, since the instructions carry their summary.
    def _build_context(self, index: int) -> tuple[str, list[dict]]:
        told = harness.prompts.build_instructions(self._workspace, self._host) + (
            f"\n\n{harness.prompts.CHAT_INSTRUCTIONS}" if self._calls.mode == "chat" else ""
        )
        if self._subagent:
            told += f"\n\n{harness.prompts.SUBAGENT_INSTRUCTIONS}"
        policy = self._files.policy
        if self._files.outside:
            told += f"\n\n{harness.prompts.OUTSIDE_INSTRUCTIONS}"
        if not self._commands.sandboxed:
            told += f"\n\n{harness.prompts.UNSANDBOXED_INSTRUCTIONS}"
        if policy.scratch is not None:
            network = "" if policy.scratch_network else " It can't reach the network."
            told += f"\n\n{harness.prompts.SCRATCH_INSTRUCTIONS.format(scratch=policy.scratch, network=network)}"
        if self._artifacts is not None:
            if policy.artifacts is not None:
                reach = (
                    "The file tools and commands reach them by their paths, scratch commands too: change a page with "
                    "edit_file, and make what it shows, like images, beside it, to link by name."
                )
            else:
                reach = "Only make_artifact reaches them: change a page by making it again, with what it shows in it."
            told += f"\n\n{harness.prompts.ARTIFACTS_INSTRUCTIONS.format(artifacts=self._artifacts, reach=reach)}"
        if policy.added:
            listed = "\n".join(f"- {folder}" for folder in policy.added)
            told += (
                "\n\nThese folders are added besides it, and you work in them as in it, by their absolute paths, "
                f"with the file tools and commands:\n{listed}"
            )
        # The memories are listed once, when the session starts. Saving one later then leaves the instructions as the
        # provider cached them.
        if self._remembered is None:
            self._remembered = harness.memories.search_memories(self._memories)
        told += f"\n\n{harness.prompts.MEMORIES_INSTRUCTIONS}\n\n{self._remembered}"
        told += self._compactor.format_summary("session")
        return told, self._conversation.build_messages(self._compactor.summary_cutoff, index, self._read_files)

    # Keeps a file given with a message among the attachments in the session's folder.
    def _keep_attachment(self, name: str, mime_type: str, data: bytes) -> Attachment:
        return gui.dialogues.keep_attachment(self._session_folder, name, mime_type, data)  # ty: ignore

    # Attachments as the files a message is sent with, each {name, mime_type, data}, without any that are gone.
    def _read_files(self, attachments: list[Attachment]) -> list[dict]:
        return gui.dialogues.read_files(self._session_folder, attachments)  # ty: ignore

    # The model that checks commands in Auto mode: the tab's assistant, unless the Settings page picks the main model.
    # A subagent uses its parent's.
    def _get_checker(self) -> PickedBackend:
        if self._subagent:
            return self._subagent["checker"]()
        return (
            self._picked_backend
            if HarnessDefaults(self._settings).checker == "main"
            else self._picked_assistant_backend
        )

    # What the checker is asked about a command: what the user asked in the turn, what the agent said last, and the
    # command, with where it runs.
    def _check_request(self, step: ToolCallStep) -> str:
        turn = self._conversation.turn
        asked = [] if turn.note else [turn.message]
        asked += [s.text for s in turn.steps if isinstance(s, MessageStep) and s.user]
        if not asked:
            last = next(
                (t for t in reversed(self._conversation.turns[: self._conversation.replying]) if not t.note),
                None,
            )
            asked = [last.message] if last is not None else ["(Nothing yet.)"]
        said = harness.transcript.get_last_text(turn)  # ty: ignore
        arguments = step.arguments or {}
        where = "in the sandbox" if self._commands.sandboxed else "outside the sandbox, as the user"
        if arguments.get("background"):
            where += ", in the background" + (", writing to the folder directly" if arguments.get("direct") else "")
        parts = ["What the user asked:\n\n" + "\n\n".join(asked)]
        if said:
            parts.append(f"What the agent said last:\n\n{said[-2000:]}")
        parts.append(f"The command, which runs {where}:\n\n{str(arguments.get('command', ''))[:8000]}")
        return "\n\n".join(parts)

    # A subagent with the session's current settings. It uses the tab's model, or the assistant's if it's quick.
    def _make_subagent(self, key: str, name: str, quick: bool) -> HarnessTab:
        given = {
            "key": key,
            "name": name,
            "picked_backend": self._picked_assistant_backend if quick else self._picked_backend,
            "assistant": self._picked_assistant_backend,
            "checker": self._get_checker,
            "mode": self._calls.mode,
            "outside": self._files.outside,
            "unsandboxed": self._commands.unsandboxed,
            "added": self.added,
            "host": self._host,
            "scratch": self._scratch,
            "artifacts": self._artifacts,
            "folder": self._session_folder,
        }
        subagent = HarnessTab(
            self._recent_workspaces,
            self._workspace,
            None,
            self._settings,
            self._theme,
            self._fonts,
            self._accounts,
            self,
            subagent=given,
        )
        subagent.permission_requested.connect(self.permission_requested)
        return subagent

    def _is_working_in_background(self) -> bool:
        return self._commands.working or self._subagents.busy

    def _run(self, step: ToolCallStep):
        step.state = "running"
        self._view.show(step)
        if step.arguments is None:
            self._calls.finish(step, "Its arguments weren't valid JSON.", True)
            return
        if step.name == "run" and step.arguments.get("background"):
            self._commands.run_background(step, self._conversation.turn)
            return
        if step.name in ("command_output", "kill_command"):
            self._commands.look(step)
            return
        if step.name == "task":
            self._subagents.start(step, self._conversation.turn)  # ty: ignore
            return
        if step.name == "run":
            self._commands.run(step, self._conversation.turn)
            return
        try:
            if step.name in ("recall", "remember", "memorize", "forget"):
                result = harness.memories.run_tool(self._memories, step.name, step.arguments)
            elif step.name == "make_artifact":
                result, made = harness.artifacts.run_tool(self._artifacts, step.arguments)  # ty: ignore
                step.artifact = str(made)
                # If the file tools reach the artifact, the agent can edit it now without reading it first.
                if self._files.policy.artifacts is not None:
                    self._files.mark_seen(str(made), step.arguments["content"])
            else:
                result = harness.tools.run_tool(self._files, step.name, step.arguments)
        except ToolError as error:
            self._calls.finish(step, str(error), True)
            return
        # Changes in the scratchpad or the artifacts aren't part of the work, so they aren't reviewed or undone.
        if (
            result["changed"] is not None
            and self._files.find_own(self._files.make_relative(result["changed"][0])) is None
        ):
            path, before = result["changed"]
            path = os.path.normpath(self._files.make_relative(path))
            try:
                after = self._files.read_contents(path)
            except ToolError:
                after = None
            harness.transcript.record_change(self._conversation.turn, path, before, after)  # ty: ignore
        if "diff" in result:
            step.diff = result["diff"]
        self._calls.finish(step, result["content"])

    # Ends the turn being worked on, with an error if it failed. Calls that didn't run, as when the turn was stopped,
    # get a result saying so, so the conversation can go on from their answer.
    def _end_turn(self, error: str | None):
        if self._conversation.replying is None:
            return
        index = self._conversation.replying
        text = self._conversation.text
        batch = self._calls.stop(harness.conversation.STOPPED)
        took = gui.response_blocks.format_duration(time.monotonic() - self._asked)
        sent = self._agent.messages[self._started_with :]
        turn = self._conversation.end_turn(error, took, sent, batch)
        # The replies that hold the turn's last steps are shown again now that it has ended.
        self._view.end_turn(index, [*filter(None, [text]), *batch])
        self.busy_changed.emit()
        self._save()
        self.response_finished.emit(1 if error else 0)
        if index == 0 and not error and self._name is None:
            text = self.last_output[:2000]
            self._title_namer.ask(
                [{"role": "user", "content": f"The request:\n\n{turn.message}\n\nThe reply:\n\n{text}"}]
            )
        # Messages still waiting are judged again in the next turn; the harness's notes go with the next results.
        self._queue.hold()
        self._go_on()

    # Stops the agent and the command it's running, keeping what came so far. Returns the messages that were waiting.
    def _stop(self) -> list[str]:
        waiting = self._unqueue()
        self._notes = []
        if self._compactor.running:
            count = self._compactor.cancel()
            # The message that waited for the compacting is taken back, with its files.
            if self._waiting is not None:
                turn = self._conversation.turns[self._waiting]
                self._pending_attachments.put_back(turn.attached)
                waiting = [turn.message, *waiting]
                self._drop_turns(self._waiting)
            self._end_compacting(count, "It was stopped.", 1)  # ty: ignore
        if self._conversation.replying is not None:
            self._agent.cancel()
            self._commands.stop(harness.conversation.STOPPED)
            self._end_turn(None)
        return waiting

    # Takes the waiting messages out of the queue, with their blocks, and returns their texts. Their attached files are
    # attached again, for the next message.
    def _unqueue(self) -> list[str]:
        waiting = self._queue.clear()
        self._pending_attachments.put_back([file for item in waiting for file in item["attached"]])
        return [item["text"] for item in waiting]

    def _refill_input(self, messages: list[str]):
        if messages := [message for message in messages if message]:
            self.fill_requested.emit("\n\n".join(messages))

    # Retrying or rewinding the turn at index drops what came after it. If the turns from index on changed files, or
    # still have work in the background, the user is first asked whether to undo the changes.
    def _ask_about_changes(self, action: str, index: int):
        changes = set(self._conversation.collect_changes(index))
        working = False
        for turn in self._conversation.turns[index:]:
            for step in turn.tool_calls:
                if (subagent := self._subagents.find_working_on(step)) is not None:
                    working = True
                    changes |= set(subagent.collect_changes())
                working = working or self._commands.is_running(step)
        if not changes and not working:
            self._go_back(action, index, False)
            return
        paths = sorted(changes)
        listed = "\n".join(f"- {ai.markdown.make_code_span(path)}" for path in paths[:8])
        listed += f"\n\n… and {len(paths) - 8} more" if len(paths) > 8 else ""
        count = "1 file" if len(paths) == 1 else f"{len(paths)} files"
        text = f"Undo the changes the agent made to {count} since then?\n\n{listed}" if paths else ""
        if working:
            text = text or "Undo the changes the agent made since then?"
            text += "\n\nWhat it still has working in the background is stopped, and what that wrote counts too."
        self.answer_requested.emit(
            {"name": f"{action}:{index}", "text": text, "button": "Undo changes", "other": "Keep files"}
        )

    def _go_back(self, action: str, index: int, undo: bool):

        # Stops the background commands and subagents these turns started, without telling the agent. What they wrote so
        # far counts as the turns' changes, for a rewind to undo or keep.
        def stop_started(turns: list[SessionTurn]):
            for turn in turns:
                for step in turn.tool_calls:
                    self._commands.drop(step)
                    self._subagents.drop(step)

        waiting = self._stop()
        stop_started(self._conversation.turns[index:])
        self._files.seen.clear()
        changes = self._conversation.collect_changes(index)
        skipped = []
        if undo:
            # What it changed outside the workspace is undone too, even with outside mode off now.
            outside, self._files.outside = self._files.outside, True
            for path, change in changes.items():
                try:
                    if self._files.read_contents(path) != change.get("after"):
                        skipped.append(path)
                    elif change["before"] is None:
                        self._files.delete(path)
                    else:
                        self._files.write(path, change["before"])
                except ToolError:
                    skipped.append(path)
            self._files.outside = outside
        # Messages sent while the agent worked on the turn are merged into the turn's own: a retry sends them with it,
        # and a rewind puts them back in the input with it.
        message, attached, included = self._conversation.merge_messages(index)
        if action == "retry":
            turn = self._conversation.turns[index]
            turn.message = message
            turn.attached = attached
            turn.included = included
            turn.changes = {}
            self._drop_turns(index + 1)
            self._view.retry_turn(index, message, ai.attachments.make_chips([*attached, *included]))
            self._ask(index)
            self._refill_input(waiting)
        else:
            self._drop_turns(index)
            self._save()
            self._pending_attachments.put_back(attached)
            self._refill_input([message, *waiting])
        if skipped:
            self.error_popup_requested.emit(
                "These files changed since the agent changed them, so they were left alone:\n\n"
                + "\n".join(f"- {ai.markdown.make_code_span(path)}" for path in skipped)
            )

    def _drop_turns(self, count: int):
        if count < self._compactor.summary_cutoff:
            self._forget_summary()
        if self._waiting is not None and self._waiting >= count:
            self._waiting = None
        del self._conversation.turns[count:]
        self._view.drop_turns(count)

    # A session is first saved with its first turn. Rewinding all its turns leaves it saved, with none.
    def _save(self):
        self.name_changed.emit()
        self.sent_attachments_changed.emit()
        first = not self._turns_file.exists()
        if self._deleted or self._subagent or (first and not self._conversation.turns):
            return
        try:
            # The session's settings, only in memory until now, go to its folder with its first save, its pin among
            # them.
            if first:
                self._settings.move_to(self._session_folder / gui.dialogues.SETTINGS_FILE)  # ty: ignore
            self._sessions.save(self._turns_file, self._build_session(self._conversation.turns))
        except OSError as error:
            self.error_popup_requested.emit(f"Couldn't save the session: {error.strerror}")
            return
        if first:
            self.target_changed.emit()

    # The session as it's saved, with only the given turns.
    def _build_session(self, turns: list[SessionTurn]) -> Dialogue[SessionTurn]:
        summary, cutoff = self._compactor.get_saved_summary(len(turns))
        session = Dialogue(
            name=self.name,  # ty: ignore
            num_tokens=self._usage.total,
            compaction_summary=summary,
            summary_cutoff=cutoff,
            turns=list(turns),
        )
        return session

    # Saves a copy of the session up to the turn at index and opens it in a new tab, with a copy of its scratchpad and
    # artifacts, as far as they can be copied. Returns why it couldn't be saved, or None. The workspace isn't copied,
    # so the fork can't undo what the agent changed before it.
    def _fork(self, index: int) -> str | None:
        # The fork's turns are copies, since the artifacts its steps name are its own.
        turns = [copy.deepcopy(dataclasses.replace(turn, changes={})) for turn in self._conversation.turns[: index + 1]]
        fork = self._build_session(turns)
        fork.name = f"{self.name} (Fork)"
        fork.num_tokens = sum(turn.num_tokens for turn in turns)
        path = self._sessions.make_dialogue_folder() / gui.dialogues.TURNS_FILE
        artifacts = (path.parent / harness.sessions.ARTIFACTS_FOLDER).resolve()
        for step in [step for turn in turns for step in turn.tool_calls if step.artifact]:
            step.artifact = str(artifacts / Path(step.artifact).name)
        try:
            gui.dialogues.copy_attachments(self._session_folder, path.parent, fork.attachments)  # ty: ignore
            self._settings.copy_to(path.parent / gui.dialogues.SETTINGS_FILE)
            self._sessions.save(path, fork)
        except OSError as error:
            return f"Couldn't save the fork: {error.strerror}"
        for folder, target in [
            (self._scratch, path.parent / harness.sessions.SCRATCH_FOLDER),
            (self._artifacts, artifacts),
        ]:
            if folder is not None and folder.exists():
                with contextlib.suppress(OSError):
                    shutil.copytree(folder, target, symlinks=True)
        self.open_requested.emit(QUrl.fromLocalFile(str(path)))
        return None

    # Asks the assistant to summarize the turns before count that the last summary doesn't cover, together with that
    # summary. asked is whether /compact asked for it.
    def _compact(self, count: int, asked: bool = False):
        turns = self._conversation.turns[self._compactor.summary_cutoff : count]
        parts = harness.transcript.summarize_turns(turns, self._read_files)
        self._view.show_compacting(count, asked)
        self._compactor.start(count, parts)
        self.busy_changed.emit()

    # Goes on with the message that waited for the compacting, or else the first waiting message, or else the harness's
    # notes.
    def _go_on(self):
        waiting, self._waiting = self._waiting, None
        if waiting is not None and waiting < len(self._conversation.turns):
            self._ask(waiting)
        elif self._queue.items and self._conversation.replying is None:
            item, row = self._queue.pop()
            self._begin_turn(item["text"], row, item["attached"], item["included"])
        elif self._notes and self._conversation.replying is None:
            notes, self._notes = self._notes, []
            files = [file for note in notes for file in note["included"]]
            self._begin_turn(
                "\n\n".join(note["text"] for note in notes),
                self._view.add(harness.conversation_view.make_block()),
                [],
                files,
                note=True,
            )

    def _end_compacting(self, count: int, text: str, status: int):
        self._view.end_compacting(count, text, status)
        self.busy_changed.emit()

    # A summary no longer stands once a turn it covers is asked again or dropped.
    def _forget_summary(self):
        self._view.forget_summary(self._compactor.summary_cutoff)
        self._compactor.forget()

    def _show_usage(self):
        self._status.right.show(  # ty: ignore
            gui.status.build_usage(self._picked_backend, self._usage.total, self._picked_assistant_backend)
        )
