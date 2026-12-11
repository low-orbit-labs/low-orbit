import json

import pytest

import chat.chats
import chat.session
import test_harness


@pytest.fixture
def chats(tmp_path, monkeypatch):
    monkeypatch.setattr(chat.chats, "FOLDER", tmp_path / "chats")
    return chat.chats.Chats()


def start(qtbot, chats, answers):
    providers = test_harness.Providers(answers)
    session = chat.session.Session(chats, None, test_harness.Theme(), test_harness.Fonts(), providers)
    return session, providers


def send(qtbot, session, text):
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit(text)


def test_a_chat_is_named_counted_and_saved(qtbot, chats):
    session, providers = start(qtbot, chats, [test_harness.reply("Hello.", tokens=7)])
    send(qtbot, session, "Hi")
    qtbot.waitUntil(lambda: session.name == "A title", timeout=5000)
    saved = json.loads(next(chat.chats.FOLDER.glob("*.json")).read_text())
    assert saved["turns"][0]["reply"] == "Hello."
    # The reply's, and the title's.
    assert saved["tokens"] == 8


def test_compacting_by_command_and_by_itself(qtbot, chats):
    session, providers = start(qtbot, chats, [test_harness.reply("One."), test_harness.reply("Two.", tokens=200_000)])
    send(qtbot, session, "First")
    assert session.command("compact", "")
    qtbot.waitUntil(lambda: session._compactor.summary == {"text": "A title", "turns": 1}, timeout=5000)
    assert not session.command("compact", "")
    send(qtbot, session, "Second")
    assert "compacted to this summary:\n\nA title" in providers.choice.instructions[-1]
    assert [message["content"] for message in providers.choice.asked[-1]] == ["Second"]
    providers.choice.answers.append(test_harness.reply("Three."))
    send(qtbot, session, "Third")
    assert session._compactor.summary["turns"] == 2
    assert [message["content"] for message in providers.choice.asked[-1]] == ["Third"]


def test_attachments_go_with_the_next_message(qtbot, chats, tmp_path):
    session, providers = start(qtbot, chats, [test_harness.reply("Read.")])
    note = tmp_path / "note.txt"
    note.write_text("Remember this.")
    session.attach([note.as_uri(), "https://example.com/a.txt"])
    assert [chip["name"] for chip in session.attachments] == ["note.txt"]
    session.detach(0)
    assert session.attachments == []
    session.attach([note.as_uri()])
    send(qtbot, session, "")
    assert session.attachments == []
    assert "Remember this." in str(providers.choice.asked[-1])
