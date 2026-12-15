from pathlib import Path, PurePath
from PySide6.QtCore import QObject, QUrl
from ai.picked_backend import PickedModel
from gui.markdown import WebSearch
from gui.saved_dialogues import Attachment, SavedDialogues
from gui.settings import Settings
from shell.ssh import SshHost

import contextlib
import dataclasses
import json
import re

import PySide6.QtCore

import gui.saved_dialogues
import gui.status
import harness.pending_changes
import harness.review
import places
import shell.ssh

# Holds a folder for each workspace, named by get_workspace_folder.
FOLDER = places.DATA / "harness"


def describe_folder(folder: PurePath | str) -> str:
    # A folder on another machine shows as host:folder.
    if (remote := shell.ssh.parse_target(str(folder))) is not None:
        arguments, folder = remote
        return f"{SshHost(arguments).name}:{folder}"
    folder = Path(folder)
    home = Path.home()
    if folder == home:
        return "~"
    return "~/" + str(folder.relative_to(home)) if folder.is_relative_to(home) else str(folder)


# A workspace's own folder. It holds sessions, with a folder per session for its scratchpad and layers, the agents'
# memories, and a settings.toml that overrides the shared settings in its sessions. It's named for the workspace's
# path, and for the host too if the workspace is on another machine.
def get_workspace_folder(key: str) -> Path:
    name = describe_folder(key) if shell.ssh.parse_target(key) is not None else key
    return FOLDER / (re.sub(r"[^\w.@]+", "-", name).strip("-") or "root")


# The key a workspace's sessions are saved under, from the target a tab opens it by. For a workspace on another
# machine, the key is what shell.ssh.make_target writes, which can differ from the target's text.
def get_key(target: QUrl) -> str:
    if target.isLocalFile():
        return target.toLocalFile()
    found = shell.ssh.parse_target(target.toString(QUrl.ComponentFormattingOption.FullyEncoded))
    return shell.ssh.make_target(*found) if found is not None else target.toString()


# The workspace of the session saved at path, or None if the file can't be read as one.
def read_workspace(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    workspace = data.get("workspace") if isinstance(data, dict) else None
    return workspace if isinstance(workspace, str) else None


# A session's scratchpad, given the file the session is or will be saved in.
def get_scratchpad(path: Path) -> Path:
    return path.parent / "scratch"


def get_artifacts(path: Path) -> Path:
    return path.parent / "artifacts"


# Where a workspace's agents keep memories for later sessions. The folder is made with the first memory.
def get_memories(key: str) -> Path:
    return get_workspace_folder(key) / "memories"


# What the agent said, with the web searches it made on the way. A step's kind names its class in the saved file.
@dataclasses.dataclass
class TextStep:
    text: str = ""
    searches: list[WebSearch] = dataclasses.field(default_factory=list)
    kind: str = "text"


# A call of one of the agent's tools. arguments is None if they weren't valid JSON. state is waiting, asking, checking,
# running, done or failed, and content is what the agent is told of it. A failed call keeps the reason, and one the
# checker doubted keeps the doubt. An edit keeps its diff, and make_artifact the page it made. A command keeps its exit
# code, and one in the background also its name there, a note on how it ended and the label the assistant gave it. A
# task keeps its subagent's key, whether the subagent has ended, and its reply.
@dataclasses.dataclass
class ToolCallStep:
    id: str = ""
    name: str = ""
    arguments: dict | None = None
    state: str = "waiting"
    content: str = ""
    failed: bool = False
    reason: str = ""
    doubt: str = ""
    duration: str = ""
    diff: str = ""
    artifact: str = ""
    code: int | None = None
    background: str = ""
    note: str = ""
    label: str = ""
    subagent: str = ""
    ended: bool = False
    reply: str | None = None
    kind: str = "call"


# A message given to the agent with its calls' results, while it worked. user is whether the user sent it, not the
# harness.
@dataclasses.dataclass
class MessageStep:
    text: str = ""
    attached: list[Attachment] = dataclasses.field(default_factory=list)
    included: list[Attachment] = dataclasses.field(default_factory=list)
    user: bool = False
    kind: str = "message"


# A message and the agent's work on it. note is whether the harness sent the message, not the user. Its messages are
# what later turns send the agent, and its changes are {path: {before, after}}. context is how many tokens its last
# request filled of the model's context.
@dataclasses.dataclass
class Turn:
    note: bool = False
    message: str = ""
    steps: list[TextStep | ToolCallStep | MessageStep] = dataclasses.field(default_factory=list)
    messages: list[dict] = dataclasses.field(default_factory=list)
    error: str | None = None
    duration: str = ""
    model: str = ""
    num_tokens: int = 0
    truncated: bool = False
    changes: dict[str, dict] = dataclasses.field(default_factory=dict)
    attached: list[Attachment] = dataclasses.field(default_factory=list)
    included: list[Attachment] = dataclasses.field(default_factory=list)
    context: int = 0

    @property
    def tool_calls(self) -> list[ToolCallStep]:
        tool_calls = [step for step in self.steps if isinstance(step, ToolCallStep)]
        return tool_calls


# A session as it's saved. workspace is the key its workspace's sessions are saved under. Its name is None until then.
# search_is_allowed is whether the agent can search the web, or None in a session that doesn't say. added is the
# folders /add-dir added. compaction_summary is as ai.compactor.Compactor keeps it.
@dataclasses.dataclass
class Session:
    workspace: str = ""
    name: str | None = None
    picked_model: PickedModel = dataclasses.field(default_factory=PickedModel)
    picked_assistant: PickedModel = dataclasses.field(default_factory=PickedModel)
    num_tokens: int = 0
    search_is_allowed: bool | None = None
    outside: bool = False
    unsandboxed: bool = False
    added: list[str] = dataclasses.field(default_factory=list)
    compaction_summary: dict | None = None
    turns: list[Turn] = dataclasses.field(default_factory=list)

    # The files given with its messages, those sent while the agent worked included.
    @property
    def attachments(self) -> list[Attachment]:
        attachments = []
        for turn in self.turns:
            attachments += [*turn.attached, *turn.included]
            for step in turn.steps:
                if isinstance(step, MessageStep):
                    attachments += [*step.attached, *step.included]
        return attachments

    # The session that a saved file's data holds. The file may have been changed by hand, so a turn or a file that
    # isn't as expected is left out.
    @classmethod
    def parse(cls, data: dict) -> Session:
        def parse_steps(items) -> list[TextStep | ToolCallStep | MessageStep]:
            classes = {"text": TextStep, "call": ToolCallStep, "message": MessageStep}
            steps = []
            for item in items if isinstance(items, list) else []:
                made = classes.get(item.get("kind")) if isinstance(item, dict) else None
                if made is None:
                    continue
                known = {field.name: item[field.name] for field in dataclasses.fields(made) if field.name in item}
                step = made(**known)
                if isinstance(step, TextStep):
                    found = step.searches if isinstance(step.searches, list) else []
                    step.searches = [
                        WebSearch(search["query"], search["at"])
                        for search in found
                        if isinstance(search, dict)
                        and isinstance(search.get("query"), str)
                        and isinstance(search.get("at"), int)
                    ]
                elif isinstance(step, MessageStep):
                    step.attached = gui.saved_dialogues.parse_attachments(step.attached)
                    step.included = gui.saved_dialogues.parse_attachments(step.included)
                steps.append(step)
            return steps

        turns = []
        for saved in data["turns"]:
            if not isinstance(saved, dict):
                continue
            known = {field.name: saved[field.name] for field in dataclasses.fields(Turn) if field.name in saved}
            turn = Turn(**known)
            turn.attached = gui.saved_dialogues.parse_attachments(turn.attached)
            turn.included = gui.saved_dialogues.parse_attachments(turn.included)
            turn.steps = parse_steps(turn.steps)
            turns.append(turn)
        num_tokens = data.get("num_tokens")
        search_is_allowed = data.get("search_is_allowed")
        session = cls(
            workspace=data["workspace"],
            name=data["name"],
            picked_model=PickedModel.parse(data.get("picked_model")),
            picked_assistant=PickedModel.parse(data.get("picked_assistant")),
            num_tokens=num_tokens if isinstance(num_tokens, int) else 0,
            search_is_allowed=search_is_allowed if isinstance(search_is_allowed, bool) else None,
            outside=bool(data.get("outside", False)),
            unsandboxed=bool(data.get("unsandboxed", False)),
            added=[folder for folder in data.get("added", []) if isinstance(folder, str)],
            compaction_summary=data.get("compaction_summary"),
            turns=turns,
        )
        return session

    # The session as the data its file holds.
    def dump(self) -> dict:
        return dataclasses.asdict(self)


# The sessions saved in one workspace, each in a folder of its own with its workspace and turns. Two workspaces whose
# paths give their folders the same name share that folder, so a session there that the other one saved isn't among
# these.
class SavedSessions(SavedDialogues):
    # Repeats changed for rows, because a property can't be notified by a signal inherited from the base class.
    rows_changed = PySide6.QtCore.Signal()

    def __init__(self, workspace: str, settings: Settings, parent: QObject | None = None):
        self._workspace = workspace
        super().__init__(get_workspace_folder(workspace) / "sessions", settings, parent)
        self.changed.connect(self.rows_changed)

    # The sessions as rows for a list, like the start screen's. The last row deletes all but the pinned.
    @PySide6.QtCore.Property(list, notify=rows_changed)
    def rows(self) -> list[dict]:
        return self.find_sessions("")

    # The sessions whose names have every word of the query, as rows with their targets, the pinned first. current is
    # the target of the tab's own session, whose row is marked. With no query, a last row deletes all but the pinned.
    @PySide6.QtCore.Slot(str, result=list)
    def find_sessions(self, query: str = "", current: str = "") -> list[dict]:
        words = query.casefold().split()
        rows = []
        for path in self.paths:
            if not all(word in self.get_name(path).casefold() for word in words):
                continue
            target = QUrl.fromLocalFile(str(path)).toString()
            # Codicons' history.
            rows.append(self.make_row(path, "", "muted", current=target == current))
        if not rows:
            return [gui.status.make_row("note", "No sessions match." if words else "No sessions are saved here yet.")]
        if not words and not all(self.is_pinned(path) for path in self.paths):
            some = any(self.is_pinned(path) for path in self.paths)
            question = "Delete every session here that isn't pinned?" if some else "Delete every session here?"
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            row = gui.status.make_row("item", "Delete all", "\uea81", "red", action="delete_all", confirm=confirm)
            rows.append(row)
        return rows

    # One of a session's buttons in a list was clicked. Deleting a session deletes its folder, with its scratchpad and
    # its commands' pending changes, and then the workspace's folder if nothing's left in it. Only this and deleting old
    # sessions delete them.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name: str, target: str):
        if name == "delete":
            path = Path(QUrl(target).toLocalFile())
            if path in self._names:
                self._delete_for_user(path)
        else:
            super().act(name, target)

    # Deletes every session here that isn't pinned, as the last row of a list does.
    @PySide6.QtCore.Slot()
    def delete_all(self):
        unpinned = [path for path in self.paths if not self.is_pinned(path)]
        for path in unpinned:
            self._delete_for_user(path)

    # The session saved at path, or None if it isn't there, can't be read or isn't valid.
    def load_session(self, path: Path) -> Session | None:
        data = self.load(path)
        return Session.parse(data) if data is not None else None

    def save_session(self, path: Path, session: Session, pin: bool = False):
        self.save(path, session.dump(), pin)

    def _validate(self, data) -> bool:
        return (
            super()._validate(data) and data.get("workspace") == self._workspace and isinstance(data.get("turns"), list)
        )

    def _delete_old(self, path: Path):
        self.delete(path)
        self._delete_folder(path)

    def _delete_for_user(self, path: Path):
        self.delete(path)
        self.deleted_by_user.emit(QUrl.fromLocalFile(str(path)).toString())
        self._delete_folder(path)

    def _delete_folder(self, path: Path):
        harness.review.forget_worktrees(path.parent)
        harness.pending_changes.remove(path.parent)
        for empty in (path.parent.parent, path.parent.parent.parent):
            with contextlib.suppress(OSError):
                empty.rmdir()
