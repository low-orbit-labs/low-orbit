from pathlib import Path
from PySide6.QtCore import QObject
from PySide6.QtGui import QColor
from gui.settings import Settings

import sys
import tomllib

import PySide6.QtCore

import places

ANSI_NAMES = ("black", "red", "green", "yellow", "blue", "purple", "cyan", "white")
FOLDERS = (places.CONFIG / "themes", Path(__file__).parent / "themes")
DEFAULT_THEME = "penumbra"


def load_theme(name: str | None) -> dict:

    def find_file(name: str, seen: set[Path]) -> Path | None:
        for folder in FOLDERS:
            path = folder / f"{name}.toml"
            if path.is_file() and path not in seen:
                return path
        return None

    themes = []
    seen = set()
    name = name or DEFAULT_THEME
    while True:
        path = find_file(name, seen)
        if path is None:
            if name == DEFAULT_THEME:
                break
            problem = "inherits from itself" if find_file(name, set()) else "doesn't exist"
            print(f"The theme {name!r} {problem}, so {DEFAULT_THEME!r} is used in its place.", file=sys.stderr)
            name = DEFAULT_THEME
            continue
        seen.add(path)
        with path.open("rb") as file:
            themes.append(tomllib.load(file))
        name = themes[-1].get("inherits", DEFAULT_THEME)
    colors = {}
    for theme in reversed(themes):
        colors |= theme
    return colors


def _make_color(key: str, changed: PySide6.QtCore.Signal) -> PySide6.QtCore.Property:

    def get(self: Theme) -> QColor:
        return self.get_color(key)

    return PySide6.QtCore.Property(QColor, get, notify=changed)


class Theme(QObject):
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

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        self._colors = load_theme(settings.get("appearance.theme"))

    @PySide6.QtCore.Property(str, notify=changed)
    def name(self) -> str:
        return self._settings.get("appearance.theme", DEFAULT_THEME)

    @PySide6.QtCore.Property(list, constant=True)
    def names(self) -> list[str]:
        return sorted({path.stem for folder in FOLDERS for path in folder.glob("*.toml")})

    @PySide6.QtCore.Property(bool, notify=changed)
    def light(self) -> bool:
        return self.get_color("base").lightnessF() > 0.5

    @PySide6.QtCore.Slot(str)
    def pick(self, name: str):
        self._settings.set("appearance.theme", name)
        self._colors = load_theme(name)
        self.changed.emit()

    @PySide6.QtCore.Slot(str, result=QColor)
    def get_color(self, name: str) -> QColor:
        if name in ANSI_NAMES:
            return QColor(self._colors["ansi"][ANSI_NAMES.index(name)])
        value = self._colors.get(name)
        return QColor(value if isinstance(value, str) else name)

    @property
    def ansi(self) -> list[QColor]:
        return [QColor(value) for value in self._colors["ansi"]]
