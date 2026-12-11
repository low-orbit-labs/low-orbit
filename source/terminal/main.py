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
    made = {}

    # A tab opens in the folder it's given, or else the home folder. One opened from a tab on another machine logs in to
    # it the same way, and goes on there.
    def new_session(target, theme, fonts, providers, parent):
        directory = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else pathlib.Path.home()
        session = terminal.session.Session(directory, made["apps"], theme, providers, parent)
        if target.scheme() == "ssh":
            encoded = target.path(PySide6.QtCore.QUrl.ComponentFormattingOption.FullyEncoded)
            with contextlib.suppress(OSError, ValueError):
                session.ssh(shlex.split(urllib.parse.unquote(encoded)))
        return session

    def setup(settings, providers):
        apps = terminal.apps.Apps(settings)
        PySide6.QtQml.qmlRegisterSingletonInstance(terminal.apps.Apps, "terminal", 1, 0, "Apps", apps)
        made.update(apps=apps)

    return gui.app.run(
        "Low-Orbit Terminal",
        "terminal",
        pathlib.Path(__file__).parent,
        new_session,
        terminal.session.COMMANDS,
        targets=[PySide6.QtCore.QUrl.fromLocalFile(str(directory.resolve()))],
        popup_keys={"toggle_files": ("Toggle file explorer", "Ctrl+O", "files")},
        setup=setup,
    )


if __name__ == "__main__":
    sys.exit(main())
