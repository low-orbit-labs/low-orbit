import pathlib
import sys
import tomllib

import PySide6.QtCore
import PySide6.QtGui

ANSI_NAMES = ("black", "red", "green", "yellow", "blue", "purple", "cyan", "white")


def load(name):
    def find(name, seen):
        for folder in (
            pathlib.Path.home() / ".config" / "low-orbit" / "themes",
            pathlib.Path(__file__).parent / "themes",
        ):
            path = folder / f"{name}.toml"
            if path.is_file() and path not in seen:
                return path
        return None

    default = "eclipse"
    themes = []
    seen = set()
    name = name or default
    while True:
        path = find(name, seen)
        if path is None:
            if name == default:
                break
            problem = "inherits from itself" if find(name, set()) else "doesn't exist"
            print(f"The theme {name!r} {problem}, so {default!r} is used in its place.", file=sys.stderr)
            name = default
            continue
        seen.add(path)
        with path.open("rb") as file:
            themes.append(tomllib.load(file))
        name = themes[-1].get("inherits", default)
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

    @PySide6.QtCore.Slot(str, result=PySide6.QtGui.QColor)
    def color(self, name):
        if name in ANSI_NAMES:
            return PySide6.QtGui.QColor(self._colors["ansi"][ANSI_NAMES.index(name)])
        value = self._colors.get(name)
        return PySide6.QtGui.QColor(value if isinstance(value, str) else name)
