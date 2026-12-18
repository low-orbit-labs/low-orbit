from collections.abc import Iterator, Sequence
from dataclasses import dataclass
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
from gui.dialogues import WebSearch
from gui.fonts import Fonts
from gui.meta_commands import MetacommandHighlighter
from gui.theme import Theme

import bisect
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
class MarkdownHighlighter(MetacommandHighlighter):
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


# The line of a call made for a reply, like a web search or one of a harness's tools, at the place at in its text. Its
# parts are each (text, kind), where the kinds are prose, code, which stands out, and icon, which is muted like prose.
# It shows in the theme color style and as a link to href, where given.
@dataclass
class CallLine:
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


# The lines of the web searches made for a reply whose text starts at start in the markdown. searching is whether the
# last is still being made.
def build_search_lines(searches: Sequence[WebSearch], start: int = 0, searching: bool = False) -> list[CallLine]:
    lines = []
    for number, search in enumerate(searches):
        if searching and number == len(searches) - 1:
            text = f"Searching “{search.query}”…" if search.query else "Searching the web…"
        else:
            text = f"Searched “{search.query}”" if search.query else "Searched the web"
        lines.append(CallLine([(f"{SEARCH_ICON} ", "icon"), (text, "prose")], start + search.at))
    return lines


# Markdown as rich text in the theme's colors, with each of lines at its place in the markdown.
def render(
    markdown: str,
    theme: Theme,
    fonts: Fonts,
    lines: Sequence[CallLine] = (),
    truncated: bool = False,
) -> str:

    # Each line's place is marked by a paragraph of its own, which the line later replaces. The marks go in from the
    # last, so the positions before them stay valid.
    def mark_lines(markdown: str) -> tuple[str, dict[str, CallLine]]:
        marks = {}
        length = len(markdown)
        for number in reversed(range(len(lines))):
            mark = f"{number}"
            marks[mark] = lines[number]
            at = min(lines[number].at, length)
            markdown = f"{markdown[:at]}\n\n{mark}\n\n{markdown[at:]}"
        return markdown, marks

    # Styles the blocks and the fragments in them, and finds the marks, with their places.
    def restyle(marks: dict[str, CallLine]) -> list[tuple[int, int, CallLine]]:
        blocks = []
        fragments = []
        marked = []
        block = document.begin()
        while block.isValid():
            if block.text() in marks:
                marked.append((block.position(), len(block.text()), marks[block.text()]))
            style = block.blockFormat()
            if style.nonBreakableLines():
                style.setNonBreakableLines(False)
                style.setBackground(surface)
            # Calls' lines get no extra height, so a run of them stays close together.
            elif block.text() not in marks:
                style.setLineHeight(LINE_HEIGHT, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
                if block.previous().text() in marks:
                    style.setTopMargin(style.topMargin() + leading)
            blocks.append((block.position(), style))
            for item in block:  # ty: ignore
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
        for position, style in blocks:
            cursor.setPosition(position)
            cursor.setBlockFormat(style)
        for position, length, style in fragments:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(style)
        return marked

    # A table's cells are ruled and padded, with their text in the middle, and its header row is shaded. A cell's
    # background doesn't cover its padding, so the text's margins pad the cell instead.
    def style_tables():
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

    # Each line replaces its mark. They go in from the last, so the positions before them stay valid.
    def draw_lines(marked: list[tuple[int, int, CallLine]]):
        for position, size, line in reversed(marked):
            cursor.setPosition(position)
            cursor.setPosition(position + size, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            # A line can name a theme color for all its parts, and can be a link. Icons use the code font, which has
            # them.
            for part, kind in line.parts:
                style = QTextCharFormat(muted)
                if kind != "prose":
                    style.merge(code)
                if kind == "code":
                    style.setForeground(theme.get_color("text"))
                if line.style:
                    style.setForeground(theme.get_color(line.style))
                if line.href:
                    style.setAnchor(True)
                    style.setAnchorHref(line.href)
                cursor.insertText(part, style)

    # Each piece of code is boxed in a one-cell table, since only a table pads its background. Qt makes each line of
    # code a block with the background. They're boxed from the last, so the positions before them stay valid.
    def box_code():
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
            cursor.setPosition(start)  # ty: ignore
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)  # ty: ignore
            piece = cursor.selection()
            cursor.removeSelectedText()
            table = cursor.insertTable(1, 1, box)
            cursor.insertFragment(piece)
            # The cell's first block doesn't take the format of the code's first line, so it's set here.
            cursor.setPosition(table.firstPosition())
            cursor.setBlockFormat(first)  # ty: ignore
            spacer = table.firstCursorPosition().block().previous()
            if spacer.textList():
                spacer.textList().remove(spacer)
            cursor.setPosition(spacer.position())
            cursor.setBlockFormat(gap)

    # Qt lays out the empty block after a table beside it, and a table's own margins don't show. So what's below gets
    # the same extra height that separates the table from the prose above.
    def space_below_tables():
        for frame in document.rootFrame().childFrames():
            below = frame.lastCursorPosition().block().next().next()
            if below.isValid():
                style = below.blockFormat()
                style.setTopMargin(style.topMargin() + leading)
                cursor.setPosition(below.position())
                cursor.setBlockFormat(style)

    # The notice is a paragraph of its own, even if the reply stopped partway through a list or a piece of code. It
    # takes the empty line that a table ends with.
    def add_notice():
        paragraph = QTextDocument()
        paragraph.setMarkdown(TRUNCATED)
        style = paragraph.begin().blockFormat()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if cursor.block().text():
            cursor.insertBlock(style, muted)
        else:
            cursor.setBlockFormat(style)
        cursor.insertText(TRUNCATED, muted)

    markdown, marks = mark_lines(markdown)
    markdown, maths = gui.latex.take_math(markdown)
    document = QTextDocument()
    document.setMarkdown(markdown)
    surface = theme.get_color("surface")
    # The block shows the text in the prose font, so code has to name the code font.
    code = gui.fonts.make_char_format(fonts.code)  # ty: ignore
    # Qt adds a line's extra height below it. Prose after a call's line or a piece of code gets the same space above, so
    # it sits as far from that as the prose before it does.
    leading = QFontMetricsF(fonts.prose).lineSpacing() * (LINE_HEIGHT - 100) / 100  # ty: ignore
    muted = QTextCharFormat()
    muted.setForeground(theme.get_color("muted"))
    cursor = QTextCursor(document)
    marked = restyle(marks)
    gui.code_blocks.highlight(document, theme)
    style_tables()
    draw_lines(marked)
    box_code()
    space_below_tables()
    if truncated:
        add_notice()
    # The body's style holds the document's own font, which is dropped so the block's applies.
    text = gui.latex.make_html(document, maths, fonts.prose, theme.get_color("text"))  # ty: ignore
    text = re.sub(r'<body style="[^"]*">', "<body>", text, count=1)
    # A line that's a link isn't underlined, so it reads like the other lines. Qt doesn't write that in the HTML, so
    # it's added here.
    for href in {line.href for line in lines if line.href}:
        text = text.replace(f'<a href="{href}"><span style="', f'<a href="{href}"><span style=" text-decoration: none;')
    return text
