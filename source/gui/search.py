import bisect
import collections.abc
import re

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQuick

import gui.fonts
import gui.markdown
import gui.response_blocks
import gui.theme


# Yields the (start, end) of each match of the query, ignoring case. Positions are in UTF-16 units, as Qt counts them,
# so a character past the first 65,536, like some Nerd Font icons, counts as two.
def find_spans(query: str, text: str) -> collections.abc.Iterator[tuple[int, int]]:
    def count_units(part: str) -> int:
        return len(part.encode("utf-16-le")) // 2

    end = 0
    position = 0
    for match in re.finditer(re.escape(query), text, re.IGNORECASE):
        position += count_units(text[end : match.start()])
        start = position
        position += count_units(match.group())
        end = match.end()
        yield start, position


# The fields searched in each block, in the order they show. The output is rich text, searched as its plain text.
FIELDS = ("command", "output")


class Search(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    query_changed = PySide6.QtCore.Signal()
    # A new query or a step moved the current match, so the view goes to it. Not emitted when the blocks change.
    moved = PySide6.QtCore.Signal()

    def __init__(self, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._blocks = None
        self._query = ""
        # Every match as (row, index of its field in FIELDS, start), in the order they show.
        self._matches = []
        self._index = -1
        # Each rich field's (rich text, plain text) by (row, field), so the rich text is converted only once.
        self._plain = {}

    def _get_blocks(self) -> gui.response_blocks.ResponseBlocks | None:
        return self._blocks

    def _set_blocks(self, blocks: gui.response_blocks.ResponseBlocks):
        self._blocks = blocks
        blocks.rowsInserted.connect(lambda *_: self._find_matches(moved=False))
        blocks.dataChanged.connect(lambda *_: self._find_matches(moved=False))
        blocks.modelReset.connect(lambda: self._find_matches(moved=False))
        self._find_matches(moved=False)

    blocks = PySide6.QtCore.Property(PySide6.QtCore.QObject, _get_blocks, _set_blocks)

    @PySide6.QtCore.Property(str, notify=query_changed)
    def query(self) -> str:
        return self._query

    @query.setter
    def query(self, query: str):
        if query != self._query:
            self._query = query
            if not query:
                self._plain.clear()
            self.query_changed.emit()
            self._find_matches(moved=True)

    @PySide6.QtCore.Property(int, notify=changed)
    def count(self) -> int:
        return len(self._matches)

    @PySide6.QtCore.Property(int, notify=changed)
    def index(self) -> int:
        return self._index

    @PySide6.QtCore.Property(int, notify=changed)
    def row(self) -> int:
        return self._matches[self._index][0] if self._matches else -1

    @PySide6.QtCore.Property(str, notify=changed)
    def field(self) -> str:
        return FIELDS[self._matches[self._index][1]] if self._matches else ""

    @PySide6.QtCore.Property(int, notify=changed)
    def start(self) -> int:
        return self._matches[self._index][2] if self._matches else -1

    # Steps forward by this many matches, or back if negative, wrapping around at either end.
    @PySide6.QtCore.Slot(int)
    def step(self, by: int):
        if self._matches:
            self._index = (self._index + by) % len(self._matches)
            self.changed.emit()
            self.moved.emit()

    def _find_matches(self, moved: bool):
        def make_plain(row: int, field: str, text: str) -> str:
            if field != "output":
                return text
            source, converted = self._plain.get((row, field), (None, ""))
            if source != text:
                document = PySide6.QtGui.QTextDocument()
                document.setHtml(text)
                source, converted = text, document.toPlainText()
                self._plain[row, field] = source, converted
            return converted

        current = self._matches[self._index] if self._matches else None
        matches = []
        if self._query and self._blocks is not None:
            roles = {bytes(name).decode(): role for role, name in self._blocks.roleNames().items()}
            for row in range(self._blocks.rowCount()):
                index = self._blocks.index(row)
                for place, field in enumerate(FIELDS):
                    text = make_plain(row, field, index.data(roles[field]))
                    matches.extend((row, place, start) for start, _ in find_spans(self._query, text))
        # The current match stays current as the query or blocks change. If it's gone, the nearest match before it
        # takes over. At first it's the last match, since the newest blocks are at the bottom.
        index = bisect.bisect_right(matches, current) - 1 if current else -1
        if index < 0:
            index = len(matches) - 1
        if (matches, index) != (self._matches, self._index):
            self._matches = matches
            self._index = index
            self.changed.emit()
        if moved and matches:
            self.moved.emit()


def _make_highlight_setting(name: str, kind: type) -> PySide6.QtCore.Property:
    attribute = "_" + name

    def get(self: SearchHighlighter):
        return getattr(self, attribute)

    def set(self: SearchHighlighter, value):
        if value != getattr(self, attribute):
            setattr(self, attribute, value)
            self.rehighlight()

    return PySide6.QtCore.Property(kind, get, set)


# Marks a search's matches in a block's text, the current match more strongly. A document takes only one highlighter,
# so this one also colors a block's Markdown, like a chat message's, under the marks.
class SearchHighlighter(PySide6.QtGui.QSyntaxHighlighter):
    def __init__(self, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._text_document = None
        self._query = ""
        self._current = -1
        self._color = PySide6.QtGui.QColor()
        self._current_color = PySide6.QtGui.QColor()
        self._current_text_color = PySide6.QtGui.QColor()
        self._markdown = False
        self._code_font = PySide6.QtGui.QFont()
        self._theme = None
        self._styles = gui.markdown.Styles()

    def _get_text_document(self) -> PySide6.QtQuick.QQuickTextDocument | None:
        return self._text_document

    def _set_text_document(self, document: PySide6.QtQuick.QQuickTextDocument):
        self._text_document = document
        self.setDocument(document.textDocument())

    text_document = PySide6.QtCore.Property(PySide6.QtQuick.QQuickTextDocument, _get_text_document, _set_text_document)
    query = _make_highlight_setting("query", str)
    # Where the current match starts, or -1 if it's in another block.
    current = _make_highlight_setting("current", int)
    color = _make_highlight_setting("color", PySide6.QtGui.QColor)
    current_color = _make_highlight_setting("current_color", PySide6.QtGui.QColor)
    current_text_color = _make_highlight_setting("current_text_color", PySide6.QtGui.QColor)
    markdown = _make_highlight_setting("markdown", bool)
    # The font for code in the Markdown.
    code_font = _make_highlight_setting("code_font", PySide6.QtGui.QFont)

    def _get_theme(self) -> gui.theme.Theme | None:
        return self._theme

    def _set_theme(self, theme: gui.theme.Theme):
        if self._theme is not None:
            self._theme.changed.disconnect(self.rehighlight)
        self._theme = theme
        theme.changed.connect(self.rehighlight)
        self.rehighlight()

    # The theme the Markdown is colored in.
    theme = PySide6.QtCore.Property(PySide6.QtCore.QObject, _get_theme, _set_theme)

    def highlightBlock(self, text: str):
        if self._markdown and self._theme is not None:
            document = self.document().toPlainText()
            code = gui.fonts.make_char_format(self._code_font)
            for start, length, form in self._styles.make_formats(document, self.currentBlock(), self._theme, code):
                self.setFormat(start, length, form)
        if not self._query:
            return
        other = PySide6.QtGui.QTextCharFormat()
        other.setBackground(self._color)
        current = PySide6.QtGui.QTextCharFormat()
        current.setBackground(self._current_color)
        current.setForeground(self._current_text_color)
        position = self.currentBlock().position()
        for start, end in find_spans(self._query, text):
            mark = current if position + start == self._current else other
            # One character at a time, since the Markdown format under a match can change partway, like where bold ends.
            for at in range(start, end):
                form = self.format(at)
                form.merge(mark)
                self.setFormat(at, 1, form)
