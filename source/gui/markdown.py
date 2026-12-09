import bisect
import itertools
import re

import PySide6.QtGui

import gui.code
import gui.commands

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


# How Markdown is colored, for a highlighter to give one block of a document at a time: the marks that go when it's
# shown are muted, and what they mark is bold, italic, struck out, a link or code, with code blocks in their language's
# colors as replies show them. Bullets, numbers and quotes, which still show, stand out.
class Styles:
    def __init__(self):
        self._text = None
        # The document's styles, as where each starts and ends, in UTF-16 units as Qt counts, in order and apart.
        self._styles = []
        # The colors of its code blocks, by language and code, so typing outside a long one doesn't color it again.
        self._code = {}

    # The formats in the document's block, as where each starts in it and how long it is, in the theme's colors.
    def formats(self, document, block, theme):
        # What each line's inline Markdown makes, as where each starts and ends in it, past its block marks before start.
        def inline(line, start):
            styles = []
            # Marks already taken are hidden from those after, like a * in code or a URL.
            hidden = "\0" * start + line[start:]

            def hide(begin, end):
                nonlocal hidden
                hidden = hidden[:begin] + "\0" * (end - begin) + hidden[end:]

            for match in CODE.finditer(hidden):
                styles.extend([(*match.span(1), MUTED), (*match.span(2), {"color": "green"})])
                styles.append((match.end(2), match.end(), MUTED))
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
                for first, last, name in colored[key]:
                    found.append((offsets[start] + first, offsets[start] + last, {"color": name}))

            position = 0
            for line in document.split("\n"):
                styles = []
                if fence is not None:
                    marks, language, start = fence
                    if re.fullmatch(rf" {{0,3}}{re.escape(marks[0])}{{{len(marks)},}}[ \t]*", line):
                        code(language, start, max(start, position - 1))
                        styles.append((0, len(line), MUTED))
                        fence = None
                elif match := FENCE.fullmatch(line):
                    styles.append((0, len(line), MUTED))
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
            yield start - first, end - start, form


# Colors Markdown in the input box, for apps whose input is it, like the chat's. Sent, it keeps its colors in its block;
# see search.py's Highlighter.
class Highlighter(gui.commands.Highlighter):
    def __init__(self, theme, parent=None):
        super().__init__(theme, parent)
        self._styles = Styles()

    def highlight_input(self, text, document):
        for start, length, form in self._styles.formats(document, self.currentBlock(), self._theme):
            self.setFormat(start, length, form)
