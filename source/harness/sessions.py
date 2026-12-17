from dataclasses import dataclass
from typing import Self
from gui.dialogues import Attachment, DialogueTurn, SavedDialogues, WebSearch

import dataclasses

import gui.dialogues

SCRATCH_FOLDER = "scratch"
ARTIFACTS_FOLDER = "artifacts"


@dataclass
class TextStep:
    text: str = ""
    searches: list[WebSearch] = dataclasses.field(default_factory=list)
    kind: str = "text"


@dataclass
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


@dataclass
class MessageStep:
    text: str = ""
    attached: list[Attachment] = dataclasses.field(default_factory=list)
    included: list[Attachment] = dataclasses.field(default_factory=list)
    user: bool = False
    kind: str = "message"


@dataclass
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

    @property
    def attachments(self) -> list[Attachment]:
        attachments = [*self.attached, *self.included]
        for step in self.steps:
            if isinstance(step, MessageStep):
                attachments += [*step.attached, *step.included]
        return attachments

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
                    step.searches = gui.dialogues.parse_web_searches(step.searches)
                elif isinstance(step, MessageStep):
                    step.attached = gui.dialogues.parse_attachments(step.attached)
                    step.included = gui.dialogues.parse_attachments(step.included)
                steps.append(step)
            return steps

        known = {field.name: saved[field.name] for field in dataclasses.fields(cls) if field.name in saved}
        turn = cls(**known)
        turn.attached = gui.dialogues.parse_attachments(turn.attached)
        turn.included = gui.dialogues.parse_attachments(turn.included)
        turn.steps = parse_steps(turn.steps)
        return turn


class SavedSessions(SavedDialogues[SessionTurn]):
    TURN = SessionTurn
    ICON = "\uea82"
    NOT_FOUND = "No sessions match."
    NONE_SAVED = "No sessions are saved here yet."
    DELETE_EVERY = "Delete every session here?"
    DELETE_UNPINNED = "Delete every session here that isn't pinned?"
