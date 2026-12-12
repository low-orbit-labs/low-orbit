import argparse
import contextlib
import pathlib
import shlex
import sys
import urllib.parse

import PySide6.QtCore
import PySide6.QtQml

import gui.app
import terminal.apps
import terminal.session


def main():
    parser = argparse.ArgumentParser(
        prog="lo-terminal", description="A terminal that shows commands and their output in boxes."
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
    app = gui.app.App("Low-Orbit Terminal", "terminal", pathlib.Path(__file__).parent)
    apps = terminal.apps.Apps(app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(terminal.apps.Apps, "terminal", 1, 0, "Apps", apps)

    # A tab opens in the folder it's given, or else the home folder. One opened from a tab on another machine logs in
    # to that machine with the same arguments.
    def new_session(target, parent):
        directory = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else pathlib.Path.home()
        session = terminal.session.Session(directory, apps, app.theme, app.accounts, parent)
        if target.scheme() == "ssh":
            encoded = target.path(PySide6.QtCore.QUrl.ComponentFormattingOption.FullyEncoded)
            with contextlib.suppress(OSError, ValueError):
                session.ssh(shlex.split(urllib.parse.unquote(encoded)))
        return session

    return app.run(
        new_session,
        terminal.session.COMMANDS,
        targets=[PySide6.QtCore.QUrl.fromLocalFile(str(directory.resolve()))],
        popup_keys={"toggle_files": ("Toggle file explorer", "Ctrl+O", "files")},
    )


if __name__ == "__main__":
    sys.exit(main())
