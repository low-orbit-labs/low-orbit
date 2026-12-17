from collections.abc import Iterator, Sequence
from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import (
    QFont,
    QFontMetricsF,
    QTextBlock,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFrameFormat,
    QTextLength,
    QTextTable,
    QTextTableFormat,
)
from gui.fonts import Fonts
from gui.meta_commands import MetaCommandHighlighter
from gui.theme import Theme

import bisect
import dataclasses
import itertools
import re

import PySide6.QtCore

import gui.code_blocks
import gui.fonts
import gui.latex

# Codicons' search icon, which starts the line that shows a search in a reply.
SEARCH_ICON = ""
# Prose's line height, as a percentage of its font's.
LINE_HEIGHT = 140
# Pixels around code in its box, and around what's in a table's cells.
CODE_PADDING = 8
CELL_PADDING = 6
# Shows in a muted line at the end of a reply that stopped at its length limit.
TRUNCATED = "The reply hit its length limit."
# The fence that opens a code block, with its language after it. A fence of backticks can't have a backtick after it.
FENCE = re.compile(r" {0,3}(`{3,}(?!.*`)|~{3,})[ \t]*(\S*).*")
RULE = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*")
QUOTE = re.compile(r"(?: {0,3}>[ \t]?)+")
# A list item's bullet or number, with a task's box after it.
ITEM = re.compile(r"[ \t]*(?:[-*+]|\d{1,9}[.)])(?:[ \t]+\[[ xX]\])?(?=[ \t]|$)")
HEADING = re.compile(r" {0,3}#{1,6}(?:[ \t].*)?")
CODE = re.compile(r"(?<!\\)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
ESCAPE = re.compile(r"\\[!-/:-@\[-`{-~]")
LINK = re.compile(r"(!?\[)([^\]]+)(\]\([^)\s]*(?:[ \t]+\"[^\"]*\")?\))")
URL = re.compile(r"<?https?://[^\s<>]*[^\s<>.,;:!?'\")\]]>?")
# By their marks, longest first, so ** isn't taken for two *. Underscores, unlike asterisks, don't mark inside a word.
EMPHASIS = (
    (re.compile(r"(\*\*\*)(?=[^\s*])(.+?)(?<=[^\s*])(\*\*\*)"), {"bold": True, "italic": True}),
    (re.compile(r"(?<!\w)(___)(?=[^\s_])(.+?)(?<=[^\s_])(___)(?!\w)"), {"bold": True, "italic": True}),
    (re.compile(r"(\*\*)(?=[^\s*])(.+?)(?<=[^\s*])(\*\*)"), {"bold": True}),
    (re.compile(r"(?<!\w)(__)(?=[^\s_])(.+?)(?<=[^\s_])(__)(?!\w)"), {"bold": True}),
    (re.compile(r"(\*)(?=[^\s*])(.+?)(?<=[^\s*])(\*)"), {"italic": True}),
    (re.compile(r"(?<!\w)(_)(?=[^\s_])(.+?)(?<=[^\s_])(_)(?!\w)"), {"italic": True}),
    (re.compile(r"(~~)(?=[^\s~])(.+?)(?<=[^\s~])(~~)"), {"strike": True}),
)
MUTED = {"color": "muted"}
MARKER = {"color": "purple"}
# Code and the marks around it, which show in the code font when one is given.
CODE_STYLE = {"code": True}
CODE_MARK = MUTED | CODE_STYLE


# Colors Markdown for a highlighter, one block at a time. Marks are muted, and what they mark is styled.
class MarkdownStyles:
    def __init__(self):
        self._text = None
        # The document's styles as (start, end, style), in UTF-16 units as Qt counts, in order and without overlap.
        self._styles = []
        # Each code block's colors, by (language, code), so typing outside a long block doesn't color it again.
        self._code = {}

    # Yields the block's formats as (start in the block, length, format). code is the format that code gets.
    def make_formats(
        self,
        document: str,
        block: QTextBlock,
        theme: Theme,
        code: QTextCharFormat,
    ) -> Iterator[tuple[int, int, QTextCharFormat]]:

        # A line's inline styles as (start, end, style). The block marks before start are skipped.
        def find_inline(line: str, start: int) -> list[tuple[int, int, dict]]:
            styles = []
            # What's already matched is hidden from the patterns after it, like a * in code or a URL.
            hidden = "\0" * start + line[start:]

            def hide(begin: int, end: int):
                nonlocal hidden
                hidden = hidden[:begin] + "\0" * (end - begin) + hidden[end:]

            for match in CODE.finditer(hidden):
                styles.extend([(*match.span(1), CODE_MARK), (*match.span(2), {"color": "green"} | CODE_STYLE)])
                styles.append((match.end(2), match.end(), CODE_MARK))
                hide(*match.span())
            for match in ESCAPE.finditer(hidden):
                hide(*match.span())
            for match in LINK.finditer(hidden):
                styles.extend([(*match.span(1), MUTED), (*match.span(2), {"color": "accent"}), (*match.span(3), MUTED)])
                hide(*match.span(1))
                hide(*match.span(3))
            for match in URL.finditer(hidden):
                styles.append((*match.span(), {"color": "accent"}))
                hide(*match.span())
            for pattern, style in EMPHASIS:
                for match in pattern.finditer(hidden):
                    styles.extend([(*match.span(1), MUTED), (*match.span(2), style), (*match.span(3), MUTED)])
                    hide(*match.span(1))
                    hide(*match.span(3))
            return styles

        # Lines are read in order, so an unclosed code block runs to the end, as it does while being typed.
        def find_styles(document: str) -> list[tuple[int, int, dict]]:
            offsets = list(itertools.accumulate((2 if ord(c) > 0xFFFF else 1 for c in document), initial=0))
            found = []
            # The open code block's fence, language and where its code starts.
            fence = None
            colored = {}

            def color_code(language: str, start: int, end: int):
                key = (language, document[start:end])
                colored[key] = self._code[key] if key in self._code else list(gui.code_blocks.find_colors(*key))
                # The uncolored stretches get the code style too.
                at = offsets[start]
                for first, last, name in colored[key]:
                    if offsets[start] + first > at:
                        found.append((at, offsets[start] + first, CODE_STYLE))
                    found.append((offsets[start] + first, offsets[start] + last, {"color": name} | CODE_STYLE))
                    at = offsets[start] + last
                if offsets[end] > at:
                    found.append((at, offsets[end], CODE_STYLE))

            position = 0
            for line in document.split("\n"):
                styles = []
                if fence is not None:
                    marks, language, start = fence
                    if re.fullmatch(rf" {{0,3}}{re.escape(marks[0])}{{{len(marks)},}}[ \t]*", line):
                        color_code(language, start, max(start, position - 1))
                        styles.append((0, len(line), CODE_MARK))
                        fence = None
                elif match := FENCE.fullmatch(line):
                    styles.append((0, len(line), CODE_MARK))
                    fence = (match.group(1), match.group(2), position + len(line) + 1)
                elif RULE.fullmatch(line):
                    styles.append((0, len(line), MUTED))
                else:
                    start = 0
                    for pattern in (QUOTE, ITEM):
                        if match := pattern.match(line, start):
                            styles.append((start, match.end(), MARKER))
                            start = match.end()
                    if HEADING.fullmatch(line, start):
                        styles.append((start, len(line), {"color": "blue", "bold": True}))
                    styles.extend(find_inline(line, start))
                # Nested styles, like italic in bold, are merged in the order they were found.
                edges = sorted({edge for first, last, _ in styles for edge in (first, last)})
                for first, last in itertools.pairwise(edges):
                    style = {}
                    for begin, end, extra in styles:
                        if begin <= first and last <= end:
                            style |= extra
                    if style:
                        found.append((offsets[position + first], offsets[position + last], style))
                position += len(line) + 1
            if fence is not None:
                color_code(fence[1], fence[2], len(document))
            self._code = colored
            return found

        if document != self._text:
            self._text = document
            self._styles = find_styles(document)
        first, last = block.position(), block.position() + block.length()
        index = bisect.bisect_right(self._styles, first, key=lambda style: style[1])
        for start, end, style in itertools.islice(self._styles, index, None):
            if start >= last:
                break
            start, end = max(start, first), min(end, last)
            form = QTextCharFormat()
            if "color" in style:
                form.setForeground(theme.get_color(style["color"]))
            if style.get("bold"):
                form.setFontWeight(QFont.Weight.Bold)
            if style.get("italic"):
                form.setFontItalic(True)
            if style.get("strike"):
                form.setFontStrikeOut(True)
            if style.get("code"):
                form.merge(code)
            yield start - first, end - start, form


# Colors Markdown in the input box, for apps whose input is Markdown, like the chat. A sent message keeps its colors in
# its block; see search.py's SearchHighlighter.
class MarkdownHighlighter(MetaCommandHighlighter):
    def __init__(
        self,
        theme: Theme,
        parent: QObject | None = None,
        fonts: Fonts | None = None,
    ):
        super().__init__(theme, parent, fonts)
        self.__styles = MarkdownStyles()

    def highlight_input(self, text: str, document: str):
        for start, length, form in self.__styles.make_formats(
            document, self.currentBlock(), self._theme, self.make_code_format()
        ):
            self.setFormat(start, length, form)


# A web search made for a reply. at is how far into the reply's text it was made, which is where its line shows.
@dataclasses.dataclass
class WebSearch:
    query: str
    at: int


# A line to show in a reply, at the place at in its text, like one of a harness's calls. Its parts are each (text,
# kind), where the kinds are prose, code, which stands out, and icon, which is muted like prose. It shows in the theme
# color style and as a link to href, where given.
@dataclasses.dataclass
class ToolCallLine:
    parts: list[tuple[str, str]]
    at: int
    style: str = ""
    href: str = ""


# Renders Markdown for QML, like the app's notices and errors in a popup.
class MarkdownRenderer(QObject):
    def __init__(self, theme: Theme, fonts: Fonts, parent: QObject | None = None):
        super().__init__(parent)
        self._theme = theme
        self._fonts = fonts

    @PySide6.QtCore.Slot(str, result=str)
    def render(self, markdown: str) -> str:
        return render(markdown, self._theme, self._fonts)


# Markdown as rich text in the theme's colors. Each of searches adds a muted line at its place in the markdown.
def render(
    markdown: str,
    theme: Theme,
    fonts: Fonts,
    searches: Sequence[WebSearch | ToolCallLine] = (),
    searching: bool = False,
    truncated: bool = False,
) -> str:
    # Each search's place is marked by a paragraph of its own, which its line later replaces. The marks go in from the
    # last, so the positions before them stay valid.
    lines = {}
    length = len(markdown)
    for number in reversed(range(len(searches))):
        line = searches[number]
        if isinstance(line, ToolCallLine):
            parts, color, href = line.parts, line.style, line.href
        else:
            if searching and number == len(searches) - 1:
                text = f"Searching “{line.query}”…" if line.query else "Searching the web…"
            else:
                text = f"Searched “{line.query}”" if line.query else "Searched the web"
            parts, color, href = [(f"{SEARCH_ICON} ", "icon"), (text, "prose")], "", ""
        mark = f"{number}"
        lines[mark] = (parts, color, href)
        at = min(line.at, length)
        markdown = f"{markdown[:at]}\n\n{mark}\n\n{markdown[at:]}"
    markdown, maths = gui.latex.take_math(markdown)
    document = QTextDocument()
    document.setMarkdown(markdown)
    surface = theme.get_color("surface")
    # The block shows the text in the prose font, so code has to name the code font.
    code = gui.fonts.make_char_format(fonts.code)
    # Qt adds a line's extra height below it. Prose after a search's line or a piece of code gets the same space above,
    # so it sits as far from that as the prose before it does.
    leading = QFontMetricsF(fonts.prose).lineSpacing() * (LINE_HEIGHT - 100) / 100
    blocks = []
    fragments = []
    marked = []
    block = document.begin()
    while block.isValid():
        if block.text() in lines:
            marked.append((block.position(), len(block.text()), lines[block.text()]))
        style = block.blockFormat()
        if style.nonBreakableLines():
            style.setNonBreakableLines(False)
            style.setBackground(surface)
        # The searches' lines get no extra height, so a run of them, like calls, stays close together.
        elif block.text() not in lines:
            style.setLineHeight(LINE_HEIGHT, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            if block.previous().text() in lines:
                style.setTopMargin(style.topMargin() + leading)
        blocks.append((block.position(), style))
        for item in block:
            fragment = item.fragment()
            style = fragment.charFormat()
            if style.fontFixedPitch() or style.fontFamilies() == ["monospace"]:
                style.merge(code)
                if style.fontFixedPitch():
                    style.setBackground(surface)
                fragments.append((fragment.position(), fragment.length(), style))
            elif style.isAnchor():
                style.setForeground(theme.get_color("accent"))
                fragments.append((fragment.position(), fragment.length(), style))
        block = block.next()
    cursor = QTextCursor(document)
    for position, style in blocks:
        cursor.setPosition(position)
        cursor.setBlockFormat(style)
    for position, length, style in fragments:
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
        cursor.setCharFormat(style)
    gui.code_blocks.highlight(document, theme)
    # A table's cells are ruled and padded, with their text in the middle, and its header row is shaded. A cell's
    # background doesn't cover its padding, so the text's margins pad the cell instead.
    for frame in document.rootFrame().childFrames():
        if isinstance(frame, QTextTable):
            style = frame.format()
            style.setBorder(1)
            style.setBorderBrush(theme.get_color("border"))
            style.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
            style.setBorderCollapse(True)
            style.setCellSpacing(0)
            style.setCellPadding(0)
            frame.setFormat(style)
            for row in range(frame.rows()):
                for column in range(frame.columns()):
                    cell = frame.cellAt(row, column)
                    shaded = cell.format()
                    shaded.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
                    if row == 0:
                        shaded.setBackground(surface)
                    cell.setFormat(shaded)
                    block = cell.firstCursorPosition().block()
                    while block.isValid() and block.position() <= cell.lastPosition():
                        padded = block.blockFormat()
                        padded.setLeftMargin(CELL_PADDING)
                        padded.setRightMargin(CELL_PADDING)
                        padded.setTopMargin(CELL_PADDING)
                        padded.setBottomMargin(CELL_PADDING)
                        cursor.setPosition(block.position())
                        cursor.setBlockFormat(padded)
                        block = block.next()
    muted = QTextCharFormat()
    muted.setForeground(theme.get_color("muted"))
    for position, size, (parts, color, href) in reversed(marked):
        cursor.setPosition(position)
        cursor.setPosition(position + size, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        # A given line can name a theme color for all its parts, and can be a link. Icons use the code font, which has
        # them.
        for part, kind in parts:
            style = QTextCharFormat(muted)
            if kind != "prose":
                style.merge(code)
            if kind == "code":
                style.setForeground(theme.get_color("text"))
            if color:
                style.setForeground(theme.get_color(color))
            if href:
                style.setAnchor(True)
                style.setAnchorHref(href)
            cursor.insertText(part, style)
    # Each piece of code is boxed in a one-cell table, since only a table pads its background. Qt makes each line of
    # code a block with the background. They're boxed from the last, so the positions before them stay valid.
    pieces = []
    block = document.begin()
    while block.isValid():
        if block.blockFormat().background().style() != Qt.BrushStyle.NoBrush:
            end = block.position() + block.length() - 1
            if pieces and pieces[-1][1] == block.position() - 1:
                pieces[-1][1] = end
            else:
                pieces.append([block.position(), end, block.blockFormat()])
        block = block.next()
    box = QTextTableFormat()
    box.setBorder(0)
    box.setMargin(0)
    box.setCellSpacing(0)
    box.setCellPadding(CODE_PADDING)
    box.setBackground(surface)
    box.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
    # Qt leaves an empty block before the table, so it's shrunk to one pixel high.
    gap = QTextBlockFormat()
    gap.setLineHeight(1, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
    for start, end, first in reversed(pieces):
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        piece = cursor.selection()
        cursor.removeSelectedText()
        table = cursor.insertTable(1, 1, box)
        cursor.insertFragment(piece)
        # The cell's first block doesn't take the format of the code's first line, so it's set here.
        cursor.setPosition(table.firstPosition())
        cursor.setBlockFormat(first)
        spacer = table.firstCursorPosition().block().previous()
        if spacer.textList():
            spacer.textList().remove(spacer)
        cursor.setPosition(spacer.position())
        cursor.setBlockFormat(gap)
    # Qt lays out the empty block after a table beside it, and a table's own margins don't show. So what's below gets
    # the same extra height that separates the table from the prose above.
    for frame in document.rootFrame().childFrames():
        below = frame.lastCursorPosition().block().next().next()
        if below.isValid():
            style = below.blockFormat()
            style.setTopMargin(style.topMargin() + leading)
            cursor.setPosition(below.position())
            cursor.setBlockFormat(style)
    # The notice is a paragraph of its own, even if the reply stopped partway through a list or a piece of code. It
    # takes the empty line that a table ends with.
    if truncated:
        paragraph = QTextDocument()
        paragraph.setMarkdown(TRUNCATED)
        style = paragraph.begin().blockFormat()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if cursor.block().text():
            cursor.insertBlock(style, muted)
        else:
            cursor.setBlockFormat(style)
        cursor.insertText(TRUNCATED, muted)
    # The body's style holds the document's own font, which is dropped so the block's applies.
    text = gui.latex.make_html(document, maths, fonts.prose, theme.get_color("text"))
    text = re.sub(r'<body style="[^"]*">', "<body>", text, count=1)
    # A line that's a link isn't underlined, so it reads like the other lines. Qt doesn't write that in the HTML, so
    # it's added here.
    for href in {line.href for line in searches if isinstance(line, ToolCallLine) and line.href}:
        text = text.replace(f'<a href="{href}"><span style="', f'<a href="{href}"><span style=" text-decoration: none;')
    return text
