import pathlib
import sys

import PySide6.QtGui
import PySide6.QtQml


def main():
    app = PySide6.QtGui.QGuiApplication(sys.argv)
    app.setApplicationName("Low-Orbit Terminal")

    engine = PySide6.QtQml.QQmlApplicationEngine()
    engine.load(pathlib.Path(__file__).with_name("Main.qml"))
    if not engine.rootObjects():
        return 1

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
