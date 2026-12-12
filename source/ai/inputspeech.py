import contextlib
import functools
import threading

import numpy
import PySide6.QtCore

import ai.backends.router
import ai.backends.wav
import ai.backends.whisper
import ai.llm

# Anthropic has no speech, so it isn't one.
INPUTS = {
    "whisper": "Whisper, on this computer",
    "openai": "OpenAI",
    "gemini": "Gemini",
    "grok": "Grok",
    "custom": "Custom",
}
# The rate speech is heard at, which Whisper needs.
RATE = 16000
# What each provider hears with, unless speech.input_models names another for it.
INPUT_MODELS = {"openai": "gpt-transcribe", "grok": "grok-voice-transcribe-2.0", "custom": "whisper-1"}


# The provider that hears speech, as the settings pick it.
def input_provider(settings):
    provider = settings.get("speech.input", "whisper")
    return provider if provider in INPUTS else "whisper"


# What a provider hears with, unless speech.input_models names another for it. Google's models change names, so its
# smallest and newest listed is used.
def input_model(settings, accounts, provider):
    model = settings.get(f"speech.input_models.{provider}", "")
    if not model and provider == "gemini":
        listed = [entry["id"] for entry in accounts.models.get("gemini", [])]
        model = next((name for size in ("flash-lite", "flash") for name in listed if size in name), "")
        model = model or (listed[0] if listed else "gemini-flash-lite-latest")
    return model or INPUT_MODELS[provider]


# What hears speech as the settings pick it: given samples, mono at RATE as floats from -1 to 1, it gives what was said.
# It's made where the providers' clients are, and used on another thread.
def hearing(settings, accounts, whisper):
    provider = input_provider(settings)
    # Unless the settings name one, as speech.language does, the language is found from the speech.
    language = settings.get("speech.language", "")
    if provider == "whisper":
        return functools.partial(whisper.transcribe, language)
    client = accounts.connect(provider)
    model = input_model(settings, accounts, provider)
    key = accounts.keys.get(provider, "")

    def hear(samples):
        data = ai.backends.wav.pack((numpy.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), RATE)
        return ai.backends.router.hear(provider, client, key, model, language, data)

    return hear


# Voice input's settings, as the AI page shows them, and the hearing itself, on another thread.
class Speech(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    _heard = PySide6.QtCore.Signal(object, str, str)

    def __init__(self, settings, accounts, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._accounts = accounts
        self._whisper = ai.backends.whisper.Whisper()
        # Which providers are set up, and Gemini's models, change what it lists.
        accounts.changed.connect(self.changed)
        self._heard.connect(lambda done, text, error: done(text, error))

    # What hears voice input, as the AI page shows it, like "Whisper · small".
    @PySide6.QtCore.Property(str, notify=changed)
    def summary(self):
        provider = input_provider(self._settings)
        if provider == "whisper":
            return "Whisper · small"
        return f"{INPUTS[provider]} · {input_model(self._settings, self._accounts, provider)}"

    # What can hear voice input, as the AI page's picker lists it: Whisper, then each provider that's set up and has
    # speech. Each is {id, name, model}, with the model it hears with.
    @PySide6.QtCore.Property(list, notify=changed)
    def listing(self):
        listed = [{"id": "whisper", "name": INPUTS["whisper"], "model": "small"}]
        for provider, name in INPUTS.items():
            if provider != "whisper" and self._accounts.configured(provider):
                listed.append(
                    {"id": provider, "name": name, "model": input_model(self._settings, self._accounts, provider)}
                )
        return listed

    @PySide6.QtCore.Property(str, notify=changed)
    def chosen(self):
        return input_provider(self._settings)

    @PySide6.QtCore.Slot(str)
    def choose(self, provider):
        self._settings.set("speech.input", provider)
        self.changed.emit()

    # While voice input listens, Whisper's model is loaded, so what was said is heard sooner. What goes wrong is said
    # once it's heard, which tries again.
    def prepare(self):
        if input_provider(self._settings) != "whisper":
            return

        def work():
            with contextlib.suppress(Exception):
                self._whisper.prepare()

        threading.Thread(target=work, daemon=True).start()

    # Hears samples, mono at RATE as floats from -1 to 1, and gives done what was said, and an error, or "" for none.
    def transcribe(self, samples, done):
        try:
            hear = hearing(self._settings, self._accounts, self._whisper)
        except ai.llm.AIError as error:
            done("", str(error))
            return

        # Anything else that goes wrong, like Whisper failing, is said too, or the input would wait for it forever.
        def work():
            try:
                self._heard.emit(done, hear(samples), "")
            except ai.llm.AIError as error:
                self._heard.emit(done, "", str(error))
            except Exception as error:  # noqa: BLE001
                self._heard.emit(done, "", f"Couldn't hear it: {error}")

        threading.Thread(target=work, daemon=True).start()
