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
    made = {}

    # The speaker reads replies aloud, for every tab.
    def setup(settings, accounts):
        speaker = ai.outputspeech.Speaker(settings, accounts, gui.sounds.Player())
        PySide6.QtQml.qmlRegisterSingletonInstance(ai.outputspeech.Speaker, "chat", 1, 0, "Speaker", speaker)
        made.update(speaker=speaker)

    # A tab opens the saved chat it's given, or else a new one. An incognito: target opens an incognito chat, which is
    # never saved: the one kept for it, like a fork's, or else a new one.
    def new_session(target, theme, fonts, accounts, parent):
        speaker = made["speaker"]
        if target.scheme() == "incognito":
            kept = chats.take(target)
            return chat.session.Session(chats, speaker, None, theme, fonts, accounts, parent, incognito=True, kept=kept)
        path = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else None
        return chat.session.Session(chats, speaker, path, theme, fonts, accounts, parent)

    folder = pathlib.Path(__file__).parent
    keys = {"new_incognito_tab": ("New incognito tab", "Ctrl+Shift+N", "incognito:")}
    return gui.app.run(
        "Low-Orbit Chat",
        "chat",
        folder,
        new_session,
        chat.session.COMMANDS,
        assistant=True,
        tab_keys=keys,
        popup_keys={"toggle_chats": ("Toggle saved chats", "Ctrl+O", "chats")},
        command_keys={"read": "Ctrl+Shift+R"},
        setup=setup,
    )


if __name__ == "__main__":
    sys.exit(main())
