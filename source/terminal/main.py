import pathlib
import sys

import gui.app
import terminal.session


def main():
    # A tab opens in the folder it's given, or else the home folder.
    def new_session(target, theme, fonts, providers, parent):
        directory = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else pathlib.Path.home()
        return terminal.session.Session(directory, theme, providers, parent)

    return gui.app.run(
        "Low-Orbit Terminal", "terminal", pathlib.Path(__file__).parent, new_session, terminal.session.COMMANDS
    )


if __name__ == "__main__":
    sys.exit(main())
