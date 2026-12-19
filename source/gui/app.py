from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Final
from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtQml import QQmlApplicationEngine
from ai.backend_accounts import BackendAccounts
from ai.input_speech import InputSpeech
from gui.clipboard import Clipboard
from gui.code_blocks import CodeBlocks
from gui.editing import Editing
from gui.fonts import Fonts, Glyphs
from gui.keybindings import Keybindings
from gui.markdown import MarkdownRenderer
from gui.meta_commands import MetacommandCompletion, Metacommands
from gui.search import Search, SearchHighlighter
from gui.settings import Settings
from gui.sounds import Sounds
from gui.tabs import Tabs
from gui.theme import Theme
from gui.updater import Updater
from gui.voice import Voice

import sys

import PySide6.QtQml

import gui.meta_commands
import gui.qml
import places


# An app's shared parts, like its settings, theme and AI accounts. They're made first, so the app can make its own
# parts from them before run opens its window. folder holds the app's QML: Start.qml, and optionally the other parts
# that run lists.
class App:
    def __init__(self, name: str, app_id: str, folder: Path, assistant: bool = False):
        self._folder = folder
        # Qt gets none of the command line, or it would read its own options from it, like from a folder named -reverse.
        app = QGuiApplication(sys.argv[:1])
        app.setApplicationName(name)
        app.setDesktopFileName(f"low-orbit-{app_id}")
        # A built app has its assets in its folder; run from source, they're in the project's.
        self._assets = folder / "assets"
        if not self._assets.is_dir():
            self._assets = folder.parent.parent / "assets" / app_id
        app.setWindowIcon(QIcon(str(self._assets / "icon.svg")))
        self._app = app

        # All the apps share one settings file.
        self.settings = Settings(places.CONFIG / "settings.toml", app_id)

        self.theme: Final = Theme(self.settings, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Theme, "gui", 1, 0, "Theme", self.theme)  # ty: ignore
        self.fonts: Final = Fonts(self.settings, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Fonts, "gui", 1, 0, "Fonts", self.fonts)  # ty: ignore
        self._markdown = MarkdownRenderer(self.theme, self.fonts, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(MarkdownRenderer, "gui", 1, 0, "Markdown", self._markdown)  # ty: ignore
        self._editing = Editing(app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Editing, "gui", 1, 0, "Editing", self._editing)  # ty: ignore
        self.accounts: Final = BackendAccounts(self.settings, assistant, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(BackendAccounts, "gui", 1, 0, "AI", self.accounts)  # ty: ignore
        self._clipboard = Clipboard(app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Clipboard, "gui", 1, 0, "Clipboard", self._clipboard)  # ty: ignore
        self._glyphs = Glyphs(app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Glyphs, "gui", 1, 0, "Glyphs", self._glyphs)  # ty: ignore
        self._sounds = Sounds(self.settings, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Sounds, "gui", 1, 0, "Sounds", self._sounds)  # ty: ignore
        self._speech = InputSpeech(self.settings, self.accounts, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(InputSpeech, "gui", 1, 0, "InputSpeech", self._speech)  # ty: ignore
        self._voice = Voice(self._speech, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Voice, "gui", 1, 0, "Voice", self._voice)  # ty: ignore
        self._updater = Updater(app_id, folder, app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Updater, "gui", 1, 0, "Updates", self._updater)  # ty: ignore
        PySide6.QtQml.qmlRegisterType(Search, "gui", 1, 0, "Search")  # ty: ignore
        PySide6.QtQml.qmlRegisterType(SearchHighlighter, "gui", 1, 0, "SearchHighlighter")  # ty: ignore
        PySide6.QtQml.qmlRegisterType(CodeBlocks, "gui", 1, 0, "CodeBlocks")  # ty: ignore
        PySide6.QtQml.qmlRegisterType(MetacommandCompletion, "gui", 1, 0, "MetacommandCompletion")  # ty: ignore
        # The tabs, once run has opened them. They outlast the window, so what was open as the app quit can still be
        # read after run returns.
        self.tabs = None

    # Opens the window, and returns the app's exit code once it quits. new_session(target, parent) makes a tab's
    # session. tab_keys are the keybindings that open a tab, as {action: (label, default keys, target)}, and popup_keys
    # those that open or close a status bar popup, as {action: (label, default keys, popup)}. session_keys are those
    # that call a slot of the current tab's session, as {action: (label, default keys, slot)}. metacommand_keys gives
    # meta-commands default keys, as {name: keys}. popup_files are the app's popups besides the status bar's, which a
    # session opens by action, as {action: QML file in folder}.
    def run(
        self,
        new_session: Callable,
        metacommands: dict[str, tuple[str, str]] | None = None,
        targets: Iterable[QUrl] = (),
        tab_keys: dict[str, tuple[str, str, str]] | None = None,
        popup_keys: dict[str, tuple[str, str, str]] | None = None,
        session_keys: dict[str, tuple[str, str, str]] | None = None,
        metacommand_keys: dict[str, str] | None = None,
        popup_files: dict[str, str] | None = None,
    ) -> int:
        gui.meta_commands.METACOMMANDS.update(metacommands or {})
        # Every meta-command can be bound to keys except /close, which the Close tab keybinding covers.
        metacommand_keys = metacommand_keys or {}
        bound = {
            f"commands.{name}": (f"/{name}", metacommand_keys.get(name, ""))
            for name in sorted(gui.meta_commands.METACOMMANDS)
            if name != "close"
        }
        tab_keys = tab_keys or {}
        popup_keys = popup_keys or {}
        session_keys = session_keys or {}
        app_keys = tab_keys | popup_keys | session_keys
        actions = {action: (label, keys) for action, (label, keys, _) in app_keys.items()}
        keybindings = Keybindings(self.settings, actions, bound, self._app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Keybindings, "gui", 1, 0, "Keymap", keybindings)  # ty: ignore

        self.tabs = Tabs(new_session, targets, self._sounds)
        commands = Metacommands(self.tabs, self._sounds, self.theme, self.fonts, self._app)
        PySide6.QtQml.qmlRegisterSingletonInstance(Metacommands, "gui", 1, 0, "Metacommands", commands)  # ty: ignore

        engine = QQmlApplicationEngine()
        engine.addImportPath(gui.qml.IMPORT_PATH)
        dark_logo = QUrl.fromLocalFile(str(self._assets / "logo.svg"))
        light_logo = QUrl.fromLocalFile(str(self._assets / "logo-light.svg"))
        tab_targets = {action: target for action, (_, _, target) in tab_keys.items()}
        popups = {action: popup for action, (_, _, popup) in popup_keys.items()}
        slots = {action: slot for action, (_, _, slot) in session_keys.items()}
        popup_files = popup_files or {}
        popup_urls = {action: QUrl.fromLocalFile(str(self._folder / file)) for action, file in popup_files.items()}
        properties = {
            "tabs": self.tabs,
            "darkLogo": dark_logo,
            "lightLogo": light_logo,
            "tabTargets": tab_targets,
            "popupActions": popups,
            "sessionActions": slots,
            "popupFiles": popup_urls,
        }
        parts = {
            "start": "Start.qml",
            "statusBarPopups": "StatusBarPopups.qml",
            "generalSettingsSection": "GeneralSettingsSection.qml",
            "aiSettingsSection": "AISettingsSection.qml",
            "appsSettingsSection": "AppsSettingsSection.qml",
        }
        for key, file in parts.items():
            part = self._folder / file
            properties[key] = QUrl.fromLocalFile(str(part)) if part.exists() else QUrl()
        engine.setInitialProperties(properties)
        engine.loadFromModule("gui", "MainWindow")
        if not engine.rootObjects():
            sys.exit(1)

        exit_code = self._app.exec()
        del engine

        return exit_code
