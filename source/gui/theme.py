import pathlib
import sys
import tomllib

import PySide6.QtCore
import PySide6.QtGui

ANSI_NAMES = ("black", "red", "green", "yellow", "blue", "purple", "cyan", "white")
FOLDERS = (pathlib.Path.home() / ".config" / "low-orbit" / "themes", pathlib.Path(__file__).parent / "themes")
DEFAULT = "penumbra"


def load(name):
    def find(name, seen):
        for folder in FOLDERS:
            path = folder / f"{name}.toml"
            if path.is_file() and path not in seen:
                return path
        return None

    themes = []
    seen = set()
    name = name or DEFAULT
    while True:
        path = find(name, seen)
        if path is None:
            if name == DEFAULT:
                break
            problem = "inherits from itself" if find(name, set()) else "doesn't exist"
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


def _color(key, changed):
    def get(self):
        return self.color(key)

    return PySide6.QtCore.Property(PySide6.QtGui.QColor, get, notify=changed)


class Theme(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    base = _color("base", changed)
    chrome = _color("chrome", changed)
    surface = _color("surface", changed)
    border = _color("border", changed)
    text = _color("text", changed)
    muted = _color("muted", changed)
    accent = _color("accent", changed)
    accent2 = _color("accent2", changed)
    accent3 = _color("accent3", changed)
    black = _color("black", changed)
    red = _color("red", changed)
    green = _color("green", changed)
    yellow = _color("yellow", changed)
    blue = _color("blue", changed)
    purple = _color("purple", changed)
    cyan = _color("cyan", changed)
    white = _color("white", changed)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._colors = load(settings.get("theme"))

    @PySide6.QtCore.Property(str, notify=changed)
    def name(self):
        return self._settings.get("theme", DEFAULT)

    @PySide6.QtCore.Property(list, constant=True)
    def names(self):
        return sorted({path.stem for folder in FOLDERS for path in folder.glob("*.toml")})

    @PySide6.QtCore.Slot(str)
    def choose(self, name):
        self._settings.set("theme", name)
        self._colors = load(name)
        self.changed.emit()

    @PySide6.QtCore.Slot(str, result=PySide6.QtGui.QColor)
    def color(self, name):
        if name in ANSI_NAMES:
            return PySide6.QtGui.QColor(self._colors["ansi"][ANSI_NAMES.index(name)])
        value = self._colors.get(name)
        return PySide6.QtGui.QColor(value if isinstance(value, str) else name)

    def ansi(self):
        return [PySide6.QtGui.QColor(value) for value in self._colors["ansi"]]
