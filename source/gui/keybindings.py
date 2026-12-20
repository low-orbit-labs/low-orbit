from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QKeySequence
from gui.settings import Settings

import PySide6.QtCore

GENERAL_ACTIONS = {
    "new_tab": ("New tab", "Ctrl+T"),
    "close_tab": ("Close tab", "Ctrl+W"),
    "next_tab": ("Next tab", "Ctrl+Tab"),
    "previous_tab": ("Previous tab", "Ctrl+Shift+Tab"),
    "move_tab_left": ("Move tab left", "Ctrl+Shift+PgUp"),
    "move_tab_right": ("Move tab right", "Ctrl+Shift+PgDown"),
    "switch_mode": ("Switch mode", "Shift+Tab"),
    "voice_input": ("Voice input", "Ctrl+Shift+Space"),
    "find": ("Find", "Ctrl+F"),
    "previous_block": ("Previous block", "Ctrl+Up"),
    "next_block": ("Next block", "Ctrl+Down"),
    "first_block": ("First block", "Ctrl+Shift+Up"),
    "last_block": ("Last block", "Ctrl+Shift+Down"),
    "zoom_in": ("Zoom in", "Ctrl+="),
    "zoom_out": ("Zoom out", "Ctrl+-"),
    "settings": ("Open settings", ""),
}

# Edits in the input box; see editing.py. Swap characters is Ctrl+T in most editors, but that's new tab here.
EDITING_ACTIONS = {
    "delete_line": ("Delete line", "Ctrl+Shift+K"),
    "delete_to_line_start": ("Delete to line start", "Ctrl+U"),
    "delete_to_line_end": ("Delete to line end", "Ctrl+K"),
    "duplicate_line": ("Duplicate line", "Ctrl+Shift+D"),
    "move_line_up": ("Move line up", "Alt+Up"),
    "move_line_down": ("Move line down", "Alt+Down"),
    "swap_characters": ("Swap characters", "Ctrl+Shift+T"),
}


# actions are the app's own, added to those every app has, like the chat's new incognito tab. commands are the
# meta-commands that keys can run, each under "commands." and its name. Both are {action: (label, default keys)}.
class Keybindings(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(
        self,
        settings: Settings,
        actions: dict[str, tuple[str, str]],
        commands: dict[str, tuple[str, str]],
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._settings = settings
        # As the Keybindings page shows them.
        self._sections = {"General": GENERAL_ACTIONS | actions, "Input box": EDITING_ACTIONS, "Meta-commands": commands}
        self._all = GENERAL_ACTIONS | actions | EDITING_ACTIONS | commands

    @PySide6.QtCore.Property(dict, notify=changed)
    def keys(self) -> dict[str, str]:
        return {action: self._settings.get(f"keys.{action}", default) for action, (_, default) in self._all.items()}

    # The names of the meta-commands that can be run by keys.
    @PySide6.QtCore.Property(list, constant=True)
    def commands(self) -> list[str]:
        return [action.removeprefix("commands.") for action in self._sections["Meta-commands"]]

    # The input box's edits, as {keys: action}.
    @PySide6.QtCore.Property(dict, notify=changed)
    def edits(self) -> dict[str, str]:
        keys = self.keys
        return {keys[action]: action for action in EDITING_ACTIONS if keys[action]}  # ty: ignore

    @PySide6.QtCore.Property(list, notify=changed)
    def sections(self) -> list[dict]:
        keys = self.keys
        return [
            {
                "title": title,
                "actions": [
                    {"action": action, "label": label, "keys": keys[action], "default": default}  # ty: ignore
                    for action, (label, default) in actions.items()
                ],
            }
            for title, actions in self._sections.items()
        ]

    # Keys taken from another action leave that action unbound, since Qt runs neither of two shortcuts with the same
    # keys. In the app's own table a default is written out, or the shared binding would show through.
    @PySide6.QtCore.Slot(str, str)
    def bind(self, action: str, keys: str):
        own = self._settings.is_overridden(f"keys.{action}")
        for other, current in self.keys.items():  # ty: ignore
            if keys and other != action and current == keys:
                self._settings.set(f"keys.{other}", "", own=own)
        default = self._all[action][1]
        self._settings.set(f"keys.{action}", None if keys == default and not own else keys)
        self.changed.emit()

    @PySide6.QtCore.Slot(int, int, result=str)
    def describe_key(self, key: int, modifiers: int) -> str:
        Key = Qt.Key
        alone = (
            Key.Key_Control,
            Key.Key_Shift,
            Key.Key_Alt,
            Key.Key_AltGr,
            Key.Key_Meta,
            Key.Key_Super_L,
            Key.Key_Super_R,
        )
        if key in alone or key in (0, Key.Key_unknown):
            return ""
        # Shift+Tab comes as Backtab, but shortcuts are written with Tab.
        if key == Key.Key_Backtab:
            key = Key.Key_Tab
        modifier = Qt.KeyboardModifier
        mask = (modifier.ShiftModifier | modifier.ControlModifier | modifier.AltModifier | modifier.MetaModifier).value
        sequence = QKeySequence(int(key) | (modifiers & mask))
        return sequence.toString(QKeySequence.SequenceFormat.PortableText)
