import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui

import gui.settings

CODE = ("FiraCode Nerd Font", PySide6.QtGui.QFontDatabase.SystemFont.FixedFont)
# The font for what chats and agents write and what the user writes to them, except code.
PROSE = ("Inter", PySide6.QtGui.QFontDatabase.SystemFont.GeneralFont)
# Code among prose is this fraction of the font size, because the code font looks bigger than prose at the same size.
CODE_SIZE = 0.9


# The font as a rich text character format.
def make_char_format(font: PySide6.QtGui.QFont) -> PySide6.QtGui.QTextCharFormat:
    form = PySide6.QtGui.QTextCharFormat()
    form.setFontFamilies([font.family()])
    form.setFontPointSize(font.pointSizeF())
    return form


def load_font(
    family: str | None,
    size: float | None,
    kind: tuple[str, PySide6.QtGui.QFontDatabase.SystemFont] = CODE,
) -> PySide6.QtGui.QFont:
    font = PySide6.QtGui.QGuiApplication.font()
    family = family or kind[0]
    if not PySide6.QtGui.QFontDatabase.hasFamily(family):
        fallback = PySide6.QtGui.QFontInfo(PySide6.QtGui.QFontDatabase.systemFont(kind[1])).family()
        print(f"The font {family!r} isn't installed, so {fallback!r} is used.", file=sys.stderr)
        family = fallback
    font.setFamily(family)
    if size:
        font.setPointSizeF(size)
    return font


class Fonts(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings: gui.settings.Settings, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        for path in sorted((pathlib.Path(__file__).parent / "fonts").glob("*.ttf")):
            PySide6.QtGui.QFontDatabase.addApplicationFont(str(path))
        self._font = load_font(settings.get("font"), settings.get("font_size"))
        self._prose = load_font(settings.get("prose_font"), settings.get("font_size"), PROSE)

    @PySide6.QtCore.Property(PySide6.QtGui.QFont, notify=changed)
    def font(self) -> PySide6.QtGui.QFont:
        return self._font

    @PySide6.QtCore.Property(PySide6.QtGui.QFont, notify=changed)
    def prose(self) -> PySide6.QtGui.QFont:
        return self._prose

    # The code font as it shows among prose.
    @PySide6.QtCore.Property(PySide6.QtGui.QFont, notify=changed)
    def code(self) -> PySide6.QtGui.QFont:
        font = PySide6.QtGui.QFont(self._font)
        font.setPointSizeF(self._font.pointSizeF() * CODE_SIZE)
        return font

    @PySide6.QtCore.Property(list, constant=True)
    def families(self) -> list[str]:
        database = PySide6.QtGui.QFontDatabase
        return [family for family in database.families() if database.isFixedPitch(family)]

    @PySide6.QtCore.Property(list, constant=True)
    def prose_families(self) -> list[str]:
        database = PySide6.QtGui.QFontDatabase
        return [family for family in database.families() if not database.isFixedPitch(family)]

    @PySide6.QtCore.Slot(str)
    def set_family(self, family: str):
        self._settings.set("font", family)
        self._font = load_font(family, self._settings.get("font_size"))
        self.changed.emit()

    @PySide6.QtCore.Slot(str)
    def set_prose_family(self, family: str):
        self._settings.set("prose_font", family)
        self._prose = load_font(family, self._settings.get("font_size"), PROSE)
        self.changed.emit()

    @PySide6.QtCore.Slot(int)
    def set_size(self, size: int):
        self._settings.set("font_size", size)
        self._font = load_font(self._settings.get("font"), size)
        self._prose = load_font(self._settings.get("prose_font"), size, PROSE)
        self.changed.emit()


class Glyphs(PySide6.QtCore.QObject):
    @PySide6.QtCore.Slot(str, PySide6.QtGui.QFont, result=PySide6.QtCore.QRectF)
    def measure_ink(self, text: str, font: PySide6.QtGui.QFont) -> PySide6.QtCore.QRectF:
        path = PySide6.QtGui.QPainterPath()
        path.addText(0, 0, font, text)
        return path.boundingRect()
