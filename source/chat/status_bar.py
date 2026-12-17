from PySide6.QtCore import QObject
from chat.chats import SavedChats
from gui.status import Segments

import PySide6.QtCore

import gui.dialogues
import gui.status

VOICE_ICON = "\ueb75"
INCOGNITO_ICON = ""


class ChatStatusBar(QObject):
    attachments_changed = PySide6.QtCore.Signal()

    def __init__(self, session, chats: SavedChats, parent: QObject | None = None):
        super().__init__(parent)
        self._session = session
        self._chats = chats
        self._left = Segments(self)
        self._right = Segments(self)

        def show_left():
            segments = [gui.status.make_segment("\ueac7", "Chats", "muted", "chats")]

            if session.search_is_allowed:
                style = "blue" if session.picked_backend.can_search else "muted"
                search_segment = gui.status.make_segment("\ueb01", "", style)
                segments.append(search_segment)

            if session.incognito:
                incognito_segment = gui.status.make_segment(INCOGNITO_ICON, "", "purple")
                segments.append(incognito_segment)

            if session.voice:
                voice_segment = gui.status.make_segment(VOICE_ICON, "", "green", "/voice")
                segments.append(voice_segment)

            file_count = len({attachment.file_name for attachment in session.sent_attachments})
            if file_count:
                count_text = str(file_count) if file_count > 1 else ""
                attachment_segment = gui.status.make_segment(
                    gui.dialogues.ATTACHMENTS_ICON, count_text, "accent3", "attachments"
                )
                segments.append(attachment_segment)

            self._left.show(segments)

        show_left()
        session.sent_attachments_changed.connect(show_left)
        session.sent_attachments_changed.connect(self.attachments_changed)
        session.incognito_changed.connect(show_left)
        session.search_is_allowed_changed.connect(show_left)
        session.voice_changed.connect(show_left)
        session.picked_backend.changed.connect(show_left)

    @PySide6.QtCore.Property(QObject, constant=True)
    def left(self) -> Segments:
        return self._left

    @PySide6.QtCore.Property(QObject, constant=True)
    def right(self) -> Segments:
        return self._right

    @PySide6.QtCore.Property(list, notify=attachments_changed)
    def attachments(self) -> list[dict]:
        return gui.dialogues.make_attachment_rows(self._session.sent_attachments)

    @PySide6.QtCore.Slot()
    def refresh(self):
        pass  # Nothing changes by itself

    @PySide6.QtCore.Slot(str)
    def delete_attachment(self, file_name: str):
        self._session.delete_attachment(file_name)

    @PySide6.QtCore.Slot(str, result=list)
    def find_chats(self, query: str) -> list[dict]:
        return self._chats.find_dialogues(query, self._session.target.toString())
