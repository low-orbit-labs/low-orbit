import difflib
import fnmatch
import mimetypes
import os
import pathlib
import re

import harness.artifacts
import harness.files
import harness.memories
import harness.sandbox

# The most of a file read gives at once, and of what listing or searching finds.
READ_LINES = 2000
READ_BYTES = 256_000
FOUND = 500

# What the model is told of each tool, by its name: what it does, and its parameters, as a JSON schema.
TOOLS = [
    {
        "name": "read_file",
        "description": (
            f"Read a text file in the workspace. Gives at most {READ_LINES} lines at once, each after its number; "
            "give offset, the line to start at, counted from 1, and limit to read the rest."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file's path, relative to the workspace."},
                "offset": {"type": "integer", "description": "The first line to read, counted from 1."},
                "limit": {"type": "integer", "description": "The most lines to read."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": (
            "Write a file in the workspace, replacing it if it exists, and making the folders it's in. A file that "
            "exists has to be read first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file's path, relative to the workspace."},
                "content": {"type": "string", "description": "Everything the file is to have."},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": (
            "Replace text in a file in the workspace. old_text must be in the file exactly once, unless all is true, "
            "which replaces every time it's there; include enough around it to make it so. The file has to be read first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file's path, relative to the workspace."},
                "old_text": {"type": "string", "description": "The exact text to replace."},
                "new_text": {"type": "string", "description": "What to put in its place."},
                "all": {"type": "boolean", "description": "Replace every time it's there."},
            },
            "required": ["path", "old_text", "new_text"],
        },
    },
    {
        "name": "replace",
        "description": (
            "Replace a file that isn't text, like an image, with a copy of another that isn't text either, or make one "
            "as a copy. Change such files with it, not with commands like cp, so the change can be undone. Text files "
            "are changed with edit_file or write_file. A file that exists has to be read first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The file to replace or make."},
                "source": {"type": "string", "description": "The file to copy."},
            },
            "required": ["path", "source"],
        },
    },
    {
        "name": "list_files",
        "description": (
            f"List the files in the workspace whose paths match a glob pattern, like **/*.py, at most {FOUND}. "
            f"Skips {', '.join(sorted(harness.sandbox.SKIPPED))}."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "The glob pattern, matched against the whole path."},
                "path": {"type": "string", "description": "The folder to list from, relative to the workspace."},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "search_files",
        "description": (
            f"Search the text files in the workspace for a regular expression, as Python writes them, giving each line "
            f"that matches as its path, line number and text, at most {FOUND}. Skips the folders list_files does."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "The regular expression."},
                "path": {"type": "string", "description": "The folder to search, relative to the workspace."},
                "glob": {"type": "string", "description": "Only files whose names match this, like *.py."},
                "ignore_case": {"type": "boolean"},
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "run",
        "description": (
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
        "parameters": {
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
    },
    {
        "name": "command_output",
        "description": "Give what a command running in the background has printed so far, and whether it has ended.",
        "parameters": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": "The command's id, as run gave it."}},
            "required": ["id"],
        },
    },
    {
        "name": "kill_command",
        "description": "Stop a command running in the background.",
        "parameters": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": "The command's id, as run gave it."}},
            "required": ["id"],
        },
    },
]
# Hands work to a subagent, which only the tab's own agent may do, so subagents start none of their own.
TASK = {
    "name": "task",
    "description": (
        "Hand a self-contained piece of work to a subagent: another agent, in the same folder with the same tools, "
        "that works on it alone, in the background: you go on at once, and you're told when it's done, with its "
        "final reply. Use it for work that would fill your context, like "
        "searching through much code, or for separate pieces that can go on at once, by calling it several times in "
        "one answer. Say all it needs in the prompt: it sees nothing else. With quick, it uses a faster, cheaper "
        "model, for simple work like finding things."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "description": {"type": "string", "description": "What it's for, in three to six words."},
            "prompt": {"type": "string", "description": "The work, and everything the subagent needs to do it."},
            "quick": {"type": "boolean", "description": "Use the faster, cheaper model."},
        },
        "required": ["description", "prompt"],
    },
}
# The tools that only read, which never ask first, and those that change files, which ask in Ask mode.
READING = {"read_file", "list_files", "search_files"}
# Those that never ask: the reading ones, those for commands in the background, which only look at them or stop them,
# handing work to a subagent, whose own calls ask in its tab, and those for the agent's own memories and artifacts,
# even in Chat mode.
UNASKED = READING | {"command_output", "kill_command", "task", harness.artifacts.TOOL["name"]} | harness.memories.NAMES
EDITING = {"write_file", "edit_file", "replace"}


# Gives the text with old replaced by new, and how many times old is there. A replacement character in old stands for
# the bytes it was shown for, and each in new keeps them.
def edited(before, old, new, every):
    count = before.count(old)
    if count or "\ufffd" not in old:
        return before.replace(old, new, -1 if every else 1), count
    pattern = re.compile("([\udc80-\udcff]+|\ufffd)".join(map(re.escape, old.split("\ufffd"))))
    parts = new.split("\ufffd")

    def replaced(match):
        runs = match.groups()
        if len(parts) - 1 != len(runs):
            return new
        return "".join(part + run for part, run in zip(parts, [*runs, ""]))

    return pattern.sub(replaced, before, count=0 if every else 1), len(pattern.findall(before))


# Runs a file tool and gives {content, output, changed}: what the model is told, what the tab shows, and (path, contents
# before) of the file it changed. Raises ToolError.
def run(files, name, arguments):
    def get(key, kind, default=None):
        value = arguments.get(key, default)
        if value is None and default is None:
            raise harness.files.ToolError(f"It needs {key}.")
        if not isinstance(value, kind):
            raise harness.files.ToolError(f"{key} must be a {kind.__name__}.")
        return value

    if name == "read_file":
        path = get("path", str)
        data = files.data(path)
        if data is None:
            raise harness.files.ToolError(f"{path} doesn't exist.")
        # One that isn't text is only described, but counts as read, for replace.
        if not harness.files.textual(data):
            files.saw(path, data)
            kind = mimetypes.guess_type(path)[0]
            held = f"{len(data)} bytes" + (f" of {kind}" if kind else "")
            return {
                "content": f"{path} isn't text: it's {held}. Change it with replace.",
                "output": held,
                "changed": None,
            }
        text = harness.files.decoded(data)
        files.saw(path, text)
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
        return {
            "content": harness.files.shown(content),
            "output": f"{len(picked)} of {len(lines)} lines",
            "changed": None,
        }
    if name == "write_file":
        path = get("path", str)
        text = get("content", str)
        before = files.text(path)
        files.check_change(path, before)
        files.write(path, text)
        files.saw(path, text)
        return {
            "content": f"Wrote {path}.",
            "output": diff(before or "", text, path),
            "changed": (path, harness.files.kept(before)),
        }
    if name == "replace":
        path = get("path", str)
        source = get("source", str)
        data = files.data(source)
        if data is None:
            raise harness.files.ToolError(f"{source} doesn't exist.")
        if harness.files.textual(data):
            raise harness.files.ToolError(f"{source} is text. Change text files with edit_file or write_file.")
        before = files.data(path)
        if before and harness.files.textual(before):
            raise harness.files.ToolError(f"{path} is text. Change it with edit_file or write_file.")
        files.check_change(path, before)
        files.write(path, data)
        files.saw(path, data)
        made = "Made" if before is None else "Replaced"
        return {
            "content": f"{made} {path} from {source}.",
            "output": f"{len(data)} bytes",
            "changed": (path, harness.files.kept(before)),
        }
    if name == "edit_file":
        path = get("path", str)
        old = get("old_text", str)
        new = get("new_text", str)
        every = get("all", bool, False)
        before = files.text(path)
        if before is None:
            raise harness.files.ToolError(f"{path} doesn't exist.")
        files.check_change(path, before)
        if not old:
            raise harness.files.ToolError("old_text is empty.")
        after, count = edited(before, old, new, every)
        if count == 0:
            raise harness.files.ToolError(f"old_text isn't in {path}. Read it again and give the text exactly.")
        if count > 1 and not every:
            raise harness.files.ToolError(
                f"old_text is in {path} {count} times. Give more of what's around it, or set all."
            )
        files.write(path, after)
        files.saw(path, after)
        replaced = f"{count} times" if count > 1 else "once"
        return {
            "content": f"Replaced it {replaced} in {path}.",
            "output": diff(before, after, path),
            "changed": (path, harness.files.kept(before)),
        }
    if name == "list_files":
        pattern = get("pattern", str)
        found = []
        for path in files.walk(get("path", str, ".")):
            if pathlib.PurePath(path).full_match(pattern) or fnmatch.fnmatch(os.path.basename(path), pattern):
                found.append(path)
                if len(found) == FOUND:
                    break
        content = "\n".join(found) if found else "No files match."
        if len(found) == FOUND:
            content += f"\n\n(Only the first {FOUND}.)"
        return {"content": content, "output": content, "changed": None}
    if name == "search_files":
        try:
            expression = re.compile(get("pattern", str), re.IGNORECASE if get("ignore_case", bool, False) else 0)
        except re.error as error:
            raise harness.files.ToolError(f"The pattern isn't a regular expression: {error}.") from None
        named = get("glob", str, "*")
        found = []
        for path in files.walk(get("path", str, ".")):
            if not fnmatch.fnmatch(os.path.basename(path), named):
                continue
            try:
                text = files.text(path)
            except harness.files.ToolError:
                continue
            for number, line in enumerate((text or "").splitlines(), 1):
                if expression.search(line):
                    found.append(f"{path}:{number}:{harness.files.shown(line[:300])}")
                    if len(found) == FOUND:
                        break
            if len(found) == FOUND:
                break
        content = "\n".join(found) if found else "Nothing matches."
        if len(found) == FOUND:
            content += f"\n\n(Only the first {FOUND}.)"
        return {"content": content, "output": content, "changed": None}
    raise harness.files.ToolError(f"There's no tool named {name}.")


# What a call that changes a file would change, as a diff, to show while it waits to be allowed; "" if that can't be
# told, as when its old text isn't there.
def preview(files, name, arguments):
    try:
        path = arguments["path"]
        before = files.text(path) or ""
        if name == "write_file":
            after = arguments["content"]
        elif name == "edit_file" and arguments["old_text"]:
            after, count = edited(before, arguments["old_text"], arguments["new_text"], bool(arguments.get("all")))
            if not count:
                return ""
        else:
            return ""
        return diff(before, after, path)
    except KeyError, TypeError, AttributeError, harness.files.ToolError:
        return ""


# The change from before to after, as a unified diff, for the tab to show.
def diff(before, after, path):
    lines = difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{path}", f"b/{path}", lineterm="", n=2)
    return harness.files.shown("\n".join(list(lines)[2:]))


# A line saying what a call does, as its block shows it, like "Edit gui/tabs.py".
def summary(name, arguments):
    arguments = arguments or {}
    path = arguments.get("path") or "."
    if name == "read_file":
        return f"Read {path}"
    if name == "write_file":
        return f"Write {path}"
    if name == "edit_file":
        return f"Edit {path}"
    if name == "replace":
        return f"Replace {path}"
    if name == "list_files":
        return f"List {arguments.get('pattern', '')}" + (f" in {path}" if path != "." else "")
    if name == "search_files":
        return f"Search for {arguments.get('pattern', '')}" + (f" in {path}" if path != "." else "")
    if name == "run":
        return f"$ {arguments.get('command', '')}" + (" &" if arguments.get("background") else "")
    if name == "task":
        return f"Task: {arguments.get('description', '')}"
    if name == "command_output":
        return f"Output of {arguments.get('id', '')}"
    if name == "kill_command":
        return f"Kill {arguments.get('id', '')}"
    if name == "make_artifact":
        return f"Make artifact {arguments.get('name', '')}"
    return name
