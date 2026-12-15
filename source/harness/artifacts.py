from pathlib import Path
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from harness.workspace_files import ToolError


# Returns a result like harness.tools.run_tool's, and the artifact's path. Its changed is None, since an artifact isn't
# part of the work.
def run_tool(folder: Path, arguments: dict) -> tuple[dict, Path]:
    name, content = arguments.get("name"), arguments.get("content")
    if not isinstance(name, str) or not isinstance(content, str):
        raise ToolError("It needs name and content, as text.")
    name = name.strip().removesuffix(".html")
    if not name or name.startswith(".") or "/" in name or "\0" in name or len(name) > 100:
        raise ToolError(f"{name!r} isn't an artifact's name. Use a few words in lowercase, joined by dashes.")
    path = folder / f"{name}.html"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as error:
        raise ToolError(f"Couldn't make it: {error.strerror}.") from None
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    return {"content": f"Made {path}, and opened it in the user's browser.", "changed": None}, path
