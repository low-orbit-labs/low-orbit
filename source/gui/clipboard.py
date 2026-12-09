import PySide6.QtCore
import PySide6.QtGui


class Clipboard(PySide6.QtCore.QObject):
    @PySide6.QtCore.Slot(str, bool)
    def copy(self, text, rich):
        if rich:
            document = PySide6.QtGui.QTextDocument()
            document.setHtml(text)
            text = document.toPlainText()  # Remove rich text
        PySide6.QtGui.QGuiApplication.clipboard().setText(text)
