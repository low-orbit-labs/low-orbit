from dataclasses import dataclass
from pathlib import PurePath
from re import Match
from harness.workspace_files import ToolError, WorkspaceFiles

import difflib
import fnmatch
import mimetypes
import os
import re

import harness.memories
import harness.sandbox
import harness.workspace_files

# The most lines and bytes of a file that read_file returns at once, and the most results of listing or searching.
READ_LINES = 2000
READ_BYTES = 256_000
FOUND_LIMIT = 500

# The icons on a call's line: Codicons' file, folder, search and edit for the file tools, terminal for a command,
# lightbulb for the agent's memories, and globe for a page opened in the browser.
FILE_ICON = "\uea7b"
FOLDER_ICON = "\uea83"
SEARCH_ICON = "\uea6d"
EDIT_ICON = "\uea73"
TERMINAL_ICON = ""
MEMORY_ICON = "\uea61"
ARTIFACT_ICON = "\ueb01"
SUBAGENT_ICON = "\uea7e"


# One of the agent's tools. name, description and parameters, a JSON schema, are what the model is given of it. The
# rest is how a call of it shows on its line: its icon, doing while it runs, like "Reading", done once it has, like
# "Read", and subject, the argument the line names, like path. asks is how a call asks to be allowed first, like
# "Wants to edit". It's empty for a tool that never asks, even in Chat mode: one that only reads, watches or stops a
# background command, hands work to a subagent, whose own calls ask in its tab, or keeps the agent's own memories and
# artifacts. edits is whether it changes a file: such a call asks only in Ask mode, and its line shows what changed.
@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    icon: str
    doing: str
    done: str
    subject: str
    asks: str = ""
    edits: bool = False

    # What the model is given of it, as answer in ai.backends.router takes a tool.
    @property
    def definition(self) -> dict:
        definition = {"name": self.name, "description": self.description, "parameters": self.parameters}
        return definition


# Every tool, in the order the model is given them.
TOOLS = [
    Tool(
        name="read_file",
        description=(
            f"Read a text file in the workspace. Gives at most {READ_LINES} lines at once, each after its number; "
            "give offset, the line to start at, counted from 1, and limit to read the rest."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file's path, relative to the workspace."},
                "offset": {"type": "integer", "description": "The first line to read, counted from 1."},
                "limit": {"type": "integer", "description": "The most lines to read."},
            },
            "required": ["path"],
        },
        icon=FILE_ICON,
        doing="Reading",
        done="Read",
        subject="path",
    ),
    Tool(
        name="write_file",
        description=(
            "Write a file in the workspace, replacing it if it exists, and making the folders it's in. A file that "
            "exists has to be read first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file's path, relative to the workspace."},
                "content": {"type": "string", "description": "Everything the file is to have."},
            },
            "required": ["path", "content"],
        },
        icon=EDIT_ICON,
        doing="Writing",
        done="Wrote",
        subject="path",
        asks="Wants to write",
        edits=True,
    ),
    Tool(
        name="edit_file",
        description=(
            "Replace text in a file in the workspace. old_text must be in the file exactly once, unless all is true, "
            "which replaces every time it's there; include enough around it to make it so. The file has to be read first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file's path, relative to the workspace."},
                "old_text": {"type": "string", "description": "The exact text to replace."},
                "new_text": {"type": "string", "description": "What to put in its place."},
                "all": {"type": "boolean", "description": "Replace every time it's there."},
            },
            "required": ["path", "old_text", "new_text"],
        },
        icon=EDIT_ICON,
        doing="Editing",
        done="Edited",
        subject="path",
        asks="Wants to edit",
        edits=True,
    ),
    Tool(
        name="replace",
        description=(
            "Replace a file that isn't text, like an image, with a copy of another that isn't text either, or make one "
            "as a copy. Change such files with it, not with commands like cp, so the change can be undone. Text files "
            "are changed with edit_file or write_file. A file that exists has to be read first."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file to replace or make."},
                "source": {"type": "string", "description": "The file to copy."},
            },
            "required": ["path", "source"],
        },
        icon=EDIT_ICON,
        doing="Replacing",
        done="Replaced",
        subject="path",
        asks="Wants to replace",
        edits=True,
    ),
    Tool(
        name="list_files",
        description=(
            f"List the files in the workspace whose paths match a glob pattern, like **/*.py, at most {FOUND_LIMIT}. "
            f"Skips {', '.join(sorted(harness.sandbox.GENERATED_FOLDERS))}."
        ),
        parameters={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "The glob pattern, matched against the whole path."},
                "path": {"type": "string", "description": "The folder to list from, relative to the workspace."},
            },
            "required": ["pattern"],
        },
        icon=FOLDER_ICON,
        doing="Listing",
        done="Listed",
        subject="pattern",
    ),
    Tool(
        name="search_files",
        description=(
            f"Search the text files in the workspace for a regular expression, as Python writes them, giving each line "
            f"that matches as its path, line number and text, at most {FOUND_LIMIT}. Skips the folders list_files does."
        ),
        parameters={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "The regular expression."},
                "path": {"type": "string", "description": "The folder to search, relative to the workspace."},
                "glob": {"type": "string", "description": "Only files whose names match this, like *.py."},
                "ignore_case": {"type": "boolean"},
            },
            "required": ["pattern"],
        },
        icon=SEARCH_ICON,
        doing="Searching the files for",
        done="Searched the files for",
        subject="pattern",
    ),
    Tool(
        name="run",
        description=(
            "Run a command in your shell, in the workspace, and give what it printed and its exit status. Each command "
            "starts in the folder the last one ended in, with the variables it exported. Unless you're told the "
            "sandbox is off, it runs in a sandbox: it can read and write only the workspace, the folders added to it "
            "and /tmp, read the system's folders, and reach the network, unless the settings cut it off; and .git is "
            "read-only. Either way, the user does git: don't commit or change branches. Don't run programs that wait "
            "for input or take over the screen, like editors and pagers. Programs it leaves running end with it. With "
            "background, it runs in a shell of its own and you go on at once, for anything that may take a while, "
            "like tests, builds or a server; you're told when it ends, with what it printed last. Meanwhile, read what "
            "it prints with command_output, and stop it with kill_command. What it writes in the "
            "workspace is there only once it ends, unless direct is set, as for a server or a watcher whose files "
            "other commands need while it runs. With scratch, it runs in your scratchpad, where it can change nothing "
            "but the scratchpad and your artifacts."
        ),
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "The command, as typed in your shell."},
                "background": {"type": "boolean", "description": "Run it in the background."},
                "direct": {
                    "type": "boolean",
                    "description": "In the background, write to the workspace at once, not once it ends.",
                },
                "scratch": {
                    "type": "boolean",
                    "description": "Run it in the scratchpad, where it can write only there and in your artifacts.",
                },
            },
            "required": ["command"],
        },
        icon=TERMINAL_ICON,
        doing="Running",
        done="Ran",
        subject="command",
        asks="Wants to run",
    ),
    Tool(
        name="command_output",
        description="Give what a command running in the background has printed so far, and whether it has ended.",
        parameters={
            "type": "object",
            "properties": {"id": {"type": "string", "description": "The command's id, as run gave it."}},
            "required": ["id"],
        },
        icon=TERMINAL_ICON,
        doing="Checking",
        done="Checked",
        subject="id",
    ),
    Tool(
        name="kill_command",
        description="Stop a command running in the background.",
        parameters={
            "type": "object",
            "properties": {"id": {"type": "string", "description": "The command's id, as run gave it."}},
            "required": ["id"],
        },
        icon=TERMINAL_ICON,
        doing="Stopping",
        done="Stopped",
        subject="id",
    ),
    Tool(
        name="recall",
        description=(
            "List your memories of this folder, the latest changed first, each by its name with its first "
            f"{harness.memories.HEAD_LINES} lines. With query, only those that hold it, case ignored."
        ),
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Text the memories must hold."}},
        },
        icon=MEMORY_ICON,
        doing="Recalling memories of",
        done="Recalled memories of",
        subject="query",
    ),
    Tool(
        name="remember",
        description="Read a memory in full, by its name.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "The memory's name."}},
            "required": ["name"],
        },
        icon=MEMORY_ICON,
        doing="Remembering",
        done="Remembered",
        subject="name",
    ),
    Tool(
        name="memorize",
        description=(
            "Save a memory, making it, or replacing all it holds if it exists; remember one that exists first, to keep "
            "what's still true. Start it with a line that sums it up, since recall shows only its first lines."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Its name: a few words in lowercase, joined by dashes."},
                "content": {"type": "string", "description": "Everything the memory is to hold, as Markdown."},
            },
            "required": ["name", "content"],
        },
        icon=MEMORY_ICON,
        doing="Memorizing",
        done="Memorized",
        subject="name",
    ),
    Tool(
        name="forget",
        description="Delete a memory that's wrong or no longer needed, by its name.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "The memory's name."}},
            "required": ["name"],
        },
        icon=MEMORY_ICON,
        doing="Forgetting",
        done="Forgot",
        subject="name",
    ),
    Tool(
        name="make_artifact",
        description=(
            "Make a web page to show the user something, like logos to pick from, a diagram or a chart, and open it in "
            "their browser: an artifact, kept with the session apart from the work. It replaces one of the same name, "
            "and opens it again. Give a whole HTML document, with its styles and scripts in it."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Its name: a few words in lowercase, joined by dashes."},
                "content": {"type": "string", "description": "The whole HTML document."},
            },
            "required": ["name", "content"],
        },
        icon=ARTIFACT_ICON,
        doing="Making artifact",
        done="Made artifact",
        subject="name",
    ),
    # Hands work to a subagent. Only the tab's own agent gets it, so subagents can't start their own.
    Tool(
        name="task",
        description=(
            "Hand a self-contained piece of work to a subagent: another agent, in the same folder with the same tools, "
            "that works on it alone, in the background: you go on at once, and you're told when it's done, with its "
            "final reply. Use it for work that would fill your context, like "
            "searching through much code, or for separate pieces that can go on at once, by calling it several times in "
            "one answer. Say all it needs in the prompt: it sees nothing else. With quick, it uses a faster, cheaper "
            "model, for simple work like finding things."
        ),
        parameters={
            "type": "object",
            "properties": {
                "description": {"type": "string", "description": "What it's for, in three to six words."},
                "prompt": {"type": "string", "description": "The work, and everything the subagent needs to do it."},
                "quick": {"type": "boolean", "description": "Use the faster, cheaper model."},
            },
            "required": ["description", "prompt"],
        },
        icon=SUBAGENT_ICON,
        doing="Subagent:",
        done="Subagent:",
        subject="description",
    ),
]


# The tool with this name. A name no tool has, which a model can make up, gets a stand-in that asks first.
def find_tool(name: str) -> Tool:
    stand_in = Tool(name, "", {}, TERMINAL_ICON, name, name, "", asks=f"Wants to {name}")
    return next((tool for tool in TOOLS if tool.name == name), stand_in)


# Returns the text with old replaced by new, and how many times old was found. A replacement character in old matches
# the undecodable bytes it was shown in place of, and each one in new keeps those bytes.
def apply_edit(before: str, old: str, new: str, every: bool) -> tuple[str, int]:
    count = before.count(old)
    if count or "\ufffd" not in old:
        return before.replace(old, new, -1 if every else 1), count
    pattern = re.compile("([\udc80-\udcff]+|\ufffd)".join(map(re.escape, old.split("\ufffd"))))
    parts = new.split("\ufffd")

    def replace_match(match: Match[str]) -> str:
        runs = match.groups()
        if len(parts) - 1 != len(runs):
            return new
        return "".join(part + run for part, run in zip(parts, [*runs, ""]))

    return pattern.sub(replace_match, before, count=0 if every else 1), len(pattern.findall(before))


# Runs a file tool and returns {content, changed}: what the model is told, and (path, content before) for the file it
# changed, or None. A tool that changes text also returns diff, which the tab shows. Raises ToolError.
def run_tool(files: WorkspaceFiles, name: str, arguments: dict) -> dict:

    def get(key: str, kind: type, default: str | int | bool | None = None):
        value = arguments.get(key, default)
        if value is None and default is None:
            raise ToolError(f"It needs {key}.")
        if not isinstance(value, kind):
            raise ToolError(f"{key} must be a {kind.__name__}.")
        return value

    def read_file() -> dict:
        path = get("path", str)
        data = files.read_data(path)
        if data is None:
            raise ToolError(f"{path} doesn't exist.")
        # A file that isn't text is only described, but it counts as read, so replace can change it.
        if not harness.workspace_files.is_textual(data):
            files.mark_seen(path, data)
            kind = mimetypes.guess_type(path)[0]
            held = f"{len(data)} bytes" + (f" of {kind}" if kind else "")
            return {"content": f"{path} isn't text: it's {held}. Change it with replace.", "changed": None}
        text = harness.workspace_files.decode_text(data)
        files.mark_seen(path, text)
        lines = text.splitlines()
        offset = max(1, get("offset", int, 1))
        limit = max(1, min(get("limit", int, READ_LINES), READ_LINES))
        picked = []
        size = 0
        for number in range(offset, min(len(lines), offset + limit - 1) + 1):
            line = f"{number:>6}\t{lines[number - 1]}"
            size += len(line) + 1
            if size > READ_BYTES:
                break
            picked.append(line)
        last = offset + len(picked) - 1
        content = "\n".join(picked) if picked else "(The file is empty.)" if not lines else "(No lines there.)"
        if last < len(lines) and picked:
            content += f"\n\n(Lines {offset} to {last} of {len(lines)}. Read on from line {last + 1}.)"
        return {"content": harness.workspace_files.format_for_display(content), "changed": None}

    def write_file() -> dict:
        path = get("path", str)
        text = get("content", str)
        before = files.read_text(path)
        files.check_change(path, before)
        files.write(path, text)
        files.mark_seen(path, text)
        return {
            "content": f"Wrote {path}.",
            "diff": diff(before or "", text, path),
            "changed": (path, harness.workspace_files.encode_for_changes(before)),
        }

    def replace_file() -> dict:
        path = get("path", str)
        source = get("source", str)
        data = files.read_data(source)
        if data is None:
            raise ToolError(f"{source} doesn't exist.")
        if harness.workspace_files.is_textual(data):
            raise ToolError(f"{source} is text. Change text files with edit_file or write_file.")
        before = files.read_data(path)
        if before and harness.workspace_files.is_textual(before):
            raise ToolError(f"{path} is text. Change it with edit_file or write_file.")
        files.check_change(path, before)
        files.write(path, data)
        files.mark_seen(path, data)
        made = "Made" if before is None else "Replaced"
        return {
            "content": f"{made} {path} from {source}.",
            "changed": (path, harness.workspace_files.encode_for_changes(before)),
        }

    def edit_file() -> dict:
        path = get("path", str)
        old = get("old_text", str)
        new = get("new_text", str)
        every = get("all", bool, False)
        before = files.read_text(path)
        if before is None:
            raise ToolError(f"{path} doesn't exist.")
        files.check_change(path, before)
        if not old:
            raise ToolError("old_text is empty.")
        after, count = apply_edit(before, old, new, every)
        if count == 0:
            raise ToolError(f"old_text isn't in {path}. Read it again and give the text exactly.")
        if count > 1 and not every:
            raise ToolError(f"old_text is in {path} {count} times. Give more of what's around it, or set all.")
        files.write(path, after)
        files.mark_seen(path, after)
        replaced = f"{count} times" if count > 1 else "once"
        return {
            "content": f"Replaced it {replaced} in {path}.",
            "diff": diff(before, after, path),
            "changed": (path, harness.workspace_files.encode_for_changes(before)),
        }

    def list_files() -> dict:
        pattern = get("pattern", str)
        found = []
        for path in files.walk(get("path", str, ".")):
            if PurePath(path).full_match(pattern) or fnmatch.fnmatch(os.path.basename(path), pattern):
                found.append(path)
                if len(found) == FOUND_LIMIT:
                    break
        content = "\n".join(found) if found else "No files match."
        if len(found) == FOUND_LIMIT:
            content += f"\n\n(Only the first {FOUND_LIMIT}.)"
        return {"content": content, "changed": None}

    def search_files() -> dict:
        try:
            expression = re.compile(get("pattern", str), re.IGNORECASE if get("ignore_case", bool, False) else 0)
        except re.error as error:
            raise ToolError(f"The pattern isn't a regular expression: {error}.") from None
        named = get("glob", str, "*")
        found = []
        for path in files.walk(get("path", str, ".")):
            if not fnmatch.fnmatch(os.path.basename(path), named):
                continue
            try:
                text = files.read_text(path)
            except ToolError:
                continue
            for number, line in enumerate((text or "").splitlines(), 1):
                if expression.search(line):
                    found.append(f"{path}:{number}:{harness.workspace_files.format_for_display(line[:300])}")
                    if len(found) == FOUND_LIMIT:
                        break
            if len(found) == FOUND_LIMIT:
                break
        content = "\n".join(found) if found else "Nothing matches."
        if len(found) == FOUND_LIMIT:
            content += f"\n\n(Only the first {FOUND_LIMIT}.)"
        return {"content": content, "changed": None}

    runners = {
        "read_file": read_file,
        "write_file": write_file,
        "replace": replace_file,
        "edit_file": edit_file,
        "list_files": list_files,
        "search_files": search_files,
    }
    if name not in runners:
        raise ToolError(f"There's no tool named {name}.")
    return runners[name]()


# The diff of what a call would change in a file, to show while the call waits to be allowed. "" if it can't be worked
# out, as when old_text isn't in the file.
def preview(files: WorkspaceFiles, name: str, arguments: dict) -> str:
    try:
        path = arguments["path"]
        before = files.read_text(path) or ""
        if name == "write_file":
            after = arguments["content"]
        elif name == "edit_file" and arguments["old_text"]:
            after, count = apply_edit(before, arguments["old_text"], arguments["new_text"], bool(arguments.get("all")))
            if not count:
                return ""
        else:
            return ""
        return diff(before, after, path)
    except KeyError, TypeError, AttributeError, ToolError:
        return ""


# The change from before to after, as a unified diff, for the tab to show.
def diff(before: str, after: str, path: str) -> str:
    lines = difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{path}", f"b/{path}", lineterm="", n=2)
    return harness.workspace_files.format_for_display("\n".join(list(lines)[2:]))
