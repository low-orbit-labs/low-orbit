import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui


def load(family, size):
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


class Fonts(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        for path in sorted((pathlib.Path(__file__).parent / "fonts").glob("*.ttf")):
            PySide6.QtGui.QFontDatabase.addApplicationFont(str(path))
        self._font = load(settings.get("font"), settings.get("font_size"))

    @PySide6.QtCore.Property(PySide6.QtGui.QFont, notify=changed)
    def font(self):
        return self._font

    @PySide6.QtCore.Property(list, constant=True)
    def families(self):
        database = PySide6.QtGui.QFontDatabase
        return [family for family in database.families() if database.isFixedPitch(family)]

    @PySide6.QtCore.Slot(str)
    def set_family(self, family):
        self._settings.set("font", family)
        self._font = load(family, self._settings.get("font_size"))
        self.changed.emit()

    @PySide6.QtCore.Slot(int)
    def set_size(self, size):
        self._settings.set("font_size", size)
        self._font = load(self._settings.get("font"), size)
        self.changed.emit()


class Glyphs(PySide6.QtCore.QObject):
    @PySide6.QtCore.Slot(str, PySide6.QtGui.QFont, result=PySide6.QtCore.QRectF)
    def ink(self, text, font):
        path = PySide6.QtGui.QPainterPath()
        path.addText(0, 0, font, text)
        return path.boundingRect()
