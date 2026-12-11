import PySide6.QtCore

import gui.tabs


class Session(PySide6.QtCore.QObject):
    ended = PySide6.QtCore.Signal()

    def __init__(self, target, parent=None):
        super().__init__(parent)
        self.target = target


# Like the harness's, it makes a session only for a target.
def new_session(target, parent):
    return Session(target, parent) if not target.isEmpty() else None


def test_a_tab_without_a_target_is_the_start_page(qtbot):
    tabs = gui.tabs.Tabs(new_session)
    assert tabs.sessions == []
    row = tabs.add(0, PySide6.QtCore.QUrl())
    assert tabs.sessions[row].kind == "start" and tabs.sessions[row].name == "New tab"
    # Another goes to it, as another Settings would.
    assert tabs.add(1, PySide6.QtCore.QUrl()) == row
    folder = PySide6.QtCore.QUrl.fromLocalFile("/tmp")
    assert tabs.sessions[tabs.add(1, folder)].target == folder
