from collections.abc import Callable
from threading import Thread
from numpy import ndarray
from PySide6.QtCore import QObject
from ai.backend_accounts import BackendAccounts
from ai.backends.exchange import AIError
from ai.backends.whisper import Whisper

import contextlib
import functools

import numpy
import PySide6.QtCore

import ai.backends.router
import ai.backends.wav
import ai.markdown

# Anthropic has no speech, so it isn't listed.
SPEECH_INPUTS = {
    "whisper": "Whisper, on this computer",
    "openai": "OpenAI",
    "gemini": "Gemini",
    "grok": "Grok",
    "custom": "Custom",
}
# The sample rate of speech input, which Whisper needs.
SAMPLE_RATE = 16000
# Each provider's transcription model, unless ai.speech.input_models names another.
INPUT_MODELS = {"openai": "gpt-transcribe", "grok": "grok-voice-transcribe-2.0", "custom": "whisper-1"}


# The provider that hears speech, as the settings pick it.
def get_input_provider(settings) -> str:
    provider = settings.get("ai.speech.input", "whisper")
    return provider if provider in SPEECH_INPUTS else "whisper"


# A provider's transcription model, unless ai.speech.input_models names another. Google's models change names, so its
# smallest and newest listed model is used.
def get_input_model(settings, accounts: BackendAccounts, provider: str) -> str:
    model = settings.get(f"ai.speech.input_models.{provider}", "")
    if not model and provider == "gemini":
        listed = [entry["id"] for entry in accounts.models.get("gemini", [])]
        model = next((name for size in ("flash-lite", "flash") for name in listed if size in name), "")
        model = model or (listed[0] if listed else "gemini-flash-lite-latest")
    return model or INPUT_MODELS[provider]


# Voice input's settings, as the Settings page shows them, and the transcription itself, which runs on another
# thread.
class InputSpeech(QObject):
    changed = PySide6.QtCore.Signal()
    _heard = PySide6.QtCore.Signal(object, str, str)

    def __init__(
        self,
        settings,
        accounts: BackendAccounts,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._settings = settings
        self._accounts = accounts
        self._whisper = Whisper()
        # The listing depends on which providers are set up, and on Gemini's models.
        accounts.changed.connect(self.changed)
        self._heard.connect(lambda done, text, error: done(text, error))

    # What hears voice input, as the Settings page shows it, like "Whisper · small".
    @PySide6.QtCore.Property(str, notify=changed)
    def summary(self) -> str:
        provider = get_input_provider(self._settings)
        if provider == "whisper":
            return "Whisper · small"
        return f"{SPEECH_INPUTS[provider]} · {get_input_model(self._settings, self._accounts, provider)}"

    # The options in the Settings page's voice input picker: Whisper, then each provider that's set up and has
    # speech. Each is {id, name, model}.
    @PySide6.QtCore.Property(list, notify=changed)
    def listing(self) -> list[dict]:
        listed = [{"id": "whisper", "name": SPEECH_INPUTS["whisper"], "model": "small"}]
        for provider, name in SPEECH_INPUTS.items():
            if provider != "whisper" and self._accounts.is_configured(provider):
                listed.append(
                    {"id": provider, "name": name, "model": get_input_model(self._settings, self._accounts, provider)}
                )
        return listed

    @PySide6.QtCore.Property(str, notify=changed)
    def picked(self) -> str:
        return get_input_provider(self._settings)

    @PySide6.QtCore.Slot(str)
    def pick(self, provider: str):
        self._settings.set("ai.speech.input", provider)
        self.changed.emit()

    # Loads Whisper's model while voice input listens, so transcription starts sooner. A failure is ignored here:
    # transcribe loads the model again and reports the error.
    def prepare(self):
        if get_input_provider(self._settings) != "whisper":
            return

        def work():
            with contextlib.suppress(Exception):
                self._whisper.prepare()

        Thread(target=work, daemon=True).start()

    # Transcribes mono samples at SAMPLE_RATE, as floats from -1 to 1, then calls done(text, error), with error "" for
    # none.
    def transcribe(self, samples: ndarray, done: Callable[[str, str], None]):

        # A function that transcribes speech with the provider the settings pick. It takes mono samples at SAMPLE_RATE,
        # as floats from -1 to 1, and returns what was said. It's made on the thread that has the providers' clients,
        # and called on another.
        def make_transcriber() -> Callable[[ndarray], str]:
            provider = get_input_provider(self._settings)
            # Unless ai.speech.language names one, the language is detected from the speech.
            language = self._settings.get("ai.speech.language", "")
            if provider == "whisper":
                return functools.partial(self._whisper.transcribe, language)
            client = self._accounts.connect(provider)
            model = get_input_model(self._settings, self._accounts, provider)
            key = self._accounts.keys.get(provider, "")  # ty: ignore

            def transcribe(samples: ndarray) -> str:
                data = ai.backends.wav.pack((numpy.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), SAMPLE_RATE)
                return ai.backends.router.hear(provider, client, key, model, language, data)

            return transcribe

        try:
            transcriber = make_transcriber()
        except AIError as error:
            done("", str(error))
            return

        # Anything else that goes wrong, like Whisper failing, is reported too, or the input would wait forever.
        def work():
            try:
                self._heard.emit(done, transcriber(samples), "")
            except AIError as error:
                self._heard.emit(done, "", str(error))
            except Exception as error:  # noqa: BLE001
                self._heard.emit(done, "", f"Couldn't hear it: {ai.markdown.escape(str(error))}")

        Thread(target=work, daemon=True).start()
