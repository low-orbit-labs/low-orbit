import json
import pathlib

import PySide6.QtCore

import chat.chats
import harness.sessions
import shell.ssh


def chat_with(name, attachment=None):
    turn = {"message": f"About {name}", "reply": "Sure.", "attachments": [attachment] if attachment else []}
    return {"name": name, "turns": [turn]}


def test_chats_save_pin_find_and_delete(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(chat.chats, "FOLDER", tmp_path)
    chats = chat.chats.Chats()
    data = b"hello"
    key = chats.hold(data, "text/plain")
    first = chats.new_path()
    chats.save(first, chat_with("First", {"name": "a.txt", "type": "text/plain", "id": key}))
    second = tmp_path / "second.json"
    chats.save(second, chat_with("Second"))
    assert (first.with_suffix("") / key).read_bytes() == data
    target = PySide6.QtCore.QUrl.fromLocalFile(str(first)).toString()
    chats.act("pin", target)
    assert chats.pinned(first) and json.loads(first.read_text())["pinned"]
    rows = chats.find("")
    assert [row["text"] for row in rows] == ["First", "Second", "Delete all but the pinned"]
    assert rows[0]["icon_button"]["name"] == "unpin" and [button["name"] for button in rows[1]["buttons"]] == [
        "pin",
        "delete",
    ]
    assert [row["text"] for row in chats.find("about second")] == ["Second"]
    # A new Chats reads the pin and the attachment back from disk.
    again = chat.chats.Chats()
    assert again.pinned(first) and again.attachment(key) == data
    with qtbot.waitSignal(chats.deleted):
        chats.act("delete_all", "")
    assert not second.exists() and first.exists()
    chats.act("delete", target)
    assert not first.exists() and not first.with_suffix("").exists()


def test_sessions_are_found_by_folder(saved_sessions):
    sessions = harness.sessions.Sessions()
    here = sessions.new_path("/a")
    sessions.save(here, {"workspace": "/a", "name": "Here", "turns": []}, pin=True)
    sessions.save(sessions.new_path("/b"), {"workspace": "/b", "name": "There", "turns": []})
    rows = sessions.find("/a", current=PySide6.QtCore.QUrl.fromLocalFile(str(here)).toString())
    assert [(row["text"], row["current"]) for row in rows] == [("Here", True)]
    assert harness.sessions.Sessions().pinned(here)


# A workspace's sessions can all be deleted except the pinned ones, as chats can, each with its scratchpad. The
# workspace's folder goes once it's empty. A session on another machine is found by the target its tab opens.
def test_sessions_are_deleted_with_their_scratchpads(saved_sessions):
    sessions = harness.sessions.Sessions()
    named = {}
    for name, workspace in [("Kept", "/a"), ("Gone", "/a"), ("Other", "/b")]:
        named[name] = sessions.new_path(workspace)
        sessions.save(named[name], {"workspace": workspace, "name": name, "turns": []}, pin=name == "Kept")
        harness.sessions.scratchpad(named[name]).mkdir(parents=True)
    rows = sessions.find("/a")
    assert [row["text"] for row in rows] == ["Kept", "Gone", "Delete all but the pinned"]
    assert rows[-1]["action"] == "delete_all" and rows[-1]["workspace"] == "/a"
    deleted = []
    sessions.deleted.connect(deleted.append)
    sessions.act("delete_all", "/a")
    assert deleted == [PySide6.QtCore.QUrl.fromLocalFile(str(named["Gone"])).toString()]
    assert [row["text"] for row in sessions.find("/a")] == ["Kept"]
    assert not harness.sessions.scratchpad(named["Gone"]).exists()
    assert harness.sessions.scratchpad(named["Kept"]).exists() and named["Other"].exists()
    # A session deleted because nothing is left in it, rather than by the user, keeps its folder.
    sessions.delete(named["Other"])
    assert harness.sessions.scratchpad(named["Other"]).exists()
    target = PySide6.QtCore.QUrl.fromLocalFile(str(named["Kept"])).toString()
    sessions.act("unpin", target)
    sessions.act("delete", target)
    assert not harness.sessions.workspace_folder("/a").exists()
    key = shell.ssh.target(["me@box"], "/home/me/my proj")
    sessions.save(sessions.new_path(key), {"workspace": key, "name": "Remote", "turns": []})
    assert [row["text"] for row in sessions.saved_in(PySide6.QtCore.QUrl(key), "")] == ["Remote", "Delete all"]


# A session's folder stays whether or not the session was saved, and so do the workspace's memories.
def test_starting_deletes_nothing(saved_sessions):
    folder = harness.sessions.FOLDER / "workspace"
    left = folder / "sessions" / "left"
    (left / "scratch").mkdir(parents=True)
    (left / "pending" / "tmp").mkdir(parents=True)
    (folder / "memories").mkdir()
    harness.sessions.Sessions()
    assert (left / "scratch").exists() and (left / "pending" / "tmp").exists() and (folder / "memories").exists()


def test_open_tabs_are_kept_by_folder(saved_sessions, tmp_path):
    here, there, gone = (str(tmp_path / name) for name in ("here.json", "there.json", "gone.json"))
    for path in (here, there):
        pathlib.Path(path).write_text("{}")
    other = harness.sessions.Sessions()
    other.visit("/b")
    other.keep_tabs({"/b": [there]})
    sessions = harness.sessions.Sessions()
    sessions.visit("/a")
    sessions.keep_tabs({"/a": [here, gone]})
    assert harness.sessions.reopened("/a") == [PySide6.QtCore.QUrl.fromLocalFile(here)]
    # Once a folder's tabs are closed, it reopens none. Another window's kept tabs are untouched.
    sessions.keep_tabs({})
    assert harness.sessions.reopened("/a") == []
    assert harness.sessions.reopened("/b") == [PySide6.QtCore.QUrl.fromLocalFile(there)]
