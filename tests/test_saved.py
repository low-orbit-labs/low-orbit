import json
import pathlib

import PySide6.QtCore

import chat.chats
import harness.sessions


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
    # Read again, they're as they were.
    again = chat.chats.Chats()
    assert again.pinned(first) and again.attachment(key) == data
    with qtbot.waitSignal(chats.deleted):
        chats.act("delete_all", "")
    assert not second.exists() and first.exists()
    chats.act("delete", target)
    assert not first.exists() and not first.with_suffix("").exists()


def test_sessions_are_found_by_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(harness.sessions, "FOLDER", tmp_path / "saved")
    monkeypatch.setattr(harness.sessions, "RECENT", tmp_path / "recent.json")
    sessions = harness.sessions.Sessions()
    here = sessions.new_path()
    sessions.save(here, {"workspace": "/a", "name": "Here", "turns": []}, pin=True)
    sessions.save(tmp_path / "saved" / "there.json", {"workspace": "/b", "name": "There", "turns": []})
    rows = sessions.find("/a", current=PySide6.QtCore.QUrl.fromLocalFile(str(here)).toString())
    assert [(row["text"], row["current"]) for row in rows] == [("Here", True)]
    assert harness.sessions.Sessions().pinned(here)


def test_open_tabs_are_kept_by_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(harness.sessions, "FOLDER", tmp_path / "saved")
    monkeypatch.setattr(harness.sessions, "RECENT", tmp_path / "recent.json")
    monkeypatch.setattr(harness.sessions, "TABS", tmp_path / "tabs.json")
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
    # With its tabs closed, a folder opens none again, and another window's are left.
    sessions.keep_tabs({})
    assert harness.sessions.reopened("/a") == []
    assert harness.sessions.reopened("/b") == [PySide6.QtCore.QUrl.fromLocalFile(there)]
