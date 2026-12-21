from argparse import ArgumentParser
from pathlib import Path
from PySide6.QtCore import QObject, QUrl
from ai.output_speech import OutputSpeech
from chat.chats import SavedChats
from chat.tab import ChatTab
from gui.app import App
from gui.auto_delete_switch import AutoDeleteSwitch
from gui.sounds import SoundPlayer

import sys

import PySide6.QtQml

import chat.chats
import chat.tab


def main() -> int:

    def make_session(target: QUrl, parent: QObject) -> ChatTab:
        path = Path(target.toLocalFile()) if target.isLocalFile() else None
        session = ChatTab(
            chats=chats,
            path=path,
            settings=app.settings,
            theme=app.theme,
            fonts=app.fonts,
            accounts=app.accounts,
            speaker=speaker,
            parent=parent,
            incognito=(target.scheme() == "incognito"),
        )
        return session

    ArgumentParser(prog="lo-chat", description="Chat with an AI model.").parse_args()  # No command-line arguments.

    app = App("Low-Orbit Chat", "chat", Path(__file__).parent, assistant=True)

    chats = SavedChats(chat.chats.CHATS_FOLDER, app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(SavedChats, "chat", 1, 0, "SavedChats", chats)  # ty: ignore

    auto_delete = AutoDeleteSwitch(app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(AutoDeleteSwitch, "chat", 1, 0, "AutoDeleteSwitch", auto_delete)  # ty: ignore

    speaker = OutputSpeech(app.settings, app.accounts, SoundPlayer())
    PySide6.QtQml.qmlRegisterSingletonInstance(OutputSpeech, "chat", 1, 0, "OutputSpeech", speaker)  # ty: ignore

    exit_code = app.run(
        make_session,
        chat.tab.METACOMMANDS,
        tab_keys={"new_incognito_tab": ("New incognito tab", "Ctrl+Shift+N", "incognito:")},
        popup_keys={"toggle_chats": ("Toggle saved chats", "Ctrl+O", "chats")},
        metacommand_keys={"read": "Ctrl+Shift+R"},
    )

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
