from PySide6.QtCore import QObject, QUrl
from gui.tabs import Tabs

import PySide6.QtCore


class Session(QObject):
    close_requested = PySide6.QtCore.Signal()
    response_finished = PySide6.QtCore.Signal(int)

    def __init__(self, target, parent=None):
        super().__init__(parent)
        self.target = target


# Like the harness, this makes a session only when the tab has a target.
def make_session(target, parent):
    return Session(target, parent) if not target.isEmpty() else None


def test_a_tab_without_a_target_is_the_start_page(qtbot):
    tabs = Tabs(make_session)
    assert tabs.sessions == []
    row = tabs.add(0, QUrl())
    assert tabs.sessions[row].kind == "start" and tabs.sessions[row].name == "New tab"
    # A second start page goes to the first, as a second Settings would.
    assert tabs.add(1, QUrl()) == row
    folder = QUrl.fromLocalFile("/tmp")
    assert tabs.sessions[tabs.add(1, folder)].target == folder


class Working(Session):
    def close(self):
        pass


class Sounds:
    def __init__(self):
        self.played = []

    def play(self, name):
        self.played.append(name)


def test_what_ends_in_another_tab_sounds_and_stays_on_it(qtbot):
    sounds = Sounds()
    tabs = Tabs(lambda target, parent: Working(target, parent), sounds=sounds)
    first, second = (tabs.sessions[tabs.add(row, QUrl(f"file:///{row}"))] for row in range(2))

    def get_unseen():
        return [tabs.data(tabs.index(row), tabs.UNSEEN) for row in range(2)]

    tabs.show(1)
    first.response_finished.emit(0)
    assert sounds.played == ["done"] and get_unseen() == [0, -1]
    # A failure stays marked even if a later command succeeds. A failure in the shown tab sounds too.
    first.response_finished.emit(2)
    first.response_finished.emit(0)
    second.response_finished.emit(1)
    assert sounds.played == ["done", "failed", "done", "failed"] and get_unseen() == [2, -1]
    tabs.show(0)
    assert get_unseen() == [-1, -1]
    # A closed tab's session no longer sounds.
    tabs.close(1)
    second.response_finished.emit(1)
    assert len(sounds.played) == 4


# A kept session, like a harness subagent's, isn't closed with its tab.
def test_a_kept_session_sounds_once_however_often_its_opened(qtbot):
    sounds = Sounds()
    session = Working(QUrl("file:///kept"))
    session.kept = True
    tabs = Tabs(lambda target, parent: session, sounds=sounds)
    for _ in range(3):
        tabs.close(tabs.add(0, session.target))
    tabs.add(0, session.target)
    session.response_finished.emit(1)
    assert sounds.played == ["failed"]
