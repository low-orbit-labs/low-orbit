from argparse import ArgumentParser
from pathlib import Path
from PySide6.QtCore import QObject, QUrl
from gui.app import App
from terminal.apps import Apps
from terminal.terminal_tab import TerminalTab

import contextlib
import shlex
import sys
import urllib.parse

import PySide6.QtQml

import terminal.terminal_tab


def main() -> int:
    parser = ArgumentParser(prog="lo-terminal", description="A terminal that shows commands and their output in boxes.")
    parser.add_argument(
        "directory",
        nargs="?",
        type=Path,
        default=Path.cwd(),
        help="the directory to open in (default: the current one)",
    )
    directory = parser.parse_args().directory
    if not directory.is_dir():
        parser.error(f"{directory} is not a directory")
    app = App("Low-Orbit Terminal", "terminal", Path(__file__).parent)
    apps = Apps(app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(Apps, "terminal", 1, 0, "Apps", apps)

    # A tab opens in the folder it's given, or else the home folder. One opened from a tab on another machine logs in
    # to that machine with the same arguments.
    def make_session(target: QUrl, parent: QObject) -> TerminalTab:
        directory = Path(target.toLocalFile()) if target.isLocalFile() else Path.home()
        session = TerminalTab(directory, apps, app.theme, app.fonts, app.accounts, parent)
        if target.scheme() == "ssh":
            encoded = target.path(QUrl.ComponentFormattingOption.FullyEncoded)
            with contextlib.suppress(OSError, ValueError):
                session.start_login(shlex.split(urllib.parse.unquote(encoded)))
        return session

    return app.run(
        make_session,
        terminal.terminal_tab.COMMANDS,
        targets=[QUrl.fromLocalFile(str(directory.resolve()))],
        popup_keys={"toggle_files": ("Toggle file explorer", "Ctrl+O", "files")},
    )


if __name__ == "__main__":
    sys.exit(main())
