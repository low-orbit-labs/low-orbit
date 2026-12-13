import collections.abc
import contextlib
import functools
import threading

import numpy
import PySide6.QtCore

import ai.backend_accounts
import ai.backends.router
import ai.backends.wav
import ai.backends.whisper
import ai.llm

# Anthropic has no speech, so it isn't listed.
INPUTS = {
    "whisper": "Whisper, on this computer",
    "openai": "OpenAI",
    "gemini": "Gemini",
    "grok": "Grok",
    "custom": "Custom",
}
# The sample rate of speech input, which Whisper needs.
RATE = 16000
# Each provider's transcription model, unless speech.input_models names another.
INPUT_MODELS = {"openai": "gpt-transcribe", "grok": "grok-voice-transcribe-2.0", "custom": "whisper-1"}


# The provider that hears speech, as the settings pick it.
def get_input_provider(settings) -> str:
    provider = settings.get("speech.input", "whisper")
    return provider if provider in INPUTS else "whisper"


# A provider's transcription model, unless speech.input_models names another. Google's models change names, so its
# smallest and newest listed model is used.
def get_input_model(settings, accounts: ai.backend_accounts.BackendAccounts, provider: str) -> str:
    model = settings.get(f"speech.input_models.{provider}", "")
    if not model and provider == "gemini":
        listed = [entry["id"] for entry in accounts.models.get("gemini", [])]
        model = next((name for size in ("flash-lite", "flash") for name in listed if size in name), "")
        model = model or (listed[0] if listed else "gemini-flash-lite-latest")
    return model or INPUT_MODELS[provider]


# A function that transcribes speech with the provider the settings pick. It takes mono samples at RATE, as floats from
# -1 to 1, and returns what was said. It's made on the thread that has the providers' clients, and called on another.
def make_transcriber(
    settings, accounts: ai.backend_accounts.BackendAccounts, whisper: ai.backends.whisper.Whisper
) -> collections.abc.Callable[[numpy.ndarray], str]:
    provider = get_input_provider(settings)
    # Unless speech.language names one, the language is detected from the speech.
    language = settings.get("speech.language", "")
    if provider == "whisper":
        return functools.partial(whisper.transcribe, language)
    client = accounts.connect(provider)
    model = get_input_model(settings, accounts, provider)
    key = accounts.keys.get(provider, "")

    def transcribe(samples: numpy.ndarray) -> str:
        data = ai.backends.wav.pack((numpy.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), RATE)
        return ai.backends.router.hear(provider, client, key, model, language, data)

    return transcribe


# Voice input's settings, as the AI page shows them, and the transcription itself, which runs on another thread.
class InputSpeech(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    _heard = PySide6.QtCore.Signal(object, str, str)

    def __init__(
        self,
        settings,
        accounts: ai.backend_accounts.BackendAccounts,
        parent: PySide6.QtCore.QObject | None = None,
    ):
        super().__init__(parent)
        self._settings = settings
        self._accounts = accounts
        self._whisper = ai.backends.whisper.Whisper()
        # The listing depends on which providers are set up, and on Gemini's models.
        accounts.changed.connect(self.changed)
        self._heard.connect(lambda done, text, error: done(text, error))

    # What hears voice input, as the AI page shows it, like "Whisper · small".
    @PySide6.QtCore.Property(str, notify=changed)
    def summary(self) -> str:
        provider = get_input_provider(self._settings)
        if provider == "whisper":
            return "Whisper · small"
        return f"{INPUTS[provider]} · {get_input_model(self._settings, self._accounts, provider)}"

    # The choices in the AI page's voice input picker: Whisper, then each provider that's set up and has speech. Each
    # is {id, name, model}.
    @PySide6.QtCore.Property(list, notify=changed)
    def listing(self) -> list[dict]:
        listed = [{"id": "whisper", "name": INPUTS["whisper"], "model": "small"}]
        for provider, name in INPUTS.items():
            if provider != "whisper" and self._accounts.is_configured(provider):
                listed.append(
                    {"id": provider, "name": name, "model": get_input_model(self._settings, self._accounts, provider)}
                )
        return listed

    @PySide6.QtCore.Property(str, notify=changed)
    def chosen(self) -> str:
        return get_input_provider(self._settings)

    @PySide6.QtCore.Slot(str)
    def choose(self, provider: str):
        self._settings.set("speech.input", provider)
        self.changed.emit()

    # Loads Whisper's model while voice input listens, so transcription starts sooner. A failure is ignored here:
    # transcribe loads the model again and reports the error.
    def prepare(self):
        if get_input_provider(self._settings) != "whisper":
            return

        def work():
            with contextlib.suppress(Exception):
                self._whisper.prepare()

        threading.Thread(target=work, daemon=True).start()

    # Transcribes mono samples at RATE, as floats from -1 to 1, then calls done(text, error), with error "" for none.
    def transcribe(self, samples: numpy.ndarray, done: collections.abc.Callable[[str, str], None]):
        try:
            transcriber = make_transcriber(self._settings, self._accounts, self._whisper)
        except ai.llm.AIError as error:
            done("", str(error))
            return

        # Anything else that goes wrong, like Whisper failing, is reported too, or the input would wait forever.
        def work():
            try:
                self._heard.emit(done, transcriber(samples), "")
            except ai.llm.AIError as error:
                self._heard.emit(done, "", str(error))
            except Exception as error:  # noqa: BLE001
                self._heard.emit(done, "", f"Couldn't hear it: {error}")

        threading.Thread(target=work, daemon=True).start()
