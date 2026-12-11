import json

import pytest

import chat.chats
import chat.kokoro
import chat.session
import chat.speaker
import gui.commands
import gui.settings
import gui.sounds
import test_harness


@pytest.fixture
def chats(tmp_path, monkeypatch):
    monkeypatch.setattr(chat.chats, "FOLDER", tmp_path / "chats")
    return chat.chats.Chats()


def start(qtbot, chats, answers):
    providers = test_harness.Providers(answers)
    speaker = chat.speaker.Speaker(test_harness.Settings({}), providers)
    session = chat.session.Session(chats, speaker, None, test_harness.Theme(), test_harness.Fonts(), providers)
    return session, providers


# Kokoro, the voice the chat reads with until another is picked, keeping what it's asked to say, and playing nothing,
# at once.
@pytest.fixture
def said(monkeypatch):
    texts = []

    def say(text):
        texts.append(text)
        return b"\0\0", 24000

    monkeypatch.setattr(chat.kokoro.Kokoro, "saying", lambda kokoro, voice: say)
    monkeypatch.setattr(gui.sounds.Player, "play", lambda player, pcm, rate: player.finished.emit())
    return texts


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


def test_replies_are_read_aloud(qtbot, chats, said):
    session, _ = start(
        qtbot, chats, [test_harness.reply("# Hi\n\nOne. Two.\n\n```\ncode\n```"), test_harness.reply("Three.")]
    )
    # Nothing has replied yet.
    assert not session.command("read", "")
    assert session.command("voice", "")
    assert session.voice
    send(qtbot, session, "First")
    qtbot.waitUntil(lambda: not session.stoppable, timeout=5000)
    assert said == ["Hi.", "One.", "Two."]
    said.clear()
    # Off again, the next reply isn't read until /read.
    assert session.command("voice", "")
    send(qtbot, session, "Second")
    assert said == []
    assert session.command("read", "")
    qtbot.waitUntil(lambda: said == ["Three."], timeout=5000)
    qtbot.waitUntil(lambda: not session.stoppable, timeout=5000)


def test_sound_turns_sound_effects_off_and_on(qtbot, chats, tmp_path, monkeypatch):
    played = []
    monkeypatch.setattr(gui.sounds.Player, "play", lambda player, pcm, rate: played.append(rate))
    session, _ = start(qtbot, chats, [])
    sounds = gui.sounds.Sounds(gui.settings.Settings(tmp_path / "settings.toml", "chat"))
    commands = gui.commands.Commands(None, sounds)
    assert commands.run(session, "/sound") == "done"
    assert not sounds.enabled
    assert played == []
    # Turned on again, one plays.
    assert commands.run(session, "/sound") == "done"
    assert sounds.enabled
    assert played == [gui.sounds.RATE]


# What only looks like a meta-command the app has, like /voice where it hasn't one, isn't sent but kept to fix. Paths
# aren't taken for one.
def test_meta_commands_the_app_hasnt_got_are_kept(qtbot, chats, tmp_path):
    session, _ = start(qtbot, chats, [])
    commands = gui.commands.Commands(None, gui.sounds.Sounds(gui.settings.Settings(tmp_path / "s.toml", "chat")))
    assert "nonsense" not in gui.commands.COMMANDS
    assert commands.run(session, "/nonsense") == "failed"
    assert commands.run(session, "/nonsense with words") == "failed"
    assert commands.run(session, "/usr/bin/ls -l") == ""
    assert commands.run(session, "/tmp is full") == ""
    assert commands.run(session, "/rename A name") == "done"
    assert session.blocks.rowCount() == 0


# Kokoro reads aloud until another voice is picked, and a voice it no longer has is its default.
def test_kokoro_is_the_voice_until_another_is_picked(qtbot, tmp_path):
    settings = gui.settings.Settings(tmp_path / "settings.toml", "chat")
    speaker = chat.speaker.Speaker(settings, test_harness.Providers([]))
    assert speaker.summary == "Kokoro · Heart"
    speaker.choose_voice("bm_george")
    assert speaker.summary == "Kokoro · George"
    settings.set("speech.voices.kokoro", "gone")
    assert speaker.summary == "Kokoro · Heart"
    # The voices are only those of the one picked.
    assert len(speaker.voices) == 20
    assert speaker.voices[0] == {"id": "af_heart", "name": "Heart", "tip": "Heart, American woman"}
