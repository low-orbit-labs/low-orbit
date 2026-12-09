import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQml

import ai.providers
import gui.clipboard
import gui.font
import gui.keybindings
import gui.qml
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
    providers = ai.providers.Providers(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(ai.providers.Providers, "gui", 1, 0, "AI", providers)
    clipboard = gui.clipboard.Clipboard(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.clipboard.Clipboard, "gui", 1, 0, "Clipboard", clipboard)
    glyphs = gui.font.Glyphs(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.font.Glyphs, "gui", 1, 0, "Glyphs", glyphs)

    tabs = gui.tabs.Tabs(lambda name, parent: terminal.session.Session(name, theme, providers, parent))
    tabs.emptied.connect(app.quit)

    engine = PySide6.QtQml.QQmlApplicationEngine()
    engine.addImportPath(gui.qml.IMPORT_PATH)
    logo = PySide6.QtCore.QUrl.fromLocalFile(str(assets / "logo.svg"))
    engine.setInitialProperties({"tabs": tabs, "logo": logo})
    engine.loadFromModule("gui", "MainWindow")
    if not engine.rootObjects():
        return 1

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
