from collections.abc import Callable
from threading import Thread
from PySide6.QtCore import QLocale, QObject
from PySide6.QtTextToSpeech import QTextToSpeech, QVoice
from ai.backend_accounts import BackendAccounts
from ai.backends.exchange import AIError
from ai.backends.kokoro import Kokoro

import functools
import re

import PySide6.QtCore

import ai.backends.gemini
import ai.backends.kokoro
import ai.backends.openaispeech
import ai.backends.router
import ai.backends.xai
import ai.markdown

# OpenAI's voices are shut down on 2027-01-06, so it isn't listed. Kokoro, the default, and the system's voices speak
# on this computer.
SPEECH_OUTPUTS = {
    "kokoro": "Kokoro, on this computer",
    "system": "System voice",
    "gemini": "Gemini",
    "grok": "Grok",
    "custom": "Custom",
}
# Each provider's speech model, unless ai.speech.output_models names another.
OUTPUT_MODELS = {"gemini": "gemini-3.8-flash-tts", "custom": "tts-1"}
VOICES = {
    "gemini": ai.backends.gemini.VOICES,
    "grok": ai.backends.xai.VOICES,
    "custom": ai.backends.openaispeech.VOICES,
}
DEFAULT_VOICES = {"gemini": "Kore", "grok": "eve", "custom": "alloy"}
# The most characters sent to be said at once. The first piece goes alone, so it's heard soon.
BATCH_CHARACTERS = 600


# A reply's speakable text as the pieces it's said in: the sentences of each line. Each piece ends with punctuation, so
# there's a pause after a heading or a list item.
def split_pieces(markdown: str) -> list[str]:

    # The part of a reply's Markdown that's read aloud: its prose, without code, math or link addresses.
    def extract_prose(markdown: str) -> str:
        text = re.sub(r"(?ms)^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1\s*$|\Z)", "\n", markdown)
        text = re.sub(r"(?s)\$\$.*?(?:\$\$|\Z)", " ", text)
        text = re.sub(r"(?s)\\\[.*?(?:\\\]|\Z)", " ", text)
        text = re.sub(r"\\\(.*?\\\)", " ", text)
        # As in gui/latex.py, a $ with a space just inside it or a digit after it isn't math, so prices are read.
        text = re.sub(r"\$[^\s$](?:[^$\n]*[^\s$\\])?\$(?!\d)", " ", text)
        text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"<[A-Za-z/!][^<>\n]*>", "", text)
        text = re.sub(r"https?://\S+", "", text)
        # Drops a table's rule lines, and turns each row into its cells, separated by commas.
        text = re.sub(r"(?m)^[ \t]*\|?[ \t:|-]*-{3,}[ \t:|-]*$", "", text)
        text = re.sub(
            r"(?m)^[ \t]*\|(.*)\|[ \t]*$", lambda row: ", ".join(cell.strip() for cell in row[1].split("|")), text
        )
        # Drops horizontal rules, then the marks that start headings, quotes and list items.
        text = re.sub(r"(?m)^ {0,3}([-*_][ \t]*){3,}$", "", text)
        text = re.sub(r"(?m)^[ \t]*(#{1,6}|>|[-*+]|\d+[.)])[ \t]+", "", text)
        return re.sub(r"\*\*|__|~~|[*`]", "", text)

    found = []
    for line in extract_prose(markdown).splitlines():
        # What was taken out, like math, can leave a space before punctuation.
        line = re.sub(r"\s+(?=[.,!?;:])", "", " ".join(line.split()))
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if re.search(r"\w", sentence):
                found.append(sentence if sentence[-1] in ".!?:;,…" else sentence + ".")
    return found


# The provider that speaks replies, as the settings pick it.
def get_output_provider(settings) -> str:
    provider = settings.get("ai.speech.output", "kokoro")
    return provider if provider in SPEECH_OUTPUTS else "kokoro"


# The voice picked for a provider, or its default if the provider no longer has that voice.
def get_voice(settings, provider: str) -> str:
    picked = settings.get(f"ai.speech.voices.{provider}", "")
    return picked if picked in VOICES.get(provider, ()) else DEFAULT_VOICES.get(provider, "")


# A function that says text with the provider the settings pick, returning mono 16-bit samples and their rate. It's made
# on the thread that has the providers' clients, and called on another. kokoro is the ai.backends.kokoro.Kokoro. Returns
# None for the system's voices, which the OutputSpeech's own engine speaks.
def make_synthesizer(settings, accounts: BackendAccounts, kokoro: Kokoro) -> Callable[[str], tuple[bytes, int]] | None:
    provider = get_output_provider(settings)
    if provider == "system":
        return None
    if provider == "kokoro":
        return functools.partial(kokoro.synthesize, settings.get("ai.speech.voices.kokoro", ""))
    client = accounts.connect(provider)
    model = settings.get(f"ai.speech.output_models.{provider}", "") or OUTPUT_MODELS.get(provider, "")
    spoken = get_voice(settings, provider)
    key = accounts.keys.get(provider, "")  # ty: ignore

    return functools.partial(ai.backends.router.say, provider, client, key, model, spoken)


# Reads replies aloud, one at a time across the chat's tabs, in the voice picked on the Settings page. add gives it
# pieces to read, or follow reads a reply as it comes, and end says the reply is over. player plays mono 16-bit samples
# at a rate: it has play, stop and playing, and emits finished once it's done.
class OutputSpeech(QObject):
    changed = PySide6.QtCore.Signal()
    voices_changed = PySide6.QtCore.Signal()
    # The session it was reading for, and why it couldn't go on.
    reading_aloud_failed = PySide6.QtCore.Signal(QObject, str)
    _said = PySide6.QtCore.Signal(int, object, str)

    def __init__(
        self,
        settings,
        accounts: BackendAccounts,
        player,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._settings = settings
        self._accounts = accounts
        self._player = player
        self._player.playing_finished.connect(self._end_if_done)
        # The system's speech engine, made on first use.
        self._system = None
        # The session it reads for, and which part of it, like a reply's turn.
        self._owner = None
        self._key = None
        self._waiting = []
        # How many pieces it has taken of the reply it follows.
        self._had = 0
        self._ended = True
        self._saying = False
        # The function that says the pieces, or None for the system's voices.
        self._synthesizer = None
        # Counts starts and stops, so sound that comes back for a reading that was stopped is dropped.
        self._count = 0
        self._said.connect(self._on_said)
        self._kokoro = Kokoro()
        # The listing depends on which providers are set up.
        accounts.changed.connect(self.voices_changed)

    # What reads aloud, as the Settings page shows it, like "Kokoro · Heart".
    @PySide6.QtCore.Property(str, notify=voices_changed)
    def summary(self) -> str:
        provider = get_output_provider(self._settings)
        voice = self._get_voice(provider)
        names = {entry["id"]: entry["name"] for entry in self._list_voices(provider)}
        return f"{SPEECH_OUTPUTS[provider].split(',')[0]} · {names.get(voice, voice)}"

    # The options in the Settings page's voice output picker, each {id, name}: Kokoro and the system's voice, then
    # each provider that's set up.
    @PySide6.QtCore.Property(list, notify=voices_changed)
    def listing(self) -> list[dict]:
        return [
            {"id": provider, "name": name}
            for provider, name in SPEECH_OUTPUTS.items()
            if provider in ("kokoro", "system") or self._accounts.is_configured(provider)
        ]

    @PySide6.QtCore.Property(str, notify=voices_changed)
    def picked(self) -> str:
        return get_output_provider(self._settings)

    @PySide6.QtCore.Slot(str)
    def pick(self, provider: str):
        self._settings.set("ai.speech.output", provider)
        self.voices_changed.emit()

    # The picked provider's voices, each {id, name, tip}. name is short, like Heart, and tip is the full one, like
    # "Heart, American woman".
    @PySide6.QtCore.Property(list, notify=voices_changed)
    def voices(self) -> list[dict]:
        return self._list_voices(self.picked)  # ty: ignore

    @PySide6.QtCore.Property(str, notify=voices_changed)
    def voice(self) -> str:
        return self._get_voice(self.picked)  # ty: ignore

    @PySide6.QtCore.Slot(str)
    def pick_voice(self, voice: str):
        self._settings.set(f"ai.speech.voices.{self.picked}", voice)
        self.voices_changed.emit()

    def _on_said(self, count: int, sound: tuple[bytes, int] | None, error: str):
        if count != self._count:
            return
        self._saying = False
        if error:
            owner = self._owner
            self.stop()
            self.reading_aloud_failed.emit(owner, error)
            return
        self._player.play(*sound)  # ty: ignore
        self._say_next()

    # Whether it's reading for the session and, if key is given, that part of it.
    def is_reading(self, owner: QObject, key: int | None = None) -> bool:
        return self._owner is owner and (key is None or self._key == key)

    # Why the picked voice can't be used, like a missing provider key, or "".
    def find_voice_problem(self) -> str:
        try:
            make_synthesizer(self._settings, self._accounts, self._kokoro)
        except AIError as error:
            return str(error)
        return ""

    # Starts reading for the session, stopping what it read before. Returns why it couldn't, or "".
    def start(self, owner: QObject, key: int) -> str:
        self.stop()
        provider = get_output_provider(self._settings)
        try:
            self._synthesizer = make_synthesizer(self._settings, self._accounts, self._kokoro)
        except AIError as error:
            return str(error)
        if provider == "system":
            engine = self._get_engine()
            picked = self._get_voice("system")
            for voice in engine.availableVoices():
                if voice.name() == picked:
                    engine.setVoice(voice)
        self._owner, self._key, self._ended = owner, key, False
        self._had = 0
        self._count += 1
        self.changed.emit()
        return ""

    def add(self, pieces: list[str]):
        if self._owner is None or not pieces:
            return
        if self._synthesizer is None:
            for piece in pieces:
                self._get_engine().enqueue(piece)
        else:
            self._waiting += pieces
            self._say_next()

    # Reads a reply as it comes. text is all of the reply so far. The last piece is held back, since it may be
    # unfinished, unless complete says the reply has ended.
    def follow(self, text: str, complete: bool = False):
        found = split_pieces(text)
        if not complete:
            found = found[:-1]
        self.add(found[self._had :])
        self._had = max(self._had, len(found))

    # Nothing more is coming, so it stops once it's said what it was given.
    def end(self):
        self._ended = True
        self._end_if_done()

    def stop(self):
        self._count += 1
        self._waiting = []
        self._saying = False
        self._player.stop()
        if self._system is not None:
            self._system.stop()
        reading = self._owner is not None
        self._owner = self._key = None
        self._ended = True
        if reading:
            self.changed.emit()

    # A provider's voices, each {id, name, tip}.
    def _list_voices(self, provider: str) -> list[dict]:
        if provider == "kokoro":
            return [
                {"id": voice, "name": name.split(",")[0], "tip": name}
                for voice, name in ai.backends.kokoro.VOICES.items()
            ]
        if provider == "system":
            names = [voice.name() for voice in self._list_system_voices()]
        else:
            names = VOICES[provider]
        return [{"id": name, "name": name, "tip": name} for name in names]

    # The system's voices for the desktop's language, or all of them if there are none for it. eSpeak NG lists each
    # voice again in each of its variants, like "English (America)+Adam", which are left out.
    def _list_system_voices(self) -> list[QVoice]:
        voices = self._get_engine().availableVoices()
        language = QLocale.system().language()
        voices = [voice for voice in voices if voice.locale().language() == language] or voices
        return [voice for voice in voices if "+" not in voice.name()] or voices

    # The voice picked for a provider, or its default if the provider no longer has that voice.
    def _get_voice(self, provider: str) -> str:
        if provider == "kokoro":
            picked = self._settings.get("ai.speech.voices.kokoro", "")
            return picked if picked in ai.backends.kokoro.VOICES else ai.backends.kokoro.DEFAULT_VOICE
        if provider == "system":
            picked = self._settings.get("ai.speech.voices.system", "")
            return (
                picked
                if picked in [voice.name() for voice in self._list_system_voices()]
                else self._get_engine().voice().name()
            )
        return get_voice(self._settings, provider)

    def _get_engine(self) -> QTextToSpeech:
        if self._system is None:
            self._system = QTextToSpeech(self)

            def on_system_state_changed(state: QTextToSpeech.State):
                if state == QTextToSpeech.State.Error and self._owner is not None:
                    owner = self._owner
                    self.stop()
                    self.reading_aloud_failed.emit(
                        owner, f"The system's voice couldn't speak: {ai.markdown.escape(self._system.errorString())}"
                    )
                else:
                    self._end_if_done()

            self._system.stateChanged.connect(on_system_state_changed)
        return self._system

    # The first piece goes alone, so it's heard soon. Later pieces go together, while the one before plays.
    def _say_next(self):
        if self._saying or not self._waiting:
            return
        batch = [self._waiting.pop(0)]
        while (
            self._waiting and self._player.playing and len(" ".join(batch)) + len(self._waiting[0]) < BATCH_CHARACTERS
        ):
            batch.append(self._waiting.pop(0))
        self._saying = True
        count, synthesizer = self._count, self._synthesizer

        def work():
            try:
                self._said.emit(count, synthesizer(" ".join(batch)), "")  # ty: ignore
            except AIError as error:
                self._said.emit(count, None, str(error))
            except Exception as error:  # noqa: BLE001
                self._said.emit(count, None, f"Couldn't read it aloud: {error}")

        Thread(target=work, daemon=True).start()

    def _end_if_done(self):
        State = QTextToSpeech.State
        speaking = self._system is not None and self._system.state() in (State.Speaking, State.Synthesizing)
        busy = self._saying or self._waiting or self._player.playing or speaking
        if self._owner is not None and self._ended and not busy:
            self.stop()
