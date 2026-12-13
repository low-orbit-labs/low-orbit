import pathlib
import sys
import tomllib

import PySide6.QtCore
import PySide6.QtGui

import gui.settings
import places

ANSI_NAMES = ("black", "red", "green", "yellow", "blue", "purple", "cyan", "white")
FOLDERS = (places.CONFIG / "themes", pathlib.Path(__file__).parent / "themes")
DEFAULT = "penumbra"


def load_theme(name: str | None) -> dict:
    def find_file(name: str, seen: set[pathlib.Path]) -> pathlib.Path | None:
        for folder in FOLDERS:
            path = folder / f"{name}.toml"
            if path.is_file() and path not in seen:
                return path
        return None

    themes = []
    seen = set()
    name = name or DEFAULT
    while True:
        path = find_file(name, seen)
        if path is None:
            if name == DEFAULT:
                break
            problem = "inherits from itself" if find_file(name, set()) else "doesn't exist"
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


def _make_color(key: str, changed: PySide6.QtCore.Signal) -> PySide6.QtCore.Property:
    def get(self: Theme) -> PySide6.QtGui.QColor:
        return self.get_color(key)

    return PySide6.QtCore.Property(PySide6.QtGui.QColor, get, notify=changed)


class Theme(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    base = _make_color("base", changed)
    chrome = _make_color("chrome", changed)
    surface = _make_color("surface", changed)
    border = _make_color("border", changed)
    text = _make_color("text", changed)
    muted = _make_color("muted", changed)
    accent = _make_color("accent", changed)
    accent2 = _make_color("accent2", changed)
    accent3 = _make_color("accent3", changed)
    black = _make_color("black", changed)
    red = _make_color("red", changed)
    green = _make_color("green", changed)
    yellow = _make_color("yellow", changed)
    blue = _make_color("blue", changed)
    purple = _make_color("purple", changed)
    cyan = _make_color("cyan", changed)
    white = _make_color("white", changed)

    def __init__(self, settings: gui.settings.Settings, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        self._colors = load_theme(settings.get("theme"))

    @PySide6.QtCore.Property(str, notify=changed)
    def name(self) -> str:
        return self._settings.get("theme", DEFAULT)

    @PySide6.QtCore.Property(list, constant=True)
    def names(self) -> list[str]:
        return sorted({path.stem for folder in FOLDERS for path in folder.glob("*.toml")})

    @PySide6.QtCore.Slot(str)
    def choose(self, name: str):
        self._settings.set("theme", name)
        self._colors = load_theme(name)
        self.changed.emit()

    @PySide6.QtCore.Slot(str, result=PySide6.QtGui.QColor)
    def get_color(self, name: str) -> PySide6.QtGui.QColor:
        if name in ANSI_NAMES:
            return PySide6.QtGui.QColor(self._colors["ansi"][ANSI_NAMES.index(name)])
        value = self._colors.get(name)
        return PySide6.QtGui.QColor(value if isinstance(value, str) else name)

    @property
    def ansi(self) -> list[PySide6.QtGui.QColor]:
        return [PySide6.QtGui.QColor(value) for value in self._colors["ansi"]]
