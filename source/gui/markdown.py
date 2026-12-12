import bisect
import itertools
import re

import PySide6.QtCore
import PySide6.QtGui

import gui.code
import gui.commands
import gui.font
import gui.latex

# Codicons' search, which starts the line a search shows in, in a reply.
SEARCH_ICON = ""
# Prose's line height, as a percentage of its font's.
LINE_HEIGHT = 140
# Pixels around code in its box, and around what's in a table's cells.
CODE_PADDING = 8
CELL_PADDING = 6
# Shows in a muted line at the end of a reply that stopped at its length limit.
TRUNCATED = "The reply hit its length limit."
# Opens a code block, with its language after it. One of backticks can't have any after it.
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
# Code, and the marks around it, which are in the code font where it's given.
CODE_STYLE = {"code": True}
CODE_MARK = MUTED | CODE_STYLE


# How a highlighter colors Markdown, one block at a time: its marks are muted, and what they mark is styled.
class Styles:
    def __init__(self):
        self._text = None
        # The document's styles, as where each starts and ends, in UTF-16 units as Qt counts, in order and apart.
        self._styles = []
        # The colors of its code blocks, by language and code, so typing outside a long one doesn't color it again.
        self._code = {}

    # The formats in the document's block, as where each starts in it and how long it is, in the theme's colors, with
    # code in the code format.
    def formats(self, document, block, theme, code):
        # What each line's inline Markdown makes, as where each starts and ends in it, past its block marks before start.
        def inline(line, start):
            styles = []
            # Marks already taken are hidden from those after, like a * in code or a URL.
            hidden = "\0" * start + line[start:]

            def hide(begin, end):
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

        # Lines are read in order, so a code block runs on until it's closed, as it's being typed.
        def find(document):
            offsets = list(itertools.accumulate((2 if ord(c) > 0xFFFF else 1 for c in document), initial=0))
            found = []
            # The open code block's fence, language and where its code starts.
            fence = None
            colored = {}

            def code(language, start, end):
                key = (language, document[start:end])
                colored[key] = self._code[key] if key in self._code else list(gui.code.colors(*key))
                # All of it is code, colored or not.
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
                        code(language, start, max(start, position - 1))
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
                    styles.extend(inline(line, start))
                # Marks inside others, like italic in bold, add to them, in the order they were found.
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
                code(fence[1], fence[2], len(document))
            self._code = colored
            return found

        if document != self._text:
            self._text = document
            self._styles = find(document)
        first, last = block.position(), block.position() + block.length()
        index = bisect.bisect_right(self._styles, first, key=lambda style: style[1])
        for start, end, style in itertools.islice(self._styles, index, None):
            if start >= last:
                break
            start, end = max(start, first), min(end, last)
            form = PySide6.QtGui.QTextCharFormat()
            if "color" in style:
                form.setForeground(theme.color(style["color"]))
            if style.get("bold"):
                form.setFontWeight(PySide6.QtGui.QFont.Weight.Bold)
            if style.get("italic"):
                form.setFontItalic(True)
            if style.get("strike"):
                form.setFontStrikeOut(True)
            if style.get("code"):
                form.merge(code)
            yield start - first, end - start, form


# Colors Markdown in the input box, for apps whose input is it, like the chat's. Sent, it keeps its colors in its block;
# see search.py's Highlighter.
class Highlighter(gui.commands.Highlighter):
    def __init__(self, theme, parent=None, fonts=None):
        super().__init__(theme, parent, fonts)
        self._styles = Styles()

    def highlight_input(self, text, document):
        for start, length, form in self._styles.formats(document, self.currentBlock(), self._theme, self.code()):
            self.setFormat(start, length, form)


# Markdown as rich text in the theme's colors. Searches, as {query, at}, show in muted lines where they were made; a
# line given as {line, at, style, href} shows as it is, in its style's color: the line as parts, each (text, kind), of
# kind prose, code, which stands out, or icon, which is muted, like prose.
def render(markdown, theme, fonts, searches=(), searching=False, truncated=False):
    # Each search's place is marked by a paragraph of its own, which its line then takes the place of. They're put
    # in from the last, so the places of those before stay where they are.
    lines = {}
    length = len(markdown)
    for number in reversed(range(len(searches))):
        query = searches[number].get("query", "")
        if "line" in searches[number]:
            text = searches[number]["line"]
        elif searching and number == len(searches) - 1:
            text = f"Searching “{query}”…" if query else "Searching the web…"
        else:
            text = f"Searched “{query}”" if query else "Searched the web"
        mark = f"{number}"
        parts = text if "line" in searches[number] else [(f"{SEARCH_ICON} ", "icon"), (text, "prose")]
        lines[mark] = (parts, searches[number])
        at = min(searches[number]["at"], length)
        markdown = f"{markdown[:at]}\n\n{mark}\n\n{markdown[at:]}"
    markdown, maths = gui.latex.take(markdown)
    document = PySide6.QtGui.QTextDocument()
    document.setMarkdown(markdown)
    surface = theme.color("surface")
    # The block shows it in the prose font, so code needs the code font named.
    code = gui.font.char_format(fonts.code)
    # Qt puts a line's added height below it, so prose after one of the given lines or a piece of code gets it above
    # too, to sit as far from it as what's before does.
    leading = PySide6.QtGui.QFontMetricsF(fonts.prose).lineSpacing() * (LINE_HEIGHT - 100) / 100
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
        # A run of lines, like calls, stays close together.
        elif block.text() not in lines:
            style.setLineHeight(LINE_HEIGHT, PySide6.QtGui.QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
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
                style.setForeground(theme.color("accent"))
                fragments.append((fragment.position(), fragment.length(), style))
        block = block.next()
    cursor = PySide6.QtGui.QTextCursor(document)
    for position, style in blocks:
        cursor.setPosition(position)
        cursor.setBlockFormat(style)
    for position, length, style in fragments:
        cursor.setPosition(position)
        cursor.setPosition(position + length, PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor)
        cursor.setCharFormat(style)
    gui.code.highlight(document, theme)
    # A table's cells are padded and ruled, their text in their middle, and its first row, the header, shaded. A
    # shown cell's background stops at its padding, so its text's margins pad it instead.
    for frame in document.rootFrame().childFrames():
        if isinstance(frame, PySide6.QtGui.QTextTable):
            style = frame.format()
            style.setBorder(1)
            style.setBorderBrush(theme.color("border"))
            style.setBorderStyle(PySide6.QtGui.QTextFrameFormat.BorderStyle.BorderStyle_Solid)
            style.setBorderCollapse(True)
            style.setCellSpacing(0)
            style.setCellPadding(0)
            frame.setFormat(style)
            for row in range(frame.rows()):
                for column in range(frame.columns()):
                    cell = frame.cellAt(row, column)
                    shaded = cell.format()
                    shaded.setVerticalAlignment(PySide6.QtGui.QTextCharFormat.VerticalAlignment.AlignMiddle)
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
    muted = PySide6.QtGui.QTextCharFormat()
    muted.setForeground(theme.color("muted"))
    for position, size, (parts, given) in reversed(marked):
        cursor.setPosition(position)
        cursor.setPosition(position + size, PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        # One given as a line of its own can have a color by the theme's name, for all its parts, and be a link. Icons
        # are in the code font, which has them.
        for part, kind in parts:
            style = PySide6.QtGui.QTextCharFormat(muted)
            if kind != "prose":
                style.merge(code)
            if kind == "code":
                style.setForeground(theme.color("text"))
            if given.get("style"):
                style.setForeground(theme.color(given["style"]))
            if given.get("href"):
                style.setAnchor(True)
                style.setAnchorHref(given["href"])
            cursor.insertText(part, style)
    # Each piece of code is boxed in a table of one cell, since only a table pads its background. Qt makes each of its
    # lines a block with the background. From the last, so the places of those before stay where they are.
    pieces = []
    block = document.begin()
    while block.isValid():
        if block.blockFormat().background().style() != PySide6.QtCore.Qt.BrushStyle.NoBrush:
            end = block.position() + block.length() - 1
            if pieces and pieces[-1][1] == block.position() - 1:
                pieces[-1][1] = end
            else:
                pieces.append([block.position(), end, block.blockFormat()])
        block = block.next()
    box = PySide6.QtGui.QTextTableFormat()
    box.setBorder(0)
    box.setMargin(0)
    box.setCellSpacing(0)
    box.setCellPadding(CODE_PADDING)
    box.setBackground(surface)
    box.setWidth(PySide6.QtGui.QTextLength(PySide6.QtGui.QTextLength.Type.PercentageLength, 100))
    # Qt leaves an empty block before the table, which is made as good as nothing.
    gap = PySide6.QtGui.QTextBlockFormat()
    gap.setLineHeight(1, PySide6.QtGui.QTextBlockFormat.LineHeightTypes.FixedHeight.value)
    for start, end, first in reversed(pieces):
        cursor.setPosition(start)
        cursor.setPosition(end, PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor)
        piece = cursor.selection()
        cursor.removeSelectedText()
        table = cursor.insertTable(1, 1, box)
        cursor.insertFragment(piece)
        # The cell's first block keeps its own format, not that of the code's first line.
        cursor.setPosition(table.firstPosition())
        cursor.setBlockFormat(first)
        spacer = table.firstCursorPosition().block().previous()
        if spacer.textList():
            spacer.textList().remove(spacer)
        cursor.setPosition(spacer.position())
        cursor.setBlockFormat(gap)
    # Qt lays out the empty block after a table beside it, and a table's own margins show nowhere, so what's below
    # gets the added height the prose above has between it and the table.
    for frame in document.rootFrame().childFrames():
        below = frame.lastCursorPosition().block().next().next()
        if below.isValid():
            style = below.blockFormat()
            style.setTopMargin(style.topMargin() + leading)
            cursor.setPosition(below.position())
            cursor.setBlockFormat(style)
    # It's a paragraph of its own, though the reply may have stopped partway through a list or a piece of code. The
    # empty line a table ends with is taken for it.
    if truncated:
        paragraph = PySide6.QtGui.QTextDocument()
        paragraph.setMarkdown(TRUNCATED)
        style = paragraph.begin().blockFormat()
        cursor.movePosition(PySide6.QtGui.QTextCursor.MoveOperation.End)
        if cursor.block().text():
            cursor.insertBlock(style, muted)
        else:
            cursor.setBlockFormat(style)
        cursor.insertText(TRUNCATED, muted)
    # The document's own font, which the block's replaces.
    text = gui.latex.to_html(document, maths, fonts.prose, theme.color("text"))
    text = re.sub(r'<body style="[^"]*">', "<body>", text, count=1)
    # A line that's a link isn't underlined, so it reads as the other lines do; the HTML has to say so, since Qt doesn't
    # write it.
    for href in {line["href"] for line in searches if line.get("href")}:
        text = text.replace(f'<a href="{href}"><span style="', f'<a href="{href}"><span style=" text-decoration: none;')
    return text
