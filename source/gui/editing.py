import functools

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQuick

KEEP = PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor


# The first and last lines a selection covers. A selection that ends at the very start of a line leaves that line out,
# like when lines are selected by dragging down to the start of the next.
def find_lines(
    document: PySide6.QtGui.QTextDocument, anchor: int, position: int
) -> tuple[PySide6.QtGui.QTextBlock, PySide6.QtGui.QTextBlock]:
    start, end = sorted((anchor, position))
    first = document.findBlock(start)
    last = document.findBlock(end)
    if end > start and end == last.position():
        last = last.previous()
    return first, last


# A cursor with the lines from first to last selected, without the line break after them. Its selectedText() returns
# line breaks as U+2029, which insertText() takes as line breaks too.
def select_lines(
    document: PySide6.QtGui.QTextDocument, first: PySide6.QtGui.QTextBlock, last: PySide6.QtGui.QTextBlock
) -> PySide6.QtGui.QTextCursor:
    cursor = PySide6.QtGui.QTextCursor(document)
    cursor.setPosition(first.position())
    cursor.setPosition(last.position() + last.length() - 1, KEEP)
    return cursor


def delete_line(document: PySide6.QtGui.QTextDocument, anchor: int, position: int) -> tuple[int, int]:
    first, last = find_lines(document, anchor, position)
    column = position - document.findBlock(position).position()
    cursor = select_lines(document, first, last)
    # A line break is deleted with the lines: the one after them, or for the document's last line, the one before.
    if last.next().isValid():
        cursor.setPosition(last.next().position(), KEEP)
    elif first.previous().isValid():
        end = cursor.position()
        cursor.setPosition(first.position() - 1)
        cursor.setPosition(end, KEEP)
    cursor.removeSelectedText()
    # The cursor keeps its column on the line it lands on, stepping back if that falls inside a character like an emoji.
    block = cursor.block()
    column = min(column, block.length() - 1)
    if not block.layout().isValidCursorPosition(column):
        column = block.layout().previousCursorPosition(column)
    return block.position() + column, block.position() + column


# Deletes from the cursor to the start or end of its line. If the cursor is already there, deletes the line break past
# it, joining the lines. A selection is deleted instead.
def delete_to_line_edge(
    document: PySide6.QtGui.QTextDocument, anchor: int, position: int, end: bool
) -> tuple[int, int]:
    move = PySide6.QtGui.QTextCursor.MoveOperation
    cursor = PySide6.QtGui.QTextCursor(document)
    cursor.setPosition(anchor)
    cursor.setPosition(position, KEEP)
    if not cursor.hasSelection():
        cursor.movePosition(move.EndOfBlock if end else move.StartOfBlock, KEEP)
    if not cursor.hasSelection():
        cursor.movePosition(move.NextCharacter if end else move.PreviousCharacter, KEEP)
    cursor.removeSelectedText()
    return cursor.position(), cursor.position()


# The copy goes below, and the selection moves onto it, so another press copies it again.
def duplicate_line(document: PySide6.QtGui.QTextDocument, anchor: int, position: int) -> tuple[int, int]:
    first, last = find_lines(document, anchor, position)
    cursor = select_lines(document, first, last)
    text = cursor.selectedText()
    shift = cursor.selectionEnd() - cursor.selectionStart() + 1
    cursor.clearSelection()
    cursor.insertText("\n" + text)
    return anchor + shift, position + shift


# Swaps the lines with the one above or below them.
def move_lines(document: PySide6.QtGui.QTextDocument, anchor: int, position: int, down: bool) -> tuple[int, int]:
    first, last = find_lines(document, anchor, position)
    other = last.next() if down else first.previous()
    if not other.isValid():
        return anchor, position
    moved = select_lines(document, first, last).selectedText()
    shift = other.length() if down else -other.length()
    # Both are rewritten in one edit. Taking out the other line and putting it back would be two.
    cursor = select_lines(document, first, other) if down else select_lines(document, other, last)
    cursor.insertText(other.text() + "\n" + moved if down else moved + "\n" + other.text())
    return anchor + shift, position + shift


# Swaps the characters on either side of the cursor and steps past them. At the end of a line, swaps the two before it.
def swap_characters(document: PySide6.QtGui.QTextDocument, anchor: int, position: int) -> tuple[int, int]:
    cursor = PySide6.QtGui.QTextCursor(document)
    cursor.setPosition(position)
    if cursor.atBlockEnd():
        cursor.movePosition(PySide6.QtGui.QTextCursor.MoveOperation.PreviousCharacter)
    if cursor.atBlockStart():
        return anchor, position
    cursor.beginEditBlock()
    cursor.movePosition(PySide6.QtGui.QTextCursor.MoveOperation.PreviousCharacter, KEEP)
    character = cursor.selectedText()
    cursor.removeSelectedText()
    cursor.movePosition(PySide6.QtGui.QTextCursor.MoveOperation.NextCharacter)
    cursor.insertText(character)
    cursor.endEditBlock()
    return cursor.position(), cursor.position()


# The edits, by their actions on the Keybindings page.
EDITS = {
    "delete_line": delete_line,
    "delete_to_line_start": functools.partial(delete_to_line_edge, end=False),
    "delete_to_line_end": functools.partial(delete_to_line_edge, end=True),
    "duplicate_line": duplicate_line,
    "move_line_up": functools.partial(move_lines, down=False),
    "move_line_down": functools.partial(move_lines, down=True),
    "swap_characters": swap_characters,
}


class Editing(PySide6.QtCore.QObject):
    @PySide6.QtCore.Slot(str, PySide6.QtQuick.QQuickTextDocument, int, int, result=list)
    def edit(self, action: str, document: PySide6.QtQuick.QQuickTextDocument, anchor: int, position: int) -> list[int]:
        return list(EDITS[action](document.textDocument(), anchor, position))
