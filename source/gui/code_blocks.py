import collections.abc
import itertools
import pathlib

import pygments.lexer
import pygments.lexers
import pygments.token
import pygments.util
import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQuick

import gui.theme

COLORS = {
    pygments.token.Comment: "muted",
    pygments.token.Keyword: "purple",
    pygments.token.Operator.Word: "purple",
    pygments.token.Name.Builtin: "cyan",
    pygments.token.Name.Function: "blue",
    pygments.token.Name.Class: "yellow",
    pygments.token.Name.Decorator: "yellow",
    pygments.token.Name.Tag: "red",
    pygments.token.Name.Attribute: "yellow",
    pygments.token.String: "green",
    pygments.token.Number: "yellow",
    pygments.token.Generic.Inserted: "green",
    pygments.token.Generic.Deleted: "red",
    pygments.token.Generic.Heading: "blue",
    pygments.token.Generic.Subheading: "blue",
}
# Rainbow CSV: a table's columns cycle through these colors.
RAINBOW = ("red", "yellow", "green", "cyan", "blue", "purple")
# The separators of the tables colored as rainbow CSV, by language name or file extension.
TABLES = {"csv": ",", "tsv": "\t"}


# Yields the colored runs of code as (start, end, theme color name), in UTF-16 units as Qt counts. A language that
# Pygments doesn't know, or none, yields nothing.
def find_colors(language: str, code: str) -> collections.abc.Iterator[tuple[int, int, str]]:
    if language.lower() in TABLES:
        runs = _find_table_runs(code, TABLES[language.lower()])
    else:
        try:
            runs = _find_lexer_runs(pygments.lexers.get_lexer_by_name(language), code)
        except pygments.util.ClassNotFound:
            return
    offsets = list(itertools.accumulate((2 if ord(c) > 0xFFFF else 1 for c in code), initial=0))
    for start, end, name in runs:
        yield offsets[start], offsets[end], name


# The colored runs of a file's text as (start, end, theme color name), in characters. The file's name picks the
# language.
def find_file_colors(name: str, text: str) -> collections.abc.Iterable[tuple[int, int, str]]:
    extension = pathlib.PurePath(name).suffix[1:].lower()
    if extension in TABLES:
        return _find_table_runs(text, TABLES[extension])
    try:
        return _find_lexer_runs(pygments.lexers.get_lexer_for_filename(name, text), text)
    except pygments.util.ClassNotFound:
        return ()


def _find_lexer_runs(lexer: pygments.lexer.Lexer, code: str) -> collections.abc.Iterator[tuple[int, int, str]]:
    def find_color(kind) -> str | None:
        while kind is not None and kind not in COLORS:
            kind = kind.parent
        return COLORS.get(kind)

    position = 0
    # Lexers like diff's only match lines that end in a line break, so one is added, and left uncolored.
    for _, kind, value in lexer.get_tokens_unprocessed(code + "\n"):
        if (name := find_color(kind)) and position < len(code):
            yield position, min(position + len(value), len(code)), name
        position += len(value)


# A quoted field can hold the separator, a line break, or a quote as two quotes.
def _find_table_runs(table: str, separator: str) -> collections.abc.Iterator[tuple[int, int, str]]:
    column = start = 0
    quoted = False
    # Where the last quoted run ended. A quote right after it is a doubled quote, so the field goes on.
    closed = -1
    for index, character in enumerate(table):
        if character == '"' and (quoted or index in (start, closed + 1)):
            quoted = not quoted
            if not quoted:
                closed = index
        elif not quoted and character in (separator, "\n"):
            yield start, index, RAINBOW[column % len(RAINBOW)]
            column = 0 if character == "\n" else column + 1
            start = index + 1
    yield start, len(table), RAINBOW[column % len(RAINBOW)]


# Colors the code blocks of a document made from Markdown, each by the language it names.
def highlight(document: PySide6.QtGui.QTextDocument, theme: gui.theme.Theme):
    # Each code block as (language, start, lines). Qt makes each line a block of its own.
    runs = []
    previous = None
    block = document.begin()
    while block.isValid():
        language = block.blockFormat().property(PySide6.QtGui.QTextFormat.Property.BlockCodeLanguage)
        if language is None:
            previous = None
        elif previous == language and runs:
            runs[-1][2].append(block.text())
        else:
            runs.append((language, block.position(), [block.text()]))
        previous = language
        block = block.next()
    cursor = PySide6.QtGui.QTextCursor(document)
    for language, position, lines in runs:
        for start, end, name in find_colors(language, "\n".join(lines)):
            style = PySide6.QtGui.QTextCharFormat()
            style.setForeground(theme.get_color(name))
            cursor.setPosition(position + start)
            cursor.setPosition(position + end, PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(style)


# Finds a rich text's code blocks, for the buttons that copy them. A code block is a run of lines with a background,
# which is how a chat's replies show code.
class CodeBlocks(PySide6.QtCore.QObject):
    count_changed = PySide6.QtCore.Signal()
    spans_changed = PySide6.QtCore.Signal()

    def __init__(self, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._document = None
        self._spans = []

    def _get_text_document(self) -> PySide6.QtQuick.QQuickTextDocument | None:
        return self._document

    def _set_text_document(self, document: PySide6.QtQuick.QQuickTextDocument | None):
        if self._document is not None:
            self._document.textDocument().contentsChanged.disconnect(self._find_blocks)
        self._document = document
        if document is not None:
            document.textDocument().contentsChanged.connect(self._find_blocks)
        self._find_blocks()

    text_document = PySide6.QtCore.Property(PySide6.QtQuick.QQuickTextDocument, _get_text_document, _set_text_document)

    @PySide6.QtCore.Property(int, notify=count_changed)
    def count(self) -> int:
        return len(self._spans)

    # Each as [start, end], from its first character to its last.
    @PySide6.QtCore.Property(list, notify=spans_changed)
    def spans(self) -> list[list[int]]:
        return self._spans

    @PySide6.QtCore.Slot(int, result=str)
    def get_text(self, index: int) -> str:
        start, end = self._spans[index]
        cursor = PySide6.QtGui.QTextCursor(self._document.textDocument())
        cursor.setPosition(start)
        cursor.setPosition(end, PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor)
        return cursor.selection().toPlainText()

    def _find_blocks(self):
        spans = []
        inside = False
        block = self._document.textDocument().begin() if self._document is not None else PySide6.QtGui.QTextBlock()
        while block.isValid():
            code = block.blockFormat().background().style() != PySide6.QtCore.Qt.BrushStyle.NoBrush
            end = block.position() + block.length() - 1
            if code and inside:
                spans[-1][1] = end
            elif code:
                spans.append([block.position(), end])
            inside = code
            block = block.next()
        if spans != self._spans:
            counted = len(spans) != len(self._spans)
            self._spans = spans
            self.spans_changed.emit()
            if counted:
                self.count_changed.emit()
