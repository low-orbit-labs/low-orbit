from pathlib import Path
from PySide6.QtCore import QUrl
from ai.picked_backend import PickedModel
from chat.saved_chats import Chat, SavedChats
from gui.markdown import WebSearch
from gui.saved_dialogues import Attachment, DialogueFiles
from harness.recent_workspaces import RecentWorkspaces
from harness.saved_sessions import MessageStep, SavedSessions, Session

import dataclasses
import json
import os
import time

import fakes

import chat.saved_chats
import gui.saved_dialogues
import harness.recent_workspaces
import harness.saved_sessions
import shell.ssh


def make_chat(name, attachment=None):
    turn = chat.saved_chats.Turn(f"About {name}", "Sure.", attachments=[attachment] if attachment else [])
    return Chat(name, turns=[turn])


def test_chats_save_pin_find_and_delete(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(chat.saved_chats, "FOLDER", tmp_path)
    chats = SavedChats(fakes.Settings({}))
    data = b"hello"
    first = chats.make_path()
    attachment = gui.saved_dialogues.keep_attachment(first.parent, "a.txt", "text/plain", data)
    file_name = attachment.file_name
    chats.save_chat(first, make_chat("First", attachment))
    second = chats.make_path()
    chats.save_chat(second, make_chat("Second"))
    assert first.parent.parent == tmp_path and first.name == "turns.json"
    assert (first.parent / "attachments" / file_name).read_bytes() == data
    assert chats.load_chat(first) == make_chat("First", attachment)
    target = QUrl.fromLocalFile(str(first)).toString()
    # Pinning changes only the chat's settings, so its turns' file keeps its modified time.
    changed = first.stat().st_mtime_ns
    chats.act("pin", target)
    assert chats.is_pinned(first) and "pinned = true" in (first.parent / "settings.toml").read_text()
    assert first.stat().st_mtime_ns == changed
    rows = chats.find_chats("")
    assert [row["text"] for row in rows] == ["First", "Second", "Delete all"]
    assert rows[0]["icon_button"]["name"] == "unpin" and [button["name"] for button in rows[1]["buttons"]] == [
        "pin",
        "delete",
    ]
    assert [row["text"] for row in chats.find_chats("about second")] == ["Second"]
    assert [row["text"] for row in chats.find_chats("A.TXT")] == ["First"]
    # A new SavedChats reads the pin and the attachment back from disk.
    again = SavedChats(fakes.Settings({}))
    saved = Attachment("a.txt", "text/plain", file_name)
    assert again.is_pinned(first) and gui.saved_dialogues.read_files(first.parent, [saved])[0]["data"] == data
    with qtbot.waitSignal(chats.deleted_by_user):
        chats.delete_all()
    assert not second.parent.exists() and first.exists()
    chats.act("delete", target)
    assert not first.parent.exists()
    # A chat that isn't in a folder of its own, like one opened from elsewhere, is deleted with only its files.
    loose = tmp_path / "loose.json"
    chats.save_chat(loose, make_chat("Loose"))
    chats.act("delete", QUrl.fromLocalFile(str(loose)).toString())
    assert not loose.exists() and not (tmp_path / "name.txt").exists() and tmp_path.exists()


# A chat is kept as files: its turns, those its summary covers marked, its name, its settings with only what was picked
# and the assistant's under [ai], its summary and its tokens. Each is written only when it changes, and only a change to
# the turns moves the chat up the list.
def test_a_chat_is_kept_as_files(tmp_path, monkeypatch):
    monkeypatch.setattr(chat.saved_chats, "FOLDER", tmp_path)
    chats = SavedChats(fakes.Settings({}))
    path = chats.make_path()
    saved = Chat(
        "Files",
        turns=[chat.saved_chats.Turn("One", "1"), chat.saved_chats.Turn("Two", "2")],
        picked_model=PickedModel("anthropic", "big", "high"),
        picked_assistant=PickedModel(model="small"),
        num_tokens=12,
        search_is_allowed=True,
        compaction_summary="One was asked.",
        summary_cutoff=1,
    )
    chats.save_chat(path, saved)
    names = ["compaction_summary.txt", "name.txt", "settings.toml", "tokens.txt", "turns.json"]
    assert sorted(file.name for file in path.parent.iterdir()) == names
    assert [turn.get("compacted") for turn in json.loads(path.read_text())] == [True, None]
    settings = (
        '[ai]\nprovider = "anthropic"\nmodel = "big"\neffort = "high"\nsearch = true\nassistant.model = "small"\n'
    )
    assert (path.parent / "settings.toml").read_text() == settings
    assert (path.parent / "name.txt").read_text() == "Files" and (path.parent / "tokens.txt").read_text() == "12"
    assert chats.load_chat(path) == saved
    other = chats.make_path()
    chats.save_chat(other, make_chat("Other"))
    changed = path.stat().st_mtime_ns
    chats.save_chat(path, dataclasses.replace(saved, name="Renamed", search_is_allowed=False))
    assert path.stat().st_mtime_ns == changed and chats.paths == [other, path] and chats.get_name(path) == "Renamed"
    chats.save_chat(path, dataclasses.replace(saved, compaction_summary=None, summary_cutoff=0))
    assert chats.paths == [path, other] and not (path.parent / "compaction_summary.txt").exists()


# A chat's files may have been changed by hand: what isn't as expected in its turns or its settings is left out.
def test_a_chat_is_parsed_without_what_isnt_as_expected(tmp_path, monkeypatch):
    monkeypatch.setattr(chat.saved_chats, "FOLDER", tmp_path)
    file_name = "0" * 64 + ".txt"
    attachment = {"name": "a.txt", "mime_type": "text/plain", "file_name": file_name}
    outside = {"name": "c.txt", "mime_type": "text/plain", "file_name": "../c.txt"}
    first = {
        "compacted": True,
        "message": "Hi",
        "num_tokens": 3,
        "web_searches": 2,
        "attachments": [attachment, outside, {"name": "b.txt"}, 7],
    }
    second = {"message": "Look", "web_searches": [{"query": "q", "at": 0}, {"query": "r"}, 7], "new": 1}
    path = tmp_path / "changed" / "turns.json"
    path.parent.mkdir()
    path.write_text(json.dumps([first, "junk", second]))
    (path.parent / "name.txt").write_text("Changed\n")
    (path.parent / "settings.toml").write_text('[ai]\nmodel = "m"\neffort = 7\nnew = 1\nsearch = false\n')
    (path.parent / "compaction_summary.txt").write_text("So far")
    (path.parent / "tokens.txt").write_text("many")
    parsed = SavedChats(fakes.Settings({})).load_chat(path)
    kept = [
        chat.saved_chats.Turn("Hi", num_tokens=3, attachments=[Attachment("a.txt", "text/plain", file_name)]),
        chat.saved_chats.Turn("Look", web_searches=[WebSearch("q", 0)]),
    ]
    assert parsed == Chat(
        "Changed",
        picked_model=PickedModel(model="m"),
        search_is_allowed=False,
        compaction_summary="So far",
        summary_cutoff=1,
        turns=kept,
    )
    assert Chat.parse(parsed.dump()) == parsed


# A session's files may have been changed by hand: a turn, a file or a setting that isn't as expected is left out.
# What's saved again has the keys a session's files have.
def test_a_session_is_parsed_without_what_isnt_as_expected():
    file = {"name": "a.txt", "mime_type": "text/plain", "file_name": "0" * 64 + ".txt"}
    told = {"kind": "message", "text": "More", "attached": [file, 3], "included": [{"name": "b"}], "user": True}
    turn = {"message": "Hi", "num_tokens": 3, "attached": [file, {"name": "b.txt"}], "steps": [told], "new": 1}
    settings = {"ai": {"search": "yes", "assistant": 7}, "added": ["/b", 7], "outside": 1}
    parsed = Session.parse(DialogueFiles("Changed", [turn, "junk"], settings))
    kept = Attachment("a.txt", "text/plain", "0" * 64 + ".txt")
    step = MessageStep("More", [kept], [], True)
    expected = harness.saved_sessions.Turn(message="Hi", num_tokens=3, attached=[kept], steps=[step])
    assert parsed == Session("Changed", added=["/b"], turns=[expected])
    dumped = parsed.dump()
    assert list(dumped.settings) == ["outside", "unsandboxed", "added", "ai"]
    assert list(dumped.settings["ai"]) == ["provider", "model", "effort", "search", "assistant"]
    assert list(dumped.turns[0]) == [
        "note",
        "message",
        "steps",
        "messages",
        "error",
        "duration",
        "model",
        "num_tokens",
        "truncated",
        "changes",
        "attached",
        "included",
        "context",
    ]
    assert dumped.turns[0]["attached"] == [file] and dumped.turns[0]["steps"][0]["attached"] == [file]
    assert Session.parse(dumped) == parsed


# A session's attachments are kept as files in its folder, those of a message sent while the agent worked included. A
# fork gets copies of the ones it has.
def test_a_sessions_attachments_are_kept_as_files(saved_sessions):
    sessions = SavedSessions("/a", fakes.Settings({}))
    path = sessions.make_path()
    asked = gui.saved_dialogues.keep_attachment(path.parent, "a.txt", "text/plain", b"asked")
    told = gui.saved_dialogues.keep_attachment(path.parent, "b.txt", "text/plain", b"told")
    step = MessageStep("More", [], [told], True)
    turn = harness.saved_sessions.Turn(message="Hi", attached=[asked], steps=[step])
    sessions.save_session(path, Session("Files", turns=[turn]))
    # A new SavedSessions reads the session back, and its attachments come from their files.
    loaded = SavedSessions("/a", fakes.Settings({})).load_session(path)
    assert loaded == Session("Files", turns=[turn])
    files = gui.saved_dialogues.read_files(path.parent, loaded.attachments)
    assert [file["data"] for file in files] == [b"asked", b"told"]
    fork = sessions.make_path()
    gui.saved_dialogues.copy_attachments(path.parent, fork.parent, [asked])
    assert [file.name for file in (fork.parent / "attachments").iterdir()] == [asked.file_name]


def test_sessions_are_found_by_workspace(saved_sessions):
    sessions = SavedSessions("/a", fakes.Settings({}))
    here = sessions.make_path()
    sessions.save_session(here, Session("Here"), pin=True)
    others = SavedSessions("/b", fakes.Settings({}))
    others.save_session(others.make_path(), Session("There"))
    rows = sessions.find_sessions(current=QUrl.fromLocalFile(str(here)).toString())
    assert [(row["text"], row["current"]) for row in rows] == [("Here", True)]
    assert SavedSessions("/a", fakes.Settings({})).is_pinned(here)
    assert harness.saved_sessions.read_workspace(here) == "/a"
    # Of two workspaces whose paths give their folders the same name, the one that saves a session first keeps the
    # name, and the other gets a number after it.
    spaced = SavedSessions("/a b", fakes.Settings({}))
    spaced.save_session(spaced.make_path(), Session("Spaced"))
    dashed = SavedSessions("/a-b", fakes.Settings({}))
    dashed.save_session(dashed.make_path(), Session("Dashed"))
    assert [spaced.folder.parent.name, dashed.folder.parent.name] == ["a-b", "a-b-2"]
    assert SavedSessions("/a b", fakes.Settings({})).paths == spaced.paths and len(dashed.paths) == 1


# A workspace's sessions can all be deleted except the pinned ones, as chats can, each with its folder, even one that
# holds a folder that can't be read, as an overlay leaves. A session on another machine is found by the target its tab
# opens.
def test_sessions_are_deleted_with_their_scratchpads(saved_sessions):
    sessions, others = SavedSessions("/a", fakes.Settings({})), SavedSessions("/b", fakes.Settings({}))
    named = {}
    for name, store in [("Kept", sessions), ("Gone", sessions), ("Other", others)]:
        named[name] = store.make_path()
        store.save_session(named[name], Session(name), pin=name == "Kept")
        harness.saved_sessions.get_scratchpad(named[name]).mkdir(parents=True)
    (named["Gone"].parent / "pending" / "work").mkdir(parents=True, mode=0)
    rows = sessions.find_sessions()
    assert [row["text"] for row in rows] == ["Kept", "Gone", "Delete all"]
    assert rows[-1]["action"] == "delete_all"
    deleted = []
    sessions.deleted_by_user.connect(deleted.append)
    sessions.delete_all()
    assert deleted == [QUrl.fromLocalFile(str(named["Gone"])).toString()]
    assert [row["text"] for row in sessions.find_sessions()] == ["Kept"]
    assert not named["Gone"].parent.exists()
    assert harness.saved_sessions.get_scratchpad(named["Kept"]).exists() and named["Other"].exists()
    target = QUrl.fromLocalFile(str(named["Kept"])).toString()
    sessions.act("unpin", target)
    sessions.act("delete", target)
    assert not named["Kept"].parent.exists()
    key = shell.ssh.make_target(["me@box"], "/home/me/my proj")
    remote = SavedSessions(key, fakes.Settings({}))
    remote.save_session(remote.make_path(), Session("Remote"))
    found = RecentWorkspaces(fakes.Settings({})).get_sessions_at(QUrl(key))
    assert [row["text"] for row in found.find_sessions()] == ["Remote", "Delete all"]


# With the setting on, the chats and sessions left unchanged for 30 days are deleted with their folders as they're
# read, except the pinned ones. With it off, as it is by default, they're kept.
def test_old_dialogues_are_deleted_with_the_setting_on(saved_sessions, tmp_path, monkeypatch):
    monkeypatch.setattr(chat.saved_chats, "FOLDER", tmp_path / "chats")
    chats = SavedChats(fakes.Settings({}))
    old, pinned, new = (chats.make_path() for _ in range(3))
    for path in (old, pinned, new):
        chats.save_chat(path, make_chat(path.parent.name), pin=path == pinned)
    sessions = SavedSessions("/a", fakes.Settings({}))
    old_session = sessions.make_path()
    sessions.save_session(old_session, Session("Old"))
    (old_session.parent / "scratch").mkdir()
    month_ago = time.time() - 31 * 24 * 60 * 60
    for path in (old, pinned, old_session):
        os.utime(path, (month_ago, month_ago))
    assert len(SavedChats(fakes.Settings({})).paths) == 3
    assert SavedSessions("/a", fakes.Settings({})).paths == [old_session]
    deleting = fakes.Settings({"auto_delete": True})
    assert SavedChats(deleting).paths == [pinned, new] and not old.parent.exists()
    assert SavedSessions("/a", deleting).paths == [] and not old_session.parent.exists()


# A session's folder stays whether or not the session was saved, and so do the workspace's memories.
def test_starting_deletes_nothing(saved_sessions):
    folder = harness.saved_sessions.get_workspace_folder("/workspace")
    left = folder / "sessions" / "left"
    (left / "scratch").mkdir(parents=True)
    (left / "pending" / "tmp").mkdir(parents=True)
    (folder / "memories").mkdir()
    SavedSessions("/workspace", fakes.Settings({}))
    assert (left / "scratch").exists() and (left / "pending" / "tmp").exists() and (folder / "memories").exists()


def test_open_tabs_are_kept_by_folder(saved_sessions, tmp_path):
    here, there, gone = (str(tmp_path / name) for name in ("here.json", "there.json", "gone.json"))
    for path in (here, there):
        Path(path).write_text("{}")
    other = RecentWorkspaces(fakes.Settings({}))
    other.visit("/b")
    other.keep_tabs({"/b": [there]})
    recent_workspaces = RecentWorkspaces(fakes.Settings({}))
    recent_workspaces.visit("/a")
    recent_workspaces.keep_tabs({"/a": [here, gone]})
    assert harness.recent_workspaces.find_reopened("/a") == [QUrl.fromLocalFile(here)]
    # Once a folder's tabs are closed, it reopens none. Another window's kept tabs are untouched.
    recent_workspaces.keep_tabs({})
    assert harness.recent_workspaces.find_reopened("/a") == []
    assert harness.recent_workspaces.find_reopened("/b") == [QUrl.fromLocalFile(there)]
