import pathlib
import sys

import PySide6.QtGui

FONTS_PATH = pathlib.Path(__file__).parent / "fonts"
DEFAULT = "FiraCode Nerd Font"


def load(family, size):
    """Return the app's font from the settings: a shipped or installed family and, optionally, a size in points."""
    for path in sorted(FONTS_PATH.glob("*.ttf")):
        PySide6.QtGui.QFontDatabase.addApplicationFont(str(path))
    font = PySide6.QtGui.QGuiApplication.font()
    family = family or DEFAULT
    if not PySide6.QtGui.QFontDatabase.hasFamily(family):
        fixed = PySide6.QtGui.QFontDatabase.systemFont(PySide6.QtGui.QFontDatabase.SystemFont.FixedFont)
        fallback = PySide6.QtGui.QFontInfo(fixed).family()
        print(f"The font {family!r} isn't installed, so {fallback!r} is used.", file=sys.stderr)
        family = fallback
    font.setFamily(family)
    if size:
        font.setPointSizeF(size)
    return font
