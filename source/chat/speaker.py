import threading

import PySide6.QtCore
import PySide6.QtTextToSpeech

import ai.llm
import ai.speech
import chat.kokoro
import gui.sounds

# How much is asked to be said at once, after the first piece, which goes alone so it's heard soon.
BATCH = 600


# Reads replies aloud, one at a time across the chat's tabs, in the voice picked on the AI page. What it reads is given
# in pieces, or followed as a reply comes, and then it's told the reply has ended.
class Speaker(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    voices_changed = PySide6.QtCore.Signal()
    # Why it couldn't go on reading, for the session it was reading for.
    failed = PySide6.QtCore.Signal(PySide6.QtCore.QObject, str)
    _said = PySide6.QtCore.Signal(int, object, str)
    _downloaded = PySide6.QtCore.Signal(object)

    def __init__(self, settings, providers, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._providers = providers
        self._player = gui.sounds.Player(self)
        self._player.finished.connect(self._end_if_done)
        # The system's own voice, made once it's used.
        self._system = None
        # The session it reads for, and what of it, like a reply's turn.
        self._owner = None
        self._key = None
        self._waiting = []
        # How many pieces of a reply it follows it has had.
        self._had = 0
        self._ended = True
        self._saying = False
        # What says the pieces, or None for the system's voice.
        self._say = None
        # Counts the times it started, so what's said for one stopped is dropped.
        self._count = 0
        self._said.connect(self._take)
        # How much of Kokoro has downloaded, from 0 to 1, or None while it isn't.
        self._download = None
        self._kokoro = chat.kokoro.Kokoro(self._downloaded.emit)
        self._downloaded.connect(self._show_download)
        # Which providers are set up changes what it lists.
        providers.changed.connect(self.voices_changed)

    # What reads aloud, as the AI page shows it, like "Kokoro · Heart".
    @PySide6.QtCore.Property(str, notify=voices_changed)
    def summary(self):
        provider = ai.speech.output_provider(self._settings)
        voice = self._voice(provider)
        names = {entry["id"]: entry["name"] for entry in self._voices(provider)}
        return f"{ai.speech.OUTPUTS[provider].split(',')[0]} · {names.get(voice, voice)}"

    # What can read aloud, as the AI page's picker lists it, each {id, name}: Kokoro and the system's voice, then each
    # provider that's set up.
    @PySide6.QtCore.Property(list, notify=voices_changed)
    def models(self):
        return [
            {"id": provider, "name": name}
            for provider, name in ai.speech.OUTPUTS.items()
            if provider in ("kokoro", "system") or self._providers._configured(provider)
        ]

    @PySide6.QtCore.Property(str, notify=voices_changed)
    def model(self):
        return ai.speech.output_provider(self._settings)

    @PySide6.QtCore.Slot(str)
    def choose_model(self, provider):
        self._settings.set("speech.output", provider)
        self.voices_changed.emit()

    # The voices of the one picked, each {id, name, tip}: its name, like Heart, and all it's called by, like "Heart,
    # American woman".
    @PySide6.QtCore.Property(list, notify=voices_changed)
    def voices(self):
        return self._voices(self.model)

    @PySide6.QtCore.Property(str, notify=voices_changed)
    def voice(self):
        return self._voice(self.model)

    @PySide6.QtCore.Slot(str)
    def choose_voice(self, voice):
        self._settings.set(f"speech.voices.{self.model}", voice)
        self.voices_changed.emit()

    # While Kokoro downloads, the first time it's used, how far it's got, as the AI page says it; else "".
    @PySide6.QtCore.Property(str, notify=voices_changed)
    def download(self):
        return "" if self._download is None else f"Downloading Kokoro's voice, {round(self._download * 100)}%"

    # Whether it's reading for the session, and if key is given, that of it.
    def reading(self, owner, key=None):
        return self._owner is owner and (key is None or self._key == key)

    # Why the voice picked can't be used, like without its provider's key, or "".
    def problem(self):
        try:
            ai.speech.saying(self._settings, self._providers)
        except ai.llm.AIError as error:
            return str(error)
        return ""

    # Starts reading for the session, in place of what it read before. Gives why it couldn't, or "".
    def start(self, owner, key):
        self.stop()
        provider = ai.speech.output_provider(self._settings)
        try:
            self._say = ai.speech.saying(self._settings, self._providers)
        except ai.llm.AIError as error:
            return str(error)
        if provider == "kokoro":
            self._say = self._kokoro.saying(self._voice("kokoro"))
        elif provider == "system":
            engine = self._engine()
            picked = self._voice("system")
            for voice in engine.availableVoices():
                if voice.name() == picked:
                    engine.setVoice(voice)
        self._owner, self._key, self._ended = owner, key, False
        self._had = 0
        self._count += 1
        self.changed.emit()
        return ""

    def add(self, pieces):
        if self._owner is None or not pieces:
            return
        if self._say is None:
            for piece in pieces:
                self._engine().enqueue(piece)
        else:
            self._waiting += pieces
            self._next()

    # Reads a reply as it comes, given all that has come of it: the pieces it hasn't had, but for the last, which may not
    # have all come, unless the text is complete, as once the reply has ended.
    def follow(self, text, complete=False):
        found = ai.speech.pieces(text)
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

    # A provider's voices, each {id, name}: the system's are those for the desktop's language, or all if it has none
    # for it.
    def _voices(self, provider):
        if provider == "kokoro":
            return [
                {"id": voice, "name": name.split(",")[0], "tip": name} for voice, name in chat.kokoro.VOICES.items()
            ]
        if provider == "system":
            names = [voice.name() for voice in self._system_voices()]
        else:
            names = ai.speech.VOICES[provider]
        return [{"id": name, "name": name, "tip": name} for name in names]

    # The system's voices for the desktop's language, or all if it has none for it. eSpeak NG lists each again in each
    # of its variants, like "English (America)+Adam", which are left out.
    def _system_voices(self):
        voices = self._engine().availableVoices()
        language = PySide6.QtCore.QLocale.system().language()
        voices = [voice for voice in voices if voice.locale().language() == language] or voices
        return [voice for voice in voices if "+" not in voice.name()] or voices

    # A provider's voice picked, or its default, as for one it no longer has.
    def _voice(self, provider):
        if provider == "kokoro":
            picked = self._settings.get("speech.voices.kokoro", "")
            return picked if picked in chat.kokoro.VOICES else chat.kokoro.DEFAULT
        if provider == "system":
            picked = self._settings.get("speech.voices.system", "")
            return (
                picked if picked in [voice.name() for voice in self._system_voices()] else self._engine().voice().name()
            )
        return ai.speech.voice(self._settings, provider)

    # Only by whole percents, so the page doesn't redraw for every piece.
    def _show_download(self, done):
        if done is None or self._download is None or round(done * 100) != round(self._download * 100):
            self._download = done
            self.voices_changed.emit()

    def _engine(self):
        if self._system is None:
            self._system = PySide6.QtTextToSpeech.QTextToSpeech(self)

            def follow(state):
                if state == PySide6.QtTextToSpeech.QTextToSpeech.State.Error and self._owner is not None:
                    owner = self._owner
                    self.stop()
                    self.failed.emit(owner, f"The system's voice couldn't speak: {self._system.errorString()}")
                else:
                    self._end_if_done()

            self._system.stateChanged.connect(follow)
        return self._system

    # The first piece goes alone, so it's heard soon; later ones together, while the one before plays.
    def _next(self):
        if self._saying or not self._waiting:
            return
        batch = [self._waiting.pop(0)]
        while self._waiting and self._player.playing and len(" ".join(batch)) + len(self._waiting[0]) < BATCH:
            batch.append(self._waiting.pop(0))
        self._saying = True
        count, say = self._count, self._say

        def work():
            try:
                self._said.emit(count, say(" ".join(batch)), "")
            except ai.llm.AIError as error:
                self._said.emit(count, None, str(error))
            except Exception as error:  # noqa: BLE001
                self._said.emit(count, None, f"Couldn't read it aloud: {error}")

        threading.Thread(target=work, daemon=True).start()

    def _take(self, count, sound, error):
        if count != self._count:
            return
        self._saying = False
        if error:
            owner = self._owner
            self.stop()
            self.failed.emit(owner, error)
            return
        self._player.play(*sound)
        self._next()

    def _end_if_done(self):
        State = PySide6.QtTextToSpeech.QTextToSpeech.State
        speaking = self._system is not None and self._system.state() in (State.Speaking, State.Synthesizing)
        busy = self._saying or self._waiting or self._player.playing or speaking
        if self._owner is not None and self._ended and not busy:
            self.stop()
