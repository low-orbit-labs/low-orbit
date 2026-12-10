import argparse
import pathlib
import sys

import PySide6.QtCore

import gui.app
import terminal.session


def main():
    parser = argparse.ArgumentParser(
        prog="low-orbit-terminal", description="A terminal that shows commands and their output in boxes."
    )
    parser.add_argument(
        "directory",
        nargs="?",
        type=pathlib.Path,
        default=pathlib.Path.cwd(),
        help="the directory to open in (default: the current one)",
    )
    directory = parser.parse_args().directory
    if not directory.is_dir():
        parser.error(f"{directory} is not a directory")

    # A tab opens in the folder it's given, or else the home folder.
    def new_session(target, theme, fonts, providers, parent):
        directory = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else pathlib.Path.home()
        return terminal.session.Session(directory, theme, providers, parent)

    return gui.app.run(
        "Low-Orbit Terminal",
        "terminal",
        pathlib.Path(__file__).parent,
        new_session,
        terminal.session.COMMANDS,
        targets=[PySide6.QtCore.QUrl.fromLocalFile(str(directory.resolve()))],
    )


if __name__ == "__main__":
    sys.exit(main())
