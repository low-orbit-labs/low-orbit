from collections.abc import Callable
from pathlib import Path
from gui.saved_dialogues import Attachment
from harness.saved_sessions import MessageStep, SessionTurn, TextStep, ToolCallStep

import re

import harness.tools

# Codicons' chevrons, after a line whose details can be shown, pointing down while they are.
CHEVRON = "\ueab6"
CHEVRON_OPEN = "\ueab4"
# The most lines of a call's details shown.
DETAIL_LINES = 60
# How many characters of the start and of the end of a command's output the model is told. The middle is cut.
OUTPUT_HEAD = 10_000
OUTPUT_TAIL = 20_000
ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


def fence_text(text: str, language: str = "") -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text}\n{fence}"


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
    if len(text) > OUTPUT_HEAD + OUTPUT_TAIL:
        cut = len(text) - OUTPUT_HEAD - OUTPUT_TAIL
        text = f"{text[:OUTPUT_HEAD]}\n\n(… {cut} characters cut …)\n\n{text[-OUTPUT_TAIL:]}"
    return text


# What the agent said last in a turn.
def get_last_text(turn: SessionTurn) -> str:
    return next((step.text for step in reversed(turn.steps) if isinstance(step, TextStep) and step.text), "")


# Counts a file as changed in the turn: what it held before its first change there, and what it holds now.
def record_change(turn: SessionTurn, path: str, before: str | dict | None, after: str | dict | None):
    turn.changes.setdefault(path, {"before": before})["after"] = after


# A call as a line in its reply, as (parts, style, href), with parts in the form gui.markdown.render takes. The style
# is red if the call failed, and yellow while it waits to be allowed. printed and preview are as build_details takes
# them. shown is whether the line's details show, which its chevron reflects.
def build_line(
    step: ToolCallStep, subagents: dict, printed: bytes | None = None, preview: str | None = None, shown: bool = False
) -> tuple[list[tuple[str, str]], str, str]:
    arguments = step.arguments or {}
    state = step.state
    name = step.name
    tool = harness.tools.find_tool(name)
    doing, done, subject = tool.doing, tool.done, arguments.get(tool.subject, "")
    # kind is how the subject is shown, as code unless set otherwise. after is the text that follows the subject, and
    # ended is the text that follows that once the call is done.
    kind, after, ended = "code", "", ""
    if tool.edits and step.diff:
        lines = step.diff.split("\n")
        added = sum(line.startswith("+") for line in lines)
        removed = sum(line.startswith("-") for line in lines)
        ended = f"  +{added} −{removed}"
    elif name == "run":
        subject = " ".join(str(subject).split())
        subject = subject if len(subject) <= 80 else subject[:79] + "…"
        after = " in the scratchpad" if arguments.get("scratch") is True else ""
        if arguments.get("background"):
            doing = done = "Started"
            after += " in the background"
            if step.code is not None:
                ended = " · it ended" + (f", exit {step.code}" if step.code else "")
        else:
            ended += f" · {step.duration}" if step.duration else ""
            ended += f" · exit {step.code}" if step.code else ""
    elif name == "task":
        kind = "prose"
        if step.reply is not None:
            ended = " · done"
    elif name == "recall":
        kind = "prose"
        # recall without a query lists every memory.
        if not subject:
            doing, done = "Recalling memories", "Recalled memories"
    # A call that the checker turned down or couldn't check says why.
    if state == "asking":
        verb, note, style = tool.asks, f" — {step.doubt}" if step.doubt else "", "yellow"
    elif state in ("waiting", "checking", "running"):
        verb, note, style = doing, "…", ""
    elif step.failed:
        verb, note, style = done, f"{ended} — {step.reason}".rstrip(" —"), "red"
    else:
        verb, note, style = done, ended, ""
    if name == "task":
        href = f"action:transcript:{step.id}" if step.subagent in subagents else f"action:details:{step.id}"
    elif step.artifact:
        href = Path(step.artifact).as_uri()
    else:
        href = f"action:details:{step.id}" if build_details(step, printed, preview) else ""
    parts = [
        (f"{tool.icon} ", "icon"),
        (f"{verb} " if subject else verb, "prose"),
        (subject, kind),
        (after + note, "prose"),
    ]
    if href.startswith("action:details:"):
        parts += [(" ", "prose"), (CHEVRON_OPEN if shown else CHEVRON, "icon")]
    return parts, style, href


# What a call's line shows when it's clicked, as Markdown, or "" for nothing. printed is what the call's command has
# printed so far, if that's known. preview is the diff of what a call waiting to be allowed would change.
def build_details(step: ToolCallStep, printed: bytes | None = None, preview: str | None = None) -> str:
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
