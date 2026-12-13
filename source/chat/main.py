import argparse
import pathlib
import sys

import PySide6.QtCore
import PySide6.QtQml

import ai.output_speech
import chat.chat_tab
import chat.saved_chats
import gui.app
import gui.sounds


def main() -> int:
    argparse.ArgumentParser(prog="lo-chat", description="Chat with the AI model of your choice.").parse_args()
    chats = chat.saved_chats.SavedChats()
    PySide6.QtQml.qmlRegisterSingletonInstance(chat.saved_chats.SavedChats, "chat", 1, 0, "SavedChats", chats)
    app = gui.app.App("Low-Orbit Chat", "chat", pathlib.Path(__file__).parent, assistant=True)
    # One speaker reads replies aloud for every tab.
    speaker = ai.output_speech.OutputSpeech(app.settings, app.accounts, gui.sounds.Player())
    PySide6.QtQml.qmlRegisterSingletonInstance(ai.output_speech.OutputSpeech, "chat", 1, 0, "OutputSpeech", speaker)

    # A tab opens the saved chat at its target, or else a new one. An "incognito:" target opens a new incognito chat.
    def make_session(target: PySide6.QtCore.QUrl, parent: PySide6.QtCore.QObject) -> chat.chat_tab.ChatTab:
        shared = (app.theme, app.fonts, app.accounts, parent)
        if target.scheme() == "incognito":
            return chat.chat_tab.ChatTab(chats, speaker, None, *shared, incognito=True)
        path = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else None
        return chat.chat_tab.ChatTab(chats, speaker, path, *shared)

    return app.run(
        make_session,
        chat.chat_tab.COMMANDS,
        tab_keys={"new_incognito_tab": ("New incognito tab", "Ctrl+Shift+N", "incognito:")},
        popup_keys={"toggle_chats": ("Toggle saved chats", "Ctrl+O", "chats")},
        command_keys={"read": "Ctrl+Shift+R"},
    )


if __name__ == "__main__":
    sys.exit(main())
