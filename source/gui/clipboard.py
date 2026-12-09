import PySide6.QtCore
import PySide6.QtGui


class Clipboard(PySide6.QtCore.QObject):
    @PySide6.QtCore.Slot(str, bool)
    def copy(self, text, rich):
        if rich:
            document = PySide6.QtGui.QTextDocument()
            document.setHtml(text)
            # Pictures drawn from text, like a chat's math, are copied as that text.
            pictures = []
            block = document.begin()
            while block.isValid():
                for item in block:
                    fragment = item.fragment()
                    alt = fragment.charFormat().property(PySide6.QtGui.QTextFormat.Property.ImageAltText)
                    if fragment.charFormat().isImageFormat() and alt:
                        pictures.append((fragment.position(), fragment.length(), alt))
                block = block.next()
            cursor = PySide6.QtGui.QTextCursor(document)
            for position, length, alt in reversed(pictures):
                cursor.setPosition(position)
                cursor.setPosition(position + length, PySide6.QtGui.QTextCursor.MoveMode.KeepAnchor)
                cursor.insertText(alt)
            text = document.toPlainText()  # Remove rich text
        PySide6.QtGui.QGuiApplication.clipboard().setText(text)
