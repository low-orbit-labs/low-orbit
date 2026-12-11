import base64
import contextlib
import functools
import os
import pathlib
import re
import struct
import threading

import google.genai.types
import httpx2
import numpy
import PySide6.QtCore

import ai.llm
import ai.providers

# Anthropic has no speech, so it isn't one.
INPUTS = {
    "whisper": "Whisper, on this computer",
    "openai": "OpenAI",
    "gemini": "Gemini",
    "grok": "Grok",
    "custom": "Custom",
}
# OpenAI's voices are shut down on 2027-01-06, so it isn't one.
# Kokoro, the default, and the system's voice speak on this computer, as the chat's speaker has them.
OUTPUTS = {
    "kokoro": "Kokoro, on this computer",
    "system": "System voice",
    "gemini": "Gemini",
    "grok": "Grok",
    "custom": "Custom",
}
# Whisper's models: small, the default, which comes with the apps, and large, slower but better, which downloads once
# it's picked.
WHISPER_MODELS = {"small": "Small, 466 MB", "large-v3-turbo": "Large, 1.6 GB"}
WHISPER_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{}.bin"
# Where models are downloaded to, in a folder for each, like whisper; and where an app has those it comes with, at the
# top of its own folder, which it doesn't have when it's run from source.
DOWNLOADED = pathlib.Path.home() / ".local" / "share" / "low-orbit"
BUNDLED = pathlib.Path(__file__).resolve().parent.parent / "models"
# The rate speech is heard at, which Whisper needs.
RATE = 16000
XAI = "https://api.x.ai/v1"
# What each provider hears and speaks with, unless speech.input_models or speech.output_models names another for it.
INPUT_MODELS = {"openai": "gpt-transcribe", "grok": "grok-voice-transcribe-2.0", "custom": "whisper-1"}
OUTPUT_MODELS = {"gemini": "gemini-3.8-flash-tts", "custom": "tts-1"}
VOICES = {
    "gemini": [
        "Achernar",
        "Achird",
        "Algenib",
        "Algieba",
        "Alnilam",
        "Aoede",
        "Autonoe",
        "Callirrhoe",
        "Charon",
        "Despina",
        "Enceladus",
        "Erinome",
        "Fenrir",
        "Gacrux",
        "Iapetus",
        "Kore",
        "Laomedeia",
        "Leda",
        "Orus",
        "Puck",
        "Pulcherrima",
        "Rasalgethi",
        "Sadachbia",
        "Sadaltager",
        "Schedar",
        "Sulafat",
        "Umbriel",
        "Vindemiatrix",
        "Zephyr",
        "Zubenelgenubi",
    ],
    "grok": [
        "altair",
        "ara",
        "atlas",
        "carina",
        "castor",
        "celeste",
        "cosmo",
        "eve",
        "helios",
        "helix",
        "iris",
        "kepler",
        "leo",
        "lumen",
        "luna",
        "lux",
        "naksh",
        "orion",
        "perseus",
        "rex",
        "rigel",
        "sal",
        "sirius",
        "ursa",
        "zagan",
        "zenith",
    ],
    "custom": [
        "alloy",
        "ash",
        "ballad",
        "cedar",
        "coral",
        "echo",
        "fable",
        "marin",
        "nova",
        "onyx",
        "sage",
        "shimmer",
        "verse",
    ],
}
DEFAULT_VOICES = {"gemini": "Kore", "grok": "eve", "custom": "alloy"}
TRANSCRIBING = (
    "Transcribe the speech in this audio exactly as it's said. Reply with only the transcript, or with nothing if no "
    "one speaks."
)


# Mono 16-bit samples as a WAV file.
def wav(pcm, rate):
    header = (b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16, b"data", len(pcm))
    return struct.pack("<4sI4s4sIHHIIHH4sI", *header) + pcm


# A WAV file's sound as mono 16-bit samples, and their rate. A server that streams it may give it no sizes.
def read_wav(data):
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ai.llm.AIError("The voice came in a form that can't be played.")
    channels, rate, bits = 1, 24000, 16
    position = 12
    while position + 8 <= len(data):
        kind, size = struct.unpack_from("<4sI", data, position)
        start = position + 8
        if kind == b"fmt ":
            _, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", data, start)
        elif kind == b"data":
            if bits != 16 or not channels:
                raise ai.llm.AIError("The voice came in a form that can't be played.")
            pcm = data[start : start + size] if 0 < size < len(data) - start else data[start:]
            pcm = pcm[: len(pcm) // (2 * channels) * 2 * channels]
            return numpy.frombuffer(pcm, "<i2").reshape(-1, channels)[:, 0].tobytes(), rate
        position = start + size + (size & 1)
    raise ai.llm.AIError("The voice came with no sound.")


# What's said of a reply's Markdown: its prose, without its code, math or links' addresses.
def speakable(markdown):
    text = re.sub(r"(?ms)^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1\s*$|\Z)", "\n", markdown)
    text = re.sub(r"(?s)\$\$.*?(?:\$\$|\Z)", " ", text)
    text = re.sub(r"(?s)\\\[.*?(?:\\\]|\Z)", " ", text)
    text = re.sub(r"\\\(.*?\\\)", " ", text)
    text = re.sub(r"\$[^$\n]+\$", " ", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>\n]+>", "", text)
    text = re.sub(r"https?://\S+", "", text)
    # Tables' rules, and their rows as cells said in a list.
    text = re.sub(r"(?m)^[ \t]*\|?[ \t:|-]*-{3,}[ \t:|-]*$", "", text)
    text = re.sub(
        r"(?m)^[ \t]*\|(.*)\|[ \t]*$", lambda row: ", ".join(cell.strip() for cell in row[1].split("|")), text
    )
    # Rules, then the marks that start headings, quotes and lists' items.
    text = re.sub(r"(?m)^ {0,3}([-*_][ \t]*){3,}$", "", text)
    text = re.sub(r"(?m)^[ \t]*(#{1,6}|>|[-*+]|\d+[.)])[ \t]+", "", text)
    return re.sub(r"\*\*|__|~~|[*`]", "", text)


# A reply's speakable text as the pieces it's said in: its lines, each in sentences. Each ends as a sentence does, so
# a heading or a list's item is paused after.
def pieces(markdown):
    found = []
    for line in speakable(markdown).splitlines():
        # What was taken out, like math, can leave a gap before punctuation.
        line = re.sub(r"\s+(?=[.,!?;:])", "", " ".join(line.split()))
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if re.search(r"\w", sentence):
                found.append(sentence if sentence[-1] in ".!?:;,…" else sentence + ".")
    return found


# The provider that hears speech, or that speaks replies, as the settings pick it.
def input_provider(settings):
    provider = settings.get("speech.input", "whisper")
    return provider if provider in INPUTS else "whisper"


def output_provider(settings):
    provider = settings.get("speech.output", "kokoro")
    return provider if provider in OUTPUTS else "kokoro"


def whisper_model(settings):
    model = settings.get("speech.whisper_model", "small")
    return model if model in WHISPER_MODELS else "small"


# What a provider hears with, unless speech.input_models names another for it. Google's models change names, so its
# smallest and newest listed is used.
def input_model(settings, providers, provider):
    model = settings.get(f"speech.input_models.{provider}", "")
    if not model and provider == "gemini":
        listed = [entry["id"] for entry in providers._models.get("gemini", [])]
        model = next((name for size in ("flash-lite", "flash") for name in listed if size in name), "")
        model = model or (listed[0] if listed else "gemini-flash-lite-latest")
    return model or INPUT_MODELS[provider]


# Where a model is, in its folder, like whisper: in the app, if it came with it, or else where it's downloaded to.
def model_path(folder, name):
    bundled = BUNDLED / folder / name
    return bundled if bundled.exists() else DOWNLOADED / folder / name


# A provider's voice picked, or its default, as for one it no longer has.
def voice(settings, provider):
    picked = settings.get(f"speech.voices.{provider}", "")
    return picked if picked in VOICES.get(provider, ()) else DEFAULT_VOICES.get(provider, "")


# Downloads the file at url to path, telling progress how much has come, from 0 to 1, and None once it's done. What is
# the file as the errors name it, like "Whisper's small model".
def download(url, path, what, progress):
    partial = path.with_name(path.name + ".part")
    progress(0.0)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with httpx2.stream("GET", url, follow_redirects=True, timeout=60) as response:
            if response.status_code != 200:
                raise ai.llm.AIError(f"Couldn't download {what} ({response.status_code}).")
            total = int(response.headers.get("content-length", 0))
            done = 0
            with partial.open("wb") as file:
                for chunk in response.iter_bytes(1 << 20):
                    file.write(chunk)
                    done += len(chunk)
                    progress(done / total if total else 0.0)
        partial.replace(path)
    except httpx2.TransportError:
        raise ai.llm.AIError(f"Couldn't download {what}. Check the internet connection.") from None
    except OSError as error:
        raise ai.llm.AIError(f"Couldn't save {what}: {error.strerror}") from None
    finally:
        partial.unlink(missing_ok=True)
        progress(None)


# The client of a provider that's set up, or else why it can't be used.
def _client(providers, provider):
    if not providers._configured(provider):
        missing = "server address" if provider == "custom" else f"{ai.providers.PROVIDERS[provider]} API key"
        raise ai.llm.AIError(f"No {missing} was given. Add one under AI, in the gear menu.")
    return providers._client(provider)


# Sends a request to xAI by itself, since OpenAI's library doesn't know its speech, and gives its response.
def _xai(send):
    try:
        response = send()
    except httpx2.TransportError:
        raise ai.llm.AIError("Couldn't reach xAI. Check the internet connection.") from None
    if response.status_code in (401, 403):
        raise ai.llm.AIError("xAI rejected the API key.")
    if response.status_code == 429:
        raise ai.llm.AIError("xAI's rate limit was reached. Try again shortly.")
    if response.status_code >= 400:
        try:
            message = response.json().get("error") or response.text
        except ValueError:
            message = response.text
        raise ai.llm.AIError(f"xAI returned an error ({response.status_code}): {str(message)[:300]}")
    return response


# What hears speech as the settings pick it: given samples, mono at RATE as floats from -1 to 1, it gives what was said.
# It's made where the providers' clients are, and used on another thread.
def hearing(settings, providers, whisper):
    provider = input_provider(settings)
    # Unless the settings name one, as speech.language does, the language is found from the speech.
    language = settings.get("speech.language", "")
    if provider == "whisper":
        return functools.partial(whisper.transcribe, whisper_model(settings), language)
    client = _client(providers, provider)
    model = input_model(settings, providers, provider)
    key = providers._keys.get(provider, "")

    def hear(samples):
        data = wav((numpy.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), RATE)
        if provider == "gemini":
            audio = google.genai.types.Part.from_bytes(data=data, mime_type="audio/wav")
            reply = ai.providers._call(
                provider, lambda: client.models.generate_content(model=model, contents=[audio, TRANSCRIBING])
            )
            return (reply.text or "").strip()
        if provider == "grok":
            # The file has to come last, which it does, after the fields.
            fields = {"model": model} | ({"language": language} if language else {})
            response = _xai(
                lambda: httpx2.post(
                    f"{XAI}/stt",
                    headers={"Authorization": f"Bearer {key}"},
                    data=fields,
                    files={"file": ("speech.wav", data, "audio/wav")},
                    timeout=60,
                )
            )
            return str(response.json().get("text", "")).strip()
        options = {"language": language} if language else {}
        file = ("speech.wav", data, "audio/wav")
        heard = ai.providers._call(
            provider, lambda: client.audio.transcriptions.create(model=model, file=file, **options)
        )
        return heard.text.strip()

    return hear


# What speaks as the settings pick it: given text, it gives its sound as mono 16-bit samples and their rate. It's made
# where the providers' clients are, and used on another thread. None for Kokoro and the system's voice, which the
# chat's speaker has.
def saying(settings, providers):
    provider = output_provider(settings)
    if provider in ("kokoro", "system"):
        return None
    client = _client(providers, provider)
    model = settings.get(f"speech.output_models.{provider}", "") or OUTPUT_MODELS.get(provider, "")
    spoken = voice(settings, provider)
    key = providers._keys.get(provider, "")

    def say(text):
        if provider == "gemini":
            interaction = ai.providers._call(
                provider,
                lambda: client.interactions.create(
                    model=model,
                    input=text,
                    response_format={"type": "audio"},
                    generation_config={"speech_config": [{"voice": spoken}]},
                    api_version="v1beta",
                ),
            )
            audio = interaction.output_audio
            if audio is None or not audio.data:
                raise ai.llm.AIError("Google gave no voice.")
            data = base64.b64decode(audio.data)
            if data[:4] == b"RIFF":
                return read_wav(data)
            return data, audio.sample_rate or 24000
        if provider == "grok":
            response = _xai(
                lambda: httpx2.post(
                    f"{XAI}/tts",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "text": text,
                        "voice_id": spoken,
                        "language": "auto",
                        "output_format": {"codec": "wav", "sample_rate": 24000},
                    },
                    timeout=60,
                )
            )
            # It comes as the file itself, or else in JSON.
            if response.headers.get("content-type", "").startswith("application/json"):
                return read_wav(base64.b64decode(response.json().get("audio", "")))
            return read_wav(response.content)
        spoken_file = ai.providers._call(
            provider,
            lambda: client.audio.speech.create(model=model, voice=spoken, input=text, response_format="wav"),
        )
        return read_wav(spoken_file.content)

    return say


# Whisper's models, each downloaded once unless the app came with it, and the last one used, kept loaded. Progress is told how much of a model has
# downloaded as it does, from 0 to 1, and None once it's done.
class Whisper:
    def __init__(self, progress):
        self._progress = progress
        self._lock = threading.Lock()
        self._loaded = (None, None)

    def transcribe(self, name, language, samples):
        with self._lock:
            model = self._load(name)
            segments = model.transcribe(samples.astype(numpy.float32), language=language or "auto")
        texts = [segment.text.strip() for segment in segments]
        # It marks what isn't speech in brackets, like [BLANK_AUDIO] or (music).
        return " ".join(text for text in texts if text and not re.fullmatch(r"[\[(*♪].*[\])*♪]", text))

    def prepare(self, name):
        with self._lock:
            self._load(name)

    def _load(self, name):
        if self._loaded[0] == name:
            return self._loaded[1]
        path = model_path("whisper", f"ggml-{name}.bin")
        if not path.exists():
            download(WHISPER_URL.format(name), path, f"Whisper's {name} model", self._progress)
        # Only once it's used, since loading it takes a moment that every app would wait for as it starts.
        import pywhispercpp.model

        try:
            model = pywhispercpp.model.Model(
                str(path),
                redirect_whispercpp_logs_to=None,
                print_progress=False,
                print_realtime=False,
                n_threads=min(8, os.cpu_count() or 4),
            )
        # One that was downloaded is downloaded again; one the app came with is reinstalled with it.
        except RuntimeError:
            if path.is_relative_to(BUNDLED):
                raise ai.llm.AIError(f"Whisper's {name} model couldn't be loaded. Reinstall the app.") from None
            path.unlink(missing_ok=True)
            raise ai.llm.AIError(
                f"Whisper's {name} model couldn't be loaded. Try again to download it again."
            ) from None
        self._loaded = (name, model)
        return model


# Voice input's settings, as the AI page shows them, and the hearing itself, on another thread.
class Speech(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    _heard = PySide6.QtCore.Signal(object, str, str)
    _downloaded = PySide6.QtCore.Signal(object)

    def __init__(self, settings, providers, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._providers = providers
        # How much of a Whisper model has downloaded, from 0 to 1, or None while none is.
        self._download = None
        self._whisper = Whisper(self._downloaded.emit)
        self._downloaded.connect(self._show_download)
        # Which providers are set up, and Gemini's models, change what it lists.
        providers.changed.connect(self.changed)
        self._heard.connect(lambda done, text, error: done(text, error))

    # What hears voice input, as the AI page shows it, like "Whisper · small".
    @PySide6.QtCore.Property(str, notify=changed)
    def summary(self):
        provider = input_provider(self._settings)
        if provider == "whisper":
            return f"Whisper · {WHISPER_MODELS[whisper_model(self._settings)].split(',')[0].lower()}"
        return f"{INPUTS[provider]} · {input_model(self._settings, self._providers, provider)}"

    # What can hear voice input, as the AI page's picker lists it: Whisper's models, then the model of each provider
    # that's set up and has speech. Each is {id, name, models}, and each of its models {id, name}.
    @PySide6.QtCore.Property(list, notify=changed)
    def listing(self):
        whisper = [{"id": model, "name": name} for model, name in WHISPER_MODELS.items()]
        listed = [{"id": "whisper", "name": INPUTS["whisper"], "models": whisper}]
        for provider, name in INPUTS.items():
            if provider != "whisper" and self._providers._configured(provider):
                model = input_model(self._settings, self._providers, provider)
                listed.append({"id": provider, "name": name, "models": [{"id": model, "name": model}]})
        return listed

    # The provider picked, and its model, as Whisper's is picked; a provider's is the one it hears with.
    @PySide6.QtCore.Property(str, notify=changed)
    def chosen(self):
        provider = input_provider(self._settings)
        return f"whisper/{whisper_model(self._settings)}" if provider == "whisper" else provider

    @PySide6.QtCore.Slot(str, str)
    def choose(self, provider, model):
        self._settings.set("speech.input", provider)
        if provider == "whisper":
            self._settings.set("speech.whisper_model", model)
        self.changed.emit()

    # While a Whisper model downloads, how far it's got, as the AI page and the input's microphone say it; else "".
    @PySide6.QtCore.Property(str, notify=changed)
    def download(self):
        if self._download is None:
            return ""
        return f"Downloading Whisper's model, {round(self._download * 100)}%"

    # While voice input listens, Whisper's model is made ready, so what was said is heard sooner: downloaded, the first
    # time, and loaded. What goes wrong is said once it's heard, which tries again.
    def prepare(self):
        if input_provider(self._settings) != "whisper":
            return
        model = whisper_model(self._settings)

        def work():
            with contextlib.suppress(Exception):
                self._whisper.prepare(model)

        threading.Thread(target=work, daemon=True).start()

    # Hears samples, mono at RATE as floats from -1 to 1, and gives done what was said, and an error, or "" for none.
    def transcribe(self, samples, done):
        try:
            hear = hearing(self._settings, self._providers, self._whisper)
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

    def _show_download(self, done):
        # Only by whole percents, so it doesn't redraw for every piece.
        if done is None or self._download is None or round(done * 100) != round(self._download * 100):
            self._download = done
            self.changed.emit()
