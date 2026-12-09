import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQml

import gui.clipboard
import gui.font
import gui.qml
import gui.tabs
import gui.theme
import terminal.session
import terminal.settings


def main():
    app = PySide6.QtGui.QGuiApplication(sys.argv)
    app.setApplicationName("Low-Orbit Terminal")
    app.setDesktopFileName("low-orbit-terminal")
    assets = pathlib.Path(__file__).parent / "assets"
    app.setWindowIcon(PySide6.QtGui.QIcon(str(assets / "icon.svg")))

    tabs = gui.tabs.Tabs(terminal.session.Session)
    tabs.emptied.connect(app.quit)

    settings = terminal.settings.load()
    theme = gui.theme.Theme(settings.get("theme"), app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.theme.Theme, "gui", 1, 0, "Theme", theme)
    clipboard = gui.clipboard.Clipboard(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.clipboard.Clipboard, "gui", 1, 0, "Clipboard", clipboard)
    glyphs = gui.font.Glyphs(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.font.Glyphs, "gui", 1, 0, "Glyphs", glyphs)
    font = gui.font.load(settings.get("font"), settings.get("font_size"))

    engine = PySide6.QtQml.QQmlApplicationEngine()
    engine.addImportPath(gui.qml.IMPORT_PATH)
    logo = PySide6.QtCore.QUrl.fromLocalFile(str(assets / "logo.svg"))
    engine.setInitialProperties({"tabs": tabs, "font": font, "logo": logo})
    engine.loadFromModule("gui", "MainWindow")
    if not engine.rootObjects():
        return 1

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
