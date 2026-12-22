from pathlib import Path
from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QTextDocument
from fakes import BackendAccounts, Fonts, Theme
from gui.meta_commands import MetacommandError, Metacommands
from gui.sounds import Sounds
from harness.diffs import DiffApps
from harness.recent_workspaces import RecentWorkspaces
from harness.sessions import ToolCallStep
from harness.tab import HarnessTab
from harness.tool_calls import ToolCalls
from harness.workspace import Workspace

import subprocess
import tomllib

import PySide6.QtCore
import pytest

import ai.picked_backend
import fakes
import gui.dialogues
import gui.meta_commands
import gui.settings
import harness.bubblewrap
import harness.conversation
import harness.conversation_view
import harness.message_queue
import harness.pending_changes
import harness.prompts
import harness.review
import harness.sessions
import harness.status_bar
import harness.subagents
import harness.tab
import harness.tool_calls
import harness.transcript
import harness.workspace


def start_session(qtbot, workspace, answers, mode="auto"):
    accounts = BackendAccounts(answers)
    recent_workspaces = RecentWorkspaces(fakes.Settings({}))
    settings = fakes.Settings({"harness.permissions": mode, "ai.checker": "main"})
    session = HarnessTab(recent_workspaces, workspace, None, settings, Theme(), Fonts(), accounts)
    return session, accounts.picked_backend, recent_workspaces.get_workspace(session.key).sessions


# What a saved session's own settings.toml holds.
def read_own_settings(session):
    return tomllib.loads((Path(session.target.toLocalFile()).parent / "settings.toml").read_text())


def get_rows(session):
    blocks = session.blocks
    return [
        {field: blocks.get(row, field) for field in ("command", "status", "command_actions", "output_actions")}
        for row in range(blocks.rowCount())
    ]


needs_bubblewrap = pytest.mark.skipif(
    harness.bubblewrap.find_sandbox_problem() is not None, reason="bubblewrap can't run here"
)


# A block's rich text as plain text.
def make_plain(html):
    document = QTextDocument()
    document.setHtml(html)
    return document.toPlainText()


@needs_bubblewrap
def test_the_agent_writes_and_runs(qtbot, places):
    answers = [
        fakes.make_reply(
            "Let me write it.",
            fakes.make_call(1, "write_file", path="a.txt", content="hello"),
            fakes.make_call(2, "run", command="cat a.txt"),
        ),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, sessions = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=20000) as finished:
        session.send_input("Write a.txt")
    assert finished.args == [0]
    assert (places / "a.txt").read_text() == "hello"
    results = picked_backend.asked[1][-1]["results"]
    assert results[0]["content"] == "Wrote a.txt."
    assert results[1]["content"].startswith("hello") and "(Exit status 0.)" in results[1]["content"]
    # Calls show as lines in the reply. A call's details show only once its line is clicked.
    assert [row["command"] for row in get_rows(session)] == ["Write a.txt", ""]
    shown = make_plain(session.blocks.get(1, "output"))
    assert "Wrote a.txt" in shown and "Ran cat a.txt" in shown and "Let me write it." in shown
    assert "hello" not in shown
    session.click_block_button("details:call_2", 1)
    assert "hello" in session.blocks.get(1, "output")
    assert "Use tabs." in picked_backend.instructions[0] and str(places) in picked_backend.instructions[0]
    path = Path(session.target.toLocalFile())
    saved = sessions.load(path)
    assert harness.workspace.read_workspace(path) == str(places) and len(saved.turns) == 1
    session.close()


def test_ask_mode_waits_to_be_allowed(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path="a.txt", content="hello")),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers, mode="ask")
    with qtbot.waitSignal(session.permission_requested, check_params_cb=lambda asking: asking is session, timeout=5000):
        session.send_input("Write a.txt")
    qtbot.waitUntil(lambda: get_rows(session)[-1]["output_actions"] != [])
    assert not (places / "a.txt").exists()
    row = session.blocks.rowCount() - 1
    assert "+hello" in session.blocks.get(row, "output")
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.click_block_button("deny", row)
    assert not (places / "a.txt").exists()
    assert picked_backend.asked[1][-1]["results"][0]["failed"]


# Each call that waits to be allowed signals permission_requested, including one that follows an allowed call. A call still marked
# as asking that isn't part of the current answer, like one in a saved session, can't be allowed.
def test_each_call_that_asks_needs_you(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path="a.txt", content="a")),
        fakes.make_reply("", fakes.make_call(2, "write_file", path="b.txt", content="b")),
        fakes.make_reply("Done."),
    ]
    session, _, _ = start_session(qtbot, places, answers, mode="ask")
    needed = []
    session.permission_requested.connect(needed.append)
    session.send_input("Write a.txt, then b.txt")
    qtbot.waitUntil(lambda: len(needed) == 1)
    session.click_block_button("approve", session.blocks.rowCount() - 1)
    qtbot.waitUntil(lambda: len(needed) == 2)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.click_block_button("deny", session.blocks.rowCount() - 1)
    assert (places / "a.txt").exists() and not (places / "b.txt").exists()
    denied = next(step for step in session._conversation.turns[0].tool_calls if step.id == "call_2")
    denied.state = "asking"
    session.click_block_button("approve", session.blocks.rowCount() - 1)
    assert not (places / "b.txt").exists()


def test_rewind_can_undo_what_the_agent_changed(qtbot, places):
    (places / "kept.txt").write_text("before")
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(0, "read_file", path="kept.txt"),
            fakes.make_call(1, "edit_file", path="kept.txt", old_text="before", new_text="after"),
            fakes.make_call(2, "write_file", path="made.txt", content="new"),
        ),
        fakes.make_reply("Done."),
    ]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Change things")
    assert (places / "kept.txt").read_text() == "after"
    with qtbot.waitSignal(session.answer_requested) as asked:
        session.run_metacommand("rewind", "")
    question = asked.args[0]
    assert "2 files" in question["text"] and question["other"] == "Keep files"
    with qtbot.waitSignal(session.fill_requested) as filled:
        session.answer(question["name"], "button")
    assert filled.args == ["Change things"]
    assert (places / "kept.txt").read_text() == "before"
    assert not (places / "made.txt").exists()
    assert session.blocks.rowCount() == 0


def test_stopping_gives_the_calls_that_didnt_run(qtbot, places):
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(1, "write_file", path="a.txt", content="x"),
            fakes.make_call(2, "write_file", path="b.txt", content="y"),
        )
    ]
    session, _, _ = start_session(qtbot, places, answers, mode="ask")
    session.send_input("Write two files")
    qtbot.waitUntil(lambda: len(get_rows(session)) == 2 and get_rows(session)[1]["output_actions"] != [])
    session.stop()
    turn = session._conversation.turns[0]
    assert turn.messages[-1]["role"] == "tool"
    assert [result["content"] for result in turn.messages[-1]["results"]] == [harness.conversation.STOPPED] * 2
    assert not session.busy


def test_a_message_about_the_work_is_sent_with_the_results(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path="a.txt", content="x")),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, sessions = start_session(qtbot, places, answers, mode="ask")
    session.picked_assistant_backend.answers.insert(0, fakes.make_reply("now"))
    session.send_input("Write a.txt")
    qtbot.waitUntil(lambda: len(get_rows(session)) == 2 and get_rows(session)[1]["output_actions"] != [])
    session.send_input("Make it say y")
    assert get_rows(session)[2]["status"] == -2
    qtbot.waitUntil(lambda: get_rows(session)[2]["command_actions"] == [])
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.click_block_button("approve", 1)
    assert picked_backend.asked[1][-2]["role"] == "tool"
    sent = f"{harness.prompts.SENT_WHILE_WORKING}\n\nMake it say y"
    assert picked_backend.asked[1][-1] == {"role": "user", "content": sent, "attachments": []}
    assert [(row["command"], row["status"]) for row in get_rows(session)][2:] == [("Make it say y", 0), ("", 0)]
    assert [step.kind for step in session._conversation.turns[0].steps] == ["call", "message", "text"]
    saved = sessions.load(Path(session.target.toLocalFile()))
    assert [message["role"] for message in saved.turns[0].messages] == ["assistant", "tool", "user", "assistant"]
    # A retry folds the message sent while working into the turn's own message.
    picked_backend.answers.append(fakes.make_reply("Again."))
    with qtbot.waitSignal(session.answer_requested) as asked:
        session.run_metacommand("retry", "")
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.answer(asked.args[0]["name"], "other")
    assert picked_backend.asked[2][-1]["content"] == "Write a.txt\n\nMake it say y"
    assert get_rows(session)[0]["command"] == "Write a.txt\n\nMake it say y" and len(get_rows(session)) == 2


def test_outside_mode_reaches_files_outside(qtbot, places):
    notes = places.parent / "notes.txt"
    notes.write_text("old")
    read = fakes.make_call(1, "read_file", path=str(notes))
    answers = [
        fakes.make_reply("", read),
        fakes.make_reply("Can't."),
        fakes.make_reply("", read, fakes.make_call(2, "write_file", path=str(notes), content="new")),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Read the notes")
    assert "/confine" in picked_backend.asked[1][-1]["results"][0]["content"]
    session.run_metacommand("confine", "")
    assert session.outside
    assert any(segment["icon"] == harness.status_bar.OUTSIDE_ICON for segment in session.status.left._segments)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Change the notes")
    # File changes aren't checked, even outside the workspace.
    assert notes.read_text() == "new" and picked_backend.checked == []
    assert harness.prompts.OUTSIDE_INSTRUCTIONS in picked_backend.instructions[2]
    assert read_own_settings(session)["outside"] is True


@needs_bubblewrap
def test_commands_are_checked_in_auto(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "run", command="rm -rf build")),
        fakes.make_reply("Ok."),
        fakes.make_reply("", fakes.make_call(2, "run", command="touch made")),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    picked_backend.checks.append(fakes.make_reply("deny: It deletes the build folder."))
    # A command the checker denies doesn't run. The agent is told why, and the user isn't asked.
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Clean up")
    result = picked_backend.asked[1][-1]["results"][0]
    assert result["failed"] and "It deletes the build folder." in result["content"]
    assert (
        "rm -rf build" in picked_backend.checked[0][-1]["content"]
        and "in the sandbox" in picked_backend.checked[0][-1]["content"]
    )
    # Dangerous mode doesn't check.
    session.set_permissions("dangerous")
    picked_backend.answers.append(fakes.make_reply("Done."))
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("List them")
    assert len(picked_backend.checked) == 1
    session.close()


# The assistant model checks commands unless the Settings page picks the main model. An open tab follows that setting
# when it changes.
@needs_bubblewrap
def test_the_assistant_checks_commands_by_default(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "run", command="touch a")),
        fakes.make_reply("Ok."),
        fakes.make_reply("", fakes.make_call(2, "run", command="touch b")),
        fakes.make_reply("Ok."),
    ]
    accounts = BackendAccounts(answers)
    settings = fakes.Settings({"harness.permissions": "auto"})
    session = HarnessTab(RecentWorkspaces(fakes.Settings({})), places, None, settings, Theme(), Fonts(), accounts)
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("List them")
    assert len(accounts.assistant.checked) == 1 and accounts.picked_backend.checked == []
    settings.values["ai.checker"] = "main"
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("List them again")
    assert len(accounts.assistant.checked) == 1 and len(accounts.picked_backend.checked) == 1
    session.close()


# A command in the scratchpad runs without asking in Ask mode, without being checked in Auto, and in Chat mode too.
@needs_bubblewrap
@pytest.mark.parametrize("mode", ["ask", "auto", "chat"])
def test_scratch_commands_neither_ask_nor_are_checked(qtbot, places, mode):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "run", command="rm -rf build; echo ran", scratch=True)),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers, mode=mode)
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Try it")
    assert picked_backend.asked[1][-1]["results"][0]["content"].startswith("ran")
    assert picked_backend.checked == []
    session.close()


# Commands that only read run in Auto mode without being checked; any that could do more are checked.
@pytest.mark.parametrize(("command", "cleared"), [("ls -la", True), ("rm -rf build", False)])
def test_commands_that_only_read_arent_checked(qtbot, command, cleared):
    ran = []
    calls = ToolCalls(lambda: fakes.PickedBackend([]), "auto", ran.append, lambda step: command, lambda: False)
    step = ToolCallStep("call_1", "run", {"command": command})
    calls.take([step])
    assert ran == ([step] if cleared else []) and (step.state == "checking") != cleared
    calls.stop("Stopped")


# Approving code to run in the user's own shell is turned down even in Dangerous mode.
@pytest.mark.parametrize(
    ("command", "refused"), [("direnv allow", True), ("cd sub && mise trust", True), ("direnv status", False)]
)
def test_commands_that_approve_code_arent_run(qtbot, command, refused):
    ran = []
    calls = ToolCalls(lambda: fakes.PickedBackend([]), "dangerous", ran.append, lambda step: command, lambda: False)
    step = ToolCallStep("call_1", "run", {"command": command})
    calls.take([step])
    assert ran == ([] if refused else [step]) and (step.content == harness.tool_calls.TRUSTING) == refused
    calls.stop("Stopped")


def test_sandbox_can_be_turned_off(qtbot, places):
    answers = [fakes.make_reply("", fakes.make_call(1, "run", command="touch hi")), fakes.make_reply("Ok.")]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    if session._commands.problem:
        with pytest.raises(MetacommandError, match="can't be sandboxed"):
            session.run_metacommand("sandbox", "")
        pytest.skip("the sandbox can't run here, so it can't be turned off")
    session.run_metacommand("sandbox", "")
    assert session.unsandboxed
    assert any(segment["icon"] == harness.status_bar.WARNING_ICON for segment in session.status.left._segments)
    picked_backend.checks.append(fakes.make_reply("deny: It runs outside the sandbox."))
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Say hi")
    assert harness.prompts.UNSANDBOXED_INSTRUCTIONS in picked_backend.instructions[0]
    assert "outside the sandbox, as the user" in picked_backend.checked[0][-1]["content"]
    assert read_own_settings(session)["unsandboxed"] is True
    session.run_metacommand("sandbox", "")
    assert not session.unsandboxed


@needs_bubblewrap
def test_folders_can_be_added(qtbot, places):
    if not harness.pending_changes.is_possible(places, harness.workspace.WORKSPACES_FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    other = places.parent / "other"
    other.mkdir()
    (other / "notes.txt").write_text("old")
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(1, "read_file", path=str(other / "notes.txt")),
            fakes.make_call(2, "write_file", path=str(other / "notes.txt"), content="new"),
            fakes.make_call(3, "run", command=f"echo made > {other}/made.txt"),
        ),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    for given in [str(Path.home()), str(places), "missing"]:
        with pytest.raises(MetacommandError):
            session.run_metacommand("add-dir", given)
    with qtbot.waitSignal(session.pick_folder_requested):
        session.run_metacommand("add-dir", "")
    session.run_metacommand("add-dir", "../other")
    assert session.added == [other.resolve()]
    assert any(segment["icon"] == harness.status_bar.FOLDER_ICON for segment in session.status.left._segments)
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Change the other folder")
    assert str(other.resolve()) in picked_backend.instructions[0]
    assert (other / "notes.txt").read_text() == "new" and (other / "made.txt").read_text() == "made\n"
    assert read_own_settings(session)["added"] == [str(other.resolve())]
    # Changes in the added folder, including those made by commands, are undone like the workspace's.
    with qtbot.waitSignal(session.answer_requested) as asked:
        session.run_metacommand("rewind", "")
    with qtbot.waitSignal(session.fill_requested):
        session.answer(asked.args[0]["name"], "button")
    assert (other / "notes.txt").read_text() == "old" and not (other / "made.txt").exists()
    session.status.click_row_button("remove_folder", session.status.folders[0]["target"])
    assert session.added == []
    session.close()


@needs_bubblewrap
def test_rewind_puts_files_back_exactly(qtbot, places):
    if not harness.pending_changes.is_possible(places, harness.workspace.WORKSPACES_FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    original = b"caf\xe9 au lait\n"
    (places / "latin.txt").write_bytes(original)
    (places / "other.txt").write_bytes(original)
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(1, "read_file", path="latin.txt"),
            fakes.make_call(2, "edit_file", path="latin.txt", old_text="lait", new_text="LAIT"),
            fakes.make_call(3, "run", command="sed -i s/lait/LAIT/ other.txt"),
        ),
        fakes.make_reply("Done."),
    ]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Shout")
    assert (places / "latin.txt").read_bytes() == (places / "other.txt").read_bytes() == b"caf\xe9 au LAIT\n"
    with qtbot.waitSignal(session.answer_requested) as asked:
        session.run_metacommand("rewind", "")
    with qtbot.waitSignal(session.fill_requested):
        session.answer(asked.args[0]["name"], "button")
    assert (places / "latin.txt").read_bytes() == (places / "other.txt").read_bytes() == original
    session.close()


def test_replace_is_undone_like_any_change(qtbot, places):
    (places / "logo.png").write_bytes(b"\x89PNG\0old")
    (places / "new.png").write_bytes(b"\x89PNG\0new")
    swap = fakes.make_call(2, "replace", path="logo.png", source="new.png")
    answers = [fakes.make_reply("", fakes.make_call(1, "read_file", path="logo.png"), swap), fakes.make_reply("Done.")]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Use the new logo")
    assert (places / "logo.png").read_bytes() == b"\x89PNG\0new"
    with qtbot.waitSignal(session.answer_requested) as asked:
        session.run_metacommand("rewind", "")
    with qtbot.waitSignal(session.fill_requested):
        session.answer(asked.args[0]["name"], "button")
    assert (places / "logo.png").read_bytes() == b"\x89PNG\0old"


def test_send_now_overrides_waiting(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path="a.txt", content="x")),
        fakes.make_reply("Done."),
        fakes.make_reply("Second."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers, mode="ask")
    session.picked_assistant_backend.answers[:0] = [fakes.make_reply("wait"), fakes.make_reply("wait")]
    session.send_input("Write a.txt")
    qtbot.waitUntil(lambda: len(get_rows(session)) == 2 and get_rows(session)[1]["output_actions"] != [])
    session.send_input("Use y instead")
    session.send_input("Then list the files")
    qtbot.waitUntil(lambda: [item["send"] for item in session._queue.items] == [False, False])
    assert get_rows(session)[2]["command_actions"] == [harness.message_queue.SEND_NOW_BUTTON]
    session.click_block_button("send", 2)
    assert get_rows(session)[2]["command_actions"] == []
    with qtbot.waitSignals([session.response_finished, session.response_finished], timeout=5000):
        session.click_block_button("approve", 1)
    assert picked_backend.asked[1][-1]["content"] == f"{harness.prompts.SENT_WHILE_WORKING}\n\nUse y instead"
    assert picked_backend.asked[2][-1]["content"] == "Then list the files"
    assert [turn.message for turn in session._conversation.turns] == ["Write a.txt", "Then list the files"]


def test_send_now_key_sends_every_waiting_message(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path="a.txt", content="x")),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers, mode="ask")
    session.picked_assistant_backend.answers[:0] = [fakes.make_reply("wait")]
    session.send_input("Write a.txt")
    qtbot.waitUntil(lambda: len(get_rows(session)) == 2 and get_rows(session)[1]["output_actions"] != [])
    session.send_input("Use y instead")
    session.send_input("Name it b.txt")
    session.send_waiting()
    assert [row["command_actions"] for row in get_rows(session)[2:]] == [[], []]
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.click_block_button("approve", 1)
    sent = [message["content"] for message in picked_backend.asked[1][-2:]]
    assert sent == [f"{harness.prompts.SENT_WHILE_WORKING}\n\n{text}" for text in ("Use y instead", "Name it b.txt")]
    assert [turn.message for turn in session._conversation.turns] == ["Write a.txt"]


def test_btw_asks_aside_while_working_and_idle(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path="a.txt", content="x")),
        fakes.make_reply("It writes a.txt."),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers, mode="ask")
    session.send_input("Write a.txt")
    qtbot.waitUntil(lambda: len(get_rows(session)) == 2 and get_rows(session)[1]["output_actions"] != [])
    with qtbot.waitSignal(session.popup_requested) as opened:
        session.run_metacommand("btw", "What are you writing?")
    assert opened.args == ["btw", ""]
    qtbot.waitUntil(lambda: not session.btw["asking"])
    assert session.btw["answer"] == "It writes a.txt." and "It writes a.txt." in session.btw["text"]
    # The question goes with the agent's own messages and instructions, and the waiting call is reported as running.
    asked = picked_backend.asked[1]
    assert asked[:-2] == picked_backend.asked[0] + [asked[-3]] and asked[-3]["calls"]
    assert asked[-2] == {
        "role": "tool",
        "results": [{"id": "call_1", "name": "write_file", "content": "It's still running.", "failed": False}],
    }
    assert asked[-1] == {"role": "user", "content": f"{harness.prompts.BTW_INSTRUCTIONS}\n\nWhat are you writing?"}
    assert picked_backend.instructions[1] == picked_backend.instructions[0]
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.click_block_button("approve", 1)
    assert all(
        harness.prompts.BTW_INSTRUCTIONS not in str(message.get("content")) for message in picked_backend.asked[2]
    )
    assert len(get_rows(session)) == 2 and len(session._conversation.turns) == 1
    # When the agent is idle, the question follows the whole session.
    picked_backend.answers.append(fakes.make_reply("Yes."))
    session.run_metacommand("btw", "Did it work?")
    qtbot.waitUntil(lambda: not session.btw["asking"])
    assert (picked_backend.asked[3][-2]["role"], picked_backend.asked[3][-2]["content"]) == ("assistant", "Done.")
    assert picked_backend.asked[3][-1]["content"].endswith("Did it work?") and session.btw["answer"] == "Yes."
    assert len(get_rows(session)) == 2 and len(session._conversation.turns) == 1


def test_switching_mode_goes_round(qtbot, places):
    session, _, _ = start_session(qtbot, places, [], mode="ask")
    shown = [(session.mode, session.mode_style)]
    for _ in range(5):
        session.toggle_mode()
        shown.append((session.mode, session.mode_style))
    names = ["Ask", "Chat", "Dangerous", "Auto", "Ask", "Chat"]
    assert [name for name, _ in shown] == names
    assert len({style for _, style in shown}) == len(set(names))


def test_chat_changes_nothing(qtbot, places):
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(1, "read_file", path="AGENTS.md"),
            fakes.make_call(2, "write_file", path="a.txt", content="x"),
        ),
        fakes.make_reply("Ok."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers, mode="chat")
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("What would you change?")
    results = picked_backend.asked[1][-1]["results"]
    assert "Use tabs." in results[0]["content"] and not results[0]["failed"]
    assert results[1]["failed"] and "Chat mode" in results[1]["content"]
    assert not (places / "a.txt").exists()
    assert "Chat mode" in picked_backend.instructions[0]


@needs_bubblewrap
def test_commands_run_outside_the_sandbox_once_its_off(qtbot, places):
    outside = places.parent / "outside.txt"
    outside.write_text("reached")
    command = f"cat {outside}"
    answers = [
        fakes.make_reply("", fakes.make_call(1, "run", command=command)),
        fakes.make_reply("Done."),
        fakes.make_reply("", fakes.make_call(2, "run", command=command)),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers, mode="auto")
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Read it in the sandbox")
    assert "reached" not in picked_backend.asked[1][-1]["results"][0]["content"]
    session.run_metacommand("sandbox", "")
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Read it outside")
    assert picked_backend.asked[3][-1]["results"][0]["content"].startswith("reached")
    session.close()


# The agent is told of its scratchpad. A command there changes nothing else, even with the sandbox off, and what's
# written there isn't counted among the session's changes. The scratchpad outlives the tab and is deleted with the
# session.
@needs_bubblewrap
def test_the_scratchpad_is_the_agents_own(qtbot, places):
    session, picked_backend, sessions = start_session(qtbot, places, [])
    scratch = session._scratch
    command = f"pwd; echo tried > tried.txt; cat try.py; echo changed > {places}/AGENTS.md"
    picked_backend.answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path=f"{scratch}/try.py", content="print(1)")),
        fakes.make_reply("", fakes.make_call(2, "run", command=command, scratch=True)),
        fakes.make_reply("Done."),
    ]
    session.run_metacommand("sandbox", "")
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Try it out")
    result = picked_backend.asked[2][-1]["results"][0]["content"]
    assert result.startswith(f"{scratch}\nprint(1)") and "(Exit status 1.)" in result
    assert (scratch / "tried.txt").read_text() == "tried\n"
    assert (places / "AGENTS.md").read_text() == "Use tabs."
    assert session._conversation.turns[0].changes == {}
    assert str(scratch) in picked_backend.instructions[0]
    path = Path(session.target.toLocalFile())
    assert path.parent / harness.sessions.SCRATCH_FOLDER == scratch
    session.close()
    assert scratch.exists()
    sessions.click_row_button("delete", QUrl.fromLocalFile(str(path)).toString())
    assert not scratch.exists()


# A make_artifact call. fakes.make_call can't build it, since its own name parameter would take the name argument.
def make_artifact_call(number, name, content):
    return {"id": f"call_{number}", "name": "make_artifact", "arguments": {"name": name, "content": content}}


# An artifact is made without asking, even in Chat mode. It opens in the browser, and its line links to it. It isn't
# counted among the session's changes, and it's deleted with the session.
@pytest.mark.parametrize("mode", ["ask", "chat"])
def test_artifacts_open_in_the_browser(qtbot, places, monkeypatch, mode):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    answers = [fakes.make_reply("", make_artifact_call(1, "logos", "<p>one</p>")), fakes.make_reply("Done.")]
    session, picked_backend, sessions = start_session(qtbot, places, answers, mode=mode)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Show me logos")
    page = session._artifacts / "logos.html"
    assert page.read_text() == "<p>one</p>" and opened == [str(page)]
    assert picked_backend.asked[1][-1]["results"][0]["content"] == f"Made {page}, and opened it in the user's browser."
    assert session._conversation.turns[0].changes == {} and str(session._artifacts) in picked_backend.instructions[0]
    assert page.as_uri() in session.blocks.get(1, "output")
    path = Path(session.target.toLocalFile())
    assert path.parent / harness.sessions.ARTIFACTS_FOLDER == session._artifacts
    session.close()
    sessions.click_row_button("delete", QUrl.fromLocalFile(str(path)).toString())
    assert not page.exists()


# Commands, including those in the scratchpad, can write next to an artifact. The file tools can change it without
# reading it first, since the agent made it. A fork gets its own copy, which the fork's line links to.
@needs_bubblewrap
def test_artifacts_are_reached_like_the_scratchpad(qtbot, places, monkeypatch):
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: None)
    session, picked_backend, sessions = start_session(qtbot, places, [])
    page = session._artifacts / "logos.html"
    picked_backend.answers = [
        fakes.make_reply("", make_artifact_call(1, "logos", '<img src="one.svg">')),
        fakes.make_reply("", fakes.make_call(2, "edit_file", path=str(page), old_text="one", new_text="two")),
        fakes.make_reply(
            "", fakes.make_call(3, "run", command=f"echo '<svg/>' > {session._artifacts}/two.svg", scratch=True)
        ),
        fakes.make_reply("", fakes.make_call(4, "run", command=f"echo '<svg/>' > {session._artifacts}/three.svg")),
        fakes.make_reply("Done."),
    ]
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Show me logos")
    assert page.read_text() == '<img src="two.svg">'
    assert (session._artifacts / "two.svg").exists() and (session._artifacts / "three.svg").exists()
    assert session._conversation.turns[0].changes == {}
    with qtbot.waitSignal(session.open_requested) as opened:
        session.click_block_button("fork", 0)
    path = Path(opened.args[0].toLocalFile())
    copy = (path.parent / harness.sessions.ARTIFACTS_FOLDER).resolve() / "logos.html"
    assert copy.read_text() == '<img src="two.svg">'
    calls = sessions.load(path).turns[0].tool_calls
    assert next(step for step in calls if step.name == "make_artifact").artifact == str(copy)
    session.close()


# The memory tools keep memories of the workspace without asking, even in Chat mode, and memories aren't counted among
# the session's changes. A later session is given each memory's first lines, as they were when it started.
@pytest.mark.parametrize("mode", ["ask", "chat"])
def test_the_agent_keeps_memories(qtbot, places, mode):

    # A memory tool's call. fakes.make_call can't build it, since its own name parameter would take the name argument.
    def make_memory_call(number, tool, **arguments):
        return {"id": f"call_{number}", "name": tool, "arguments": arguments}

    memories = Workspace(str(places.resolve()), fakes.Settings({})).memories
    note = "Tabs, not spaces.\nThe user asked for tabs.\nIn every file.\nEven Makefiles."
    session, picked_backend, _ = start_session(qtbot, places, [], mode=mode)
    picked_backend.answers = [
        fakes.make_reply(
            "",
            make_memory_call(1, "memorize", name="tabs", content=note),
            make_memory_call(2, "memorize", name="spare", content="x"),
        ),
        fakes.make_reply("", make_memory_call(3, "recall", query="TABS"), make_memory_call(4, "forget", name="spare")),
        fakes.make_reply("Saved."),
    ]
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Remember that I like tabs")
    assert (memories / "tabs.md").read_text() == note and not (memories / "spare.md").exists()
    assert picked_backend.asked[2][-1]["results"][0]["content"] == (
        "tabs:\nTabs, not spaces.\nThe user asked for tabs.\nIn every file.\n(And 1 more line.)"
    )
    assert session._conversation.turns[0].changes == {}
    assert "There are no memories yet." in picked_backend.instructions[0]
    session.close()
    later, picked_backend, _ = start_session(qtbot, places, [], mode=mode)
    picked_backend.answers = [
        fakes.make_reply(
            "", make_memory_call(1, "remember", name="tabs"), make_memory_call(2, "remember", name="../secrets")
        ),
        fakes.make_reply("Done."),
    ]
    with qtbot.waitSignal(later.response_finished, timeout=20000):
        later.send_input("What do I like?")
    assert (
        "tabs:\nTabs, not spaces." in picked_backend.instructions[0]
        and "Even Makefiles" not in picked_backend.instructions[0]
    )
    results = picked_backend.asked[1][-1]["results"]
    assert results[0]["content"] == note
    assert results[1]["failed"] and "isn't a memory's name" in results[1]["content"]
    later.close()


# A session's pending folder is made in the session's folder once it runs a command, and stays after its tab closes.
@needs_bubblewrap
def test_pending_is_kept_in_the_sessions_folder(qtbot, places):
    if not harness.pending_changes.is_possible(places, harness.workspace.WORKSPACES_FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    answers = [fakes.make_reply("", fakes.make_call(1, "run", command="touch made")), fakes.make_reply("Done.")]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Make it")
    pending = Path(session.target.toLocalFile()).parent / "pending"
    assert (places / "made").exists() and sorted(path.name for path in pending.iterdir()) == ["state", "tmp"]
    session.close()
    assert pending.exists()


# A tab makes nothing in its workspace's folder until the agent works in it, except the file that claims the folder for
# the workspace.
def test_a_tab_makes_nothing_until_it_works(qtbot, places):
    session, _, _ = start_session(qtbot, places, [])
    session.close()
    folder = Workspace(str(places.resolve()), fakes.Settings({})).folder
    assert [file.name for file in folder.iterdir()] == ["workspace.txt"]


# Each workspace has its own folder, named after its path. Its settings.toml overrides the shared settings in its
# sessions. Setting a value there changes only that file.
def test_workspaces_have_their_own_folders_and_settings(qtbot, places, tmp_path):
    assert Workspace("/home/me/Documents/low-orbit", fakes.Settings({})).folder.name == "home-me-Documents-low-orbit"
    folder = Workspace(str(places), fakes.Settings({})).folder
    recent_workspaces = RecentWorkspaces(fakes.Settings({}))
    shared = gui.settings.Settings(tmp_path / "settings.toml", "harness")
    shared.set("harness.permissions", "ask")
    (folder / "settings.toml").write_text('[harness]\npermissions = "chat"\n')
    session = HarnessTab(recent_workspaces, places, None, shared, Theme(), Fonts(), BackendAccounts([]))
    assert session.mode == "Chat"
    own = shared.override_with(folder / "settings.toml")
    own.set("harness.permissions", "auto")
    own.set("ai.checker", "main", own=True)
    assert own.get("harness.permissions") == "auto" and shared.get("harness.permissions") == "ask"
    assert own.get("ai.checker") == "main" and shared.get("ai.checker") is None
    session.close()


# A tab reads its default model from the settings it's given, such as a workspace's overrides of the shared ones.
def test_a_tabs_default_model_follows_its_workspaces_settings(qtbot, tmp_path):
    class Listed(QObject):
        changed = PySide6.QtCore.Signal()

    shared = gui.settings.Settings(tmp_path / "settings.toml", "harness")
    shared.set("ai.model", "shared-model", own=True)
    (tmp_path / "own.toml").write_text('[harness.ai]\nmodel = "own-model"\n')
    accounts = Listed()
    accounts.settings, accounts.models = shared, {}
    main = ai.picked_backend.PickedBackend(accounts, "ai", ("fallback-model", "low"))
    assert ai.picked_backend.PickedBackend(accounts, base=main).model == "shared-model"
    own = shared.override_with(tmp_path / "own.toml")
    assert ai.picked_backend.PickedBackend(accounts, base=main, settings=own).model == "own-model"


def test_diffs_follow_the_theme(qtbot, places):
    (places / "kept.txt").write_text("before")
    edit = fakes.make_call(1, "edit_file", path="kept.txt", old_text="before", new_text="after")
    answers = [fakes.make_reply("", fakes.make_call(0, "read_file", path="kept.txt"), edit), fakes.make_reply("Done.")]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Change it")
    row = 1
    session.click_block_button("details:call_1", row)
    assert "#808080" in session.blocks.get(row, "output") and "+after" in session.blocks.get(row, "output")
    session._theme.get_color = lambda name: QColor("#123456")
    session._theme.changed.emit()
    assert "#123456" in session.blocks.get(row, "output")


def test_messages_include_and_attach_files(qtbot, places, tmp_path):
    outside = tmp_path / "picked.txt"
    outside.write_text("Picked by you.")
    session, picked_backend, _ = start_session(qtbot, places, [fakes.make_reply("Read them.")])
    session.attachments.attach([QUrl.fromLocalFile(str(outside))])
    assert [chip["name"] for chip in session.attachments.chips] == ["picked.txt"]
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Follow @[AGENTS.md]")
    sent = picked_backend.asked[0][-1]
    assert [(file["name"], file["data"]) for file in sent["attachments"]] == [
        ("picked.txt", b"Picked by you."),
        ("AGENTS.md", b"Use tabs."),
    ]
    assert session.attachments.chips == []
    assert [chip["name"] for chip in session.blocks.get(0, "attachments")] == ["picked.txt", "AGENTS.md"]


# Deleting a file from the status bar's list takes it out of the messages, and deletes it unless a message still to be
# sent has it.
def test_attachments_can_be_deleted(qtbot, places, tmp_path):
    outside = tmp_path / "picked.txt"
    outside.write_text("Picked by you.")
    answers = [fakes.make_reply("Read them."), fakes.make_reply("Without them.")]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    session.attachments.attach([QUrl.fromLocalFile(str(outside))])
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Follow @[AGENTS.md]")
    rows = session.status.attachments
    assert [row["text"] for row in rows] == ["picked.txt", "AGENTS.md"]
    folder = session._session_folder / "attachments"
    picked = folder / rows[0]["target"]
    session.attachments.attach([QUrl.fromLocalFile(str(outside))])
    session.status.click_row_button("delete_attachment", rows[0]["target"])
    assert [row["text"] for row in session.status.attachments] == ["AGENTS.md"]
    assert [chip["name"] for chip in session.blocks.get(0, "attachments")] == ["AGENTS.md"]
    assert picked.exists()
    session.attachments.detach(0)
    session.status.click_row_button("delete_attachment", session.status.attachments[0]["target"])
    assert session.status.attachments == [] and list(folder.iterdir()) == [picked]
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Go on")
    assert picked_backend.asked[-1][0]["attachments"] == []


# A file deleted while the agent works on its message isn't sent with the agent's next requests either. A message left
# with neither text nor files says so.
def test_a_file_deleted_mid_turn_isnt_sent_again(qtbot, places, tmp_path):
    outside = tmp_path / "picked.txt"
    outside.write_text("Picked by you.")
    answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path="a.txt", content="a")),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers, mode="ask")
    session.attachments.attach([QUrl.fromLocalFile(str(outside))])
    with qtbot.waitSignal(session.permission_requested, timeout=5000):
        session.send_input("")
    session.status.click_row_button("delete_attachment", session.status.attachments[0]["target"])
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.click_block_button("approve", session.blocks.rowCount() - 1)
    assert picked_backend.asked[-1][0] == {"role": "user", "content": gui.dialogues.NO_FILES, "attachments": []}


def test_a_missing_include_isnt_sent(qtbot, places):
    session, picked_backend, _ = start_session(qtbot, places, [])
    with qtbot.waitSignal(session.fill_requested) as filled:
        session.send_input("Read @[nope.txt]")
    assert filled.args == ["Read @[nope.txt]"]
    assert picked_backend.asked == [] and not session.busy


def test_fork(qtbot, places):
    (places / "kept.txt").write_text("before")
    edit = fakes.make_call(1, "edit_file", path="kept.txt", old_text="before", new_text="after")
    answers = [fakes.make_reply("", fakes.make_call(0, "read_file", path="kept.txt"), edit), fakes.make_reply("Done.")]
    session, _, sessions = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Change it")
    with qtbot.waitSignal(session.open_requested) as opened:
        session.click_block_button("fork", 0)
    path = Path(opened.args[0].toLocalFile())
    fork = sessions.load(path)
    assert fork.name.endswith("(Fork)") and harness.workspace.read_workspace(path) == str(places)
    assert len(fork.turns) == 1 and fork.turns[0].changes == {}


def test_compacting_by_command_and_by_itself(qtbot, places):
    answers = [fakes.make_reply("One.", tokens=200_000), fakes.make_reply("Two."), fakes.make_reply("Three.")]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("First")
    # The first request filled most of the context, so the next message waits for the session to be compacted.
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Second")
    assert (session._compactor.summary, session._compactor.summary_cutoff) == ("A title", 1)
    assert "compacted to this summary:\n\nA title" in picked_backend.instructions[1]
    assert [message["content"] for message in picked_backend.asked[1]] == ["Second"]
    assert session.blocks.get(session._view.rows[1], "divider") == harness.conversation_view.COMPACTED_DIVIDER
    session.run_metacommand("compact", "")
    qtbot.waitUntil(lambda: not session.busy)
    assert session._compactor.summary_cutoff == 2
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Third")
    assert [message["content"] for message in picked_backend.asked[2]] == ["Third"]


def test_pin_and_search(qtbot, places):
    session, _, sessions = start_session(qtbot, places, [fakes.make_reply("One."), fakes.make_reply("Two.")])
    # A session pinned before its first message is pinned once it's saved.
    session.run_metacommand("pin", "")
    assert session.badges
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("First")
    saved = Path(session.target.toLocalFile())
    assert gui.dialogues.is_pinned(saved) and read_own_settings(session)["pinned"]
    assert sessions.find_dialogues()[0]["icon_button"]["name"] == "unpin"
    session.run_metacommand("pin", "")
    assert not gui.dialogues.is_pinned(saved) and not session.badges
    # A pin from the list shows on the tab, and the tab's own settings written after it keep it.
    sessions.click_row_button("pin", session.target.toString())
    assert session.badges
    assert session.search_is_allowed
    session.run_metacommand("search", "")
    assert not session.search_is_allowed
    own = read_own_settings(session)
    assert own["ai"]["search"] is False and own["pinned"]


@needs_bubblewrap
def test_running_commands_are_named_and_killed(qtbot, places):
    session, picked_backend, _ = start_session(
        qtbot, places, [fakes.make_reply("", fakes.make_call(1, "run", command="sleep 30")), fakes.make_reply("Done.")]
    )
    session.send_input("Wait a while")
    qtbot.waitUntil(lambda: bool(session._commands.running), timeout=10000)
    status = session.status
    icon = [
        status.left.data(status.left.index(row), status.left.FIRST_ROLE + 1) for row in range(status.left.rowCount())
    ]
    assert "" in icon and not any("sleep" in text for text in icon)
    assert status.commands[0]["text"] == "sleep 30" and status.commands[0]["detail"].endswith("s")
    status.name_commands()
    qtbot.waitUntil(lambda: status.commands[0]["text"] == "A title", timeout=5000)
    with qtbot.waitSignal(session.response_finished, timeout=10000):
        status.click_row_button("kill", status.commands[0]["target"])
    result = picked_backend.asked[1][-1]["results"][0]["content"]
    assert "The user killed it." in result
    assert session.last_output == "Done."
    session.close()


@needs_bubblewrap
def test_commands_in_the_background(qtbot, places):
    script = "for i in 1 2 3; do echo line $i; sleep 0.1; done; sleep 30"
    answers = [
        fakes.make_reply("", fakes.make_call(1, "run", command=script, background=True)),
        fakes.make_reply("Started."),
        fakes.make_reply("", fakes.make_call(2, "command_output", id="bg-1")),
        fakes.make_reply("", fakes.make_call(3, "kill_command", id="bg-1")),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=10000):
        session.send_input("Start it")
    assert "background as bg-1" in picked_backend.asked[1][-1]["results"][0]["content"]
    # The command keeps running after the turn, and its block shows what it prints.
    assert [run.step.arguments["command"] for run in session._commands.running] == [script]
    row = 1
    assert "Started for i in 1 2 3" in make_plain(session.blocks.get(row, "output"))
    session.click_block_button("details:call_1", row)
    qtbot.waitUntil(lambda: "line 3" in session.blocks.get(row, "output"), timeout=10000)
    with qtbot.waitSignal(session.response_finished, timeout=10000):
        session.send_input("Check it")
    output = picked_backend.asked[3][-1]["results"][0]["content"]
    assert "line 1" in output and "(It's still running.)" in output
    assert picked_backend.asked[4][-1]["results"][0]["content"] == "Killed it."
    assert session._commands.running == [] and "it ended, exit 137" in session.blocks.get(row, "output")
    session.close()


# Scripted answers for agents working at once. A subagent answers its prompt. The tab's agent hands out two tasks,
# carries on, and notes each subagent's end.
def answer_splitting(messages, instructions):
    last = messages[-1]
    if "You're a subagent" in instructions:
        return fakes.make_reply("Found it.")
    if last["role"] == "user" and last["content"].startswith("(Background)"):
        return fakes.make_reply("Noted.")
    if last["role"] == "tool":
        return fakes.make_reply("They're on it.")
    tasks = [
        fakes.make_call(1, "task", description="Look around", prompt="List the files."),
        fakes.make_call(2, "task", description="Read the rules", prompt="Read AGENTS.md."),
    ]
    return fakes.make_reply("", *tasks)


def test_subagents_work_in_the_background(qtbot, places):
    session, picked_backend, _ = start_session(qtbot, places, answer_splitting)
    session.send_input("Split it up")

    # The agent is told of each subagent's end, with its calls' results if it's still working, or else in a turn of
    # its own. The last request holds all of these messages.
    def list_told():
        return [m for m in picked_backend.asked[-1] if m["role"] == "user" and m["content"].startswith("(Background)")]

    qtbot.waitUntil(lambda: not session.busy and len(list_told()) == 2, timeout=10000)
    first = session._conversation.turns[0].messages
    assert all("in the background" in result["content"] for result in first[1]["results"])
    assert all(message["content"].startswith("(Background) The subagent") for message in list_told())
    assert [file["data"] for message in list_told() for file in message["attachments"]] == [b"Found it.", b"Found it."]
    assert sum("You're a subagent" in told for told in picked_backend.instructions) == 2
    assert "Subagent: Look around" in session.blocks.get(1, "output")
    with qtbot.waitSignal(session.open_requested) as opened:
        session.click_block_button("transcript:call_1", 1)
    key = opened.args[0].path()
    subagent = harness.subagents.SUBAGENTS[key]
    assert subagent.read_only and subagent.name == "Look around" and subagent.last_output == "Found it."
    # A subagent shares the tab's models.
    assert subagent.picked_assistant_backend is session.picked_assistant_backend
    session.close()
    assert key not in harness.subagents.SUBAGENTS


def test_a_subagent_waits_for_you(qtbot, places):

    def answer_writing(messages, instructions):
        last = messages[-1]
        if "You're a subagent" in instructions:
            return (
                fakes.make_reply("", fakes.make_call(2, "write_file", path="a.txt", content="hi"))
                if last["role"] == "user"
                else fakes.make_reply("Wrote it.")
            )
        if last["role"] == "user" and last["content"].startswith("(Background)"):
            return fakes.make_reply("It's written.")
        if last["role"] == "tool":
            return fakes.make_reply("A subagent is on it.")
        return fakes.make_reply("", fakes.make_call(1, "task", description="Write it", prompt="Write a.txt."))

    session, _, _ = start_session(qtbot, places, answer_writing, mode="ask")
    needed = []
    session.permission_requested.connect(needed.append)
    # The tab's agent doesn't wait for the subagent.
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Have it written")
    qtbot.waitUntil(lambda: session.status.subagents[0]["text"].endswith("(waiting for you)"), timeout=5000)
    assert session.status.subagents[0]["detail"].endswith(" tokens")
    left = session.status.left
    styles = [left.data(left.index(row), left.FIRST_ROLE + 2) for row in range(left.rowCount())]
    assert "yellow" in styles
    subagent = session._subagents.working[0]
    assert needed == [subagent]
    asking = next(r for r in range(subagent.blocks.rowCount()) if subagent.blocks.get(r, "output_actions"))
    subagent.click_block_button("approve", asking)
    qtbot.waitUntil(lambda: session.last_output == "It's written.", timeout=10000)
    assert (places / "a.txt").read_text() == "hi"


# Makes folder a repository with its files committed, and returns a function that runs git there.
def make_repository(folder):

    def run_git(*arguments):
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(folder), *arguments]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout

    run_git("init", "-q")
    run_git("add", "-A")
    run_git("commit", "-qm", "start")
    return run_git


@needs_bubblewrap
def test_commands_changes_are_the_sessions(qtbot, places, monkeypatch):
    if not harness.pending_changes.is_possible(places, harness.workspace.WORKSPACES_FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    opened = []
    monkeypatch.setattr(DiffApps, "program", "meld")
    monkeypatch.setattr(DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    (places / "a.txt").write_text("one\n")
    (places / "other.txt").write_text("other\n")
    git = make_repository(places)
    (places / "other.txt").write_text("not the session's\n")
    answers = [
        fakes.make_reply(
            "", fakes.make_call(1, "run", command="echo two > a.txt && mkdir sub && cd sub && export SHOWN=1")
        ),
        fakes.make_reply("", fakes.make_call(2, "run", command='pwd; echo "x=$SHOWN"')),
        fakes.make_reply("Done."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=10000):
        session.send_input("Change it")
    # The second command started in the folder where the first ended, with the variable it exported.
    assert f"{places / 'sub'}\nx=1" in picked_backend.asked[2][-1]["results"][0]["content"]
    assert (places / "a.txt").read_text() == "two\n"
    # /git opens a worktree that has only what the session changed, and staging there stages it in the repository.
    session.run_metacommand("git", "")
    [(folder,)] = opened
    shown = subprocess.run(
        ["git", "-C", str(folder), "status", "--porcelain"], check=True, capture_output=True, text=True
    )
    assert shown.stdout == " M a.txt\n"
    subprocess.run(["git", "-C", str(folder), "add", "a.txt"], check=True)
    qtbot.waitUntil(lambda: git("status", "--porcelain") == "M  a.txt\n M other.txt\n", timeout=5000)
    git("reset", "-q")
    # Rewinding can undo what the command changed.
    with qtbot.waitSignal(session.answer_requested) as asked:
        session.run_metacommand("rewind", "")
    session.answer(asked.args[0]["name"], "button")
    assert (places / "a.txt").read_text() == "one\n"
    with pytest.raises(MetacommandError, match="hasn't changed any files"):
        session.run_metacommand("git", "")
    session.close()
    # The review outlives the tab.
    assert folder.exists() and git("worktree", "list").count("\n") == 2


@needs_bubblewrap
# With the sandbox off, and in the background, what commands change in the workspace still counts as the session's.
def test_unsandboxed_and_background_changes_are_the_sessions(qtbot, places, monkeypatch):
    if not harness.pending_changes.is_possible(places, harness.workspace.WORKSPACES_FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    opened = []
    monkeypatch.setattr(DiffApps, "program", "meld")
    monkeypatch.setattr(DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    make_repository(places)
    # The later command waits until the test makes a file outside the workspace, which it can see with the sandbox off.
    go = places.parent / "go"
    later = f"until [ -e {go} ]; do sleep 0.1; done; echo later > later.txt"
    direct = "echo now > now.txt; sleep 30"
    answers = [
        fakes.make_reply("", fakes.make_call(1, "run", command=f"cat {places.parent / 'outside.txt'} > a.txt")),
        fakes.make_reply("Done."),
        fakes.make_reply(
            "",
            fakes.make_call(2, "run", command=later, background=True),
            fakes.make_call(3, "run", command=direct, background=True, direct=True),
        ),
        fakes.make_reply("Started."),
        # The agent's answer once it's told that the first background command ended.
        fakes.make_reply("Noted."),
    ]
    (places.parent / "outside.txt").write_text("reached\n")
    # Dangerous mode, so nothing asks about commands once the sandbox is off.
    session, _, _ = start_session(qtbot, places, answers, mode="dangerous")
    session.run_metacommand("sandbox", "")
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Change it with the sandbox off")
    assert (places / "a.txt").read_text() == "reached\n"
    with qtbot.waitSignal(session.response_finished, timeout=20000):
        session.send_input("Start them")
    # A direct command writes to the workspace at once. The other's writes land only once it ends, and count as the
    # session's.
    qtbot.waitUntil(lambda: (places / "now.txt").exists(), timeout=30000)
    assert not (places / "later.txt").exists()
    go.touch()
    qtbot.waitUntil(lambda: (places / "later.txt").exists() and not session.busy, timeout=20000)
    session.run_metacommand("git", "")
    [(folder,)] = opened
    assert sorted(path.name for path in folder.iterdir()) == [".git", "a.txt", "later.txt"]
    session.close()


@needs_bubblewrap
def test_background_commands_tell_when_they_end(qtbot, places):

    def answer_building(messages, instructions):
        last = messages[-1]
        if last["role"] == "user" and last["content"].startswith("(Background) The command"):
            return fakes.make_reply("The build finished.")
        if last["role"] == "tool":
            return fakes.make_reply("Started it.")
        return fakes.make_reply("", fakes.make_call(1, "run", command="sleep 0.5; echo built", background=True))

    session, _, _ = start_session(qtbot, places, answer_building)
    session.send_input("Build it")
    qtbot.waitUntil(lambda: session.last_output == "The build finished.", timeout=15000)
    told = session._conversation.turns[1]
    assert told.message.startswith("(Background) The command bg-1") and "exit status 0" in told.message
    assert "built" in session._read_files(told.included)[0]["data"].decode()
    session.close()


def test_the_agent_doesnt_sleep_on_background_work(qtbot, places):

    def answer_waiting(messages, instructions):
        last = messages[-1]
        if "You're a subagent" in instructions:
            return fakes.make_reply("", fakes.make_call(2, "write_file", path="a.txt", content="hi"))
        if last["role"] == "tool" and last["results"][0]["name"] == "task":
            return fakes.make_reply("", fakes.make_call(3, "run", command="sleep 10"))
        if last["role"] == "tool":
            return fakes.make_reply("Ok.")
        return fakes.make_reply("", fakes.make_call(1, "task", description="Write it", prompt="Write a.txt."))

    session, picked_backend, _ = start_session(qtbot, places, answer_waiting, mode="ask")
    session.send_input("Have it written")
    assert session.stoppable
    qtbot.waitUntil(lambda: session.last_output == "Ok.", timeout=10000)
    refused = [m for m in picked_backend.asked[-1] if m["role"] == "tool"][-1]["results"][0]
    assert refused["failed"] and refused["content"] == harness.tool_calls.WAITING
    qtbot.waitUntil(lambda: not session.stoppable)
    session.close()


# A subagent with work running in the background isn't done until it has been told that the work ended and is idle
# again.
@needs_bubblewrap
def test_a_subagent_is_done_once_its_background_work_is(qtbot, places):

    def answer_building(messages, instructions):
        last = messages[-1]
        if "You're a subagent" in instructions:
            if last["role"] == "user" and last["content"].startswith("(Background)"):
                return fakes.make_reply("Built it.")
            if last["role"] == "tool":
                return fakes.make_reply("Started.")
            return fakes.make_reply("", fakes.make_call(2, "run", command="sleep 0.3; echo built", background=True))
        if last["role"] == "user" and last["content"].startswith("(Background)"):
            return fakes.make_reply("Noted.")
        if last["role"] == "tool":
            return fakes.make_reply("On it.")
        return fakes.make_reply("", fakes.make_call(1, "task", description="Build it", prompt="Build it."))

    session, _, _ = start_session(qtbot, places, answer_building)
    session.send_input("Have it built")
    qtbot.waitUntil(lambda: session.last_output == "Noted.", timeout=15000)
    told = session._conversation.turns[-1]
    assert told.note and session._read_files(told.included)[0]["data"] == b"Built it."
    session.close()


# Retrying or rewinding stops what the dropped turns started. Its end isn't reported later, and its changes can be
# undone.
@needs_bubblewrap
def test_rewinding_stops_what_its_turns_started(qtbot, places):
    if not harness.pending_changes.is_possible(places, harness.workspace.WORKSPACES_FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")

    def answer_starting(messages, instructions):
        last = messages[-1]
        if "You're a subagent" in instructions:
            if last["role"] == "tool":
                return fakes.make_reply("", fakes.make_call(4, "run", command="sleep 30"))
            return fakes.make_reply("", fakes.make_call(3, "write_file", path="a.txt", content="hi"))
        if last["role"] == "tool":
            return fakes.make_reply("On it.")
        if last["role"] == "user" and last["content"].startswith("(Background)"):
            return fakes.make_reply("Told.")
        work = fakes.make_call(1, "task", description="Write it", prompt="Write a.txt.")
        return fakes.make_reply(
            "", work, fakes.make_call(2, "run", command="echo x > b.txt; echo written; sleep 30", background=True)
        )

    session, _, _ = start_session(qtbot, places, answer_starting)
    with qtbot.waitSignal(session.response_finished, timeout=10000):
        session.send_input("Start things")
    [subagent] = session._subagents.working
    qtbot.waitUntil(lambda: (places / "a.txt").exists() and subagent._commands._command is not None, timeout=10000)
    qtbot.waitUntil(
        lambda: "written" in harness.transcript.make_plain(session._commands._background["bg-1"].data), timeout=10000
    )
    with qtbot.waitSignal(session.answer_requested) as asked:
        session.run_metacommand("rewind", "")
    question = asked.args[0]
    assert "a.txt" in question["text"] and "background" in question["text"]
    session.answer(question["name"], "button")
    assert not (places / "a.txt").exists() and not (places / "b.txt").exists()
    assert session._subagents.working == [] and session._commands.running == []
    qtbot.wait(500)
    assert not session.busy and session._conversation.turns == []
    session.close()


# A sleep is refused only while something will report back. A server that runs until it's stopped doesn't count.
@needs_bubblewrap
def test_the_agent_can_sleep_beside_a_server(qtbot, places):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "run", command="sleep 30", background=True, direct=True)),
        fakes.make_reply("", fakes.make_call(2, "run", command="sleep 0.1; echo up")),
        fakes.make_reply("Up."),
    ]
    session, picked_backend, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=10000):
        session.send_input("Start the server")
    result = picked_backend.asked[2][-1]["results"][0]
    assert not result.get("failed") and "up" in result["content"]
    session.close()


# The checker is told what the user asked, never a note the harness started a turn with.
@needs_bubblewrap
def test_the_checker_isnt_told_notes_as_asked(qtbot, places):

    def answer_checking(messages, instructions):
        last = messages[-1]
        told = any(m["role"] == "user" and m["content"].startswith("(Background)") for m in messages)
        if last["role"] == "tool":
            return fakes.make_reply("Checked." if told else "Started it.")
        if told:
            return fakes.make_reply("", fakes.make_call(2, "run", command="touch after"))
        return fakes.make_reply("", fakes.make_call(1, "run", command="sleep 0.3", background=True))

    session, picked_backend, _ = start_session(qtbot, places, answer_checking)
    session.send_input("Build it")
    qtbot.waitUntil(lambda: session.last_output == "Checked.", timeout=15000)
    asked = picked_backend.checked[-1][0]["content"]
    assert asked.startswith("What the user asked:\n\nBuild it") and "(Background)" not in asked
    notes = [turn.message for turn in session._conversation.turns if turn.note]
    assert notes and "exit status 0" in notes[0]
    session.close()


# The harness's notes aren't shown, whether they go with the agent's results or start a turn, even in a reopened
# session. Only the user's message gets a block of its own.
def test_notes_arent_shown(qtbot, places):
    session, picked_backend, _ = start_session(qtbot, places, answer_splitting)
    session.send_input("Split it up")

    def list_told():
        return [m for m in picked_backend.asked[-1] if m["role"] == "user" and m["content"].startswith("(Background)")]

    qtbot.waitUntil(lambda: not session.busy and len(list_told()) == 2, timeout=10000)

    def list_shown(tab):
        blocks = tab.blocks
        commands = [blocks.get(row, "command") for row in range(blocks.rowCount())]
        outputs = [blocks.get(row, "output") for row in range(blocks.rowCount())]
        return [command for command in commands if command], outputs

    commands, outputs = list_shown(session)
    assert commands == ["Split it up"]
    assert not any("(Background)" in output for output in outputs)
    assert any("Noted." in output for output in outputs)
    path = session._turns_file
    session.close()
    accounts = BackendAccounts(answer_splitting)
    settings = fakes.Settings({"harness.permissions": "auto"})
    reopened = HarnessTab(RecentWorkspaces(fakes.Settings({})), places, path, settings, Theme(), Fonts(), accounts)
    assert list_shown(reopened)[0] == ["Split it up"]
    commands, outputs = list_shown(reopened)
    assert commands == ["Split it up"] and outputs[0] == ""
    assert not any("(Background)" in output for output in outputs)
    assert any("Noted." in output for output in outputs)
    reopened.close()


# The status bar shows git's state of the files the session changed, like the terminal's git segment, but only for
# those files and without the branch.
def test_git_segment_shows_the_sessions_files(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(DiffApps, "program", "meld")
    monkeypatch.setattr(DiffApps, "open", lambda self, *folders: opened.append(folders) or True)

    def run_git(*arguments):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments], cwd=places, check=True)

    (places / "kept.txt").write_text("before\n")
    (places / "other.txt").write_text("not the session's\n")
    run_git("init", "-q")
    run_git("add", "-A")
    run_git("commit", "-qm", "start")
    (places / "other.txt").write_text("changed by you\n")
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(1, "read_file", path="kept.txt"),
            fakes.make_call(2, "edit_file", path="kept.txt", old_text="before", new_text="after"),
            fakes.make_call(3, "write_file", path="made file.txt", content="new"),
        ),
        fakes.make_reply("Done."),
    ]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Change things")

    def get_segment():
        session.status.refresh()
        return next((s["text"] for s in session.status.left._segments if s["action"] == "git"), None)

    qtbot.waitUntil(lambda: get_segment() == "!1 ?1", timeout=5000)
    run_git("add", "kept.txt")
    qtbot.waitUntil(lambda: get_segment() == "+1 ?1", timeout=5000)
    rows = [(row["kind"], row["text"], row.get("insert")) for row in session.status.git_status.changes]
    assert rows == [
        ("item", "Review and stage", None),
        ("heading", "Staged", None),
        ("item", "kept.txt", "@kept.txt"),
        ("heading", "Untracked", None),
        ("item", "made file.txt", "@[made file.txt]"),
    ]
    # The first row, Review and stage, does what /git does.
    session.status.git_status.review_changes()
    assert len(opened) == 1
    session.close()


# A meta-command that can't be done says why, naming itself, for a popup to show.
def test_a_failed_metacommand_says_why(qtbot, places, tmp_path, monkeypatch):
    monkeypatch.setattr(gui.meta_commands, "METACOMMANDS", gui.meta_commands.METACOMMANDS | harness.tab.METACOMMANDS)
    session, _, _ = start_session(qtbot, places, [])
    commands = Metacommands(None, Sounds(gui.settings.Settings(tmp_path / "s.toml", "harness")), Theme(), Fonts())
    reasons = []
    session.error_popup_requested.connect(reasons.append)
    assert commands.run(session, "/git") == "failed" and reasons == [
        "The meta-command `/git` has nothing to show, since the session hasn't changed any files."
    ]
    assert commands.run(session, "/retry") == "failed" and reasons[1] == (
        "The meta-command `/retry` has nothing to retry yet."
    )
    assert (
        commands.run(session, "/copy") == "failed" and reasons[2] == "The meta-command `/copy` has nothing to copy yet."
    )
    # One whose text is wrong stays in the input to fix, and says why too.
    assert commands.run(session, "/btw") == "failed" and reasons[3] == "The meta-command `/btw` needs an argument."
    assert commands.run(session, "/name") == "failed" and reasons[4] == "The meta-command `/name` needs an argument."
    assert commands.run(session, "/resume no such words") == "failed" and reasons[5] == (
        "The meta-command `/resume` found no session of this folder matching `no such words`."
    )
    session.close()


# A change to the review window's files, like discarding a change or deleting a file, is made in the workspace too,
# and a change in the workspace shows in the review. A file put back as it was drops out of the next review.
def test_the_review_follows_the_workspace(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(DiffApps, "program", "meld")
    monkeypatch.setattr(DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    (places / "a.txt").write_text("one\n")
    git = make_repository(places)
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(1, "read_file", path="a.txt"),
            fakes.make_call(2, "edit_file", path="a.txt", old_text="one", new_text="two"),
            fakes.make_call(3, "write_file", path="new.txt", content="new\n"),
        ),
        fakes.make_reply("Done."),
    ]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Change things")
    session.run_metacommand("git", "")
    [(folder,)] = opened
    # Deleting the new file in the review window deletes it in the workspace, and it drops out of the next review.
    (folder / "new.txt").unlink()
    qtbot.waitUntil(lambda: not (places / "new.txt").exists(), timeout=5000)
    # A change in the workspace shows in the review window.
    (places / "a.txt").write_text("three\n")
    qtbot.waitUntil(lambda: (folder / "a.txt").read_text() == "three\n", timeout=5000)
    # Discarding the change in the review window puts the workspace's file back too.
    subprocess.run(["git", "-C", str(folder), "checkout", "--", "a.txt"], check=True)
    qtbot.waitUntil(lambda: (places / "a.txt").read_text() == "one\n", timeout=5000)
    assert git("status", "--porcelain") == ""
    with pytest.raises(MetacommandError, match="hasn't changed any files"):
        session.run_metacommand("git", "")
    session.close()
    assert folder.exists()


# /git makes the review from the session's patch, rebased onto the current state. A file staged differently since then
# gets the session's change merged in, or conflict markers where both changed the same lines. Resolving a conflict
# carries the result to the workspace.
def test_the_review_is_rebased_onto_whats_current(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(DiffApps, "program", "meld")
    monkeypatch.setattr(DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    (places / "a.txt").write_text("one\ntwo\nthree\n")
    (places / "b.txt").write_text("x\n")
    git = make_repository(places)
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(1, "read_file", path="a.txt"),
            fakes.make_call(2, "edit_file", path="a.txt", old_text="one", new_text="ONE"),
            fakes.make_call(3, "read_file", path="b.txt"),
            fakes.make_call(4, "edit_file", path="b.txt", old_text="x", new_text="session"),
        ),
        fakes.make_reply("Done."),
    ]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Change things")
    # Other changes to the same files are then staged, while the workspace keeps the session's changes.
    for name, staged in (("a.txt", "one\ntwo\nTHREE\n"), ("b.txt", "staged\n")):
        kept = (places / name).read_text()
        (places / name).write_text(staged)
        git("add", name)
        (places / name).write_text(kept)
    session.run_metacommand("git", "")
    [(folder,)] = opened
    assert (folder / "a.txt").read_text() == "ONE\ntwo\nTHREE\n"
    assert (folder / "b.txt").read_text() == "<<<<<<< Current\nstaged\n=======\nsession\n>>>>>>> Session\n"
    # Resolving the conflict in favor of the current side carries that to the workspace. The rest stays as it was.
    (folder / "b.txt").write_text("staged\n")
    qtbot.waitUntil(lambda: (places / "b.txt").read_text() == "staged\n", timeout=5000)
    assert (places / "a.txt").read_text() == "ONE\ntwo\nthree\n"
    session.close()


# What's staged in the repository from outside while the review is open shows in the review too, and staging in the
# review afterwards doesn't undo it.
def test_the_review_follows_staging_from_outside(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(DiffApps, "program", "meld")
    monkeypatch.setattr(DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    (places / "a.txt").write_text("one\ntwo\nthree\nfour\nfive\n")
    (places / "b.txt").write_text("x\n")
    git = make_repository(places)
    answers = [
        fakes.make_reply(
            "",
            fakes.make_call(1, "read_file", path="a.txt"),
            fakes.make_call(2, "edit_file", path="a.txt", old_text="one", new_text="ONE"),
            fakes.make_call(3, "edit_file", path="a.txt", old_text="five", new_text="FIVE"),
            fakes.make_call(4, "read_file", path="b.txt"),
            fakes.make_call(5, "edit_file", path="b.txt", old_text="x", new_text="y"),
        ),
        fakes.make_reply("Done."),
    ]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Change things")
    session.run_metacommand("git", "")
    [(folder,)] = opened

    def get_status(where):
        return subprocess.run(
            ["git", "-C", str(where), "status", "--porcelain"], check=True, capture_output=True, text=True
        ).stdout

    # Only the first of a.txt's changes is staged, from outside.
    blob = (
        subprocess.run(
            ["git", "-C", str(places), "hash-object", "-w", "--stdin"],
            input=b"ONE\ntwo\nthree\nfour\nfive\n",
            check=True,
            capture_output=True,
        )
        .stdout.decode()
        .strip()
    )
    git("update-index", "--cacheinfo", f"100644,{blob},a.txt")
    qtbot.waitUntil(lambda: get_status(folder) == "MM a.txt\n M b.txt\n", timeout=5000)
    subprocess.run(["git", "-C", str(folder), "add", "b.txt"], check=True)
    qtbot.waitUntil(lambda: get_status(places) == "MM a.txt\nM  b.txt\n", timeout=5000)
    staged = git("diff", "--cached", "a.txt")
    assert "+ONE" in staged and "FIVE" not in staged
    session.close()


# A repository with no commits yet can be reviewed too. The review starts from an empty commit that no branch points
# to.
def test_review_without_a_commit(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(DiffApps, "program", "meld")
    monkeypatch.setattr(DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    subprocess.run(["git", "init", "-q", str(places)], check=True)
    answers = [
        fakes.make_reply("", fakes.make_call(1, "write_file", path="newfile", content="")),
        fakes.make_reply("Done."),
    ]
    session, _, _ = start_session(qtbot, places, answers)
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.send_input("Touch a file")
    session.run_metacommand("git", "")
    [(folder,)] = opened

    def get_status(where):
        return subprocess.run(
            ["git", "-C", str(where), "status", "--porcelain"], check=False, capture_output=True, text=True
        ).stdout

    assert get_status(folder) == "?? newfile\n"
    subprocess.run(["git", "-C", str(folder), "add", "newfile"], check=True)
    qtbot.waitUntil(lambda: "A  newfile\n" in get_status(places), timeout=5000)
    branches = subprocess.run(["git", "-C", str(places), "branch"], check=False, capture_output=True, text=True).stdout
    assert branches == ""
    session.close()
