from pathlib import Path, PurePath
from typing import Self
from PySide6.QtCore import QUrl
from gui.markdown import WebSearch
from gui.saved_dialogues import Attachment, DialogueTurn, SavedDialogues
from shell.ssh import SshHost

import dataclasses
import re

import gui.saved_dialogues
import harness.pending_changes
import places
import shell.ssh

# Holds a folder for each workspace, named by get_workspace_folder.
FOLDER = places.DATA / "harness"
WORKSPACE = "workspace.txt"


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
# memories, a settings.toml that overrides the shared settings in its sessions, and the workspace's key in WORKSPACE.
# It's named for the workspace's path, and for the host too if the workspace is on another machine, with a number after
# that if another workspace's folder has the name.
def get_workspace_folder(key: str) -> Path:
    described = describe_folder(key) if shell.ssh.parse_target(key) is not None else key
    name = re.sub(r"[^\w.@]+", "-", described).strip("-") or "root"
    folder, number = FOLDER / name, 1
    while (owner := gui.saved_dialogues.read_text(folder / WORKSPACE)) is not None and owner != key:
        number += 1
        folder = FOLDER / f"{name}-{number}"
    return folder


# The key a workspace's sessions are saved under, from the target a tab opens it by. For a workspace on another
# machine, the key is what shell.ssh.make_target writes, which can differ from the target's text.
def get_key(target: QUrl) -> str:
    if target.isLocalFile():
        return target.toLocalFile()
    found = shell.ssh.parse_target(target.toString(QUrl.ComponentFormattingOption.FullyEncoded))
    return shell.ssh.make_target(*found) if found is not None else target.toString()


# The workspace of the session saved at path, as its workspace's folder has it, or None if it's not in one.
def read_workspace(path: Path) -> str | None:
    return gui.saved_dialogues.read_text(path.parent.parent.parent / WORKSPACE)


# A session's scratchpad, given the file the session is or will be saved in.
def get_scratchpad(path: Path) -> Path:
    return path.parent / "scratch"


def get_artifacts(path: Path) -> Path:
    return path.parent / "artifacts"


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
class SessionTurn(DialogueTurn):
    note: bool = False
    message: str = ""
    steps: list[TextStep | ToolCallStep | MessageStep] = dataclasses.field(default_factory=list)
    messages: list[dict] = dataclasses.field(default_factory=list)
    error: str | None = None
    duration: str = ""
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

    # The files given with its messages, those sent while the agent worked included.
    @property
    def attachments(self) -> list[Attachment]:
        attachments = [*self.attached, *self.included]
        for step in self.steps:
            if isinstance(step, MessageStep):
                attachments += [*step.attached, *step.included]
        return attachments

    # What the user and the agent said. The harness's notes are left out.
    @property
    def searchable_text(self) -> str:
        said = [
            step.text
            for step in self.steps
            if isinstance(step, TextStep) or (isinstance(step, MessageStep) and step.user)
        ]
        texts = said if self.note else [self.message, *said]
        text = "\n".join(texts)
        return text

    @classmethod
    def parse(cls, saved: dict) -> Self:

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

        known = {field.name: saved[field.name] for field in dataclasses.fields(cls) if field.name in saved}
        turn = cls(**known)
        turn.attached = gui.saved_dialogues.parse_attachments(turn.attached)
        turn.included = gui.saved_dialogues.parse_attachments(turn.included)
        turn.steps = parse_steps(turn.steps)
        return turn


class SavedSessions(SavedDialogues[SessionTurn]):
    TURN = SessionTurn
    ICON = "\uea82"
    NOT_FOUND = "No sessions match."
    NONE_SAVED = "No sessions are saved here yet."
    DELETE_EVERY = "Delete every session here?"
    DELETE_UNPINNED = "Delete every session here that isn't pinned?"

    # A session's folder holds its commands' pending changes, which can have folders that can't be read or written.
    def _remove_folder(self, folder: Path):
        harness.pending_changes.remove(folder)
