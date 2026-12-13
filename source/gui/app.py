import collections.abc
import contextlib
import pathlib
import sys

import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtQml

import ai.backend_accounts
import ai.backend_choice
import ai.backends.router
import ai.input_speech
import gui.clipboard
import gui.code_blocks
import gui.editing
import gui.fonts
import gui.keybindings
import gui.meta_commands
import gui.qml
import gui.search
import gui.settings
import gui.sounds
import gui.tabs
import gui.theme
import gui.voice
import places


# An app's shared parts, like its settings, theme and AI accounts. They're made first, so the app can make its own
# parts from them before run opens its window. folder holds the app's QML: Start.qml, and optionally the other parts
# that run lists.
class App:
    def __init__(self, name: str, app_id: str, folder: pathlib.Path, assistant: bool = False):
        self._folder = folder
        # Qt gets none of the command line, or it would read its own options from it, like from a folder named -reverse.
        app = PySide6.QtGui.QGuiApplication(sys.argv[:1])
        app.setApplicationName(name)
        app.setDesktopFileName(f"low-orbit-{app_id}")
        # A built app has its assets in its folder; run from source, they're in the project's.
        self._assets = folder / "assets"
        if not self._assets.is_dir():
            self._assets = folder.parent.parent / "assets" / app_id
        app.setWindowIcon(PySide6.QtGui.QIcon(str(self._assets / "icon.svg")))
        self._app = app

        # All the apps share one settings file. The terminal once had its own.
        path = places.CONFIG / "settings.toml"
        old = places.CONFIG.with_name("low-orbit-terminal") / "settings.toml"
        if old.exists() and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            old.replace(path)
            with contextlib.suppress(OSError):
                old.parent.rmdir()
        self.settings = gui.settings.Settings(path, app_id)

        self.theme = gui.theme.Theme(self.settings, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(gui.theme.Theme, "gui", 1, 0, "Theme", self.theme)
        self.fonts = gui.fonts.Fonts(self.settings, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(gui.fonts.Fonts, "gui", 1, 0, "Fonts", self.fonts)
        self._editing = gui.editing.Editing(app)
        PySide6.QtQml.qmlRegisterSingletonInstance(gui.editing.Editing, "gui", 1, 0, "Editing", self._editing)
        self.accounts = ai.backend_accounts.BackendAccounts(self.settings, app_id, assistant, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(
            ai.backend_accounts.BackendAccounts, "gui", 1, 0, "AI", self.accounts
        )
        self._clipboard = gui.clipboard.Clipboard(app)
        PySide6.QtQml.qmlRegisterSingletonInstance(gui.clipboard.Clipboard, "gui", 1, 0, "Clipboard", self._clipboard)
        self._glyphs = gui.fonts.Glyphs(app)
        PySide6.QtQml.qmlRegisterSingletonInstance(gui.fonts.Glyphs, "gui", 1, 0, "Glyphs", self._glyphs)
        self._sounds = gui.sounds.Sounds(self.settings, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(gui.sounds.Sounds, "gui", 1, 0, "Sounds", self._sounds)
        self._speech = ai.input_speech.InputSpeech(self.settings, self.accounts, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(
            ai.input_speech.InputSpeech, "gui", 1, 0, "InputSpeech", self._speech
        )
        self._voice = gui.voice.Voice(self._speech, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(gui.voice.Voice, "gui", 1, 0, "Voice", self._voice)
        PySide6.QtQml.qmlRegisterType(gui.search.Search, "gui", 1, 0, "Search")
        PySide6.QtQml.qmlRegisterType(gui.search.SearchHighlighter, "gui", 1, 0, "SearchHighlighter")
        PySide6.QtQml.qmlRegisterType(gui.code_blocks.CodeBlocks, "gui", 1, 0, "CodeBlocks")
        PySide6.QtQml.qmlRegisterType(gui.meta_commands.MetaCommandCompletion, "gui", 1, 0, "MetaCommandCompletion")
        # The tabs, once run has opened them. They outlast the window, so what was open as the app quit can still be
        # read after run returns.
        self.tabs = None

    # Opens the window, and returns the app's exit code once it quits. new_session(target, parent) makes a tab's
    # session. tab_keys are the keybindings that open a tab, as {action: (label, default keys, target)}, and popup_keys
    # those that open or close a status bar popup, as {action: (label, default keys, popup)}. session_keys are those
    # that call a slot of the current tab's session, as {action: (label, default keys, slot)}. command_keys gives
    # meta-commands default keys, as {name: keys}.
    def run(
        self,
        new_session: collections.abc.Callable,
        commands: dict[str, tuple[str, str]] | None = None,
        targets: collections.abc.Iterable[PySide6.QtCore.QUrl] = (),
        tab_keys: dict[str, tuple[str, str, str]] | None = None,
        popup_keys: dict[str, tuple[str, str, str]] | None = None,
        session_keys: dict[str, tuple[str, str, str]] | None = None,
        command_keys: dict[str, str] | None = None,
    ) -> int:
        gui.meta_commands.COMMANDS.update(commands or {})
        # Every meta-command can be bound to keys except /close, which the Close tab keybinding covers.
        command_keys = command_keys or {}
        bound = {
            f"commands.{name}": (f"/{name}", command_keys.get(name, ""))
            for name in gui.meta_commands.COMMANDS
            if name != "close"
        }
        tab_keys = tab_keys or {}
        popup_keys = popup_keys or {}
        session_keys = session_keys or {}
        app_keys = tab_keys | popup_keys | session_keys
        actions = {action: (label, keys) for action, (label, keys, _) in app_keys.items()}
        keybindings = gui.keybindings.Keybindings(self.settings, actions, bound, self._app)
        PySide6.QtQml.qmlRegisterSingletonInstance(gui.keybindings.Keybindings, "gui", 1, 0, "Keybindings", keybindings)

        self.tabs = gui.tabs.Tabs(new_session, targets, self._sounds)
        commands = gui.meta_commands.MetaCommands(self.tabs, self._sounds, self._app)
        PySide6.QtQml.qmlRegisterSingletonInstance(
            gui.meta_commands.MetaCommands, "gui", 1, 0, "MetaCommands", commands
        )

        engine = PySide6.QtQml.QQmlApplicationEngine()
        engine.addImportPath(gui.qml.IMPORT_PATH)
        logo = PySide6.QtCore.QUrl.fromLocalFile(str(self._assets / "logo.svg"))
        tab_targets = {action: target for action, (_, _, target) in tab_keys.items()}
        popups = {action: popup for action, (_, _, popup) in popup_keys.items()}
        slots = {action: slot for action, (_, _, slot) in session_keys.items()}
        properties = {
            "tabs": self.tabs,
            "logo": logo,
            "tabTargets": tab_targets,
            "popupActions": popups,
            "sessionActions": slots,
        }
        parts = {
            "start": "Start.qml",
            "statusPopups": "StatusPopups.qml",
            "popups": "Popups.qml",
            "aiSection": "AISection.qml",
            "aiModels": "AIModels.qml",
            "settingsSection": "SettingsSection.qml",
        }
        for key, file in parts.items():
            part = self._folder / file
            properties[key] = PySide6.QtCore.QUrl.fromLocalFile(str(part)) if part.exists() else PySide6.QtCore.QUrl()
        engine.setInitialProperties(properties)
        engine.loadFromModule("gui", "MainWindow")
        if not engine.rootObjects():
            sys.exit(1)

        code = self._app.exec()
        del engine

        return code
