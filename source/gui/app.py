import contextlib
import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQml

import ai.providers
import ai.speech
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


# Runs an app. Its folder holds its own QML: Start.qml, and optionally StatusPopups.qml, AISection.qml, AIModels.qml
# and SettingsSection.qml. Tab keys are its keybindings that open a tab with a target, each as (label, default keys, target)
# by its action, and popup keys those that open or close a status bar popup, each as (label, default keys, popup). Setup is called with the settings and providers before any tab opens, and quitting with the tabs'
# sessions as the app quits. Command keys are the default keys of its meta-commands that have any, like the chat's /read,
# by name.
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
    # The app reads its own command line, so Qt isn't given it to read options from, like a folder named -reverse.
    app = PySide6.QtGui.QGuiApplication(sys.argv[:1])
    app.setApplicationName(name)
    app.setDesktopFileName(f"low-orbit-{app_id}")
    # A built app has its assets in its folder; run from source, they're in the project's.
    assets = folder / "assets"
    if not assets.is_dir():
        assets = folder.parent.parent / "assets" / app_id
    app.setWindowIcon(PySide6.QtGui.QIcon(str(assets / "icon.svg")))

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
    sounds = gui.sounds.Sounds(settings, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.sounds.Sounds, "gui", 1, 0, "Sounds", sounds)
    speech = ai.speech.Speech(settings, providers, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(ai.speech.Speech, "gui", 1, 0, "Speech", speech)
    voice = gui.voice.Voice(speech, app)
    PySide6.QtQml.qmlRegisterSingletonInstance(gui.voice.Voice, "gui", 1, 0, "Voice", voice)
    PySide6.QtQml.qmlRegisterType(gui.search.Search, "gui", 1, 0, "Search")
    PySide6.QtQml.qmlRegisterType(gui.search.Highlighter, "gui", 1, 0, "SearchHighlighter")
    PySide6.QtQml.qmlRegisterType(gui.code.CodeBlocks, "gui", 1, 0, "CodeBlocks")
    PySide6.QtQml.qmlRegisterType(gui.commands.Completion, "gui", 1, 0, "CommandCompletion")
    if setup is not None:
        setup(settings, providers)

    gui.commands.COMMANDS.update(commands or {})
    # Every meta-command can be bound to keys but /close, which Close tab does.
    command_keys = command_keys or {}
    gui.keybindings.COMMANDS.update(
        {
            f"commands.{name}": (f"/{name}", command_keys.get(name, ""))
            for name in gui.commands.COMMANDS
            if name != "close"
        }
    )
    tab_keys = tab_keys or {}
    popup_keys = popup_keys or {}
    gui.keybindings.ACTIONS.update(
        {action: (label, keys) for action, (label, keys, _) in (tab_keys | popup_keys).items()}
    )

    tabs = gui.tabs.Tabs(lambda target, parent: new_session(target, theme, fonts, providers, parent), targets)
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
