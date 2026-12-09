import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQml

import ai.providers
import gui.clipboard
import gui.editing
import gui.font
import gui.keybindings
import gui.qml
import gui.search
import gui.settings
import gui.tabs
import gui.theme
import terminal.session


def main():
    app = PySide6.QtGui.QGuiApplication(sys.argv)
    app.setApplicationName("Low-Orbit Terminal")
    app.setDesktopFileName("low-orbit-terminal")
    assets = pathlib.Path(__file__).parent / "assets"
    app.setWindowIcon(PySide6.QtGui.QIcon(str(assets / "icon.svg")))

    settings = gui.settings.Settings(pathlib.Path.home() / ".config" / "low-orbit-terminal" / "settings.toml")
    theme = gui.theme.Theme(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.theme.Theme, "gui", 1, 0, "Theme", theme)
    fonts = gui.font.Fonts(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.font.Fonts, "gui", 1, 0, "Fonts", fonts)
    keybindings = gui.keybindings.Keybindings(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.keybindings.Keybindings, "gui", 1, 0, "Keybindings", keybindings)
    editing = gui.editing.Editing(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.editing.Editing, "gui", 1, 0, "Editing", editing)
    providers = ai.providers.Providers(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(ai.providers.Providers, "gui", 1, 0, "AI", providers)
    clipboard = gui.clipboard.Clipboard(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.clipboard.Clipboard, "gui", 1, 0, "Clipboard", clipboard)
    glyphs = gui.font.Glyphs(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.font.Glyphs, "gui", 1, 0, "Glyphs", glyphs)
    PySide6.QtQml.qmlRegisterType(gui.search.Search, "gui", 1, 0, "Search")
    PySide6.QtQml.qmlRegisterType(gui.search.Highlighter, "gui", 1, 0, "SearchHighlighter")

    # A tab opens in the folder it's given, or else the home folder.
    def new_session(name, target, parent):
        directory = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else pathlib.Path.home()
        return terminal.session.Session(name, directory, theme, providers, parent)

    tabs = gui.tabs.Tabs(new_session)

    engine = PySide6.QtQml.QQmlApplicationEngine()
    engine.addImportPath(gui.qml.IMPORT_PATH)
    logo = PySide6.QtCore.QUrl.fromLocalFile(str(assets / "logo.svg"))
    start = PySide6.QtCore.QUrl.fromLocalFile(str(pathlib.Path(__file__).parent / "Start.qml"))
    engine.setInitialProperties({"tabs": tabs, "logo": logo, "start": start})
    engine.loadFromModule("gui", "MainWindow")
    if not engine.rootObjects():
        return 1

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
