import PySide6.QtCore
import PySide6.QtGui

ACTIONS = {
    "new_tab": ("New tab", "Ctrl+T"),
    "close_tab": ("Close tab", "Ctrl+W"),
    "next_tab": ("Next tab", "Ctrl+Tab"),
    "previous_tab": ("Previous tab", "Ctrl+Shift+Tab"),
    "move_tab_left": ("Move tab left", ""),
    "move_tab_right": ("Move tab right", ""),
    "switch_mode": ("Switch mode", "Shift+Tab"),
    "find": ("Find", "Ctrl+F"),
    "settings": ("Open settings", ""),
}


class Keybindings(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self._settings = settings

    @PySide6.QtCore.Property(dict, notify=changed)
    def keys(self):
        return {action: self._settings.get(f"keys.{action}", default) for action, (_, default) in ACTIONS.items()}

    @PySide6.QtCore.Property(list, notify=changed)
    def actions(self):
        keys = self.keys
        return [
            {"action": action, "label": label, "keys": keys[action], "default": default}
            for action, (label, default) in ACTIONS.items()
        ]

    # Keys taken from another action leave it unbound, since Qt runs neither of two shortcuts with the same keys.
    @PySide6.QtCore.Slot(str, str)
    def bind(self, action, keys):
        for other, current in self.keys.items():
            if keys and other != action and current == keys:
                self._settings.set(f"keys.{other}", "")
        self._settings.set(f"keys.{action}", None if keys == ACTIONS[action][1] else keys)
        self.changed.emit()

    @PySide6.QtCore.Slot(int, int, result=str)
    def name(self, key, modifiers):
        Key = PySide6.QtCore.Qt.Key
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
        modifier = PySide6.QtCore.Qt.KeyboardModifier
        mask = (modifier.ShiftModifier | modifier.ControlModifier | modifier.AltModifier | modifier.MetaModifier).value
        sequence = PySide6.QtGui.QKeySequence(int(key) | (modifiers & mask))
        return sequence.toString(PySide6.QtGui.QKeySequence.SequenceFormat.PortableText)
