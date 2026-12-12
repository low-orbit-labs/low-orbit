import bisect
import re

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQuick

import gui.font
import gui.markdown


# Where the query is found, ignoring case, as starts and ends in UTF-16 units, which is how Qt counts positions, so a
# character past the first 65,536, like some Nerd Font icons, counts as two.
def spans(query, text):
    def units(part):
        return len(part.encode("utf-16-le")) // 2

    end = 0
    position = 0
    for match in re.finditer(re.escape(query), text, re.IGNORECASE):
        position += units(text[end : match.start()])
        start = position
        position += units(match.group())
        end = match.end()
        yield start, position


class Search(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    query_changed = PySide6.QtCore.Signal()
    # The current match moved by a new query or a step, which is when the view goes to it, but not by the blocks changing.
    moved = PySide6.QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._blocks = None
        self._fields = []
        self._rich_fields = []
        self._query = ""
        # Every match, as its row, its field's place in fields and where it starts, in the order they show.
        self._matches = []
        self._index = -1
        # Each rich field's plain text, by row and field, with the rich text it came from, so it's converted only once.
        self._plain = {}

    def _get_blocks(self):
        return self._blocks

    def _set_blocks(self, blocks):
        self._blocks = blocks
        blocks.rowsInserted.connect(lambda *_: self._find(moved=False))
        blocks.dataChanged.connect(lambda *_: self._find(moved=False))
        blocks.modelReset.connect(lambda: self._find(moved=False))
        self._find(moved=False)

    blocks = PySide6.QtCore.Property(PySide6.QtCore.QObject, _get_blocks, _set_blocks)

    # The fields searched in each block, in the order they show.
    def _get_fields(self):
        return self._fields

    def _set_fields(self, fields):
        self._fields = fields
        self._find(moved=False)

    fields = PySide6.QtCore.Property(list, _get_fields, _set_fields)

    # The fields that hold rich text, which is searched as it reads.
    def _get_rich_fields(self):
        return self._rich_fields

    def _set_rich_fields(self, fields):
        self._rich_fields = fields
        self._find(moved=False)

    rich_fields = PySide6.QtCore.Property(list, _get_rich_fields, _set_rich_fields)

    @PySide6.QtCore.Property(str, notify=query_changed)
    def query(self):
        return self._query

    @query.setter
    def query(self, query):
        if query != self._query:
            self._query = query
            if not query:
                self._plain.clear()
            self.query_changed.emit()
            self._find(moved=True)

    @PySide6.QtCore.Property(int, notify=changed)
    def count(self):
        return len(self._matches)

    @PySide6.QtCore.Property(int, notify=changed)
    def index(self):
        return self._index

    @PySide6.QtCore.Property(int, notify=changed)
    def row(self):
        return self._matches[self._index][0] if self._matches else -1

    @PySide6.QtCore.Property(str, notify=changed)
    def field(self):
        return self._fields[self._matches[self._index][1]] if self._matches else ""

    @PySide6.QtCore.Property(int, notify=changed)
    def start(self):
        return self._matches[self._index][2] if self._matches else -1

    # Steps to the match by matches on, back for a negative number, going around at either end.
    @PySide6.QtCore.Slot(int)
    def step(self, by):
        if self._matches:
            self._index = (self._index + by) % len(self._matches)
            self.changed.emit()
            self.moved.emit()

    def _find(self, moved):
        def plain(row, field, text):
            if field not in self._rich_fields:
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
                for place, field in enumerate(self._fields):
                    text = plain(row, field, index.data(roles[field]))
                    matches.extend((row, place, start) for start, _ in spans(self._query, text))
        # The current match stays as the query or blocks change, or else the nearest one before it does. At first, it's
        # the last, since the newest blocks are at the bottom.
        index = bisect.bisect_right(matches, current) - 1 if current else -1
        if index < 0:
            index = len(matches) - 1
        if (matches, index) != (self._matches, self._index):
            self._matches = matches
            self._index = index
            self.changed.emit()
        if moved and matches:
            self.moved.emit()


def _highlight_setting(name, kind):
    attribute = "_" + name

    def get(self):
        return getattr(self, attribute)

    def set(self, value):
        if value != getattr(self, attribute):
            setattr(self, attribute, value)
            self.rehighlight()

    return PySide6.QtCore.Property(kind, get, set)


# Marks where a search's query is in a block's text, and the current match more strongly. A document takes one
# highlighter's colors, so this one also colors a block's Markdown, like a chat message's, under the marks.
class Highlighter(PySide6.QtGui.QSyntaxHighlighter):
    def __init__(self, parent=None):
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

    def _get_text_document(self):
        return self._text_document

    def _set_text_document(self, document):
        self._text_document = document
        self.setDocument(document.textDocument())

    text_document = PySide6.QtCore.Property(PySide6.QtQuick.QQuickTextDocument, _get_text_document, _set_text_document)
    query = _highlight_setting("query", str)
    # Where the current match starts, or -1 if it's in another block.
    current = _highlight_setting("current", int)
    color = _highlight_setting("color", PySide6.QtGui.QColor)
    current_color = _highlight_setting("current_color", PySide6.QtGui.QColor)
    current_text_color = _highlight_setting("current_text_color", PySide6.QtGui.QColor)
    markdown = _highlight_setting("markdown", bool)
    # What code in the Markdown is shown in, beside prose.
    code_font = _highlight_setting("code_font", PySide6.QtGui.QFont)

    def _get_theme(self):
        return self._theme

    def _set_theme(self, theme):
        if self._theme is not None:
            self._theme.changed.disconnect(self.rehighlight)
        self._theme = theme
        theme.changed.connect(self.rehighlight)
        self.rehighlight()

    # The theme the Markdown is colored in.
    theme = PySide6.QtCore.Property(PySide6.QtCore.QObject, _get_theme, _set_theme)

    def highlightBlock(self, text):
        if self._markdown and self._theme is not None:
            document = self.document().toPlainText()
            code = gui.font.char_format(self._code_font)
            for start, length, form in self._styles.formats(document, self.currentBlock(), self._theme, code):
                self.setFormat(start, length, form)
        if not self._query:
            return
        other = PySide6.QtGui.QTextCharFormat()
        other.setBackground(self._color)
        current = PySide6.QtGui.QTextCharFormat()
        current.setBackground(self._current_color)
        current.setForeground(self._current_text_color)
        position = self.currentBlock().position()
        for start, end in spans(self._query, text):
            mark = current if position + start == self._current else other
            # A character at a time, since the Markdown under it can change along the match, like a bold word's end.
            for at in range(start, end):
                form = self.format(at)
                form.merge(mark)
                self.setFormat(at, 1, form)
