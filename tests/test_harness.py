import base64
import json
import pathlib
import subprocess

import PySide6.QtCore
import PySide6.QtGui
import pytest

import ai.providers
import gui.settings
import harness.bubblewrap
import harness.calls
import harness.diffs
import harness.pending
import harness.queue
import harness.review
import harness.sandbox
import harness.session
import harness.sessions
import harness.status
import harness.subagents
import harness.transcript


class Theme(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def color(self, name):
        return PySide6.QtGui.QColor("#808080")

    def ansi(self):
        return [PySide6.QtGui.QColor("#808080")] * 8


class Fonts(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    @property
    def font(self):
        return PySide6.QtGui.QFont("monospace", 11)


# A model that gives the answers it's given, in order, and keeps what it was asked.
class Choice(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, answers, parent=None):
        super().__init__(parent)
        # A list, given in order, or a function of what it's asked and told, for agents that work at once.
        self.answers = answers if callable(answers) else list(answers)
        self.asked = []
        self.instructions = []
        # What the checker is answered, in order, allow once there are none, and what it was asked, apart from the rest.
        self.checks = []
        self.checked = []
        self.model = "scripted"
        self.summary = "scripted"
        self.picked = {}

    def restore(self, picked):
        pass

    def effort_used(self):
        return ""

    def can_search(self):
        return False

    def context(self):
        return None

    def prepare(self, thinking=True):
        def answer(instructions, messages, search, show, stopped, spend, searched, truncated, cache=False, tools=()):
            if instructions == harness.calls.CHECKING:
                self.checked.append(messages)
                return self.checks.pop(0) if self.checks else {"content": "allow", "calls": [], "native": None}
            self.asked.append(messages)
            self.instructions.append(instructions)
            reply = self.answers(messages, instructions) if callable(self.answers) else self.answers.pop(0)
            if reply["content"]:
                show(reply["content"])
            spend(reply.get("tokens", 1))
            return {key: value for key, value in reply.items() if key != "tokens"}

        return answer


class Providers(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, answers):
        super().__init__()
        self.choice = None
        self.answers = answers
        self.auto_compact = True
        self.search = True

    def tab_choice(self, parent, assistant=False, settings=None):
        if assistant:
            self.assistant = Choice([{"content": "A title", "calls": [], "native": None}] * 5, parent)
            return self.assistant
        self.choice = Choice(self.answers, parent)
        return self.choice


class Settings:
    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)

    def with_overrides(self, path):
        return self


def reply(content, *calls, tokens=1):
    return {"content": content, "calls": list(calls), "native": None, "tokens": tokens}


def call(number, name, **arguments):
    return {"id": f"call_{number}", "name": name, "arguments": arguments}


@pytest.fixture
def places(tmp_path, monkeypatch):
    monkeypatch.setattr(harness.sessions, "FOLDER", tmp_path / "saved")
    monkeypatch.setattr(harness.sessions, "RECENT", tmp_path / "recent.json")
    monkeypatch.setattr(harness.sandbox, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(harness.sessions, "TABS", tmp_path / "tabs.json")
    monkeypatch.setattr(harness.session, "PERSONAL", tmp_path / "AGENTS.md")
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "AGENTS.md").write_text("Use tabs.")
    return workspace


def start(qtbot, workspace, answers, mode="auto"):
    providers = Providers(answers)
    sessions = harness.sessions.Sessions()
    settings = Settings({"harness.permissions": mode, "harness.checker": "main"})
    session = harness.session.Session(sessions, workspace, None, settings, Theme(), Fonts(), providers)
    return session, providers.choice, sessions


def rows(session):
    blocks = session.blocks
    return [
        {field: blocks.get(row, field) for field in ("command", "status", "command_actions", "output_actions")}
        for row in range(blocks.rowCount())
    ]


needs_bubblewrap = pytest.mark.skipif(harness.bubblewrap.available() is not None, reason="bubblewrap can't run here")


@needs_bubblewrap
def test_the_agent_writes_and_runs(qtbot, places):
    answers = [
        reply(
            "Let me write it.",
            call(1, "write_file", path="a.txt", content="hello"),
            call(2, "run", command="cat a.txt"),
        ),
        reply("Done."),
    ]
    session, choice, sessions = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=20000) as finished:
        session.submit("Write a.txt")
    assert finished.args == [0]
    assert (places / "a.txt").read_text() == "hello"
    results = choice.asked[1][-1]["results"]
    assert results[0]["content"] == "Wrote a.txt."
    assert results[1]["content"].startswith("hello") and "(Exit status 0.)" in results[1]["content"]
    # The calls are lines in the reply, which shows their details only once they're clicked.
    assert [row["command"] for row in rows(session)] == ["Write a.txt", ""]
    shown = session.blocks.get(1, "output")
    assert "Wrote a.txt" in shown and "Ran cat a.txt" in shown and "Let me write it." in shown
    assert "hello" not in shown
    session.act("details:call_2", 1)
    assert "hello" in session.blocks.get(1, "output")
    assert "Use tabs." in choice.instructions[0] and str(places) in choice.instructions[0]
    saved = sessions.load(pathlib.Path(session.target.toLocalFile()))
    assert saved["workspace"] == str(places) and len(saved["turns"]) == 1
    session.close()


def test_ask_mode_waits_to_be_allowed(qtbot, places):
    answers = [reply("", call(1, "write_file", path="a.txt", content="hello")), reply("Done.")]
    session, choice, _ = start(qtbot, places, answers, mode="ask")
    session.submit("Write a.txt")
    qtbot.waitUntil(lambda: rows(session)[-1]["output_actions"] != [])
    assert not (places / "a.txt").exists()
    row = session.blocks.rowCount() - 1
    assert "+hello" in session.blocks.get(row, "output")
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.act("deny", row)
    assert not (places / "a.txt").exists()
    assert choice.asked[1][-1]["results"][0]["failed"]


def test_rewind_can_undo_what_the_agent_changed(qtbot, places):
    (places / "kept.txt").write_text("before")
    answers = [
        reply(
            "",
            call(0, "read_file", path="kept.txt"),
            call(1, "edit_file", path="kept.txt", old_text="before", new_text="after"),
            call(2, "write_file", path="made.txt", content="new"),
        ),
        reply("Done."),
    ]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Change things")
    assert (places / "kept.txt").read_text() == "after"
    with qtbot.waitSignal(session.question) as asked:
        session.command("rewind", "")
    question = asked.args[0]
    assert "2 files" in question["text"] and question["other"] == "Keep files"
    with qtbot.waitSignal(session.fill) as filled:
        session.answer(question["name"], "button")
    assert filled.args == ["Change things"]
    assert (places / "kept.txt").read_text() == "before"
    assert not (places / "made.txt").exists()
    assert session.blocks.rowCount() == 0


def test_stopping_gives_the_calls_that_didnt_run(qtbot, places):
    answers = [
        reply("", call(1, "write_file", path="a.txt", content="x"), call(2, "write_file", path="b.txt", content="y"))
    ]
    session, _, _ = start(qtbot, places, answers, mode="ask")
    session.submit("Write two files")
    qtbot.waitUntil(lambda: len(rows(session)) == 2 and rows(session)[1]["output_actions"] != [])
    session.kill()
    turn = session._turns[0]
    assert turn["messages"][-1]["role"] == "tool"
    assert [result["content"] for result in turn["messages"][-1]["results"]] == [harness.session.STOPPED] * 2
    assert not session.busy


def test_a_message_about_the_work_is_sent_with_the_results(qtbot, places):
    answers = [reply("", call(1, "write_file", path="a.txt", content="x")), reply("Done.")]
    session, choice, sessions = start(qtbot, places, answers, mode="ask")
    session.assistant_choice.answers.insert(0, reply("now"))
    session.submit("Write a.txt")
    qtbot.waitUntil(lambda: len(rows(session)) == 2 and rows(session)[1]["output_actions"] != [])
    session.submit("Make it say y")
    assert rows(session)[2]["status"] == -2
    qtbot.waitUntil(lambda: rows(session)[2]["command_actions"] == [])
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.act("approve", 1)
    assert choice.asked[1][-2]["role"] == "tool"
    sent = f"{harness.session.SENT_WHILE_WORKING}\n\nMake it say y"
    assert choice.asked[1][-1] == {"role": "user", "content": sent, "attachments": []}
    assert [(row["command"], row["status"]) for row in rows(session)][2:] == [("Make it say y", 0), ("", 0)]
    assert [step["kind"] for step in session._turns[0]["steps"]] == ["call", "message", "text"]
    saved = sessions.load(pathlib.Path(session.target.toLocalFile()))
    assert [message["role"] for message in saved["turns"][0]["messages"]] == ["assistant", "tool", "user", "assistant"]
    # A retry sends it as part of the turn's own message.
    choice.answers.append(reply("Again."))
    with qtbot.waitSignal(session.question) as asked:
        session.command("retry", "")
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.answer(asked.args[0]["name"], "other")
    assert choice.asked[2][-1]["content"] == "Write a.txt\n\nMake it say y"
    assert rows(session)[0]["command"] == "Write a.txt\n\nMake it say y" and len(rows(session)) == 2


def test_outside_mode_reaches_files_outside(qtbot, places):
    notes = places.parent / "notes.txt"
    notes.write_text("old")
    read = call(1, "read_file", path=str(notes))
    answers = [
        reply("", read),
        reply("Can't."),
        reply("", read, call(2, "write_file", path=str(notes), content="new")),
        reply("Done."),
    ]
    session, choice, sessions = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Read the notes")
    assert "/confine" in choice.asked[1][-1]["results"][0]["content"]
    assert session.command("confine", "") and session.outside
    assert any(segment["icon"] == harness.status.OUTSIDE_ICON for segment in session.status.left._segments)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Change the notes")
    # File changes aren't checked, outside the workspace either.
    assert notes.read_text() == "new" and choice.checked == []
    assert harness.session.OUTSIDE in choice.instructions[2]
    assert sessions.load(pathlib.Path(session.target.toLocalFile()))["outside"] is True


@needs_bubblewrap
def test_commands_are_checked_in_auto(qtbot, places):
    answers = [
        reply("", call(1, "run", command="rm -rf build")),
        reply("Ok."),
        reply("", call(2, "run", command="touch made")),
    ]
    session, choice, _ = start(qtbot, places, answers)
    choice.checks.append(reply("deny: It deletes the build folder."))
    # One the checker turns down doesn't run, and the agent is told why, without asking you.
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Clean up")
    result = choice.asked[1][-1]["results"][0]
    assert result["failed"] and "It deletes the build folder." in result["content"]
    assert "rm -rf build" in choice.checked[0][-1]["content"] and "in the sandbox" in choice.checked[0][-1]["content"]
    # Dangerous mode doesn't check.
    session.set_permissions("dangerous")
    choice.answers.append(reply("Done."))
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("List them")
    assert len(choice.checked) == 1
    session.close()


# The assistant checks commands unless the AI page picks the main model, which open tabs follow too.
@needs_bubblewrap
def test_the_assistant_checks_commands_by_default(qtbot, places):
    answers = [
        reply("", call(1, "run", command="touch a")),
        reply("Ok."),
        reply("", call(2, "run", command="touch b")),
        reply("Ok."),
    ]
    providers = Providers(answers)
    settings = Settings({"harness.permissions": "auto"})
    session = harness.session.Session(harness.sessions.Sessions(), places, None, settings, Theme(), Fonts(), providers)
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("List them")
    assert len(providers.assistant.checked) == 1 and providers.choice.checked == []
    settings.values["harness.checker"] = "main"
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("List them again")
    assert len(providers.assistant.checked) == 1 and len(providers.choice.checked) == 1
    session.close()


# A command in the scratchpad runs without asking in Ask mode, without being checked in Auto, and in Chat mode too.
@needs_bubblewrap
@pytest.mark.parametrize("mode", ["ask", "auto", "chat"])
def test_scratch_commands_neither_ask_nor_are_checked(qtbot, places, mode):
    answers = [reply("", call(1, "run", command="rm -rf build; echo ran", scratch=True)), reply("Done.")]
    session, choice, _ = start(qtbot, places, answers, mode=mode)
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Try it")
    assert choice.asked[1][-1]["results"][0]["content"].startswith("ran")
    assert choice.checked == []
    session.close()


# Commands that only read run in Auto mode without being checked; any that could do more are checked.
@pytest.mark.parametrize(("command", "cleared"), [("ls -la", True), ("rm -rf build", False)])
def test_commands_that_only_read_arent_checked(qtbot, command, cleared):
    ran = []
    calls = harness.calls.Calls(lambda: Choice([]), "auto", ran.append, lambda step: command, lambda: False)
    step = {"id": "call_1", "name": "run", "arguments": {"command": command}, "state": "waiting"}
    calls.take([step])
    assert ran == ([step] if cleared else []) and (step["state"] == "checking") != cleared
    calls.stop("Stopped")


def test_sandbox_can_be_turned_off(qtbot, places):
    answers = [reply("", call(1, "run", command="touch hi")), reply("Ok.")]
    session, choice, sessions = start(qtbot, places, answers)
    if session.problem:
        assert not session.command("sandbox", "")
        return
    assert session.command("sandbox", "") and session.unsandboxed
    assert any(segment["icon"] == harness.status.WARNING_ICON for segment in session.status.left._segments)
    choice.checks.append(reply("deny: It runs outside the sandbox."))
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Say hi")
    assert harness.session.UNSANDBOXED in choice.instructions[0]
    assert "outside the sandbox, as the user" in choice.checked[0][-1]["content"]
    assert sessions.load(pathlib.Path(session.target.toLocalFile()))["unsandboxed"] is True
    assert session.command("sandbox", "") and not session.unsandboxed


@needs_bubblewrap
def test_folders_can_be_added(qtbot, places):
    if not harness.pending.possible(places, harness.sessions.FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    other = places.parent / "other"
    other.mkdir()
    (other / "notes.txt").write_text("old")
    answers = [
        reply(
            "",
            call(1, "read_file", path=str(other / "notes.txt")),
            call(2, "write_file", path=str(other / "notes.txt"), content="new"),
            call(3, "run", command=f"echo made > {other}/made.txt"),
        ),
        reply("Done."),
    ]
    session, choice, sessions = start(qtbot, places, answers)
    for given in [str(pathlib.Path.home()), str(places), "missing"]:
        assert not session.command("add-dir", given)
    with qtbot.waitSignal(session.pick_folder):
        assert session.command("add-dir", "")
    assert session.command("add-dir", "../other") and session.added == [other.resolve()]
    assert any(segment["icon"] == harness.status.FOLDER_ICON for segment in session.status.left._segments)
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Change the other folder")
    assert str(other.resolve()) in choice.instructions[0]
    assert (other / "notes.txt").read_text() == "new" and (other / "made.txt").read_text() == "made\n"
    assert sessions.load(pathlib.Path(session.target.toLocalFile()))["added"] == [str(other.resolve())]
    # Its changes, by commands too, are undone like the workspace's.
    with qtbot.waitSignal(session.question) as asked:
        session.command("rewind", "")
    with qtbot.waitSignal(session.fill):
        session.answer(asked.args[0]["name"], "button")
    assert (other / "notes.txt").read_text() == "old" and not (other / "made.txt").exists()
    session.status.act("remove_folder", session.status.folders[0]["target"])
    assert session.added == []
    session.close()


@needs_bubblewrap
def test_rewind_puts_files_back_exactly(qtbot, places):
    if not harness.pending.possible(places, harness.sessions.FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    original = b"caf\xe9 au lait\n"
    (places / "latin.txt").write_bytes(original)
    (places / "other.txt").write_bytes(original)
    answers = [
        reply(
            "",
            call(1, "read_file", path="latin.txt"),
            call(2, "edit_file", path="latin.txt", old_text="lait", new_text="LAIT"),
            call(3, "run", command="sed -i s/lait/LAIT/ other.txt"),
        ),
        reply("Done."),
    ]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Shout")
    assert (places / "latin.txt").read_bytes() == (places / "other.txt").read_bytes() == b"caf\xe9 au LAIT\n"
    with qtbot.waitSignal(session.question) as asked:
        session.command("rewind", "")
    with qtbot.waitSignal(session.fill):
        session.answer(asked.args[0]["name"], "button")
    assert (places / "latin.txt").read_bytes() == (places / "other.txt").read_bytes() == original
    session.close()


def test_replace_is_undone_like_any_change(qtbot, places):
    (places / "logo.png").write_bytes(b"\x89PNG\0old")
    (places / "new.png").write_bytes(b"\x89PNG\0new")
    swap = call(2, "replace", path="logo.png", source="new.png")
    answers = [reply("", call(1, "read_file", path="logo.png"), swap), reply("Done.")]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Use the new logo")
    assert (places / "logo.png").read_bytes() == b"\x89PNG\0new"
    with qtbot.waitSignal(session.question) as asked:
        session.command("rewind", "")
    with qtbot.waitSignal(session.fill):
        session.answer(asked.args[0]["name"], "button")
    assert (places / "logo.png").read_bytes() == b"\x89PNG\0old"


def test_send_now_overrides_waiting(qtbot, places):
    answers = [reply("", call(1, "write_file", path="a.txt", content="x")), reply("Done."), reply("Second.")]
    session, choice, _ = start(qtbot, places, answers, mode="ask")
    session.assistant_choice.answers[:0] = [reply("wait"), reply("wait")]
    session.submit("Write a.txt")
    qtbot.waitUntil(lambda: len(rows(session)) == 2 and rows(session)[1]["output_actions"] != [])
    session.submit("Use y instead")
    session.submit("Then list the files")
    qtbot.waitUntil(lambda: [item["send"] for item in session._queue.items] == [False, False])
    assert rows(session)[2]["command_actions"] == [harness.queue.SEND_NOW]
    session.act("send", 2)
    assert rows(session)[2]["command_actions"] == []
    with qtbot.waitSignals([session.finished, session.finished], timeout=5000):
        session.act("approve", 1)
    assert choice.asked[1][-1]["content"] == f"{harness.session.SENT_WHILE_WORKING}\n\nUse y instead"
    assert choice.asked[2][-1]["content"] == "Then list the files"
    assert [turn["message"] for turn in session._turns] == ["Write a.txt", "Then list the files"]


def test_btw_asks_aside_while_working_and_idle(qtbot, places):
    answers = [reply("", call(1, "write_file", path="a.txt", content="x")), reply("It writes a.txt."), reply("Done.")]
    session, choice, _ = start(qtbot, places, answers, mode="ask")
    assert not session.command("btw", "")
    session.submit("Write a.txt")
    qtbot.waitUntil(lambda: len(rows(session)) == 2 and rows(session)[1]["output_actions"] != [])
    with qtbot.waitSignal(session.popup) as opened:
        assert session.command("btw", "What are you writing?")
    assert opened.args == ["btw", ""]
    qtbot.waitUntil(lambda: not session.btw["asking"])
    assert session.btw["answer"] == "It writes a.txt." and "It writes a.txt." in session.btw["text"]
    # It's asked as the agent is, with the call still waiting given as running.
    asked = choice.asked[1]
    assert asked[:-2] == choice.asked[0] + [asked[-3]] and asked[-3]["calls"]
    assert asked[-2] == {
        "role": "tool",
        "results": [{"id": "call_1", "name": "write_file", "content": "It's still running.", "failed": False}],
    }
    assert asked[-1] == {"role": "user", "content": f"{harness.session.BTW}\n\nWhat are you writing?"}
    assert choice.instructions[1] == choice.instructions[0]
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.act("approve", 1)
    assert all(harness.session.BTW not in str(message.get("content")) for message in choice.asked[2])
    assert len(rows(session)) == 2 and len(session._turns) == 1
    # Idle, it's asked after the whole session.
    choice.answers.append(reply("Yes."))
    session.command("btw", "Did it work?")
    qtbot.waitUntil(lambda: not session.btw["asking"])
    assert (choice.asked[3][-2]["role"], choice.asked[3][-2]["content"]) == ("assistant", "Done.")
    assert choice.asked[3][-1]["content"].endswith("Did it work?") and session.btw["answer"] == "Yes."
    assert len(rows(session)) == 2 and len(session._turns) == 1


def test_switching_mode_goes_round(qtbot, places):
    session, _, _ = start(qtbot, places, [], mode="ask")
    shown = [(session.mode, session.mode_style)]
    for _ in range(5):
        session.toggle_mode()
        shown.append((session.mode, session.mode_style))
    names = ["Ask", "Chat", "Dangerous", "Auto", "Ask", "Chat"]
    assert [name for name, _ in shown] == names
    assert len({style for _, style in shown}) == len(set(names))


def test_chat_changes_nothing(qtbot, places):
    answers = [
        reply("", call(1, "read_file", path="AGENTS.md"), call(2, "write_file", path="a.txt", content="x")),
        reply("Ok."),
    ]
    session, choice, _ = start(qtbot, places, answers, mode="chat")
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("What would you change?")
    results = choice.asked[1][-1]["results"]
    assert "Use tabs." in results[0]["content"] and not results[0]["failed"]
    assert results[1]["failed"] and "Chat mode" in results[1]["content"]
    assert not (places / "a.txt").exists()
    assert "Chat mode" in choice.instructions[0]


@needs_bubblewrap
def test_commands_run_outside_the_sandbox_once_its_off(qtbot, places):
    outside = places.parent / "outside.txt"
    outside.write_text("reached")
    command = f"cat {outside}"
    answers = [
        reply("", call(1, "run", command=command)),
        reply("Done."),
        reply("", call(2, "run", command=command)),
        reply("Done."),
    ]
    session, choice, _ = start(qtbot, places, answers, mode="auto")
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Read it in the sandbox")
    assert "reached" not in choice.asked[1][-1]["results"][0]["content"]
    assert session.command("sandbox", "")
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Read it outside")
    assert choice.asked[3][-1]["results"][0]["content"].startswith("reached")
    session.close()


# The agent tries things out in its scratchpad, which it's told of: a command there changes nothing else, even with the
# sandbox off, and what's written there isn't the session's change. The scratchpad is kept with the session, and goes
# with it.
@needs_bubblewrap
def test_the_scratchpad_is_the_agents_own(qtbot, places):
    session, choice, sessions = start(qtbot, places, [])
    scratch = session._scratch
    command = f"pwd; echo tried > tried.txt; cat try.py; echo changed > {places}/AGENTS.md"
    choice.answers = [
        reply("", call(1, "write_file", path=f"{scratch}/try.py", content="print(1)")),
        reply("", call(2, "run", command=command, scratch=True)),
        reply("Done."),
    ]
    assert session.command("sandbox", "")
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Try it out")
    result = choice.asked[2][-1]["results"][0]["content"]
    assert result.startswith(f"{scratch}\nprint(1)") and "(Exit status 1.)" in result
    assert (scratch / "tried.txt").read_text() == "tried\n"
    assert (places / "AGENTS.md").read_text() == "Use tabs."
    assert session._turns[0]["changes"] == {}
    assert str(scratch) in choice.instructions[0]
    path = pathlib.Path(session.target.toLocalFile())
    assert harness.sessions.scratchpad(path) == scratch
    session.close()
    assert scratch.exists()
    sessions.act("delete", PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString())
    assert not scratch.exists()


# A call making an artifact, whose name argument call's own would take.
def artifact(number, name, content):
    return {"id": f"call_{number}", "name": "make_artifact", "arguments": {"name": name, "content": content}}


# An artifact is made without asking, even in Chat mode, and opens in the browser, as its line does; it isn't the
# session's change, and goes with the session.
@pytest.mark.parametrize("mode", ["ask", "chat"])
def test_artifacts_open_in_the_browser(qtbot, places, monkeypatch, mode):
    opened = []
    monkeypatch.setattr(PySide6.QtGui.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    answers = [reply("", artifact(1, "logos", "<p>one</p>")), reply("Done.")]
    session, choice, sessions = start(qtbot, places, answers, mode=mode)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Show me logos")
    page = session._artifacts / "logos.html"
    assert page.read_text() == "<p>one</p>" and opened == [str(page)]
    assert choice.asked[1][-1]["results"][0]["content"] == f"Made {page}, and opened it in the user's browser."
    assert session._turns[0]["changes"] == {} and str(session._artifacts) in choice.instructions[0]
    step = next(step for step in session._turns[0]["steps"] if step.get("name") == "make_artifact")
    assert harness.transcript.line(step, session._files, {})[2] == page.as_uri()
    path = pathlib.Path(session.target.toLocalFile())
    assert harness.sessions.artifacts(path) == session._artifacts
    session.close()
    sessions.act("delete", PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString())
    assert not page.exists()


# Commands, in the scratchpad too, write beside an artifact, and the file tools change it without reading it first,
# since the agent made it. A fork has a copy, which its line leads to.
@needs_bubblewrap
def test_artifacts_are_reached_like_the_scratchpad(qtbot, places, monkeypatch):
    monkeypatch.setattr(PySide6.QtGui.QDesktopServices, "openUrl", lambda url: None)
    session, choice, sessions = start(qtbot, places, [])
    page = session._artifacts / "logos.html"
    choice.answers = [
        reply("", artifact(1, "logos", '<img src="one.svg">')),
        reply("", call(2, "edit_file", path=str(page), old_text="one", new_text="two")),
        reply("", call(3, "run", command=f"echo '<svg/>' > {session._artifacts}/two.svg", scratch=True)),
        reply("", call(4, "run", command=f"echo '<svg/>' > {session._artifacts}/three.svg")),
        reply("Done."),
    ]
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Show me logos")
    assert page.read_text() == '<img src="two.svg">'
    assert (session._artifacts / "two.svg").exists() and (session._artifacts / "three.svg").exists()
    assert session._turns[0]["changes"] == {}
    with qtbot.waitSignal(session.open) as opened:
        session.act("fork", 0)
    path = pathlib.Path(opened.args[0].toLocalFile())
    copy = harness.sessions.artifacts(path).resolve() / "logos.html"
    assert copy.read_text() == '<img src="two.svg">'
    steps = sessions.load(path)["turns"][0]["steps"]
    assert next(step for step in steps if step.get("name") == "make_artifact")["artifact"] == str(copy)
    session.close()


# The agent keeps memories of the workspace with its memory tools, without asking, even in Chat mode; they aren't the
# session's change. A later session is given them, each with its first lines, as they were when it started.
@pytest.mark.parametrize("mode", ["ask", "chat"])
def test_the_agent_keeps_memories(qtbot, places, mode):
    # A memory tool's call, whose name argument call's own would take.
    def memory(number, tool, **arguments):
        return {"id": f"call_{number}", "name": tool, "arguments": arguments}

    memories = harness.sessions.memories(str(places.resolve()))
    note = "Tabs, not spaces.\nThe user asked for tabs.\nIn every file.\nEven Makefiles."
    session, choice, _ = start(qtbot, places, [], mode=mode)
    choice.answers = [
        reply("", memory(1, "memorize", name="tabs", content=note), memory(2, "memorize", name="spare", content="x")),
        reply("", memory(3, "recall", query="TABS"), memory(4, "forget", name="spare")),
        reply("Saved."),
    ]
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Remember that I like tabs")
    assert (memories / "tabs.md").read_text() == note and not (memories / "spare.md").exists()
    assert choice.asked[2][-1]["results"][0]["content"] == (
        "tabs:\nTabs, not spaces.\nThe user asked for tabs.\nIn every file.\n(And 1 more line.)"
    )
    assert session._turns[0]["changes"] == {}
    assert "There are no memories yet." in choice.instructions[0]
    session.close()
    later, choice, _ = start(qtbot, places, [], mode=mode)
    choice.answers = [
        reply("", memory(1, "remember", name="tabs"), memory(2, "remember", name="../secrets")),
        reply("Done."),
    ]
    with qtbot.waitSignal(later.finished, timeout=20000):
        later.submit("What do I like?")
    assert "tabs:\nTabs, not spaces." in choice.instructions[0] and "Even Makefiles" not in choice.instructions[0]
    results = choice.asked[1][-1]["results"]
    assert results[0]["content"] == note
    assert results[1]["failed"] and "isn't a memory's name" in results[1]["content"]
    later.close()


# What's pending of a session's commands is kept in its folder once it runs one, and stays once its tab is closed.
@needs_bubblewrap
def test_pending_is_kept_in_the_sessions_folder(qtbot, places):
    if not harness.pending.possible(places, harness.sessions.FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    answers = [reply("", call(1, "run", command="touch made")), reply("Done.")]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Make it")
    pending = pathlib.Path(session.target.toLocalFile()).parent / "pending"
    assert (places / "made").exists() and sorted(path.name for path in pending.iterdir()) == ["state", "tmp"]
    session.close()
    assert pending.exists()


# A tab makes nothing in its workspace's folder until the agent works in it.
def test_a_tab_makes_nothing_until_it_works(qtbot, places):
    session, _, _ = start(qtbot, places, [])
    session.close()
    assert not harness.sessions.workspace_folder(str(places)).exists()


# Each workspace has a folder of its own, named for it, which sessions saved all together are moved to, with the tabs
# kept open; and its settings.toml goes over the shared settings in its sessions, and is changed only where it sets them.
def test_workspaces_have_their_own_folders_and_settings(qtbot, places, tmp_path):
    assert harness.sessions.workspace_folder("/home/me/Documents/low-orbit").name == "home-me-Documents-low-orbit"
    folder = harness.sessions.workspace_folder(str(places))
    old = harness.sessions.FOLDER / "2026-01-01-000000-abcd.json"
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps({"name": "Old", "workspace": str(places), "turns": []}))
    # And as they were saved after, as files in the workspace's folder, with their scratchpads beside them.
    later = folder / "sessions" / "2026-01-02-000000-abcd.json"
    later.parent.mkdir(parents=True)
    later.write_text(json.dumps({"name": "Later", "workspace": str(places), "turns": []}))
    (folder / "scratch" / later.stem).mkdir(parents=True)
    (folder / "scratch" / later.stem / "notes.txt").write_text("kept")
    (folder / "scratch" / "unsaved").mkdir()
    harness.sessions.TABS.write_text(json.dumps({str(places): [str(old)]}))
    sessions = harness.sessions.Sessions()
    moved = folder / "sessions" / old.stem / "session.json"
    assert not old.exists() and sessions.load(moved)["name"] == "Old"
    assert sessions.load(folder / "sessions" / later.stem / "session.json")["name"] == "Later"
    assert (folder / "sessions" / later.stem / "scratch" / "notes.txt").read_text() == "kept"
    assert not later.exists() and not (folder / "scratch").exists()
    assert (folder / "sessions" / "unsaved" / "scratch").is_dir()
    assert harness.sessions.reopened(str(places)) == [PySide6.QtCore.QUrl.fromLocalFile(str(moved))]
    shared = gui.settings.Settings(tmp_path / "settings.toml", "harness")
    shared.set("harness.permissions", "ask")
    (folder / "settings.toml").write_text('[harness]\npermissions = "chat"\n')
    session = harness.session.Session(sessions, places, None, shared, Theme(), Fonts(), Providers([]))
    assert session.permissions == "chat"
    own = shared.with_overrides(folder / "settings.toml")
    own.set("harness.permissions", "auto")
    own.set("harness.checker", "main")
    assert own.get("harness.permissions") == "auto" and shared.get("harness.permissions") == "ask"
    assert shared.get("harness.checker") == "main"
    session.close()


# A tab's default model is read through the settings it's given, like a workspace's own over the shared ones.
def test_a_tabs_default_model_follows_its_workspaces_settings(qtbot, tmp_path):
    class Listed(PySide6.QtCore.QObject):
        changed = PySide6.QtCore.Signal()

    shared = gui.settings.Settings(tmp_path / "settings.toml", "harness")
    shared.set("ai.model", "shared-model", own=True)
    (tmp_path / "own.toml").write_text('[harness.ai]\nmodel = "own-model"\n')
    providers = Listed()
    providers._settings, providers._models = shared, {}
    main = ai.providers.Choice(providers, "ai", ("fallback-model", "low"))
    assert ai.providers.Choice(providers, base=main).model == "shared-model"
    own = shared.with_overrides(tmp_path / "own.toml")
    assert ai.providers.Choice(providers, base=main, settings=own).model == "own-model"


def test_diffs_follow_the_theme(qtbot, places):
    (places / "kept.txt").write_text("before")
    edit = call(1, "edit_file", path="kept.txt", old_text="before", new_text="after")
    answers = [reply("", call(0, "read_file", path="kept.txt"), edit), reply("Done.")]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Change it")
    row = 1
    session.act("details:call_1", row)
    assert "#808080" in session.blocks.get(row, "output") and "+after" in session.blocks.get(row, "output")
    session._theme.color = lambda name: PySide6.QtGui.QColor("#123456")
    session._theme.changed.emit()
    assert "#123456" in session.blocks.get(row, "output")


def test_messages_include_and_attach_files(qtbot, places, tmp_path):
    outside = tmp_path / "picked.txt"
    outside.write_text("Picked by you.")
    session, choice, _ = start(qtbot, places, [reply("Read them.")])
    session.attach([PySide6.QtCore.QUrl.fromLocalFile(str(outside))])
    assert [chip["name"] for chip in session.attachments] == ["picked.txt"]
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Follow @[AGENTS.md]")
    sent = choice.asked[0][-1]
    assert [(file["name"], file["data"]) for file in sent["attachments"]] == [
        ("picked.txt", b"Picked by you."),
        ("AGENTS.md", b"Use tabs."),
    ]
    assert session.attachments == []
    assert [chip["name"] for chip in session.blocks.get(0, "attachments")] == ["picked.txt", "AGENTS.md"]


def test_a_missing_include_isnt_sent(qtbot, places):
    session, choice, _ = start(qtbot, places, [])
    with qtbot.waitSignal(session.fill) as filled:
        session.submit("Read @[nope.txt]")
    assert filled.args == ["Read @[nope.txt]"]
    assert choice.asked == [] and not session.busy


def test_fork_and_export(qtbot, places):
    (places / "kept.txt").write_text("before")
    edit = call(1, "edit_file", path="kept.txt", old_text="before", new_text="after")
    answers = [reply("", call(0, "read_file", path="kept.txt"), edit), reply("Done.")]
    session, _, sessions = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Change it")
    with qtbot.waitSignal(session.open) as opened:
        session.act("fork", 0)
    fork = sessions.load(pathlib.Path(opened.args[0].toLocalFile()))
    assert fork["name"].endswith("(fork)") and fork["workspace"] == str(places)
    assert len(fork["turns"]) == 1 and fork["turns"][0]["changes"] == {}
    assert session.command("export", "session.md")
    exported = (places / "session.md").read_text()
    assert "## You\n\nChange it" in exported and "```diff" in exported and "+after" in exported


def test_compacting_by_command_and_by_itself(qtbot, places):
    answers = [reply("One.", tokens=200_000), reply("Two."), reply("Three.")]
    session, choice, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("First")
    # The first request filled most of the context, so the next message waits for the session to be compacted.
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Second")
    assert session._compactor.summary == {"text": "A title", "turns": 1}
    assert "compacted to this summary:\n\nA title" in choice.instructions[1]
    assert [message["content"] for message in choice.asked[1]] == ["Second"]
    assert session.blocks.get(session._rows[1], "divider") == harness.session.DIVIDER
    assert session.command("compact", "")
    qtbot.waitUntil(lambda: not session.busy)
    assert session._compactor.summary["turns"] == 2
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Third")
    assert [message["content"] for message in choice.asked[2]] == ["Third"]


def test_pin_and_search(qtbot, places):
    session, _, sessions = start(qtbot, places, [reply("One."), reply("Two.")])
    # Pinned before its first message, it's pinned once it's saved.
    assert session.command("pin", "") and session.badges
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("First")
    saved = pathlib.Path(session.target.toLocalFile())
    assert sessions.pinned(saved) and sessions.load(saved)["pinned"]
    assert sessions.find(places)[0]["icon_button"]["name"] == "unpin"
    assert session.command("pin", "") and not sessions.pinned(saved) and not session.badges
    assert session.search
    assert session.command("search", "") and not session.search
    assert sessions.load(saved)["search"] is False


@needs_bubblewrap
def test_running_commands_are_named_and_killed(qtbot, places):
    session, choice, _ = start(qtbot, places, [reply("", call(1, "run", command="sleep 30")), reply("Done.")])
    session.submit("Wait a while")
    qtbot.waitUntil(lambda: bool(session.running_commands), timeout=10000)
    status = session.status
    icon = [
        status.left.data(status.left.index(row), status.left.FIRST_ROLE + 1) for row in range(status.left.rowCount())
    ]
    assert "" in icon and not any("sleep" in text for text in icon)
    assert status.commands[0]["text"] == "sleep 30" and status.commands[0]["detail"].endswith("s")
    status.name_commands()
    qtbot.waitUntil(lambda: status.commands[0]["text"] == "A title", timeout=5000)
    with qtbot.waitSignal(session.finished, timeout=10000):
        status.act("kill", status.commands[0]["target"])
    result = choice.asked[1][-1]["results"][0]["content"]
    assert "The user killed it." in result
    assert session.last_output() == "Done."
    session.close()


@needs_bubblewrap
def test_commands_in_the_background(qtbot, places):
    script = "for i in 1 2 3; do echo line $i; sleep 0.1; done; sleep 30"
    answers = [
        reply("", call(1, "run", command=script, background=True)),
        reply("Started."),
        reply("", call(2, "command_output", id="bg-1")),
        reply("", call(3, "kill_command", id="bg-1")),
        reply("Done."),
    ]
    session, choice, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=10000):
        session.submit("Start it")
    assert "background as bg-1" in choice.asked[1][-1]["results"][0]["content"]
    # It goes on after the turn, and its block shows what it prints.
    assert [step["arguments"]["command"] for step in session.running_commands] == [script]
    row = 1
    assert "Started for i in 1 2 3" in session.blocks.get(row, "output")
    session.act("details:call_1", row)
    qtbot.waitUntil(lambda: "line 3" in session.blocks.get(row, "output"), timeout=10000)
    with qtbot.waitSignal(session.finished, timeout=10000):
        session.submit("Check it")
    output = choice.asked[3][-1]["results"][0]["content"]
    assert "line 1" in output and "(It's still running.)" in output
    assert choice.asked[4][-1]["results"][0]["content"] == "Killed it."
    assert session.running_commands == [] and "it ended, exit 137" in session.blocks.get(row, "output")
    session.close()


# Subagents answer their prompts; the tab's agent hands out two tasks, goes on, and notes each subagent's end.
def splitting(messages, instructions):
    last = messages[-1]
    if "You're a subagent" in instructions:
        return reply("Found it.")
    if last["role"] == "user" and last["content"].startswith("(Background)"):
        return reply("Noted.")
    if last["role"] == "tool":
        return reply("They're on it.")
    tasks = [
        call(1, "task", description="Look around", prompt="List the files."),
        call(2, "task", description="Read the rules", prompt="Read AGENTS.md."),
    ]
    return reply("", *tasks)


def test_subagents_work_in_the_background(qtbot, places):
    session, choice, _ = start(qtbot, places, splitting)
    session.submit("Split it up")

    # Each subagent's end is told, with the results of the agent's calls if it's still working, or else in a turn of
    # its own; the last request has them all.
    def told():
        return [m for m in choice.asked[-1] if m["role"] == "user" and m["content"].startswith("(Background)")]

    qtbot.waitUntil(lambda: not session.busy and len(told()) == 2, timeout=10000)
    first = session._turns[0]["messages"]
    assert all("in the background" in result["content"] for result in first[1]["results"])
    assert all(message["content"].startswith("(Background) The subagent") for message in told())
    assert [file["data"] for message in told() for file in message["attachments"]] == [b"Found it.", b"Found it."]
    assert sum("You're a subagent" in told for told in choice.instructions) == 2
    assert "Subagent: Look around" in session.blocks.get(1, "output")
    with qtbot.waitSignal(session.open) as opened:
        session.act("transcript:call_1", 1)
    key = opened.args[0].path()
    subagent = harness.subagents.SUBAGENTS[key]
    assert subagent.read_only and subagent.name == "Look around" and subagent.last_output() == "Found it."
    session.close()
    assert key not in harness.subagents.SUBAGENTS


def test_a_subagent_waits_for_you(qtbot, places):
    def writing(messages, instructions):
        last = messages[-1]
        if "You're a subagent" in instructions:
            return (
                reply("", call(2, "write_file", path="a.txt", content="hi"))
                if last["role"] == "user"
                else reply("Wrote it.")
            )
        if last["role"] == "user" and last["content"].startswith("(Background)"):
            return reply("It's written.")
        if last["role"] == "tool":
            return reply("A subagent is on it.")
        return reply("", call(1, "task", description="Write it", prompt="Write a.txt."))

    session, _, _ = start(qtbot, places, writing, mode="ask")
    # The tab's agent doesn't wait for it.
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Have it written")
    qtbot.waitUntil(lambda: session.status.subagents[0]["text"].endswith("(waiting for you)"), timeout=5000)
    assert session.status.subagents[0]["detail"].endswith(" tokens")
    left = session.status.left
    styles = [left.data(left.index(row), left.FIRST_ROLE + 2) for row in range(left.rowCount())]
    assert "yellow" in styles
    subagent = session.subagents[0]
    asking = next(r for r in range(subagent.blocks.rowCount()) if subagent.blocks.get(r, "output_actions"))
    subagent.act("approve", asking)
    qtbot.waitUntil(lambda: session.last_output() == "It's written.", timeout=10000)
    assert (places / "a.txt").read_text() == "hi"


@needs_bubblewrap
# Makes folder a repository, with what it has committed, and gives what runs git there.
def repository(folder):
    def git(*arguments):
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(folder), *arguments]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout

    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "start")
    return git


def test_commands_changes_are_the_sessions(qtbot, places, monkeypatch):
    if not harness.pending.possible(places, harness.sessions.FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    opened = []
    monkeypatch.setattr(harness.diffs.DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    (places / "a.txt").write_text("one\n")
    (places / "other.txt").write_text("other\n")
    git = repository(places)
    (places / "other.txt").write_text("not the session's\n")
    answers = [
        reply("", call(1, "run", command="echo two > a.txt && mkdir sub && cd sub && export SHOWN=1")),
        reply("", call(2, "run", command='pwd; echo "x=$SHOWN"')),
        reply("Done."),
    ]
    session, choice, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=10000):
        session.submit("Change it")
    # The second command started where the first ended, with what it exported.
    assert f"{places / 'sub'}\nx=1" in choice.asked[2][-1]["results"][0]["content"]
    assert (places / "a.txt").read_text() == "two\n"
    # /git opens a worktree that has only what the session changed, and staging there stages it in the repository.
    assert session.command("git", "") is True
    [(folder,)] = opened
    shown = subprocess.run(
        ["git", "-C", str(folder), "status", "--porcelain"], check=True, capture_output=True, text=True
    )
    assert shown.stdout == " M a.txt\n"
    subprocess.run(["git", "-C", str(folder), "add", "a.txt"], check=True)
    qtbot.waitUntil(lambda: git("status", "--porcelain") == "M  a.txt\n M other.txt\n", timeout=5000)
    git("reset", "-q")
    # Rewinding can undo what the command changed.
    with qtbot.waitSignal(session.question) as asked:
        session.command("rewind", "")
    session.answer(asked.args[0]["name"], "button")
    assert (places / "a.txt").read_text() == "one\n"
    assert session.command("git", "") is False
    session.close()
    # The review is kept with the session; deleting the session deletes it, and the repository forgets it.
    assert folder.exists() and git("worktree", "list").count("\n") == 2
    harness.review.forget(folder.parent.parent)
    assert not folder.exists() and git("worktree", "list").count("\n") == 1


@needs_bubblewrap
# With the sandbox off, and in the background, what commands change in the workspace still counts as the session's.
def test_unsandboxed_and_background_changes_are_the_sessions(qtbot, places, monkeypatch):
    if not harness.pending.possible(places, harness.sessions.FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")
    opened = []
    monkeypatch.setattr(harness.diffs.DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    repository(places)
    # It waits for the test to say, by a file outside the workspace, which it reaches with the sandbox off.
    go = places.parent / "go"
    later = f"until [ -e {go} ]; do sleep 0.1; done; echo later > later.txt"
    direct = "echo now > now.txt; sleep 30"
    answers = [
        reply("", call(1, "run", command=f"cat {places.parent / 'outside.txt'} > a.txt")),
        reply("Done."),
        reply(
            "",
            call(2, "run", command=later, background=True),
            call(3, "run", command=direct, background=True, direct=True),
        ),
        reply("Started."),
        # It's told once the first one ends.
        reply("Noted."),
    ]
    (places.parent / "outside.txt").write_text("reached\n")
    # Dangerous mode, so nothing asks about commands once the sandbox is off.
    session, _, _ = start(qtbot, places, answers, mode="dangerous")
    assert session.command("sandbox", "")
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Change it with the sandbox off")
    assert (places / "a.txt").read_text() == "reached\n"
    with qtbot.waitSignal(session.finished, timeout=20000):
        session.submit("Start them")
    # A direct one writes at once; the other, only once it ends, and what it wrote counts as the session's.
    qtbot.waitUntil(lambda: (places / "now.txt").exists(), timeout=30000)
    assert not (places / "later.txt").exists()
    go.touch()
    qtbot.waitUntil(lambda: (places / "later.txt").exists() and not session.busy, timeout=20000)
    assert session.command("git", "") is True
    [(folder,)] = opened
    assert sorted(path.name for path in folder.iterdir()) == [".git", "a.txt", "later.txt"]
    session.close()


@needs_bubblewrap
def test_background_commands_tell_when_they_end(qtbot, places):
    def building(messages, instructions):
        last = messages[-1]
        if last["role"] == "user" and last["content"].startswith("(Background) The command"):
            return reply("The build finished.")
        if last["role"] == "tool":
            return reply("Started it.")
        return reply("", call(1, "run", command="sleep 0.5; echo built", background=True))

    session, _, _ = start(qtbot, places, building)
    session.submit("Build it")
    qtbot.waitUntil(lambda: session.last_output() == "The build finished.", timeout=15000)
    told = session._turns[1]
    assert told["message"].startswith("(Background) The command bg-1") and "exit status 0" in told["message"]
    assert "built" in base64.b64decode(told["included"][0]["data"]).decode()
    session.close()


def test_the_agent_doesnt_sleep_on_background_work(qtbot, places):
    def waiting(messages, instructions):
        last = messages[-1]
        if "You're a subagent" in instructions:
            return reply("", call(2, "write_file", path="a.txt", content="hi"))
        if last["role"] == "tool" and last["results"][0]["name"] == "task":
            return reply("", call(3, "run", command="sleep 10"))
        if last["role"] == "tool":
            return reply("Ok.")
        return reply("", call(1, "task", description="Write it", prompt="Write a.txt."))

    session, choice, _ = start(qtbot, places, waiting, mode="ask")
    session.submit("Have it written")
    assert session.stoppable
    qtbot.waitUntil(lambda: session.last_output() == "Ok.", timeout=10000)
    refused = [m for m in choice.asked[-1] if m["role"] == "tool"][-1]["results"][0]
    assert refused["failed"] and refused["content"] == harness.calls.WAITING
    assert not session.stoppable
    session.close()


# A subagent that leaves work running in the background isn't done until that's told and it's idle again.
@needs_bubblewrap
def test_a_subagent_is_done_once_its_background_work_is(qtbot, places):
    def building(messages, instructions):
        last = messages[-1]
        if "You're a subagent" in instructions:
            if last["role"] == "user" and last["content"].startswith("(Background)"):
                return reply("Built it.")
            if last["role"] == "tool":
                return reply("Started.")
            return reply("", call(2, "run", command="sleep 0.3; echo built", background=True))
        if last["role"] == "user" and last["content"].startswith("(Background)"):
            return reply("Noted.")
        if last["role"] == "tool":
            return reply("On it.")
        return reply("", call(1, "task", description="Build it", prompt="Build it."))

    session, _, _ = start(qtbot, places, building)
    session.submit("Have it built")
    qtbot.waitUntil(lambda: session.last_output() == "Noted.", timeout=15000)
    told = session._turns[-1]
    assert told["note"] and base64.b64decode(told["included"][0]["data"]) == b"Built it."
    session.close()


# Retrying or rewinding stops what the dropped turns started: it isn't told of later, and its changes can be undone.
@needs_bubblewrap
def test_rewinding_stops_what_its_turns_started(qtbot, places):
    if not harness.pending.possible(places, harness.sessions.FOLDER):
        pytest.skip("bubblewrap can't mount a layer here")

    def starting(messages, instructions):
        last = messages[-1]
        if "You're a subagent" in instructions:
            if last["role"] == "tool":
                return reply("", call(4, "run", command="sleep 30"))
            return reply("", call(3, "write_file", path="a.txt", content="hi"))
        if last["role"] == "tool":
            return reply("On it.")
        if last["role"] == "user" and last["content"].startswith("(Background)"):
            return reply("Told.")
        work = call(1, "task", description="Write it", prompt="Write a.txt.")
        return reply("", work, call(2, "run", command="echo x > b.txt; echo written; sleep 30", background=True))

    session, _, _ = start(qtbot, places, starting)
    with qtbot.waitSignal(session.finished, timeout=10000):
        session.submit("Start things")
    [subagent] = session.subagents
    qtbot.waitUntil(lambda: (places / "a.txt").exists() and subagent._commands._command is not None, timeout=10000)
    qtbot.waitUntil(
        lambda: "written" in harness.transcript.plain(session._commands._background["bg-1"]["data"]), timeout=10000
    )
    with qtbot.waitSignal(session.question) as asked:
        session.command("rewind", "")
    question = asked.args[0]
    assert "a.txt" in question["text"] and "background" in question["text"]
    session.answer(question["name"], "button")
    assert not (places / "a.txt").exists() and not (places / "b.txt").exists()
    assert session.subagents == [] and session.running_commands == []
    qtbot.wait(500)
    assert not session.busy and session._turns == []
    session.clear()
    session.close()


# Sleeping is turned down only while something will report back, not beside a server that goes on until it's stopped.
@needs_bubblewrap
def test_the_agent_can_sleep_beside_a_server(qtbot, places):
    answers = [
        reply("", call(1, "run", command="sleep 30", background=True, direct=True)),
        reply("", call(2, "run", command="sleep 0.1; echo up")),
        reply("Up."),
    ]
    session, choice, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=10000):
        session.submit("Start the server")
    result = choice.asked[2][-1]["results"][0]
    assert not result.get("failed") and "up" in result["content"]
    session.close()


# The checker is told what the user asked, never a note the harness started a turn with.
@needs_bubblewrap
def test_the_checker_isnt_told_notes_as_asked(qtbot, places):
    def checking(messages, instructions):
        last = messages[-1]
        told = any(m["role"] == "user" and m["content"].startswith("(Background)") for m in messages)
        if last["role"] == "tool":
            return reply("Checked." if told else "Started it.")
        if told:
            return reply("", call(2, "run", command="touch after"))
        return reply("", call(1, "run", command="sleep 0.3", background=True))

    session, choice, _ = start(qtbot, places, checking)
    session.submit("Build it")
    qtbot.waitUntil(lambda: session.last_output() == "Checked.", timeout=15000)
    asked = choice.checked[-1][0]["content"]
    assert asked.startswith("What the user asked:\n\nBuild it") and "(Background)" not in asked
    assert session.command("export", "out.md") is True
    exported = (places / "out.md").read_text()
    assert "## Harness" in exported and "exit status 0" in exported
    session.close()


# The harness's notes aren't shown, whether they go with the agent's results or start a turn, nor once it's reopened:
# only your message has a block of its own.
def test_notes_arent_shown(qtbot, places):
    session, choice, sessions = start(qtbot, places, splitting)
    session.submit("Split it up")

    def told():
        return [m for m in choice.asked[-1] if m["role"] == "user" and m["content"].startswith("(Background)")]

    qtbot.waitUntil(lambda: not session.busy and len(told()) == 2, timeout=10000)

    def shown(tab):
        blocks = tab.blocks
        commands = [blocks.get(row, "command") for row in range(blocks.rowCount())]
        outputs = [blocks.get(row, "output") for row in range(blocks.rowCount())]
        return [command for command in commands if command], outputs

    commands, outputs = shown(session)
    assert commands == ["Split it up"]
    assert not any("(Background)" in output for output in outputs)
    assert any("Noted." in output for output in outputs)
    path = session._path
    session.close()
    providers = Providers(splitting)
    settings = Settings({"harness.permissions": "auto"})
    reopened = harness.session.Session(sessions, places, path, settings, Theme(), Fonts(), providers)
    assert shown(reopened)[0] == ["Split it up"]
    commands, outputs = shown(reopened)
    assert commands == ["Split it up"] and outputs[0] == ""
    assert not any("(Background)" in output for output in outputs)
    assert any("Noted." in output for output in outputs)
    reopened.close()


# The status bar shows the files the session changed as git has them, like the terminal's git segment, but for only those
# files, and without the branch.
def test_git_segment_shows_the_sessions_files(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(harness.diffs.DiffApps, "open", lambda self, *folders: opened.append(folders) or True)

    def git(*arguments):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments], cwd=places, check=True)

    (places / "kept.txt").write_text("before\n")
    (places / "other.txt").write_text("not the session's\n")
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "start")
    (places / "other.txt").write_text("changed by you\n")
    answers = [
        reply(
            "",
            call(1, "read_file", path="kept.txt"),
            call(2, "edit_file", path="kept.txt", old_text="before", new_text="after"),
            call(3, "write_file", path="made file.txt", content="new"),
        ),
        reply("Done."),
    ]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Change things")

    def segment():
        session.status.refresh()
        return next((s["text"] for s in session.status.left._segments if s["action"] == "git"), None)

    qtbot.waitUntil(lambda: segment() == "!1 ?1", timeout=5000)
    git("add", "kept.txt")
    qtbot.waitUntil(lambda: segment() == "+1 ?1", timeout=5000)
    rows = [(row["kind"], row["text"], row.get("insert")) for row in session.status.changes]
    assert rows == [
        ("item", "Review and stage", None),
        ("heading", "Staged", None),
        ("item", "kept.txt", "@kept.txt"),
        ("heading", "Untracked", None),
        ("item", "made file.txt", "@[made file.txt]"),
    ]
    # Its first row does what /git does.
    session.status.review()
    assert len(opened) == 1
    session.close()


# What's changed in the review window's files, as by discarding a change or deleting a file, is changed the same in the
# workspace, and the other way; a file put back drops out of the next review.
def test_the_review_follows_the_workspace(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(harness.diffs.DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    (places / "a.txt").write_text("one\n")
    git = repository(places)
    answers = [
        reply(
            "",
            call(1, "read_file", path="a.txt"),
            call(2, "edit_file", path="a.txt", old_text="one", new_text="two"),
            call(3, "write_file", path="new.txt", content="new\n"),
        ),
        reply("Done."),
    ]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Change things")
    assert session.command("git", "") is True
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
    assert session.command("git", "") is False
    session.close()
    assert folder.exists()


# /git makes the review from the session's patch, rebased onto what's current: a file staged differently since gets the
# session's change merged in, and where both changed the same lines, conflict markers, whose resolution is carried to
# the workspace.
def test_the_review_is_rebased_onto_whats_current(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(harness.diffs.DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    (places / "a.txt").write_text("one\ntwo\nthree\n")
    (places / "b.txt").write_text("x\n")
    git = repository(places)
    answers = [
        reply(
            "",
            call(1, "read_file", path="a.txt"),
            call(2, "edit_file", path="a.txt", old_text="one", new_text="ONE"),
            call(3, "read_file", path="b.txt"),
            call(4, "edit_file", path="b.txt", old_text="x", new_text="session"),
        ),
        reply("Done."),
    ]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Change things")
    # Since, other changes to the same files are staged, and the workspace still has the session's.
    for name, staged in (("a.txt", "one\ntwo\nTHREE\n"), ("b.txt", "staged\n")):
        kept = (places / name).read_text()
        (places / name).write_text(staged)
        git("add", name)
        (places / name).write_text(kept)
    assert session.command("git", "") is True
    [(folder,)] = opened
    assert (pathlib.Path(session.target.toLocalFile()).parent / "changes.patch").is_file()
    assert (folder / "a.txt").read_text() == "ONE\ntwo\nTHREE\n"
    assert (folder / "b.txt").read_text() == "<<<<<<< Current\nstaged\n=======\nsession\n>>>>>>> Session\n"
    # Resolving the conflict for what's current carries it to the workspace; the rest is left as it was.
    (folder / "b.txt").write_text("staged\n")
    qtbot.waitUntil(lambda: (places / "b.txt").read_text() == "staged\n", timeout=5000)
    assert (places / "a.txt").read_text() == "ONE\ntwo\nthree\n"
    session.close()


# What's staged in the repository from outside while the review is open shows there too, and staging in the review after
# doesn't undo it.
def test_the_review_follows_staging_from_outside(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(harness.diffs.DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    (places / "a.txt").write_text("one\ntwo\nthree\nfour\nfive\n")
    (places / "b.txt").write_text("x\n")
    git = repository(places)
    answers = [
        reply(
            "",
            call(1, "read_file", path="a.txt"),
            call(2, "edit_file", path="a.txt", old_text="one", new_text="ONE"),
            call(3, "edit_file", path="a.txt", old_text="five", new_text="FIVE"),
            call(4, "read_file", path="b.txt"),
            call(5, "edit_file", path="b.txt", old_text="x", new_text="y"),
        ),
        reply("Done."),
    ]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Change things")
    assert session.command("git", "") is True
    [(folder,)] = opened

    def status(where):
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
    qtbot.waitUntil(lambda: status(folder) == "MM a.txt\n M b.txt\n", timeout=5000)
    subprocess.run(["git", "-C", str(folder), "add", "b.txt"], check=True)
    qtbot.waitUntil(lambda: status(places) == "MM a.txt\nM  b.txt\n", timeout=5000)
    staged = git("diff", "--cached", "a.txt")
    assert "+ONE" in staged and "FIVE" not in staged
    session.close()


# A repository with nothing committed yet can be reviewed too, from an empty commit, which no branch gets.
def test_review_without_a_commit(qtbot, places, monkeypatch):
    opened = []
    monkeypatch.setattr(harness.diffs.DiffApps, "open", lambda self, *folders: opened.append(folders) or True)
    subprocess.run(["git", "init", "-q", str(places)], check=True)
    answers = [reply("", call(1, "write_file", path="newfile", content="")), reply("Done.")]
    session, _, _ = start(qtbot, places, answers)
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit("Touch a file")
    assert session.command("git", "") is True
    [(folder,)] = opened

    def status(where):
        return subprocess.run(
            ["git", "-C", str(where), "status", "--porcelain"], check=False, capture_output=True, text=True
        ).stdout

    assert status(folder) == "?? newfile\n"
    subprocess.run(["git", "-C", str(folder), "add", "newfile"], check=True)
    qtbot.waitUntil(lambda: "A  newfile\n" in status(places), timeout=5000)
    branches = subprocess.run(["git", "-C", str(places), "branch"], check=False, capture_output=True, text=True).stdout
    assert branches == ""
    session.close()
