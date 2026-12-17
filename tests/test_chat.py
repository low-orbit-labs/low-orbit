from pathlib import Path
from ai.backends.kokoro import Kokoro
from ai.output_speech import OutputSpeech
from chat.chats import SavedChats
from chat.tab import ChatTab
from fakes import BackendAccounts, Fonts, Theme
from gui.meta_commands import MetaCommandError, MetaCommands
from gui.sounds import SoundPlayer, Sounds

import json
import threading

import pytest

import chat.chats
import chat.tab
import fakes
import gui.dialogues
import gui.meta_commands
import gui.settings
import gui.sounds


@pytest.fixture
def chats(tmp_path, monkeypatch):
    monkeypatch.setattr(chat.chats, "CHATS_FOLDER", tmp_path / "chats")
    return SavedChats(chat.chats.CHATS_FOLDER, fakes.Settings({}))


def start_session(qtbot, chats, answers):
    accounts = BackendAccounts(answers)
    speaker = OutputSpeech(fakes.Settings({}), accounts, SoundPlayer())
    session = ChatTab(
        chats=chats,
        path=None,
        settings=fakes.Settings({}),
        theme=Theme(),
        fonts=Fonts(),
        accounts=accounts,
        speaker=speaker,
    )
    return session, accounts


# Fakes Kokoro, the chat's default reader: it records what it's asked to say, and playing ends at once, silently.
@pytest.fixture
def said(monkeypatch):
    texts = []

    def say(text):
        texts.append(text)
        return b"\0\0", 24000

    monkeypatch.setattr(Kokoro, "synthesize", lambda kokoro, voice, text: say(text))
    monkeypatch.setattr(SoundPlayer, "play", lambda player, pcm, rate: player.playing_finished.emit())
    return texts


def send(qtbot, session, text):
    with qtbot.waitSignal(session.response_finished, timeout=5000):
        session.submit(text)


def test_a_chat_is_named_counted_and_saved(qtbot, chats):
    session, _ = start_session(qtbot, chats, [fakes.make_reply("Hello.", tokens=7)])
    send(qtbot, session, "Hi")
    qtbot.waitUntil(lambda: session.name == "A title", timeout=5000)
    path = next(chat.chats.CHATS_FOLDER.glob("*/turns.json"))
    assert json.loads(path.read_text())[0]["reply"] == "Hello."
    # The reply's tokens plus the title's.
    assert (path.parent / "tokens.txt").read_text() == "8"


# A chat's own settings, like whether /search lets it search, are only in memory until it's saved, and then in its
# settings.toml, which it reads when it's opened again.
def test_a_chat_keeps_its_own_settings(qtbot, chats):
    session, accounts = start_session(qtbot, chats, [fakes.make_reply("Hello.")])
    session.run_metacommand("search", "")
    assert not session.search_is_allowed
    assert not list(chat.chats.CHATS_FOLDER.glob("*/settings.toml"))
    send(qtbot, session, "Hi")
    path = next(chat.chats.CHATS_FOLDER.glob("*/turns.json"))
    assert (path.parent / "settings.toml").read_text() == "[ai]\nsearch = false\n"
    speaker = OutputSpeech(fakes.Settings({}), accounts, SoundPlayer())
    opened = ChatTab(
        chats=chats,
        path=path,
        settings=fakes.Settings({}),
        theme=Theme(),
        fonts=Fonts(),
        accounts=accounts,
        speaker=speaker,
    )
    assert not opened.search_is_allowed


# A fork is saved as a chat of its own, even an incognito chat's, which itself stays unsaved.
def test_a_fork_is_saved_under_its_own_name(qtbot, chats):
    session, _ = start_session(qtbot, chats, [fakes.make_reply("Hello.")])
    session.toggle_incognito()
    send(qtbot, session, "Hi")
    assert not list(chat.chats.CHATS_FOLDER.glob("*/turns.json"))
    with qtbot.waitSignal(session.open_requested) as opened:
        session.run_metacommand("fork", "")
    fork = chats.load(Path(opened.args[0].toLocalFile()))
    assert fork.name.endswith(" (Fork)")
    assert [(turn.message, turn.reply) for turn in fork.turns] == [("Hi", "Hello.")]
    assert len(list(chat.chats.CHATS_FOLDER.glob("*/turns.json"))) == 1


# /incognito in a tab with a chat leaves that chat as it is, and opens the incognito chat in a new tab.
def test_incognito_beside_a_chat_opens_a_new_tab(qtbot, chats):
    session, _ = start_session(qtbot, chats, [fakes.make_reply("Hello.")])
    send(qtbot, session, "Hi")
    with qtbot.waitSignal(session.open_requested) as opened:
        session.run_metacommand("incognito", "")
    assert opened.args[0].scheme() == "incognito" and not session.incognito
    assert [turn.message for turn in session._turns] == ["Hi"]


# A chat rewound to no turns is still saved, so /pin pins and unpins it as it's saved.
def test_a_rewound_chat_is_pinned_where_its_saved(qtbot, chats):
    session, _ = start_session(qtbot, chats, [fakes.make_reply("Hello.")])
    send(qtbot, session, "Hi")
    path = Path(session.target.toLocalFile())
    session.run_metacommand("rewind", "")
    session.run_metacommand("pin", "")
    assert gui.dialogues.is_pinned(path) and session.badges
    session.run_metacommand("pin", "")
    assert not gui.dialogues.is_pinned(path) and not session.badges
    # A pin from the list of chats shows on the tab too.
    chats.act("pin", session.target.toString())
    assert session.badges


# A title still coming when the tab opens another chat, like an incognito one after rewinding to no turns, isn't given
# to that chat.
def test_a_late_title_isnt_given_to_the_next_chat(qtbot, chats):
    session, accounts = start_session(qtbot, chats, [fakes.make_reply("Hello.")])
    titling = threading.Event()
    accounts.assistant.answers = lambda messages, instructions: titling.wait(5) and fakes.make_reply("A title")
    send(qtbot, session, "Hi")
    session.run_metacommand("rewind", "")
    session.click("incognito")
    titling.set()
    qtbot.wait(300)
    assert session.incognito and session.name == "New chat"


# An incognito chat rewound to no turns doesn't give its title to the chat saved once incognito is off.
def test_an_incognito_title_isnt_saved(qtbot, chats):
    session, accounts = start_session(qtbot, chats, [fakes.make_reply("Hello."), fakes.make_reply("Again.")])
    accounts.assistant.answers = [fakes.make_reply("Secret plan"), fakes.make_reply("")]
    session.toggle_incognito()
    send(qtbot, session, "My secret plan")
    qtbot.waitUntil(lambda: session.name == "Secret plan", timeout=5000)
    session.run_metacommand("rewind", "")
    session.toggle_incognito()
    assert not session.incognito and session.name == "New chat"
    send(qtbot, session, "Hi")
    assert chats.load(Path(session.target.toLocalFile())).name == "Hi"


def test_compacting_by_command_and_by_itself(qtbot, chats):
    session, accounts = start_session(
        qtbot, chats, [fakes.make_reply("One."), fakes.make_reply("Two.", tokens=200_000)]
    )
    send(qtbot, session, "First")
    session.run_metacommand("compact", "")
    qtbot.waitUntil(
        lambda: (session._compactor.summary, session._compactor.summary_cutoff) == ("A title", 1), timeout=5000
    )
    with pytest.raises(MetaCommandError, match="nothing new to compact"):
        session.run_metacommand("compact", "")
    send(qtbot, session, "Second")
    assert "compacted to this summary:\n\nA title" in accounts.picked_backend.instructions[-1]
    assert [message["content"] for message in accounts.picked_backend.asked[-1]] == ["Second"]
    accounts.picked_backend.answers.append(fakes.make_reply("Three."))
    send(qtbot, session, "Third")
    assert session._compactor.summary_cutoff == 2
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


# The status bar lists each file the messages have once. Deleting one takes it out of them and deletes it, unless a
# message still to be sent has it, and a message left with neither text nor files is sent saying so. A chat the
# assistant hasn't named is then named as a new one.
def test_attachments_can_be_deleted(qtbot, chats, tmp_path):
    answers = [fakes.make_reply("Read."), fakes.make_reply("Read both."), fakes.make_reply("Gone.")]
    session, accounts = start_session(qtbot, chats, answers)
    accounts.assistant.answers = [fakes.make_reply("")] * 5
    note = tmp_path / "note.txt"
    note.write_text("Remember this.")
    other = tmp_path / "other.txt"
    other.write_text("And this.")
    session.attachments.attach([note.as_uri()])
    send(qtbot, session, "")
    session.attachments.attach([note.as_uri(), other.as_uri()])
    send(qtbot, session, "Both")
    rows = session.status.attachments
    assert [row["text"] for row in rows] == ["note.txt", "other.txt"]
    files = [segment for segment in session.status.left._segments if segment["action"] == "attachments"]
    assert [segment["text"] for segment in files] == ["2"]
    session.attachments.attach([note.as_uri()])
    session.status.delete_attachment(rows[0]["target"])
    assert [row["text"] for row in session.status.attachments] == ["other.txt"]
    assert session.blocks.get(0, "attachments") == []
    assert [chip["name"] for chip in session.blocks.get(1, "attachments")] == ["other.txt"]
    assert session.name == "New chat" and chats.load(Path(session.target.toLocalFile())).name == "New chat"
    folder = Path(session.target.toLocalFile()).parent / "attachments"
    assert sorted(file.read_text() for file in folder.iterdir()) == ["And this.", "Remember this."]
    session.attachments.detach(0)
    send(qtbot, session, "Third")
    asked = accounts.picked_backend.asked[-1]
    assert asked[0] == {"role": "user", "content": gui.dialogues.NO_FILES, "attachments": []}
    assert "Remember this." not in str(asked) and "And this." in str(asked)
    session.status.delete_attachment(session.status.attachments[0]["target"])
    assert session.status.attachments == [] and [file.read_text() for file in folder.iterdir()] == ["Remember this."]
    assert not any(segment["action"] == "attachments" for segment in session.status.left._segments)


# A file is kept in the chat's folder from when it's attached, and rewinding its message puts it back in the input. A
# chat that's never saved, like an incognito one, leaves no folder once its tab closes, though its fork gets copies.
def test_attachments_are_kept_as_files(qtbot, chats, tmp_path):
    session, accounts = start_session(qtbot, chats, [fakes.make_reply("Read."), fakes.make_reply("Read again.")])
    note = tmp_path / "note.txt"
    note.write_text("Remember this.")
    session.attachments.attach([note.as_uri()])
    [kept] = chat.chats.CHATS_FOLDER.glob("*/attachments/*")
    send(qtbot, session, "Read it")
    assert kept.parent.parent == Path(session.target.toLocalFile()).parent and kept.read_text() == "Remember this."
    # Rewinding the only message leaves the chat saved without turns, and its file waits for the next message again.
    session.run_metacommand("rewind", "")
    assert kept.exists() and [chip["name"] for chip in session.attachments.chips] == ["note.txt"]
    assert chats.load(Path(session.target.toLocalFile())).turns == []
    send(qtbot, session, "Read it again")
    assert "Remember this." in str(accounts.picked_backend.asked[-1])
    session.close()
    assert kept.exists()
    hidden, _ = start_session(qtbot, chats, [fakes.make_reply("Read.")])
    hidden.toggle_incognito()
    hidden.attachments.attach([note.as_uri()])
    send(qtbot, hidden, "Read it")
    with qtbot.waitSignal(hidden.open_requested) as opened:
        hidden.run_metacommand("fork", "")
    fork = Path(opened.args[0].toLocalFile())
    assert [file.read_text() for file in (fork.parent / "attachments").iterdir()] == ["Remember this."]
    assert len(list(chat.chats.CHATS_FOLDER.glob("*/turns.json"))) == 2
    assert len(list(chat.chats.CHATS_FOLDER.iterdir())) == 3
    hidden.close()
    assert len(list(chat.chats.CHATS_FOLDER.iterdir())) == 2


# Turning incognito on in a chat rewound to nothing starts a new chat, and the files waiting in the input go with it.
def test_waiting_files_go_with_a_new_incognito_chat(qtbot, chats, tmp_path):
    session, accounts = start_session(qtbot, chats, [fakes.make_reply("Read."), fakes.make_reply("Read again.")])
    note = tmp_path / "note.txt"
    note.write_text("Remember this.")
    session.attachments.attach([note.as_uri()])
    send(qtbot, session, "Read it")
    session.run_metacommand("rewind", "")
    session.toggle_incognito()
    send(qtbot, session, "Read it again")
    assert session.incognito and "Remember this." in str(accounts.picked_backend.asked[-1])


def test_replies_are_read_aloud(qtbot, chats, said):
    session, _ = start_session(
        qtbot, chats, [fakes.make_reply("# Hi\n\nOne. Two.\n\n```\ncode\n```"), fakes.make_reply("Three.")]
    )

    # A reply being read has the button that stops it.
    def is_reading():
        rows = range(session.blocks.rowCount())
        return any(chat.tab.STOP_READING_ALOUD_BUTTON in session.blocks.get(row, "output_actions") for row in rows)

    # Nothing has replied yet.
    with pytest.raises(MetaCommandError, match="no reply to read"):
        session.run_metacommand("read", "")
    session.run_metacommand("voice", "")
    assert session.voice
    send(qtbot, session, "First")
    qtbot.waitUntil(lambda: not is_reading(), timeout=5000)
    assert said == ["Hi.", "One.", "Two."]
    said.clear()
    # With voice off again, the next reply isn't read until /read.
    session.run_metacommand("voice", "")
    send(qtbot, session, "Second")
    assert said == []
    session.run_metacommand("read", "")
    qtbot.waitUntil(lambda: said == ["Three."], timeout=5000)
    qtbot.waitUntil(lambda: not is_reading(), timeout=5000)


def test_sound_turns_sound_effects_off_and_on(qtbot, chats, tmp_path, monkeypatch):
    played = []
    monkeypatch.setattr(SoundPlayer, "play", lambda player, pcm, rate: played.append(rate))
    session, _ = start_session(qtbot, chats, [])
    sounds = Sounds(gui.settings.Settings(tmp_path / "settings.toml", "chat"))
    commands = MetaCommands(None, sounds, Theme(), Fonts())
    assert commands.run(session, "/sound") == "done"
    assert not sounds.enabled
    assert played == []
    # Turned on again, a sound plays.
    assert commands.run(session, "/sound") == "done"
    assert sounds.enabled
    assert played == [gui.sounds.SAMPLE_RATE]


# A line that looks like a meta-command but isn't one of the app's isn't sent: it stays in the input to fix, and the
# popup says so. Paths aren't mistaken for meta-commands.
def test_meta_commands_the_app_hasnt_got_are_kept(qtbot, chats, tmp_path):
    session, _ = start_session(qtbot, chats, [])
    commands = MetaCommands(None, Sounds(gui.settings.Settings(tmp_path / "s.toml", "chat")), Theme(), Fonts())
    reasons = []
    session.error_popup_requested.connect(reasons.append)
    assert "nonsense" not in gui.meta_commands.METACOMMANDS
    assert commands.run(session, "/nonsense") == "failed" and reasons == ["There's no meta-command `/nonsense`."]
    assert commands.run(session, "/nonsense with words") == "failed"
    assert commands.run(session, "/usr/bin/ls -l") == "other"
    assert commands.run(session, "/tmp is full") == "other"
    assert commands.run(session, "/name A name") == "done"
    assert session.blocks.rowCount() == 0


# /effort with a level the model hasn't got lists the ones it has, and stays in the input to fix. With a model that has
# none, it can't be done at all.
def test_effort_says_which_levels_there_are(qtbot, chats, tmp_path):
    session, accounts = start_session(qtbot, chats, [])
    commands = MetaCommands(None, Sounds(gui.settings.Settings(tmp_path / "s.toml", "chat")), Theme(), Fonts())
    reasons = []
    session.error_popup_requested.connect(reasons.append)
    accounts.picked_backend.efforts = ["low", "medium", "high"]
    assert commands.run(session, "/effort extreme") == "failed"
    assert reasons == ["The meta-command `/effort` takes `low`, `medium` or `high`, not `extreme`."]
    accounts.picked_backend.efforts = []
    assert commands.run(session, "/effort high") == "failed"
    assert reasons[1] == "The meta-command `/effort` can't set an effort, since the model picked has no effort levels."


# A popup's reason shows the meta-commands it names in green and the code font, as the input does. Other code, like a
# path, is left as Markdown code.
def test_a_reason_colors_its_meta_commands(qtbot, tmp_path):
    commands = MetaCommands(None, Sounds(gui.settings.Settings(tmp_path / "s.toml", "chat")), Theme(), Fonts())
    colored = commands.color_commands("The meta-command `/name` found no file at `/tmp`.")
    span = "<span style=\"color: #808080; font-family: 'monospace'; font-size: 10.0pt\">/name</span>"
    assert colored == f"The meta-command {span} found no file at `/tmp`."


# Kokoro reads aloud until another is picked. A saved voice that Kokoro no longer has falls back to its default.
def test_kokoro_reads_until_another_is_picked(qtbot, tmp_path):
    settings = gui.settings.Settings(tmp_path / "settings.toml", "chat")
    speaker = OutputSpeech(settings, BackendAccounts([]), SoundPlayer())
    assert speaker.summary == "Kokoro · Heart"
    speaker.pick_voice("bm_george")
    assert speaker.summary == "Kokoro · George"
    settings.set("ai.speech.voices.kokoro", "gone")
    assert speaker.summary == "Kokoro · Heart"
    # Only the picked model's voices are listed.
    assert len(speaker.voices) == 20
    assert speaker.voices[0] == {"id": "af_heart", "name": "Heart", "tip": "Heart, American woman"}
