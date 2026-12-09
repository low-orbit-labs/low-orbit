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
# Math in Markdown: displayed between $$ or \[ and \], or in its line between \( and \) or $. A $ that opens math has no
# space after it, and one that closes it no space before it and no digit after it, so prices aren't taken for math. Code
# is matched too, to be left as it is, and so are escapes, so \$ stays a dollar sign.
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
# Math taken out of Markdown is marked by a character of its own from Unicode's last private use area, which no font has.
FIRST = 0x100000
MARKS = re.compile("[\U00100000-\U0010fffd]")


# Markdown with its math taken out, so it isn't read as Markdown, and the math, each as the text it was, its LaTeX and
# whether it's displayed. Each is marked where it was, for to_html; displayed math on lines of its own is a paragraph.
def take(markdown):
    maths = []

    def mark(match):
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


# The document's HTML, with each of the maths that take marked in its Markdown drawn in its place, as big as the font
# and in the color. Displayed math that's a paragraph of its own is centered there.
def to_html(document, maths, font, color):
    if not maths:
        return document.toHtml()
    metrics = PySide6.QtGui.QFontMetricsF(font)
    size = metrics.xHeight() / X_HEIGHT
    ratio = max(screen.devicePixelRatio() for screen in PySide6.QtGui.QGuiApplication.screens())
    # Math in a line is aligned to its middle, which Qt Quick takes as the middle of the line, and the text's layout as
    # half the x-height of the picture's font above the baseline. So each picture reaches as far as that further above
    # its baseline than below, and at least as far both ways as the text, and the two agree on where its baseline is.
    # The font is the size whose half x-height is nearest the text's difference, so lines grow least, in whole pixels.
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

    def picture(match):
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
        # Qt Quick centers a picture only after text, so it's between spaces that aren't trimmed.
        if index in alone:
            return f"&nbsp;{image} />&nbsp;"
        return f'<span style="font-size:{pixels}px">{image} style="vertical-align: middle;" /></span>'

    return MARKS.sub(picture, document.toHtml())


# A picture of the LaTeX as a PNG's data URL, with its width and height in pixels, drawn at the ratio of device pixels
# to pixels. Padding is the text's ascent and descent, and how much further the picture reaches above than below.
@functools.lru_cache(maxsize=1000)
def draw(latex, display, size, color, ratio, padding):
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
