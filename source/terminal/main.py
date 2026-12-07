import pathlib
import sys

import PySide6.QtGui
import PySide6.QtQml

import gui.qml
import gui.tabs
import terminal.session


def main():
    app = PySide6.QtGui.QGuiApplication(sys.argv)
    app.setApplicationName("Low-Orbit Terminal")
    app.setDesktopFileName("low-orbit-terminal")
    app.setWindowIcon(PySide6.QtGui.QIcon(str(pathlib.Path(__file__).parent / "assets" / "icon.svg")))

    tabs = gui.tabs.Tabs(terminal.session.Session)
    tabs.emptied.connect(app.quit)

    engine = PySide6.QtQml.QQmlApplicationEngine()
    engine.addImportPath(gui.qml.IMPORT_PATH)
    engine.setInitialProperties({"tabs": tabs})
    engine.loadFromModule("gui", "MainWindow")
    if not engine.rootObjects():
        return 1

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
