from collections.abc import Callable
from gui.dialogues import Attachment
from harness.sessions import MessageStep, SessionTurn, TextStep, ToolCallStep

import re

import harness.tools

# The most lines of a call's details shown.
DETAIL_LINES = 60
# How many characters of the start and of the end of a command's output the model is told. The middle is cut.
OUTPUT_HEAD_CHARACTERS = 10_000
OUTPUT_TAIL_CHARACTERS = 20_000
ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


# The given files that are text, each {name, mime_type, data}, joined into one text with each under its name, for where
# files can't be attached.
def read_attached_text(files: list[dict], most: int = 4000) -> str:
    texts = []
    for file in files:
        if file["mime_type"] == "text/plain":
            texts.append(f"{file['name']}:\n{file['data'].decode(errors='replace')[:most]}")
    return "\n\n".join(texts)


# A command's output as plain text: without escape sequences, with only what was last written over each line, and
# with its middle cut if it's long.
def make_plain(data: bytes) -> str:
    text = ANSI.sub(b"", data).decode(errors="replace").replace("\r\n", "\n")
    text = "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n")).strip("\n")
    if len(text) > OUTPUT_HEAD_CHARACTERS + OUTPUT_TAIL_CHARACTERS:
        cut = len(text) - OUTPUT_HEAD_CHARACTERS - OUTPUT_TAIL_CHARACTERS
        text = f"{text[:OUTPUT_HEAD_CHARACTERS]}\n\n(… {cut} characters cut …)\n\n{text[-OUTPUT_TAIL_CHARACTERS:]}"
    return text


# What the agent said last in a turn.
def get_last_text(turn: SessionTurn) -> str:
    return next((step.text for step in reversed(turn.steps) if isinstance(step, TextStep) and step.text), "")


# Counts a file as changed in the turn: what it held before its first change there, and what it holds now.
def record_change(turn: SessionTurn, path: str, before: str | dict | None, after: str | dict | None):
    turn.changes.setdefault(path, {"before": before})["after"] = after


# What a call's line shows when it's clicked, as Markdown, or "" for nothing. printed is what the call's command has
# printed so far, if that's known. preview is the diff of what a call waiting to be allowed would change.
def build_details(step: ToolCallStep, printed: bytes | None = None, preview: str | None = None) -> str:

    def fence_text(text: str, language: str = "") -> str:
        longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
        fence = "`" * max(3, longest + 1)
        return f"{fence}{language}\n{text}\n{fence}"

    arguments = step.arguments or {}
    name = step.name
    if harness.tools.find_tool(name).edits:
        diff = step.diff or (preview if step.state == "asking" else "")
        if not diff:
            return ""
        lines = diff.split("\n")
        return fence_text("\n".join(lines[: DETAIL_LINES * 2]), "diff")
    if name == "run":
        if step.state == "asking":
            return fence_text(str(arguments.get("command", "")), "sh")
        text = step.content if printed is None else make_plain(printed)
        if not text.strip():
            return ""
        return fence_text("\n".join(text.split("\n")[-DETAIL_LINES:]))
    if name == "task":
        return step.reply or ""
    # A memory saved shows what it holds now.
    if name == "memorize":
        return fence_text(str(arguments.get("content", "")), "markdown")
    if name in ("list_files", "search_files", "command_output", "recall", "remember") and step.state == "done":
        return fence_text("\n".join(step.content.split("\n")[:DETAIL_LINES]))
    return ""


# Turns as text for the assistant to summarize: for each turn, one part for what was asked and one for the agent's work.
# read_files gives attachments as files with their data, each {name, mime_type, data}.
def summarize_turns(turns: list[SessionTurn], read_files: Callable[[list[Attachment]], list[dict]]) -> list[str]:

    def summarize_work(turn: SessionTurn) -> str:
        parts = []
        for step in turn.steps:
            if isinstance(step, TextStep):
                parts.append(step.text)
                continue
            if isinstance(step, MessageStep):
                note = f"{step.text}\n\n{read_attached_text(read_files(step.included))}".strip()
                parts.append(f"(The user, while it worked: {step.text})" if step.user else note)
                continue
            tool = harness.tools.find_tool(step.name)
            parts.append(f"{tool.done} {(step.arguments or {}).get(tool.subject, '')}".strip())
            result = step.diff or (step.content if step.name == "run" else "")
            if result:
                parts.append(result[:2000])
        return "\n\n".join(parts) or turn.error or "(Nothing.)"

    parts = []
    for turn in turns:
        if turn.note:
            parts += [f"The harness:\n\n{turn.message}\n\n{read_attached_text(read_files(turn.included))}".strip()]
        else:
            names = ", ".join(item.name for item in [*turn.attached, *turn.included])
            said = f"{turn.message}\n\n(With {names})" if names else turn.message
            parts += [f"The user:\n\n{said}"]
        parts += [f"The agent:\n\n{summarize_work(turn)}"]
    return parts
