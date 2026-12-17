from argparse import ArgumentParser
from pathlib import Path
from PySide6.QtCore import QObject, QUrl
from ai.output_speech import OutputSpeech
from chat.chat_tab import ChatTab
from chat.saved_chats import SavedChats
from gui.app import App
from gui.auto_delete_setting import AutoDeleteSetting
from gui.sounds import SoundPlayer

import sys

import PySide6.QtQml

import chat.chat_tab
import chat.saved_chats


def main() -> int:
    ArgumentParser(prog="lo-chat", description="Chat with the AI model of your choice.").parse_args()
    app = App("Low-Orbit Chat", "chat", Path(__file__).parent, assistant=True)
    chats = SavedChats(chat.saved_chats.FOLDER, app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(SavedChats, "chat", 1, 0, "SavedChats", chats)
    auto_delete = AutoDeleteSetting(app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(AutoDeleteSetting, "chat", 1, 0, "AutoDelete", auto_delete)
    # One speaker reads replies aloud for every tab.
    speaker = OutputSpeech(app.settings, app.accounts, SoundPlayer())
    PySide6.QtQml.qmlRegisterSingletonInstance(OutputSpeech, "chat", 1, 0, "OutputSpeech", speaker)

    # A tab opens the saved chat at its target, or else a new one. An "incognito:" target opens a new incognito chat.
    def make_session(target: QUrl, parent: QObject) -> ChatTab:
        shared = (app.settings, app.theme, app.fonts, app.accounts, parent)
        if target.scheme() == "incognito":
            return ChatTab(chats, speaker, None, *shared, incognito=True)
        path = Path(target.toLocalFile()) if target.isLocalFile() else None
        return ChatTab(chats, speaker, path, *shared)

    return app.run(
        make_session,
        chat.chat_tab.COMMANDS,
        tab_keys={"new_incognito_tab": ("New incognito tab", "Ctrl+Shift+N", "incognito:")},
        popup_keys={"toggle_chats": ("Toggle saved chats", "Ctrl+O", "chats")},
        command_keys={"read": "Ctrl+Shift+R"},
    )


if __name__ == "__main__":
    sys.exit(main())
