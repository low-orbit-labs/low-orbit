from PySide6.QtCore import QObject
from PySide6.QtGui import QGuiApplication, QTextCursor, QTextDocument, QTextFormat

import PySide6.QtCore


class Clipboard(QObject):
    @PySide6.QtCore.Slot(str, bool)
    def copy(self, text: str, rich: bool):
        if rich:
            document = QTextDocument()
            document.setHtml(text)
            # Pictures drawn from text, like a chat's math, are copied as that text.
            pictures = []
            block = document.begin()
            while block.isValid():
                for item in block:  # ty: ignore
                    fragment = item.fragment()
                    alt = fragment.charFormat().property(QTextFormat.Property.ImageAltText)
                    if fragment.charFormat().isImageFormat() and alt:
                        pictures.append((fragment.position(), fragment.length(), alt))
                block = block.next()
            cursor = QTextCursor(document)
            for position, length, alt in reversed(pictures):
                cursor.setPosition(position)
                cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
                cursor.insertText(alt)
            text = document.toPlainText()
        QGuiApplication.clipboard().setText(text)
