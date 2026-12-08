import pathlib
import sys
import tomllib

import PySide6.QtCore
import PySide6.QtGui

BUILT_IN_PATH = pathlib.Path(__file__).parent / "themes"
USER_PATH = pathlib.Path.home() / ".config" / "low-orbit" / "themes"
DEFAULT = "eclipse"


def _find(name, seen):
    for folder in (USER_PATH, BUILT_IN_PATH):
        path = folder / f"{name}.toml"
        if path.is_file() and path not in seen:
            return path
    return None


def load(name):
    """Return the colors of the theme called name: your file of that name, or else the built-in one.

    A theme can name another in `inherits` (the default theme otherwise): colors it leaves out come from there.
    """
    themes = []
    seen = set()
    name = name or DEFAULT
    while True:
        path = _find(name, seen)
        if path is None:
            if name == DEFAULT:
                break
            problem = "inherits from itself" if _find(name, set()) else "doesn't exist"
            print(f"The theme {name!r} {problem}, so {DEFAULT!r} is used in its place.", file=sys.stderr)
            name = DEFAULT
            continue
        seen.add(path)
        with path.open("rb") as file:
            themes.append(tomllib.load(file))
        name = themes[-1].get("inherits", DEFAULT)
    colors = {}
    for theme in reversed(themes):
        colors |= theme
    return colors


def _color(key):
    def get(self):
        return PySide6.QtGui.QColor(self._colors[key])

    return PySide6.QtCore.Property(PySide6.QtGui.QColor, get, constant=True)


class Theme(PySide6.QtCore.QObject):
    base = _color("base")
    chrome = _color("chrome")
    surface = _color("surface")
    border = _color("border")
    text = _color("text")
    muted = _color("muted")
    accent = _color("accent")
    accent2 = _color("accent2")
    accent3 = _color("accent3")

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self._colors = load(name)
