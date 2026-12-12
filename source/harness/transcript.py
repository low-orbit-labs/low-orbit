import base64
import pathlib
import re

import harness.memories
import harness.tools

# The icon on each kind of call's line in a reply: Codicons' file, folder, search and edit. Commands have
# TERMINAL_ICON, and subagents SUBAGENT_ICON.
CALL_ICONS = {
    "read_file": "\uea7b",
    "list_files": "\uea83",
    "search_files": "\uea6d",
    "write_file": "\uea73",
    "edit_file": "\uea73",
    # Codicons' lightbulb, for the agent's memories.
    **dict.fromkeys(harness.memories.NAMES, "\uea61"),
    # Codicons' globe, for a page opened in the browser.
    "make_artifact": "\ueb01",
}
SUBAGENT_ICON = "\uea7e"
# Codicons' terminal, for a command.
TERMINAL_ICON = ""
# Codicons' chevrons, after a line whose details can be shown, pointing down while they are.
CHEVRON = "\ueab6"
CHEVRON_OPEN = "\ueab4"
# The most lines of a call's details shown.
DETAIL_LINES = 60
# How many characters of the start and of the end of a command's output the model is told. The middle is cut.
OUTPUT_HEAD = 10_000
OUTPUT_TAIL = 20_000
ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


def fenced(text, language=""):
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text}\n{fence}"


# The given files that are text, joined into one text with each under its name, for where files can't be attached.
def attached_text(files, most=4000):
    texts = []
    for file in files:
        if file.get("type") == "text/plain":
            texts.append(f"{file['name']}:\n{base64.b64decode(file['data']).decode(errors='replace')[:most]}")
    return "\n\n".join(texts)


# Text as a file given to the agent with a note.
def text_file(name, text):
    return {"name": name, "type": "text/plain", "data": base64.b64encode(text.encode()).decode()}


# A command's output as plain text: without escape sequences, with only what was last written over each line, and
# with its middle cut if it's long.
def plain(data):
    text = ANSI.sub(b"", data).decode(errors="replace").replace("\r\n", "\n")
    text = "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n")).strip("\n")
    if len(text) > OUTPUT_HEAD + OUTPUT_TAIL:
        cut = len(text) - OUTPUT_HEAD - OUTPUT_TAIL
        text = f"{text[:OUTPUT_HEAD]}\n\n(… {cut} characters cut …)\n\n{text[-OUTPUT_TAIL:]}"
    return text


# What the agent said last in a turn.
def last_text(turn):
    return next((step["text"] for step in reversed(turn["steps"]) if step["kind"] == "text" and step["text"]), "")


# Counts a file as changed in the turn: what it held before its first change there, and what it holds now.
def changed(turn, path, before, after):
    turn["changes"].setdefault(path, {"before": before})["after"] = after


# A call as a line in its reply, as (parts, style, href), with parts in the form gui.markdown.render takes. The style
# is red if the call failed, and yellow while it waits to be allowed. printed and preview are as details takes them.
# shown is whether the line's details show, which its chevron reflects.
def line(step, subagents, printed=None, preview=None, shown=False):
    arguments = step["arguments"] or {}
    state = step["state"]
    command = " ".join(str(arguments.get("command", "")).split())
    command = command if len(command) <= 80 else command[:79] + "…"
    path = arguments.get("path", "")
    pattern = arguments.get("pattern", "")
    background = bool(arguments.get("background"))
    where = " in the scratchpad" if arguments.get("scratch") is True else ""
    name = step["name"]
    # kind is how the subject is shown, as code unless set otherwise. after is the text that follows the subject, and
    # ended is the text that follows that once the call is done.
    kind, after, ended = "code", "", ""
    if name in harness.tools.EDITING:
        verbs = {
            "edit_file": ("Editing", "Edited", "edit"),
            "write_file": ("Writing", "Wrote", "write"),
            "replace": ("Replacing", "Replaced", "replace"),
        }[name]
        doing, done, wants, subject = verbs[0], verbs[1], f"Wants to {verbs[2]}", path
        if step.get("diff"):
            lines = step["diff"].split("\n")
            added = sum(line.startswith("+") for line in lines)
            removed = sum(line.startswith("-") for line in lines)
            ended = f"  +{added} −{removed}"
    elif name == "run" and background:
        doing = done = "Started"
        wants, subject, after = "Wants to run", command, f"{where} in the background"
        if step.get("code") is not None:
            ended = " · it ended" + (f", exit {step['code']}" if step["code"] else "")
    elif name == "run":
        doing, done, wants, subject, after = "Running", "Ran", "Wants to run", command, where
        ended += f" · {step['duration']}" if step.get("duration") else ""
        ended += f" · exit {step['code']}" if step.get("code") else ""
    elif name == "task":
        doing = done = wants = "Subagent:"
        subject, kind = arguments.get("description", ""), "prose"
        if step.get("reply") is not None:
            ended = " · done"
    else:
        words = {
            "read_file": ("Reading", "Read", path),
            "list_files": ("Listing", "Listed", pattern),
            "search_files": ("Searching the files for", "Searched the files for", pattern),
            "command_output": ("Checking", "Checked", arguments.get("id", "")),
            "kill_command": ("Stopping", "Stopped", arguments.get("id", "")),
            "make_artifact": ("Making artifact", "Made artifact", arguments.get("name", "")),
            "recall": ("Recalling memories of", "Recalled memories of", arguments.get("query", "")),
            "remember": ("Remembering", "Remembered", arguments.get("name", "")),
            "memorize": ("Memorizing", "Memorized", arguments.get("name", "")),
            "forget": ("Forgetting", "Forgot", arguments.get("name", "")),
        }.get(name, (name, name, ""))
        # recall without a query lists every memory.
        if name == "recall" and not words[2]:
            words = ("Recalling memories", "Recalled memories", "")
        doing, done, subject = words
        wants = f"Wants to {name}"
        kind = "prose" if name == "recall" else kind
    icon = SUBAGENT_ICON if name == "task" else CALL_ICONS.get(name, TERMINAL_ICON)
    # A call that the checker turned down or couldn't check says why.
    if state == "asking":
        verb, note, style = wants, f" — {step['doubt']}" if step.get("doubt") else "", "yellow"
    elif state in ("waiting", "checking", "running"):
        verb, note, style = doing, "…", ""
    elif step["failed"]:
        verb, note, style = done, f"{ended} — {step.get('reason', '')}".rstrip(" —"), "red"
    else:
        verb, note, style = done, ended, ""
    if name == "task":
        href = (
            f"action:transcript:{step['id']}" if step.get("subagent") in subagents else f"action:details:{step['id']}"
        )
    elif step.get("artifact"):
        href = pathlib.Path(step["artifact"]).as_uri()
    else:
        href = f"action:details:{step['id']}" if details(step, printed, preview) else ""
    parts = [(f"{icon} ", "icon"), (f"{verb} " if subject else verb, "prose"), (subject, kind), (after + note, "prose")]
    if href.startswith("action:details:"):
        parts += [(" ", "prose"), (CHEVRON_OPEN if shown else CHEVRON, "icon")]
    return parts, style, href


# What a call's line shows when it's clicked, as Markdown, or "" for nothing. printed is what the call's command has
# printed so far, if that's known. preview is the diff of what a call waiting to be allowed would change.
def details(step, printed=None, preview=None):
    arguments = step["arguments"] or {}
    name = step["name"]
    if name in harness.tools.EDITING:
        diff = step.get("diff")
        if diff is None and step["state"] == "asking":
            diff = preview
        if not diff:
            return ""
        lines = diff.split("\n")
        return fenced("\n".join(lines[: DETAIL_LINES * 2]), "diff")
    if name == "run":
        if step["state"] == "asking":
            return fenced(str(arguments.get("command", "")), "sh")
        text = step["content"] if printed is None else plain(printed)
        if not text.strip():
            return ""
        return fenced("\n".join(text.split("\n")[-DETAIL_LINES:]))
    if name == "task":
        return step.get("reply") or ""
    # A memory saved shows what it holds now.
    if name == "memorize":
        return fenced(str(arguments.get("content", "")), "markdown")
    if name in ("list_files", "search_files", "command_output", "recall", "remember") and step["state"] == "done":
        return fenced("\n".join(step["content"].split("\n")[:DETAIL_LINES]))
    return ""


# A session as Markdown, under its name and where it works.
def exported(name, location, turns):
    lines = [f"# {name}", "", f"In `{location}`"]

    # The user's message, or the harness's note with the text it attached, then the agent's heading, which the
    # agent's work follows.
    def said(message, files, turn, note=False):
        if note:
            told = attached_text(files)
            return [
                "",
                "## Harness",
                "",
                message,
                *(["", fenced(told)] if told else []),
                "",
                f"## {turn['model'] or 'Agent'}",
            ]
        names = [item["name"] for item in files]
        sent = ["", f"(With {', '.join(names)})"] if names else []
        return ["", "## You", "", message, *sent, "", f"## {turn['model'] or 'Agent'}"]

    for turn in turns:
        lines += said(turn["message"], [*turn["attached"], *turn["included"]], turn, turn.get("note"))
        for step in turn["steps"]:
            if step["kind"] == "text":
                lines += ["", step["text"]]
                continue
            if step["kind"] == "message" and step.get("user"):
                lines += said(step["text"], [*step["attached"], *step["included"]], turn)
                continue
            if step["kind"] == "message":
                told = attached_text(step["included"])
                lines += ["", f"*{step['text']}*", *(["", fenced(told)] if told else [])]
                continue
            lines += ["", f"**{harness.tools.summary(step['name'], step['arguments'])}**"]
            if step.get("diff"):
                lines += ["", fenced(step["diff"], "diff")]
            elif step["name"] == "run" and step["content"]:
                lines += ["", fenced(step["content"])]
        if turn["error"]:
            lines += ["", f"*{turn['error']}*"]
    return "\n".join(lines) + "\n"


# Turns as text for the assistant to summarize: for each turn, one part for what was asked and one for the agent's work.
def summarized(turns):
    def worked(turn):
        parts = []
        for step in turn["steps"]:
            if step["kind"] == "text":
                parts.append(step["text"])
                continue
            if step["kind"] == "message":
                note = f"{step['text']}\n\n{attached_text(step['included'])}".strip()
                parts.append(f"(The user, while it worked: {step['text']})" if step.get("user") else note)
                continue
            parts.append(harness.tools.summary(step["name"], step["arguments"]))
            result = step.get("diff") or (step["content"] if step["name"] == "run" else "")
            if result:
                parts.append(result[:2000])
        return "\n\n".join(parts) or turn["error"] or "(Nothing.)"

    parts = []
    for turn in turns:
        if turn.get("note"):
            parts += [f"The harness:\n\n{turn['message']}\n\n{attached_text(turn['included'])}".strip()]
        else:
            names = ", ".join(item["name"] for item in [*turn["attached"], *turn["included"]])
            said = f"{turn['message']}\n\n(With {names})" if names else turn["message"]
            parts += [f"The user:\n\n{said}"]
        parts += [f"The agent:\n\n{worked(turn)}"]
    return parts
