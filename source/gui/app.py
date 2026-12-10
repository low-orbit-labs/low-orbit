import contextlib
import json
import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQml

import ai.providers
import gui.clipboard
import gui.code
import gui.commands
import gui.editing
import gui.font
import gui.keybindings
import gui.qml
import gui.search
import gui.settings
import gui.tabs
import gui.theme


# Runs one of the apps, like the terminal, as name. Its folder holds its assets and its own parts of the window: its
# Start.qml, and if it has them, its StatusPopups.qml, which its status bar's segments open, and its AISection.qml, which
# the AI page shows. Each new tab gets the session that new_session makes from what the tab opens, like a folder.
# Commands are the app's own meta-commands, besides those every app has. An app that restores its tabs, like the chat,
# opens again those it had open when it last quit. One with an assistant, like the chat, has a second model for work
# like naming its tabs. Tab keys are the app's own keybindings that open a new tab with a target, like the chat's
# incognito tab, each as its label, default keys and target, by its action.
def run(name, app_id, folder, new_session, commands=None, restore=False, assistant=False, tab_keys=None):
    app = PySide6.QtGui.QGuiApplication(sys.argv)
    app.setApplicationName(name)
    app.setDesktopFileName(f"low-orbit-{app_id}")
    app.setWindowIcon(PySide6.QtGui.QIcon(str(folder / "assets" / "icon.svg")))

    # All the apps share one settings file. The terminal once had its own.
    path = pathlib.Path.home() / ".config" / "low-orbit" / "settings.toml"
    old = pathlib.Path.home() / ".config" / "low-orbit-terminal" / "settings.toml"
    if old.exists() and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        old.replace(path)
        with contextlib.suppress(OSError):
            old.parent.rmdir()
    settings = gui.settings.Settings(path, app_id)

    theme = gui.theme.Theme(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.theme.Theme, "gui", 1, 0, "Theme", theme)
    fonts = gui.font.Fonts(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.font.Fonts, "gui", 1, 0, "Fonts", fonts)
    keybindings = gui.keybindings.Keybindings(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.keybindings.Keybindings, "gui", 1, 0, "Keybindings", keybindings)
    editing = gui.editing.Editing(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.editing.Editing, "gui", 1, 0, "Editing", editing)
    providers = ai.providers.Providers(settings, app_id, assistant, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(ai.providers.Providers, "gui", 1, 0, "AI", providers)
    clipboard = gui.clipboard.Clipboard(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.clipboard.Clipboard, "gui", 1, 0, "Clipboard", clipboard)
    glyphs = gui.font.Glyphs(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.font.Glyphs, "gui", 1, 0, "Glyphs", glyphs)
    PySide6.QtQml.qmlRegisterType(gui.search.Search, "gui", 1, 0, "Search")
    PySide6.QtQml.qmlRegisterType(gui.search.Highlighter, "gui", 1, 0, "SearchHighlighter")
    PySide6.QtQml.qmlRegisterType(gui.code.CodeBlocks, "gui", 1, 0, "CodeBlocks")
    PySide6.QtQml.qmlRegisterType(gui.commands.Completion, "gui", 1, 0, "CommandCompletion")

    gui.commands.COMMANDS.update(commands or {})
    # Every meta-command can be bound to keys but /close, which Close tab does.
    gui.keybindings.COMMANDS.update(
        {f"commands.{name}": (f"/{name}", "") for name in gui.commands.COMMANDS if name != "close"}
    )
    tab_keys = tab_keys or {}
    gui.keybindings.ACTIONS.update({action: (label, keys) for action, (label, keys, _) in tab_keys.items()})

    # The tabs restored are those whose session has a target to open it with again, like a saved chat's file.
    restored = pathlib.Path.home() / ".local" / "state" / "low-orbit" / f"{app_id}-tabs.json"
    targets = []
    if restore:
        with contextlib.suppress(FileNotFoundError, ValueError):
            targets = [PySide6.QtCore.QUrl(target) for target in json.loads(restored.read_text())]
    tabs = gui.tabs.Tabs(lambda target, parent: new_session(target, theme, fonts, providers, parent), targets)
    if restore:

        def remember():
            sessions = [session for session in tabs.sessions if hasattr(session, "target")]
            restored.parent.mkdir(parents=True, exist_ok=True)
            restored.write_text(json.dumps([s.target.toString() for s in sessions if not s.target.isEmpty()]))

        app.aboutToQuit.connect(remember)
    commands = gui.commands.Commands(tabs, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.commands.Commands, "gui", 1, 0, "Commands", commands)

    engine = PySide6.QtQml.QQmlApplicationEngine()
    engine.addImportPath(gui.qml.IMPORT_PATH)
    logo = PySide6.QtCore.QUrl.fromLocalFile(str(folder / "assets" / "logo.svg"))
    tab_targets = {action: target for action, (_, _, target) in tab_keys.items()}
    properties = {"tabs": tabs, "logo": logo, "tabTargets": tab_targets}
    for key, file in (("start", "Start.qml"), ("statusPopups", "StatusPopups.qml"), ("aiSection", "AISection.qml")):
        part = folder / file
        properties[key] = PySide6.QtCore.QUrl.fromLocalFile(str(part)) if part.exists() else PySide6.QtCore.QUrl()
    engine.setInitialProperties(properties)
    engine.loadFromModule("gui", "MainWindow")
    if not engine.rootObjects():
        return 1

    code = app.exec()
    del engine

    return code
