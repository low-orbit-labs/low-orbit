import json

import fakes
import pytest

import ai.backends.kokoro
import ai.outputspeech
import chat.chats
import chat.session
import gui.commands
import gui.settings
import gui.sounds


@pytest.fixture
def chats(tmp_path, monkeypatch):
    monkeypatch.setattr(chat.chats, "FOLDER", tmp_path / "chats")
    return chat.chats.Chats()


def start(qtbot, chats, answers):
    accounts = fakes.Accounts(answers)
    speaker = ai.outputspeech.Speaker(fakes.Settings({}), accounts, gui.sounds.Player())
    session = chat.session.Session(chats, speaker, None, fakes.Theme(), fakes.Fonts(), accounts)
    return session, accounts


# Fakes Kokoro, the chat's default reader: it records what it's asked to say, and playing ends at once, silently.
@pytest.fixture
def said(monkeypatch):
    texts = []

    def say(text):
        texts.append(text)
        return b"\0\0", 24000

    monkeypatch.setattr(ai.backends.kokoro.Kokoro, "saying", lambda kokoro, voice: say)
    monkeypatch.setattr(gui.sounds.Player, "play", lambda player, pcm, rate: player.finished.emit())
    return texts


def send(qtbot, session, text):
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit(text)


def test_a_chat_is_named_counted_and_saved(qtbot, chats):
    session, _ = start(qtbot, chats, [fakes.reply("Hello.", tokens=7)])
    send(qtbot, session, "Hi")
    qtbot.waitUntil(lambda: session.name == "A title", timeout=5000)
    saved = json.loads(next(chat.chats.FOLDER.glob("*.json")).read_text())
    assert saved["turns"][0]["reply"] == "Hello."
    # The reply's tokens plus the title's.
    assert saved["tokens"] == 8


def test_compacting_by_command_and_by_itself(qtbot, chats):
    session, accounts = start(qtbot, chats, [fakes.reply("One."), fakes.reply("Two.", tokens=200_000)])
    send(qtbot, session, "First")
    assert session.command("compact", "")
    qtbot.waitUntil(lambda: session._compactor.summary == {"text": "A title", "turns": 1}, timeout=5000)
    assert not session.command("compact", "")
    send(qtbot, session, "Second")
    assert "compacted to this summary:\n\nA title" in accounts.choice.instructions[-1]
    assert [message["content"] for message in accounts.choice.asked[-1]] == ["Second"]
    accounts.choice.answers.append(fakes.reply("Three."))
    send(qtbot, session, "Third")
    assert session._compactor.summary["turns"] == 2
    assert [message["content"] for message in accounts.choice.asked[-1]] == ["Third"]


def test_attachments_go_with_the_next_message(qtbot, chats, tmp_path):
    session, accounts = start(qtbot, chats, [fakes.reply("Read.")])
    note = tmp_path / "note.txt"
    note.write_text("Remember this.")
    session.attachments.attach([note.as_uri(), "https://example.com/a.txt"])
    assert [chip["name"] for chip in session.attachments.chips] == ["note.txt"]
    session.attachments.detach(0)
    assert session.attachments.chips == []
    session.attachments.attach([note.as_uri()])
    send(qtbot, session, "")
    assert session.attachments.chips == []
    assert "Remember this." in str(accounts.choice.asked[-1])


def test_replies_are_read_aloud(qtbot, chats, said):
    session, _ = start(qtbot, chats, [fakes.reply("# Hi\n\nOne. Two.\n\n```\ncode\n```"), fakes.reply("Three.")])

    # A reply being read has the button that stops it.
    def reading():
        rows = range(session.blocks.rowCount())
        return any(chat.session.READING_BUTTON in session.blocks.get(row, "output_actions") for row in rows)

    # Nothing has replied yet.
    assert not session.command("read", "")
    assert session.command("voice", "")
    assert session.voice
    send(qtbot, session, "First")
    qtbot.waitUntil(lambda: not reading(), timeout=5000)
    assert said == ["Hi.", "One.", "Two."]
    said.clear()
    # With voice off again, the next reply isn't read until /read.
    assert session.command("voice", "")
    send(qtbot, session, "Second")
    assert said == []
    assert session.command("read", "")
    qtbot.waitUntil(lambda: said == ["Three."], timeout=5000)
    qtbot.waitUntil(lambda: not reading(), timeout=5000)


def test_sound_turns_sound_effects_off_and_on(qtbot, chats, tmp_path, monkeypatch):
    played = []
    monkeypatch.setattr(gui.sounds.Player, "play", lambda player, pcm, rate: played.append(rate))
    session, _ = start(qtbot, chats, [])
    sounds = gui.sounds.Sounds(gui.settings.Settings(tmp_path / "settings.toml", "chat"))
    commands = gui.commands.Commands(None, sounds)
    assert commands.run(session, "/sound") == "done"
    assert not sounds.enabled
    assert played == []
    # Turned on again, a sound plays.
    assert commands.run(session, "/sound") == "done"
    assert sounds.enabled
    assert played == [gui.sounds.RATE]


# A line that looks like a meta-command but isn't one of the app's isn't sent: it stays in the input to fix. Paths
# aren't mistaken for meta-commands.
def test_meta_commands_the_app_hasnt_got_are_kept(qtbot, chats, tmp_path):
    session, _ = start(qtbot, chats, [])
    commands = gui.commands.Commands(None, gui.sounds.Sounds(gui.settings.Settings(tmp_path / "s.toml", "chat")))
    assert "nonsense" not in gui.commands.COMMANDS
    assert commands.run(session, "/nonsense") == "failed"
    assert commands.run(session, "/nonsense with words") == "failed"
    assert commands.run(session, "/usr/bin/ls -l") == "other"
    assert commands.run(session, "/tmp is full") == "other"
    assert commands.run(session, "/rename A name") == "done"
    assert session.blocks.rowCount() == 0


# Kokoro reads aloud until another is picked. A saved voice that Kokoro no longer has falls back to its default.
def test_kokoro_reads_until_another_is_picked(qtbot, tmp_path):
    settings = gui.settings.Settings(tmp_path / "settings.toml", "chat")
    speaker = ai.outputspeech.Speaker(settings, fakes.Accounts([]), gui.sounds.Player())
    assert speaker.summary == "Kokoro · Heart"
    speaker.choose_voice("bm_george")
    assert speaker.summary == "Kokoro · George"
    settings.set("speech.voices.kokoro", "gone")
    assert speaker.summary == "Kokoro · Heart"
    # Only the picked model's voices are listed.
    assert len(speaker.voices) == 20
    assert speaker.voices[0] == {"id": "af_heart", "name": "Heart", "tip": "Heart, American woman"}
