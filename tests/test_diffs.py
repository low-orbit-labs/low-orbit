import base64

import PySide6.QtCore

import harness.diffs


class Settings(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


# An app that can't stage compares the session's files as they were with how they are now, in two folders.
def test_copies_for_an_app_that_compares(tmp_path, monkeypatch):
    monkeypatch.setattr(harness.diffs, "COPIES", tmp_path / "changes")
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "kept.txt").write_text("now\n")
    (workspace / "made.txt").write_text("made\n")
    binary = {"data": base64.b64encode(b"\0old").decode()}
    before, now = harness.diffs.copies(workspace, {"kept.txt": "was\n", "made.txt": None, "pic.bin": binary}, "A: b")
    assert before.name == now.name == "A b"
    assert sorted(path.name for path in before.iterdir()) == ["kept.txt", "pic.bin"]
    assert sorted(path.name for path in now.iterdir()) == ["kept.txt", "made.txt"]
    assert (before / "kept.txt").read_text() == "was\n" and (before / "pic.bin").read_bytes() == b"\0old"


def test_each_app_opens_its_own_way(monkeypatch):
    runs = []
    monkeypatch.setattr(
        PySide6.QtCore.QProcess,
        "startDetached",
        staticmethod(lambda program, arguments, folder: (runs.append([program, *arguments]) is None, 0)),
    )
    for program in ["/usr/bin/code", "/usr/bin/zed", "/usr/bin/meld", "/opt/other"]:
        apps = harness.diffs.DiffApps(Settings(diff_app=program))
        assert not apps.compares and apps.open("/review/Session")
    kdiff3 = harness.diffs.DiffApps(Settings(diff_app="/usr/bin/kdiff3"))
    assert kdiff3.compares and kdiff3.open("/before", "/now")
    assert runs == [
        ["/usr/bin/code", "--new-window", "/review/Session"],
        ["/usr/bin/zed", "--new", "/review/Session"],
        ["/usr/bin/meld", "/review/Session"],
        ["/opt/other", "/review/Session"],
        ["/usr/bin/kdiff3", "/before", "/now"],
    ]
