from pathlib import Path
from PySide6.QtCore import QObject, QRectF
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QGuiApplication, QPainterPath, QTextCharFormat
from gui.settings import Settings

import sys

import PySide6.QtCore

CODE_FONT = ("FiraCode Nerd Font", QFontDatabase.SystemFont.FixedFont)
# The font for what chats and agents write and what the user writes to them, except code.
PROSE_FONT = ("Inter", QFontDatabase.SystemFont.GeneralFont)
# Code among prose is this fraction of the font size, because the code font looks bigger than prose at the same size.
CODE_SIZE = 0.9


# The font as a rich text character format.
def make_char_format(font: QFont) -> QTextCharFormat:
    form = QTextCharFormat()
    form.setFontFamilies([font.family()])
    form.setFontPointSize(font.pointSizeF())
    return form


def load_font(
    family: str | None,
    size: float | None,
    kind: tuple[str, QFontDatabase.SystemFont] = CODE_FONT,
) -> QFont:
    font = QGuiApplication.font()
    family = family or kind[0]
    if not QFontDatabase.hasFamily(family):
        fallback = QFontInfo(QFontDatabase.systemFont(kind[1])).family()
        print(f"The font {family!r} isn't installed, so {fallback!r} is used.", file=sys.stderr)
        family = fallback
    font.setFamily(family)
    if size:
        font.setPointSizeF(size)
    return font


class Fonts(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        for path in sorted((Path(__file__).parent / "fonts").glob("*.ttf")):
            QFontDatabase.addApplicationFont(str(path))
        self._font = load_font(settings.get("appearance.font"), settings.get("appearance.font_size"))
        self._prose = load_font(settings.get("appearance.prose_font"), settings.get("appearance.font_size"), PROSE_FONT)

    @PySide6.QtCore.Property(QFont, notify=changed)
    def font(self) -> QFont:
        return self._font

    @PySide6.QtCore.Property(QFont, notify=changed)
    def prose(self) -> QFont:
        return self._prose

    # The code font as it shows among prose.
    @PySide6.QtCore.Property(QFont, notify=changed)
    def code(self) -> QFont:
        font = QFont(self._font)
        font.setPointSizeF(self._font.pointSizeF() * CODE_SIZE)
        return font

    @PySide6.QtCore.Property(list, constant=True)
    def families(self) -> list[str]:
        database = QFontDatabase
        return [family for family in database.families() if database.isFixedPitch(family)]

    @PySide6.QtCore.Property(list, constant=True)
    def prose_families(self) -> list[str]:
        database = QFontDatabase
        return [family for family in database.families() if not database.isFixedPitch(family)]

    @PySide6.QtCore.Slot(str)
    def set_family(self, family: str):
        self._settings.set("appearance.font", family)
        self._font = load_font(family, self._settings.get("appearance.font_size"))
        self.changed.emit()

    @PySide6.QtCore.Slot(str)
    def set_prose_family(self, family: str):
        self._settings.set("appearance.prose_font", family)
        self._prose = load_font(family, self._settings.get("appearance.font_size"), PROSE_FONT)
        self.changed.emit()

    @PySide6.QtCore.Slot(int)
    def set_size(self, size: int):
        self._settings.set("appearance.font_size", size)
        self._font = load_font(self._settings.get("appearance.font"), size)
        self._prose = load_font(self._settings.get("appearance.prose_font"), size, PROSE_FONT)
        self.changed.emit()


class Glyphs(QObject):
    @PySide6.QtCore.Slot(str, QFont, result=QRectF)
    def measure_ink(self, text: str, font: QFont) -> QRectF:
        path = QPainterPath()
        path.addText(0, 0, font, text)
        return path.boundingRect()
