from gui.markdown import WebSearch

import json
import pathlib

import PySide6.QtCore

import chat.saved_chats
import harness.saved_sessions
import shell.ssh


def make_chat(name, attachment=None):
    turn = chat.saved_chats.Turn(f"About {name}", "Sure.", attachments=[attachment] if attachment else [])
    return chat.saved_chats.Chat(name, turns=[turn])


def test_chats_save_pin_find_and_delete(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(chat.saved_chats, "FOLDER", tmp_path)
    chats = chat.saved_chats.SavedChats()
    data = b"hello"
    attachment = chat.saved_chats.make_attachment("a.txt", "text/plain", data)
    key = attachment.id
    first = chats.make_path()
    chats.save_chat(first, make_chat("First", attachment))
    second = tmp_path / "second.json"
    chats.save_chat(second, make_chat("Second"))
    assert (first.with_suffix("") / key).read_bytes() == data
    assert chats.load_chat(first) == make_chat("First", attachment)
    target = PySide6.QtCore.QUrl.fromLocalFile(str(first)).toString()
    chats.act("pin", target)
    assert chats.is_pinned(first) and json.loads(first.read_text())["pinned"]
    rows = chats.find_chats("")
    assert [row["text"] for row in rows] == ["First", "Second", "Delete all but the pinned"]
    assert rows[0]["icon_button"]["name"] == "unpin" and [button["name"] for button in rows[1]["buttons"]] == [
        "pin",
        "delete",
    ]
    assert [row["text"] for row in chats.find_chats("about second")] == ["Second"]
    assert [row["text"] for row in chats.find_chats("A.TXT")] == ["First"]
    # A new SavedChats reads the pin and the attachment back from disk.
    again = chat.saved_chats.SavedChats()
    saved = chat.saved_chats.Attachment("a.txt", "text/plain", key)
    assert again.is_pinned(first) and again.read_attachment(first, saved) == data
    with qtbot.waitSignal(chats.deleted_by_user):
        chats.act("delete_all", "")
    assert not second.exists() and first.exists()
    chats.act("delete", target)
    assert not first.exists() and not first.with_suffix("").exists()


# A chat's file may be older or changed by hand: what isn't as expected in its turns is left out.
def test_a_chat_is_parsed_without_what_isnt_as_expected():
    attachment = {"name": "a.txt", "type": "text/plain", "id": "1.txt"}
    first = {"message": "Hi", "tokens": 3, "searches": 2, "attachments": [attachment, {"name": "b.txt"}, 7], "new": 1}
    second = {"message": "Look", "searches": [{"query": "q", "at": 0}, {"query": "r"}, 7]}
    summary = {"text": "So far", "turns": 1}
    parsed = chat.saved_chats.Chat.parse(
        {"name": "Old", "search": False, "summary": summary, "turns": [first, "junk", second]}
    )
    kept = [
        chat.saved_chats.Turn(
            "Hi", tokens=3, attachments=[chat.saved_chats.Attachment("a.txt", "text/plain", "1.txt")]
        ),
        chat.saved_chats.Turn("Look", web_searches=[WebSearch("q", 0)]),
    ]
    assert parsed == chat.saved_chats.Chat(
        "Old", tokens=3, search_is_allowed=False, compaction_summary=summary, turns=kept
    )
    assert chat.saved_chats.Chat.parse(parsed.dump()) == parsed


# A session's file may be older or changed by hand: a turn or a file that isn't as expected is left out. What's saved
# again has the keys a session's file has always had.
def test_a_session_is_parsed_without_what_isnt_as_expected():
    file = {"name": "a.txt", "type": "text/plain", "data": "YQ=="}
    told = {"kind": "message", "text": "More", "attached": [file, 3], "included": [{"name": "b"}], "user": True}
    turn = {"message": "Hi", "tokens": 3, "attached": [file, {"name": "b.txt"}], "steps": [told], "new": 1}
    data = {"workspace": "/a", "name": "Old", "search": "yes", "added": ["/b", 7], "turns": [turn, "junk"]}
    parsed = harness.saved_sessions.Session.parse(data)
    kept = harness.saved_sessions.Attachment("a.txt", "text/plain", "YQ==")
    step = {"kind": "message", "text": "More", "attached": [kept], "included": [], "user": True}
    expected = harness.saved_sessions.Turn(message="Hi", tokens=3, attached=[kept], steps=[step])
    assert parsed == harness.saved_sessions.Session("/a", "Old", added=["/b"], turns=[expected])
    dumped = parsed.dump()
    assert list(dumped) == [
        "workspace",
        "name",
        "choice",
        "assistant_choice",
        "tokens",
        "search_is_allowed",
        "outside",
        "unsandboxed",
        "added",
        "compaction_summary",
        "turns",
    ]
    assert list(dumped["turns"][0]) == [
        "note",
        "message",
        "steps",
        "messages",
        "error",
        "duration",
        "model",
        "tokens",
        "truncated",
        "changes",
        "attached",
        "included",
        "context",
    ]
    assert dumped["turns"][0]["attached"] == [file] and dumped["turns"][0]["steps"][0]["attached"] == [file]
    assert harness.saved_sessions.Session.parse(dumped) == parsed


def test_sessions_are_found_by_folder(saved_sessions):
    sessions = harness.saved_sessions.SavedSessions()
    here = sessions.make_path("/a")
    sessions.save_session(here, harness.saved_sessions.Session("/a", "Here"), pin=True)
    sessions.save_session(sessions.make_path("/b"), harness.saved_sessions.Session("/b", "There"))
    rows = sessions.find_sessions("/a", current=PySide6.QtCore.QUrl.fromLocalFile(str(here)).toString())
    assert [(row["text"], row["current"]) for row in rows] == [("Here", True)]
    assert harness.saved_sessions.SavedSessions().is_pinned(here)


# A workspace's sessions can all be deleted except the pinned ones, as chats can, each with its scratchpad. The
# workspace's folder goes once it's empty. A session on another machine is found by the target its tab opens.
def test_sessions_are_deleted_with_their_scratchpads(saved_sessions):
    sessions = harness.saved_sessions.SavedSessions()
    named = {}
    for name, workspace in [("Kept", "/a"), ("Gone", "/a"), ("Other", "/b")]:
        named[name] = sessions.make_path(workspace)
        sessions.save_session(named[name], harness.saved_sessions.Session(workspace, name), pin=name == "Kept")
        harness.saved_sessions.get_scratchpad(named[name]).mkdir(parents=True)
    rows = sessions.find_sessions("/a")
    assert [row["text"] for row in rows] == ["Kept", "Gone", "Delete all but the pinned"]
    assert rows[-1]["action"] == "delete_all" and rows[-1]["workspace"] == "/a"
    deleted = []
    sessions.deleted_by_user.connect(deleted.append)
    sessions.act("delete_all", "/a")
    assert deleted == [PySide6.QtCore.QUrl.fromLocalFile(str(named["Gone"])).toString()]
    assert [row["text"] for row in sessions.find_sessions("/a")] == ["Kept"]
    assert not harness.saved_sessions.get_scratchpad(named["Gone"]).exists()
    assert harness.saved_sessions.get_scratchpad(named["Kept"]).exists() and named["Other"].exists()
    # A session deleted because nothing is left in it, rather than by the user, keeps its folder.
    sessions.delete(named["Other"])
    assert harness.saved_sessions.get_scratchpad(named["Other"]).exists()
    target = PySide6.QtCore.QUrl.fromLocalFile(str(named["Kept"])).toString()
    sessions.act("unpin", target)
    sessions.act("delete", target)
    assert not harness.saved_sessions.get_workspace_folder("/a").exists()
    key = shell.ssh.make_target(["me@box"], "/home/me/my proj")
    sessions.save_session(sessions.make_path(key), harness.saved_sessions.Session(key, "Remote"))
    assert [row["text"] for row in sessions.find_saved_in(PySide6.QtCore.QUrl(key), "")] == ["Remote", "Delete all"]


# A session's folder stays whether or not the session was saved, and so do the workspace's memories.
def test_starting_deletes_nothing(saved_sessions):
    folder = harness.saved_sessions.FOLDER / "workspace"
    left = folder / "sessions" / "left"
    (left / "scratch").mkdir(parents=True)
    (left / "pending" / "tmp").mkdir(parents=True)
    (folder / "memories").mkdir()
    harness.saved_sessions.SavedSessions()
    assert (left / "scratch").exists() and (left / "pending" / "tmp").exists() and (folder / "memories").exists()


def test_open_tabs_are_kept_by_folder(saved_sessions, tmp_path):
    here, there, gone = (str(tmp_path / name) for name in ("here.json", "there.json", "gone.json"))
    for path in (here, there):
        pathlib.Path(path).write_text("{}")
    other = harness.saved_sessions.SavedSessions()
    other.visit("/b")
    other.keep_tabs({"/b": [there]})
    sessions = harness.saved_sessions.SavedSessions()
    sessions.visit("/a")
    sessions.keep_tabs({"/a": [here, gone]})
    assert harness.saved_sessions.find_reopened("/a") == [PySide6.QtCore.QUrl.fromLocalFile(here)]
    # Once a folder's tabs are closed, it reopens none. Another window's kept tabs are untouched.
    sessions.keep_tabs({})
    assert harness.saved_sessions.find_reopened("/a") == []
    assert harness.saved_sessions.find_reopened("/b") == [PySide6.QtCore.QUrl.fromLocalFile(there)]
