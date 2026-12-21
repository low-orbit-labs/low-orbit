from pathlib import Path
from PySide6.QtCore import QUrl
from chat.chats import ChatTurn, SavedChats
from gui.auto_delete_switch import AutoDeleteSwitch
from gui.dialogues import Attachment, Dialogue, WebSearch
from harness.recent_workspaces import RecentWorkspaces
from harness.sessions import MessageStep, SessionTurn, TextStep
from harness.workspace import Workspace

import dataclasses
import json
import os
import time

import fakes
import gui.dialogues
import harness.recent_workspaces
import harness.sessions
import harness.workspace
import shell.ssh


def make_chat(name, attachment=None):
    turn = ChatTurn(f"About {name}", "Sure.", attached=[attachment] if attachment else [])
    return Dialogue(name, turns=[turn])


def test_chats_save_pin_find_and_delete(qtbot, tmp_path):
    chats = SavedChats(tmp_path, fakes.Settings({}))
    assert [row["text"] for row in chats.find_dialogues("")] == ["No chats are saved yet."]
    data = b"hello"
    first = chats.make_dialogue_folder() / gui.dialogues.TURNS_FILE
    attachment = gui.dialogues.keep_attachment(first.parent, "a.txt", "text/plain", data)
    file_name = attachment.file_name
    chats.save(first, make_chat("First", attachment))
    second = chats.make_dialogue_folder() / gui.dialogues.TURNS_FILE
    chats.save(second, make_chat("Second"))
    assert first.parent.parent == tmp_path and first.name == "turns.json"
    assert (first.parent / "attachments" / file_name).read_bytes() == data
    assert chats.load(first) == make_chat("First", attachment)
    target = QUrl.fromLocalFile(str(first)).toString()
    # Pinning changes only the chat's settings, so its turns' file keeps its modified time.
    changed = first.stat().st_mtime_ns
    chats.click_row_button("pin", target)
    assert gui.dialogues.is_pinned(first) and "pinned = true" in (first.parent / "settings.toml").read_text()
    assert first.stat().st_mtime_ns == changed
    rows = chats.find_dialogues("")
    assert [row["text"] for row in rows] == ["First", "Second", "Delete all"]
    assert rows[0]["icon_button"]["name"] == "unpin" and [button["name"] for button in rows[1]["buttons"]] == [
        "pin",
        "delete",
    ]
    assert [row["text"] for row in chats.find_dialogues("about second")] == ["Second"]
    assert [row["text"] for row in chats.find_dialogues("A.TXT")] == ["First"]
    # A new SavedChats reads the pin and the attachment back from disk.
    again = SavedChats(tmp_path, fakes.Settings({}))
    saved = Attachment("a.txt", "text/plain", file_name)
    assert again.rows[0]["icon_button"]["name"] == "unpin"
    assert gui.dialogues.read_files(first.parent, [saved])[0]["data"] == data
    with qtbot.waitSignal(chats.deleted_by_user):
        chats.delete_all()
    assert not second.parent.exists() and first.exists()
    chats.click_row_button("delete", target)
    assert not first.parent.exists()
    # A list deletes only the chats in its folder, not a file opened from elsewhere.
    loose = tmp_path / "loose.json"
    chats.save(loose, make_chat("Loose"))
    chats.click_row_button("delete", QUrl.fromLocalFile(str(loose)).toString())
    assert loose.exists()


# A chat is kept as files: its turns, those its summary covers marked, its name, its summary and its tokens. Each is
# written only when it changes, and only a change to the turns moves the chat up the list. Its settings.toml is its
# tab's to write.
def test_a_chat_is_kept_as_files(tmp_path):
    chats = SavedChats(tmp_path, fakes.Settings({}))
    path = chats.make_dialogue_folder() / gui.dialogues.TURNS_FILE
    saved = Dialogue(
        "Files",
        turns=[ChatTurn("One", "1"), ChatTurn("Two", "2")],
        num_tokens=12,
        compaction_summary="One was asked.",
        summary_cutoff=1,
    )
    chats.save(path, saved)
    names = ["compaction_summary.txt", "name.txt", "tokens.txt", "turns.json"]
    assert sorted(file.name for file in path.parent.iterdir()) == names
    assert [turn.get("compacted") for turn in json.loads(path.read_text())] == [True, None]
    assert (path.parent / "name.txt").read_text() == "Files" and (path.parent / "tokens.txt").read_text() == "12"
    assert chats.load(path) == saved
    other = chats.make_dialogue_folder() / gui.dialogues.TURNS_FILE
    chats.save(other, make_chat("Other"))
    changed = path.stat().st_mtime_ns
    chats.save(path, dataclasses.replace(saved, name="Renamed"))
    assert path.stat().st_mtime_ns == changed and chats.paths == [other, path] and chats.load(path).name == "Renamed"
    chats.save(path, dataclasses.replace(saved, compaction_summary=None, summary_cutoff=0))
    assert chats.paths == [path, other] and not (path.parent / "compaction_summary.txt").exists()


# A chat's files may have been changed by hand: what isn't as expected in its turns is left out.
def test_a_chat_is_parsed_without_what_isnt_as_expected(tmp_path):
    file_name = "0" * 64 + ".txt"
    attachment = {"name": "a.txt", "mime_type": "text/plain", "file_name": file_name}
    outside = {"name": "c.txt", "mime_type": "text/plain", "file_name": "../c.txt"}
    first = {
        "compacted": True,
        "message": "Hi",
        "num_tokens": 3,
        "web_searches": 2,
        "attached": [attachment, outside, {"name": "b.txt"}, 7],
    }
    second = {"message": "Look", "web_searches": [{"query": "q", "at": 0}, {"query": "r"}, 7], "new": 1}
    path = tmp_path / "changed" / "turns.json"
    path.parent.mkdir()
    path.write_text(json.dumps([first, "junk", second]))
    (path.parent / "name.txt").write_text("Changed\n")
    (path.parent / "compaction_summary.txt").write_text("So far")
    (path.parent / "tokens.txt").write_text("many")
    chats = SavedChats(tmp_path, fakes.Settings({}))
    parsed = chats.load(path)
    kept = [
        ChatTurn("Hi", num_tokens=3, attached=[Attachment("a.txt", "text/plain", file_name)]),
        ChatTurn("Look", web_searches=[WebSearch("q", 0)]),
    ]
    assert parsed == Dialogue(
        "Changed",
        compaction_summary="So far",
        summary_cutoff=1,
        turns=kept,
    )
    # Saved again, it reads back the same.
    chats.save(path, parsed)
    assert chats.load(path) == parsed


# A session's turn may have been changed by hand: a file that isn't as expected is left out. What's saved again has
# the keys a session's turns have.
def test_a_session_turn_is_parsed_without_what_isnt_as_expected():
    file = {"name": "a.txt", "mime_type": "text/plain", "file_name": "0" * 64 + ".txt"}
    told = {"kind": "message", "text": "More", "attached": [file, 3], "included": [{"name": "b"}], "user": True}
    turn = {"message": "Hi", "num_tokens": 3, "attached": [file, {"name": "b.txt"}], "steps": [told], "new": 1}
    parsed = SessionTurn.parse(turn)
    kept = Attachment("a.txt", "text/plain", "0" * 64 + ".txt")
    step = MessageStep("More", [kept], [], True)
    assert parsed == SessionTurn(message="Hi", num_tokens=3, attached=[kept], steps=[step])
    dumped = dataclasses.asdict(parsed)
    assert list(dumped) == [
        "note",
        "message",
        "steps",
        "messages",
        "error",
        "duration",
        "num_tokens",
        "truncated",
        "changes",
        "attached",
        "included",
        "context",
    ]
    assert dumped["attached"] == [file] and dumped["steps"][0]["attached"] == [file]
    assert SessionTurn.parse(dumped) == parsed


# A session's attachments are kept as files in its folder, those of a message sent while the agent worked included. A
# fork gets copies of the ones it has.
def test_a_sessions_attachments_are_kept_as_files(saved_sessions):
    sessions = Workspace("/a", fakes.Settings({})).sessions
    path = sessions.make_dialogue_folder() / gui.dialogues.TURNS_FILE
    asked = gui.dialogues.keep_attachment(path.parent, "a.txt", "text/plain", b"asked")
    told = gui.dialogues.keep_attachment(path.parent, "b.txt", "text/plain", b"told")
    step = MessageStep("More", [], [told], True)
    turn = SessionTurn(message="Hi", attached=[asked], steps=[step])
    sessions.save(path, Dialogue("Files", turns=[turn]))
    # A new SavedSessions reads the session back, and its attachments come from their files.
    loaded = Workspace("/a", fakes.Settings({})).sessions.load(path)
    assert loaded == Dialogue("Files", turns=[turn])
    files = gui.dialogues.read_files(path.parent, loaded.attachments)
    assert [file["data"] for file in files] == [b"asked", b"told"]
    fork = sessions.make_dialogue_folder() / gui.dialogues.TURNS_FILE
    gui.dialogues.copy_attachments(path.parent, fork.parent, [asked])
    assert [file.name for file in (fork.parent / "attachments").iterdir()] == [asked.file_name]


def test_sessions_are_found_by_workspace(saved_sessions):
    sessions = Workspace("/a", fakes.Settings({})).sessions
    here = sessions.make_dialogue_folder() / gui.dialogues.TURNS_FILE
    sessions.save(here, Dialogue("Here"))
    sessions.click_row_button("pin", QUrl.fromLocalFile(str(here)).toString())
    others = Workspace("/b", fakes.Settings({})).sessions
    others.save(others.make_dialogue_folder() / gui.dialogues.TURNS_FILE, Dialogue("There"))
    rows = sessions.find_dialogues(current=QUrl.fromLocalFile(str(here)).toString())
    assert [(row["text"], row["current"]) for row in rows] == [("Here", True)]
    assert gui.dialogues.is_pinned(here)
    assert harness.workspace.read_workspace(here) == "/a"
    # Of two workspaces whose paths give their folders the same name, the one opened first keeps the name, even before
    # it saves a session, and the other gets a number after it.
    spaced = Workspace("/a b", fakes.Settings({}))
    dashed = Workspace("/a-b", fakes.Settings({}))
    assert [spaced.folder.name, dashed.folder.name] == ["a-b", "a-b-2"]
    spaced.sessions.save(spaced.sessions.make_dialogue_folder() / gui.dialogues.TURNS_FILE, Dialogue("Spaced"))
    assert Workspace("/a b", fakes.Settings({})).sessions.paths == spaced.sessions.paths and not dashed.sessions.paths


# A workspace's sessions can all be deleted except the pinned ones, as chats can, each with its folder, even one that
# holds a folder that can't be read, as an overlay leaves. A session on another machine is found by the target its tab
# opens.
def test_sessions_are_deleted_with_their_scratchpads(saved_sessions):
    sessions, others = Workspace("/a", fakes.Settings({})).sessions, Workspace("/b", fakes.Settings({})).sessions
    named = {}
    for name, store in [("Kept", sessions), ("Gone", sessions), ("Other", others)]:
        named[name] = store.make_dialogue_folder() / gui.dialogues.TURNS_FILE
        store.save(named[name], Dialogue(name))
        (named[name].parent / harness.sessions.SCRATCH_FOLDER).mkdir(parents=True)
    sessions.click_row_button("pin", QUrl.fromLocalFile(str(named["Kept"])).toString())
    (named["Gone"].parent / "pending" / "work").mkdir(parents=True, mode=0)
    rows = sessions.find_dialogues()
    assert [row["text"] for row in rows] == ["Kept", "Gone", "Delete all"]
    assert rows[-1]["action"] == "delete_all"
    deleted = []
    sessions.deleted_by_user.connect(deleted.append)
    sessions.delete_all()
    assert deleted == [QUrl.fromLocalFile(str(named["Gone"])).toString()]
    assert [row["text"] for row in sessions.find_dialogues()] == ["Kept"]
    assert not named["Gone"].parent.exists()
    assert (named["Kept"].parent / harness.sessions.SCRATCH_FOLDER).exists() and named["Other"].exists()
    target = QUrl.fromLocalFile(str(named["Kept"])).toString()
    sessions.click_row_button("unpin", target)
    sessions.click_row_button("delete", target)
    assert not named["Kept"].parent.exists()
    key = shell.ssh.make_target(["me@box"], "/home/me/my proj")
    remote = Workspace(key, fakes.Settings({})).sessions
    remote.save(remote.make_dialogue_folder() / gui.dialogues.TURNS_FILE, Dialogue("Remote"))
    found = RecentWorkspaces(fakes.Settings({})).get_sessions_at(QUrl(key))
    assert [row["text"] for row in found.find_dialogues()] == ["Remote", "Delete all"]


# A session is found by its name, what the user and the agent said and its files' names, but not by the harness's
# notes. A search that finds none, and a list with none saved, has a note that says so.
def test_sessions_are_found_by_what_was_said(saved_sessions):
    sessions = Workspace("/a", fakes.Settings({})).sessions
    assert [row["text"] for row in sessions.find_dialogues()] == ["No sessions are saved here yet."]
    plan = Attachment("plan.txt", "text/plain", "0" * 64 + ".txt")
    steps = [TextStep("The tests pass."), MessageStep("Also the docs", user=True), MessageStep("Command ended")]
    said = SessionTurn(message="Fix the build", steps=steps, attached=[plan])
    note = SessionTurn(note=True, message="The background command failed.")
    sessions.save(sessions.make_dialogue_folder() / gui.dialogues.TURNS_FILE, Dialogue("Work", turns=[said, note]))
    found = ["fix build", "TESTS pass", "docs", "plan.txt", "work"]
    assert [[row["text"] for row in sessions.find_dialogues(words)] for words in found] == [["Work"]] * len(found)
    for words in ("background", "command ended"):
        assert [row["text"] for row in sessions.find_dialogues(words)] == ["No sessions match."]


# With the setting on, the chats and sessions left unchanged for 30 days are deleted with their folders as they're
# read, except the pinned ones. With it off, as it is by default, they're kept.
def test_old_dialogues_are_deleted_with_the_setting_on(saved_sessions, tmp_path):
    chats = SavedChats(tmp_path / "chats", fakes.Settings({}))
    old, pinned, new = (chats.make_dialogue_folder() / gui.dialogues.TURNS_FILE for _ in range(3))
    for path in (old, pinned, new):
        chats.save(path, make_chat(path.parent.name))
    chats.click_row_button("pin", QUrl.fromLocalFile(str(pinned)).toString())
    sessions = Workspace("/a", fakes.Settings({})).sessions
    old_session = sessions.make_dialogue_folder() / gui.dialogues.TURNS_FILE
    sessions.save(old_session, Dialogue("Old"))
    (old_session.parent / harness.sessions.SCRATCH_FOLDER).mkdir()
    month_ago = time.time() - 31 * 24 * 60 * 60
    for path in (old, pinned, old_session):
        os.utime(path, (month_ago, month_ago))
    assert len(SavedChats(tmp_path / "chats", fakes.Settings({})).paths) == 3
    assert Workspace("/a", fakes.Settings({})).sessions.paths == [old_session]
    deleting = fakes.Settings({"general.auto_delete": True})
    assert SavedChats(tmp_path / "chats", deleting).paths == [pinned, new] and not old.parent.exists()
    assert Workspace("/a", deleting).sessions.paths == [] and not old_session.parent.exists()


# The Settings page's switch for deleting old dialogues writes the setting in the app's own table.
def test_auto_delete_is_switched_in_the_apps_settings(qtbot, tmp_path):
    switch = AutoDeleteSwitch(fakes.Settings({}).override_with(tmp_path / "settings.toml"))
    assert not switch.enabled
    with qtbot.waitSignal(switch.enabled_changed):
        switch.set_enabled(True)
    assert switch.enabled and "[test.general]\nauto_delete = true" in (tmp_path / "settings.toml").read_text()


# A session's folder stays whether or not the session was saved, and so do the workspace's memories.
def test_starting_deletes_nothing(saved_sessions):
    folder = Workspace("/workspace", fakes.Settings({})).folder
    left = folder / "sessions" / "left"
    (left / "scratch").mkdir(parents=True)
    (left / "pending" / "tmp").mkdir(parents=True)
    (folder / "memories").mkdir()
    Workspace("/workspace", fakes.Settings({}))
    assert (left / "scratch").exists() and (left / "pending" / "tmp").exists() and (folder / "memories").exists()


# Two windows' visits are both kept, since each reads the recent folders again before adding its own.
def test_recent_folders_are_kept_across_windows(saved_sessions):
    first, second = RecentWorkspaces(fakes.Settings({})), RecentWorkspaces(fakes.Settings({}))
    first.visit("/a")
    second.visit("/b")
    assert harness.recent_workspaces.read_recent_folders() == ["/b", "/a"]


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
