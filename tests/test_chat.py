from pathlib import Path
from ai.backends.kokoro import Kokoro
from ai.output_speech import OutputSpeech
from chat.chat_tab import ChatTab
from chat.saved_chats import SavedChats
from fakes import BackendAccounts, Fonts, Theme
from gui.meta_commands import MetaCommandError, MetaCommands
from gui.sounds import SoundPlayer, Sounds

import json

import fakes
import pytest

import chat.chat_tab
import chat.saved_chats
import gui.meta_commands
import gui.settings
import gui.sounds


@pytest.fixture
def chats(tmp_path, monkeypatch):
    monkeypatch.setattr(chat.saved_chats, "FOLDER", tmp_path / "chats")
    return SavedChats(fakes.Settings({}))


def start_session(qtbot, chats, answers):
    accounts = BackendAccounts(answers)
    speaker = OutputSpeech(fakes.Settings({}), accounts, SoundPlayer())
    session = ChatTab(chats, speaker, None, Theme(), Fonts(), accounts)
    return session, accounts


# Fakes Kokoro, the chat's default reader: it records what it's asked to say, and playing ends at once, silently.
@pytest.fixture
def said(monkeypatch):
    texts = []

    def say(text):
        texts.append(text)
        return b"\0\0", 24000

    monkeypatch.setattr(Kokoro, "synthesize", lambda kokoro, voice, text: say(text))
    monkeypatch.setattr(SoundPlayer, "play", lambda player, pcm, rate: player.finished.emit())
    return texts


def send(qtbot, session, text):
    with qtbot.waitSignal(session.finished, timeout=5000):
        session.submit(text)


def test_a_chat_is_named_counted_and_saved(qtbot, chats):
    session, _ = start_session(qtbot, chats, [fakes.make_reply("Hello.", tokens=7)])
    send(qtbot, session, "Hi")
    qtbot.waitUntil(lambda: session.name == "A title", timeout=5000)
    saved = json.loads(next(chat.saved_chats.FOLDER.glob("*/dialogue.json")).read_text())
    assert saved["turns"][0]["reply"] == "Hello."
    # The reply's tokens plus the title's.
    assert saved["num_tokens"] == 8


# A fork is saved as a chat of its own, even an incognito chat's, which itself stays unsaved.
def test_a_fork_is_saved_under_its_own_name(qtbot, chats):
    session, _ = start_session(qtbot, chats, [fakes.make_reply("Hello.")])
    session.toggle_incognito()
    send(qtbot, session, "Hi")
    assert not list(chat.saved_chats.FOLDER.glob("*/dialogue.json"))
    with qtbot.waitSignal(session.open) as opened:
        assert session.run_command("fork", "")
    fork = chats.load_chat(Path(opened.args[0].toLocalFile()))
    assert fork.name.endswith(" (Fork)")
    assert [(turn.message, turn.reply) for turn in fork.turns] == [("Hi", "Hello.")]
    assert len(list(chat.saved_chats.FOLDER.glob("*/dialogue.json"))) == 1


# /incognito in a tab with a chat leaves that chat as it is, and opens the incognito chat in a new tab.
def test_incognito_beside_a_chat_opens_a_new_tab(qtbot, chats):
    session, _ = start_session(qtbot, chats, [fakes.make_reply("Hello.")])
    send(qtbot, session, "Hi")
    with qtbot.waitSignal(session.open) as opened:
        assert session.run_command("incognito", "")
    assert opened.args[0].scheme() == "incognito" and not session.incognito
    assert [turn.message for turn in session._turns] == ["Hi"]


def test_compacting_by_command_and_by_itself(qtbot, chats):
    session, accounts = start_session(
        qtbot, chats, [fakes.make_reply("One."), fakes.make_reply("Two.", tokens=200_000)]
    )
    send(qtbot, session, "First")
    assert session.run_command("compact", "")
    qtbot.waitUntil(lambda: session._compactor.summary == {"text": "A title", "turns": 1}, timeout=5000)
    with pytest.raises(MetaCommandError, match="nothing new to compact"):
        session.run_command("compact", "")
    send(qtbot, session, "Second")
    assert "compacted to this summary:\n\nA title" in accounts.picked_backend.instructions[-1]
    assert [message["content"] for message in accounts.picked_backend.asked[-1]] == ["Second"]
    accounts.picked_backend.answers.append(fakes.make_reply("Three."))
    send(qtbot, session, "Third")
    assert session._compactor.summary["turns"] == 2
    assert [message["content"] for message in accounts.picked_backend.asked[-1]] == ["Third"]


def test_attachments_go_with_the_next_message(qtbot, chats, tmp_path):
    session, accounts = start_session(qtbot, chats, [fakes.make_reply("Read.")])
    note = tmp_path / "note.txt"
    note.write_text("Remember this.")
    session.attachments.attach([note.as_uri(), "https://example.com/a.txt"])
    assert [chip["name"] for chip in session.attachments.chips] == ["note.txt"]
    session.attachments.detach(0)
    assert session.attachments.chips == []
    session.attachments.attach([note.as_uri()])
    send(qtbot, session, "")
    assert session.attachments.chips == []
    assert "Remember this." in str(accounts.picked_backend.asked[-1])


# A file waits in a temporary folder until its message is in a saved chat, whose folder then has it. Rewinding the
# message takes the file back, and the temporary folder goes with the tab. An incognito chat's files never leave its
# temporary folder, though its fork gets copies.
def test_attachments_are_kept_as_files(qtbot, chats, tmp_path):
    session, accounts = start_session(qtbot, chats, [fakes.make_reply("Read."), fakes.make_reply("Read again.")])
    note = tmp_path / "note.txt"
    note.write_text("Remember this.")
    session.attachments.attach([note.as_uri()])
    temporary = Path(session._temporary.name)
    waiting = list((temporary / "attachments").iterdir())
    assert len(waiting) == 1 and not chat.saved_chats.FOLDER.exists()
    send(qtbot, session, "Read it")
    saved = Path(session.target.toLocalFile()).parent / "attachments" / waiting[0].name
    assert saved.read_text() == "Remember this."
    # Rewinding the only message deletes the chat, and its file waits for the next message again.
    assert session.run_command("rewind", "")
    assert not saved.exists() and [chip["name"] for chip in session.attachments.chips] == ["note.txt"]
    send(qtbot, session, "Read it again")
    assert "Remember this." in str(accounts.picked_backend.asked[-1]) and saved.exists()
    session.close()
    assert not temporary.exists()
    hidden, _ = start_session(qtbot, chats, [fakes.make_reply("Read.")])
    hidden.toggle_incognito()
    hidden.attachments.attach([note.as_uri()])
    send(qtbot, hidden, "Read it")
    with qtbot.waitSignal(hidden.open) as opened:
        assert hidden.run_command("fork", "")
    fork = Path(opened.args[0].toLocalFile())
    assert [file.read_text() for file in (fork.parent / "attachments").iterdir()] == ["Remember this."]
    assert len(list(chat.saved_chats.FOLDER.glob("*/dialogue.json"))) == 2
    hidden.close()


def test_replies_are_read_aloud(qtbot, chats, said):
    session, _ = start_session(
        qtbot, chats, [fakes.make_reply("# Hi\n\nOne. Two.\n\n```\ncode\n```"), fakes.make_reply("Three.")]
    )

    # A reply being read has the button that stops it.
    def is_reading():
        rows = range(session.blocks.rowCount())
        return any(chat.chat_tab.READING_BUTTON in session.blocks.get(row, "output_actions") for row in rows)

    # Nothing has replied yet.
    with pytest.raises(MetaCommandError, match="no reply to read"):
        session.run_command("read", "")
    assert session.run_command("voice", "")
    assert session.voice
    send(qtbot, session, "First")
    qtbot.waitUntil(lambda: not is_reading(), timeout=5000)
    assert said == ["Hi.", "One.", "Two."]
    said.clear()
    # With voice off again, the next reply isn't read until /read.
    assert session.run_command("voice", "")
    send(qtbot, session, "Second")
    assert said == []
    assert session.run_command("read", "")
    qtbot.waitUntil(lambda: said == ["Three."], timeout=5000)
    qtbot.waitUntil(lambda: not is_reading(), timeout=5000)


def test_sound_turns_sound_effects_off_and_on(qtbot, chats, tmp_path, monkeypatch):
    played = []
    monkeypatch.setattr(SoundPlayer, "play", lambda player, pcm, rate: played.append(rate))
    session, _ = start_session(qtbot, chats, [])
    sounds = Sounds(gui.settings.Settings(tmp_path / "settings.toml", "chat"))
    commands = MetaCommands(None, sounds)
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
    session, _ = start_session(qtbot, chats, [])
    commands = MetaCommands(None, Sounds(gui.settings.Settings(tmp_path / "s.toml", "chat")))
    assert "nonsense" not in gui.meta_commands.COMMANDS
    assert commands.run(session, "/nonsense") == "failed"
    assert commands.run(session, "/nonsense with words") == "failed"
    assert commands.run(session, "/usr/bin/ls -l") == "other"
    assert commands.run(session, "/tmp is full") == "other"
    assert commands.run(session, "/rename A name") == "done"
    assert session.blocks.rowCount() == 0


# Kokoro reads aloud until another is picked. A saved voice that Kokoro no longer has falls back to its default.
def test_kokoro_reads_until_another_is_picked(qtbot, tmp_path):
    settings = gui.settings.Settings(tmp_path / "settings.toml", "chat")
    speaker = OutputSpeech(settings, BackendAccounts([]), SoundPlayer())
    assert speaker.summary == "Kokoro · Heart"
    speaker.pick_voice("bm_george")
    assert speaker.summary == "Kokoro · George"
    settings.set("speech.voices.kokoro", "gone")
    assert speaker.summary == "Kokoro · Heart"
    # Only the picked model's voices are listed.
    assert len(speaker.voices) == 20
    assert speaker.voices[0] == {"id": "af_heart", "name": "Heart", "tip": "Heart, American woman"}
