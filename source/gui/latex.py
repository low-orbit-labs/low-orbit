import base64
import functools
import html
import math
import re

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtSvg
import ziamath

# Qt draws ziamath's SVG 1.1, but not its SVG 2.
ziamath.config.svg2 = False
# The x-height of ziamath's font, STIX Two Math, in ems. Math is sized so its x-height is the text's.
X_HEIGHT = 0.473
# Math in Markdown. An opening $ has no space after it, and a closing $ has no space before it and no digit after, so
# prices aren't math. Code and escapes are matched too, so they can be left alone.
MATH = re.compile(
    r"(?P<code>^[ \t]*(?P<fence>`{3,}|~{3,})[\s\S]*?(?:^[ \t]*(?P=fence)|\Z)"
    r"|(?P<ticks>(?<!`)`+(?!`))(?:(?!\n[ \t]*\n)[\s\S])*?(?<!`)(?P=ticks)(?!`)"
    r"|\\[\\$])"
    r"|\$\$(?P<display>[\s\S]+?)\$\$"
    r"|\\\[(?P<bracketed>[\s\S]+?)\\\]"
    r"|\\\((?P<parenthesized>[\s\S]+?)\\\)"
    r"|\$(?P<inline>[^\s$](?:[^$\n]*[^\s$\\])?)\$(?!\d)",
    re.MULTILINE,
)
# Math taken out of Markdown is marked by its own character from Unicode's last private use area, which no font has.
FIRST = 0x100000
MARKS = re.compile("[\U00100000-\U0010fffd]")


# Takes the math out of Markdown, so it isn't read as Markdown, leaving a mark for make_html where each was. Returns the
# Markdown and the maths, each (source text, LaTeX, displayed). Displayed math on lines of its own becomes a paragraph.
def take_math(markdown: str) -> tuple[str, list[tuple[str, str, bool]]]:
    maths = []

    def mark(match: re.Match[str]) -> str:
        kind = match.lastgroup
        if kind == "code":
            return match.group()
        marked = chr(FIRST + len(maths))
        maths.append((match.group(), match[kind], kind in ("display", "bracketed")))
        text = match.string
        start = text.rfind("\n", 0, match.start()) + 1
        end = text.find("\n", match.end())
        indent = text[start : match.start()]
        if maths[-1][2] and not indent.strip() and not text[match.end() : end if end >= 0 else None].strip():
            return f"\n{indent}{marked}\n"
        return marked

    return MATH.sub(mark, markdown), maths


# The document's HTML, with each math that take_math() marked drawn in its place, sized to the font and in the color.
# Displayed math in a paragraph of its own is centered.
def make_html(
    document: PySide6.QtGui.QTextDocument,
    maths: list[tuple[str, str, bool]],
    font: PySide6.QtGui.QFont,
    color: PySide6.QtGui.QColor,
) -> str:
    if not maths:
        return document.toHtml()
    metrics = PySide6.QtGui.QFontMetricsF(font)
    size = metrics.xHeight() / X_HEIGHT
    ratio = max(screen.devicePixelRatio() for screen in PySide6.QtGui.QGuiApplication.screens())
    # Qt Quick aligns a picture's middle to half the font's x-height above the baseline, so each picture reaches that
    # much further above its baseline than below.
    gap = metrics.ascent() - metrics.descent()
    guess = round(2 * gap * PySide6.QtGui.QFontInfo(font).pixelSize() / metrics.xHeight())
    halves = {}
    for pixels in range(max(1, guess - 4), guess + 5):
        sized = PySide6.QtGui.QFont(font)
        sized.setPixelSize(pixels)
        halves[pixels] = PySide6.QtGui.QFontMetrics(sized).xHeight() / 2
    pixels = min(halves, key=lambda pixels: (halves[pixels] % 1, abs(halves[pixels] - gap)))
    padding = (metrics.ascent(), metrics.descent(), halves[pixels])
    marks = {chr(FIRST + index): index for index in range(len(maths))}
    alone = set()
    cursor = PySide6.QtGui.QTextCursor(document)
    block = document.begin()
    while block.isValid():
        index = marks.get(block.text().strip())
        if index is not None and maths[index][2]:
            alone.add(index)
            style = block.blockFormat()
            style.setAlignment(PySide6.QtCore.Qt.AlignmentFlag.AlignHCenter)
            cursor.setPosition(block.position())
            cursor.setBlockFormat(style)
        block = block.next()

    def make_picture(match: re.Match[str]) -> str:
        index = marks.get(match.group())
        if index is None:
            return match.group()
        text, latex, display = maths[index]
        try:
            url, width, height = draw(latex, display, size, color.name(), ratio, None if index in alone else padding)
        # Math that ziamath can't read shows as it was written.
        except Exception:  # noqa: BLE001
            return html.escape(text)
        image = f'<img src="{url}" alt="{html.escape(text)}" width="{width}" height="{height}"'
        # Qt Quick centers a picture only when it follows text, so it's put between non-breaking spaces.
        if index in alone:
            return f"&nbsp;{image} />&nbsp;"
        return f'<span style="font-size:{pixels}px">{image} style="vertical-align: middle;" /></span>'

    return MARKS.sub(make_picture, document.toHtml())


# Draws the LaTeX as a PNG. Returns its data URL, width and height in pixels. ratio is device pixels per pixel. padding
# is (the text's ascent, its descent, how much further the picture reaches above its baseline than below), or None.
@functools.lru_cache(maxsize=1000)
def draw(
    latex: str, display: bool, size: float, color: str, ratio: float, padding: tuple[float, float, float] | None
) -> tuple[str, int, float]:
    formula = ziamath.Latex(latex, size=size, color=color, inline=not display)
    renderer = PySide6.QtSvg.QSvgRenderer(PySide6.QtCore.QByteArray(formula.svg().encode()))
    box = renderer.viewBoxF()
    above, below = -box.top(), box.bottom()
    if padding is None:
        ascent, descent = math.ceil(above), math.ceil(below)
    else:
        text_ascent, text_descent, half = padding
        descent = math.ceil(max(below, text_descent, above - half, text_ascent - half))
        ascent = descent + half
    width = math.ceil(box.width())
    image = PySide6.QtGui.QImage(
        round(width * ratio), round((ascent + descent) * ratio), PySide6.QtGui.QImage.Format.Format_ARGB32_Premultiplied
    )
    image.fill(PySide6.QtCore.Qt.GlobalColor.transparent)
    painter = PySide6.QtGui.QPainter(image)
    renderer.render(
        painter, PySide6.QtCore.QRectF(0, (ascent - above) * ratio, box.width() * ratio, box.height() * ratio)
    )
    painter.end()
    data = PySide6.QtCore.QByteArray()
    buffer = PySide6.QtCore.QBuffer(data)
    buffer.open(PySide6.QtCore.QIODevice.OpenModeFlag.WriteOnly)
    PySide6.QtGui.QImageWriter(buffer, b"PNG").write(image)
    return f"data:image/png;base64,{base64.b64encode(data.data()).decode()}", width, ascent + descent
