import pathlib

import PySide6.QtCore
import PySide6.QtGui

import harness.workspace_files

TOOL = {
    "name": "make_artifact",
    "description": (
        "Make a web page to show the user something, like logos to pick from, a diagram or a chart, and open it in "
        "their browser: an artifact, kept with the session apart from the work. It replaces one of the same name, "
        "and opens it again. Give a whole HTML document, with its styles and scripts in it."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Its name: a few words in lowercase, joined by dashes."},
            "content": {"type": "string", "description": "The whole HTML document."},
        },
        "required": ["name", "content"],
    },
}


# Returns a result like harness.tools.run_tool's, and the artifact's path. Its changed is None, since an artifact isn't
# part of the work.
def run_tool(folder: pathlib.Path, arguments: dict) -> tuple[dict, pathlib.Path]:
    name, content = arguments.get("name"), arguments.get("content")
    if not isinstance(name, str) or not isinstance(content, str):
        raise harness.workspace_files.ToolError("It needs name and content, as text.")
    name = name.strip().removesuffix(".html")
    if not name or name.startswith(".") or "/" in name or "\0" in name or len(name) > 100:
        raise harness.workspace_files.ToolError(
            f"{name!r} isn't an artifact's name. Use a few words in lowercase, joined by dashes."
        )
    path = folder / f"{name}.html"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as error:
        raise harness.workspace_files.ToolError(f"Couldn't make it: {error.strerror}.") from None
    PySide6.QtGui.QDesktopServices.openUrl(PySide6.QtCore.QUrl.fromLocalFile(str(path)))
    return {"content": f"Made {path}, and opened it in the user's browser.", "changed": None}, path
