from PySide6.QtCore import QObject
from gui.settings import Settings

import PySide6.QtCore

import gui.saved_dialogues


# The Settings page's switch for deleting the dialogues left unchanged for 30 days as they're read, like a chat's or a
# workspace's sessions. The setting is in the app's own table.
class AutoDeleteSetting(QObject):
    enabled_changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings

    @PySide6.QtCore.Property(bool, notify=enabled_changed)
    def enabled(self) -> bool:
        return self._settings.get(gui.saved_dialogues.AUTO_DELETE) is True

    @PySide6.QtCore.Slot(bool)
    def set_enabled(self, enabled: bool):
        self._settings.set(gui.saved_dialogues.AUTO_DELETE, enabled, own=True)
        self.enabled_changed.emit()
