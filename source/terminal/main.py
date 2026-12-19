from argparse import ArgumentParser
from pathlib import Path
from PySide6.QtCore import QObject, QTimer, QUrl
from gui.app import App
from terminal.apps import Apps
from terminal.tab import TerminalTab

import contextlib
import shlex
import sys
import urllib.parse

import PySide6.QtQml

import terminal.tab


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
    PySide6.QtQml.qmlRegisterSingletonInstance(Apps, "terminal", 1, 0, "Apps", apps)  # ty: ignore

    def make_session(target: QUrl, parent: QObject) -> TerminalTab:
        directory = Path(target.toLocalFile()) if target.isLocalFile() else Path.home()
        session = TerminalTab(
            directory=directory,
            apps=apps,
            theme=app.theme,
            fonts=app.fonts,
            accounts=app.accounts,
            parent=parent,
        )
        if target.scheme() == "ssh":
            encoded = target.path(QUrl.ComponentFormattingOption.FullyEncoded)
            if encoded:
                with contextlib.suppress(OSError, ValueError):
                    session.start_login(shlex.split(urllib.parse.unquote(encoded)))
            else:
                # The start page's Open Remote: /ssh's popup asks where, once the tab is up.
                QTimer.singleShot(0, lambda: session.popup_requested.emit("ssh", ""))
        return session

    exit_code = app.run(
        make_session,
        terminal.tab.METACOMMANDS,
        targets=[QUrl.fromLocalFile(str(directory.resolve()))],
        popup_keys={"toggle_files": ("Toggle file explorer", "Ctrl+O", "files")},
        popup_files={"ssh": "SshPopups.qml"},
    )

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
