import argparse
import pathlib
import sys

import PySide6.QtQml

import ai.outputspeech
import chat.chats
import chat.session
import gui.app
import gui.sounds


def main():
    argparse.ArgumentParser(prog="lo-chat", description="Chat with the AI model of your choice.").parse_args()
    chats = chat.chats.Chats()
    PySide6.QtQml.qmlRegisterSingletonInstance(chat.chats.Chats, "chat", 1, 0, "Chats", chats)
    app = gui.app.App("Low-Orbit Chat", "chat", pathlib.Path(__file__).parent, assistant=True)
    # One speaker reads replies aloud for every tab.
    speaker = ai.outputspeech.Speaker(app.settings, app.accounts, gui.sounds.Player())
    PySide6.QtQml.qmlRegisterSingletonInstance(ai.outputspeech.Speaker, "chat", 1, 0, "Speaker", speaker)

    # A tab opens the saved chat at its target, or else a new one. An "incognito:" target opens an incognito chat: the
    # one kept for it, like a fork, or else a new one.
    def new_session(target, parent):
        shared = (app.theme, app.fonts, app.accounts, parent)
        if target.scheme() == "incognito":
            return chat.session.Session(chats, speaker, None, *shared, incognito=True, kept=chats.take(target))
        path = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else None
        return chat.session.Session(chats, speaker, path, *shared)

    return app.run(
        new_session,
        chat.session.COMMANDS,
        tab_keys={"new_incognito_tab": ("New incognito tab", "Ctrl+Shift+N", "incognito:")},
        popup_keys={"toggle_chats": ("Toggle saved chats", "Ctrl+O", "chats")},
        command_keys={"read": "Ctrl+Shift+R"},
    )


if __name__ == "__main__":
    sys.exit(main())
