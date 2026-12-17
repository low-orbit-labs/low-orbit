from pathlib import Path
from harness.workspace_files import ToolError

# How many of a memory's first lines recall shows, and the most memories it lists, the latest changed first.
HEAD_LINES = 3
FOUND_LIMIT = 100


# What recall returns: the memories in folder that hold query, case ignored, or all of them if query is empty.
def search_memories(folder: Path, query: str = "") -> str:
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
    for name, text in found[:FOUND_LIMIT]:
        lines = text.strip().splitlines()
        rest = len(lines) - HEAD_LINES
        more = f"\n(And {rest} more line{'s' if rest > 1 else ''}.)" if rest > 0 else ""
        entries.append(f"{name}:\n" + "\n".join(lines[:HEAD_LINES]) + more)
    content = "\n\n".join(entries)
    if len(found) > FOUND_LIMIT:
        content += f"\n\n({len(found) - FOUND_LIMIT} more, changed earlier. Search with a query to find them.)"
    return content


# Runs a memory tool on the memories in folder and returns a result like harness.tools.run_tool's. Its changed is always
# None, since memories aren't part of the work. Raises harness.workspace_files.ToolError.
def run_tool(folder: Path, name: str, arguments: dict) -> dict:

    def get(key: str, default: str | None = None) -> str:
        value = arguments.get(key, default)
        if not isinstance(value, str):
            raise ToolError(f"It needs {key}, as text.")
        return value

    if name == "recall":
        content = search_memories(folder, get("query", ""))
        return {"content": content, "changed": None}
    given = get("name").strip().removesuffix(".md")
    if not given or given.startswith(".") or "/" in given or "\0" in given or len(given) > 100:
        raise ToolError(f"{given!r} isn't a memory's name. Use a few words in lowercase, joined by dashes.")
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
        raise ToolError(f"There's no memory named {given}. Find them with recall.") from None
    except OSError as error:
        raise ToolError(f"Couldn't do it: {error.strerror}.") from None
    raise ToolError(f"There's no tool named {name}.")
