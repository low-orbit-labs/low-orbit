import argparse
import pathlib
import sys

import PySide6.QtQml

import chat.chats
import chat.session
import gui.app


def main():
    argparse.ArgumentParser(prog="low-orbit-chat", description="Chat with the AI model of your choice.").parse_args()
    chats = chat.chats.Chats()
    PySide6.QtQml.qmlRegisterSingletonInstance(chat.chats.Chats, "chat", 1, 0, "Chats", chats)

    # A tab opens the saved chat it's given, or else a new one. An incognito: target opens an incognito chat, which is
    # never saved: the one kept for it, like a fork's, or else a new one.
    def new_session(target, theme, fonts, providers, parent):
        if target.scheme() == "incognito":
            kept = chats.take(target)
            return chat.session.Session(chats, None, theme, fonts, providers, parent, incognito=True, kept=kept)
        path = pathlib.Path(target.toLocalFile()) if target.isLocalFile() else None
        return chat.session.Session(chats, path, theme, fonts, providers, parent)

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
    )


if __name__ == "__main__":
    sys.exit(main())
