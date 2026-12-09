import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui


def load(family, size):
    for path in sorted((pathlib.Path(__file__).parent / "fonts").glob("*.ttf")):
        PySide6.QtGui.QFontDatabase.addApplicationFont(str(path))
    font = PySide6.QtGui.QGuiApplication.font()
    family = family or "FiraCode Nerd Font"
    if not PySide6.QtGui.QFontDatabase.hasFamily(family):
        fixed = PySide6.QtGui.QFontDatabase.systemFont(PySide6.QtGui.QFontDatabase.SystemFont.FixedFont)
        fallback = PySide6.QtGui.QFontInfo(fixed).family()
        print(f"The font {family!r} isn't installed, so {fallback!r} is used.", file=sys.stderr)
        family = fallback
    font.setFamily(family)
    if size:
        font.setPointSizeF(size)
    return font


class Glyphs(PySide6.QtCore.QObject):
    @PySide6.QtCore.Slot(str, PySide6.QtGui.QFont, result=PySide6.QtCore.QRectF)
    def ink(self, text, font):
        path = PySide6.QtGui.QPainterPath()
        path.addText(0, 0, font, text)
        return path.boundingRect()
