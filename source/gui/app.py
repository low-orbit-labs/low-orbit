import contextlib
import sys

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQml

import ai.backendaccounts
import ai.backendchoice
import ai.backends.router
import ai.inputspeech
import gui.clipboard
import gui.code
import gui.commands
import gui.editing
import gui.font
import gui.keybindings
import gui.qml
import gui.search
import gui.settings
import gui.sounds
import gui.tabs
import gui.theme
import gui.voice
import places


# Runs an app. folder holds the app's QML: Start.qml, and optionally the other parts listed below. tab_keys are the
# keybindings that open a tab, as {action: (label, default keys, target)}, and popup_keys those that open or close a
# status bar popup, as {action: (label, default keys, popup)}. command_keys gives meta-commands default keys, as
# {name: keys}. setup(settings, accounts) is called before any tab opens, and quitting(sessions) as the app quits.
def run(
    name,
    app_id,
    folder,
    new_session,
    commands=None,
    targets=(),
    assistant=False,
    tab_keys=None,
    popup_keys=None,
    command_keys=None,
    setup=None,
    quitting=None,
):
    # Qt gets none of the command line, or it would read its own options from it, like from a folder named -reverse.
    app = PySide6.QtGui.QGuiApplication(sys.argv[:1])
    app.setApplicationName(name)
    app.setDesktopFileName(f"low-orbit-{app_id}")
    # A built app has its assets in its folder; run from source, they're in the project's.
    assets = folder / "assets"
    if not assets.is_dir():
        assets = folder.parent.parent / "assets" / app_id
    app.setWindowIcon(PySide6.QtGui.QIcon(str(assets / "icon.svg")))

    # All the apps share one settings file. The terminal once had its own.
    path = places.CONFIG / "settings.toml"
    old = places.CONFIG.with_name("low-orbit-terminal") / "settings.toml"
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
    editing = gui.editing.Editing(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.editing.Editing, "gui", 1, 0, "Editing", editing)
    accounts = ai.backendaccounts.Accounts(settings, app_id, assistant, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(ai.backendaccounts.Accounts, "gui", 1, 0, "AI", accounts)
    clipboard = gui.clipboard.Clipboard(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.clipboard.Clipboard, "gui", 1, 0, "Clipboard", clipboard)
    glyphs = gui.font.Glyphs(app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.font.Glyphs, "gui", 1, 0, "Glyphs", glyphs)
    sounds = gui.sounds.Sounds(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.sounds.Sounds, "gui", 1, 0, "Sounds", sounds)
    speech = ai.inputspeech.Speech(settings, accounts, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(ai.inputspeech.Speech, "gui", 1, 0, "Speech", speech)
    voice = gui.voice.Voice(speech, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.voice.Voice, "gui", 1, 0, "Voice", voice)
    PySide6.QtQml.qmlRegisterType(gui.search.Search, "gui", 1, 0, "Search")
    PySide6.QtQml.qmlRegisterType(gui.search.Highlighter, "gui", 1, 0, "SearchHighlighter")
    PySide6.QtQml.qmlRegisterType(gui.code.CodeBlocks, "gui", 1, 0, "CodeBlocks")
    PySide6.QtQml.qmlRegisterType(gui.commands.Completion, "gui", 1, 0, "CommandCompletion")
    if setup is not None:
        setup(settings, accounts)

    gui.commands.COMMANDS.update(commands or {})
    # Every meta-command can be bound to keys except /close, which the Close tab keybinding covers.
    command_keys = command_keys or {}
    bound = {
        f"commands.{name}": (f"/{name}", command_keys.get(name, ""))
        for name in gui.commands.COMMANDS
        if name != "close"
    }
    tab_keys = tab_keys or {}
    popup_keys = popup_keys or {}
    actions = {action: (label, keys) for action, (label, keys, _) in (tab_keys | popup_keys).items()}
    keybindings = gui.keybindings.Keybindings(settings, actions, bound, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.keybindings.Keybindings, "gui", 1, 0, "Keybindings", keybindings)

    tabs = gui.tabs.Tabs(lambda target, parent: new_session(target, theme, fonts, accounts, parent), targets, sounds)
    commands = gui.commands.Commands(tabs, sounds, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.commands.Commands, "gui", 1, 0, "Commands", commands)

    engine = PySide6.QtQml.QQmlApplicationEngine()
    engine.addImportPath(gui.qml.IMPORT_PATH)
    logo = PySide6.QtCore.QUrl.fromLocalFile(str(assets / "logo.svg"))
    tab_targets = {action: target for action, (_, _, target) in tab_keys.items()}
    popups = {action: popup for action, (_, _, popup) in popup_keys.items()}
    properties = {"tabs": tabs, "logo": logo, "tabTargets": tab_targets, "popupActions": popups}
    parts = {
        "start": "Start.qml",
        "statusPopups": "StatusPopups.qml",
        "popups": "Popups.qml",
        "aiSection": "AISection.qml",
        "aiModels": "AIModels.qml",
        "settingsSection": "SettingsSection.qml",
    }
    for key, file in parts.items():
        part = folder / file
        properties[key] = PySide6.QtCore.QUrl.fromLocalFile(str(part)) if part.exists() else PySide6.QtCore.QUrl()
    engine.setInitialProperties(properties)
    engine.loadFromModule("gui", "MainWindow")
    if not engine.rootObjects():
        return 1

    code = app.exec()
    if quitting is not None:
        quitting(tabs.sessions)
    del engine

    return code
