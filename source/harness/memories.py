import pathlib

import harness.workspace_files

# How many of a memory's first lines recall shows, and the most memories it lists, the latest changed first.
HEAD_LINES = 3
FOUND = 100

# The definitions of the memory tools given to the model, in the form of harness.tools.TOOLS.
TOOLS = [
    {
        "name": "recall",
        "description": (
            "List your memories of this folder, the latest changed first, each by its name with its first "
            f"{HEAD_LINES} lines. With query, only those that hold it, case ignored."
        ),
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Text the memories must hold."}},
        },
    },
    {
        "name": "remember",
        "description": "Read a memory in full, by its name.",
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "The memory's name."}},
            "required": ["name"],
        },
    },
    {
        "name": "memorize",
        "description": (
            "Save a memory, making it, or replacing all it holds if it exists; remember one that exists first, to keep "
            "what's still true. Start it with a line that sums it up, since recall shows only its first lines."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Its name: a few words in lowercase, joined by dashes."},
                "content": {"type": "string", "description": "Everything the memory is to hold, as Markdown."},
            },
            "required": ["name", "content"],
        },
    },
    {
        "name": "forget",
        "description": "Delete a memory that's wrong or no longer needed, by its name.",
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "The memory's name."}},
            "required": ["name"],
        },
    },
]
NAMES = {tool["name"] for tool in TOOLS}


# What recall returns: the memories in folder that hold query, case ignored, or all of them if query is empty.
def search_memories(folder: pathlib.Path, query: str = "") -> str:
    found = []
    for path in folder.glob("*.md"):
        if path.name.startswith("."):
            continue
        try:
            found.append((path.stat().st_mtime, path.stem, path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    found.sort(reverse=True)
    found = [(name, text) for _, name, text in found if query.casefold() in f"{name}\n{text}".casefold()]
    if not found:
        return "No memories hold that." if query else "There are no memories yet."
    entries = []
    for name, text in found[:FOUND]:
        lines = text.strip().splitlines()
        rest = len(lines) - HEAD_LINES
        more = f"\n(And {rest} more line{'s' if rest > 1 else ''}.)" if rest > 0 else ""
        entries.append(f"{name}:\n" + "\n".join(lines[:HEAD_LINES]) + more)
    content = "\n\n".join(entries)
    if len(found) > FOUND:
        content += f"\n\n({len(found) - FOUND} more, changed earlier. Search with a query to find them.)"
    return content


# Runs a memory tool on the memories in folder and returns a result like harness.tools.run_tool's. Its changed is always
# None, since memories aren't part of the work. Raises harness.workspace_files.ToolError.
def run_tool(folder: pathlib.Path, name: str, arguments: dict) -> dict:
    def get(key: str, default: str | None = None) -> str:
        value = arguments.get(key, default)
        if not isinstance(value, str):
            raise harness.workspace_files.ToolError(f"It needs {key}, as text.")
        return value

    if name == "recall":
        content = search_memories(folder, get("query", ""))
        return {"content": content, "changed": None}
    given = get("name").strip().removesuffix(".md")
    if not given or given.startswith(".") or "/" in given or "\0" in given or len(given) > 100:
        raise harness.workspace_files.ToolError(
            f"{given!r} isn't a memory's name. Use a few words in lowercase, joined by dashes."
        )
    path = folder / f"{given}.md"
    try:
        if name == "remember":
            text = path.read_text(encoding="utf-8", errors="replace")
            return {"content": text or "(It's empty.)", "changed": None}
        if name == "memorize":
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(get("content"), encoding="utf-8")
            return {"content": f"Saved {given}.", "changed": None}
        if name == "forget":
            path.unlink()
            return {"content": f"Deleted {given}.", "changed": None}
    except FileNotFoundError:
        raise harness.workspace_files.ToolError(f"There's no memory named {given}. Find them with recall.") from None
    except OSError as error:
        raise harness.workspace_files.ToolError(f"Couldn't do it: {error.strerror}.") from None
    raise harness.workspace_files.ToolError(f"There's no tool named {name}.")
