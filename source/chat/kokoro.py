import functools
import threading

import numpy

import ai.speech

URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/{}"
# Its model at half precision, which runs about as fast as the full one at half the size, and its voices.
MODEL = "kokoro-v1.0.fp16.onnx"
VOICES_FILE = "voices-v1.0.bin"
# Its English voices, by how they're listed: the 20 its makers grade best, with men graded lower to have as many as
# women. An id starts with its accent, a for American or b for British, then f or m.
VOICES = {
    "af_heart": "Heart, American woman",
    "af_bella": "Bella, American woman",
    "af_nicole": "Nicole, American woman",
    "af_aoede": "Aoede, American woman",
    "af_kore": "Kore, American woman",
    "af_sarah": "Sarah, American woman",
    "af_alloy": "Alloy, American woman",
    "af_nova": "Nova, American woman",
    "af_sky": "Sky, American woman",
    "am_fenrir": "Fenrir, American man",
    "am_michael": "Michael, American man",
    "am_puck": "Puck, American man",
    "am_echo": "Echo, American man",
    "am_eric": "Eric, American man",
    "am_onyx": "Onyx, American man",
    "bf_emma": "Emma, British woman",
    "bf_isabella": "Isabella, British woman",
    "bm_george": "George, British man",
    "bm_fable": "Fable, British man",
    "bm_lewis": "Lewis, British man",
}
DEFAULT = "af_heart"


# Kokoro, which speaks on this computer. The chat comes with its model, which is downloaded the first time it's used
# when it's run from source. Progress is told how much of a file has downloaded as it does, from 0 to 1, and None once
# it's done.
class Kokoro:
    def __init__(self, progress):
        self._progress = progress
        self._lock = threading.Lock()
        self._model = None

    # What says text in the voice picked, or the default for one it doesn't have, as mono 16-bit samples and their
    # rate; it's used on another thread.
    def saying(self, voice):
        return functools.partial(self._say, voice if voice in VOICES else DEFAULT)

    def _say(self, voice, text):
        with self._lock:
            if self._model is None:
                paths = [ai.speech.model_path("kokoro", name) for name in (MODEL, VOICES_FILE)]
                for name, path in zip((MODEL, VOICES_FILE), paths, strict=True):
                    if not path.exists():
                        ai.speech.download(URL.format(name), path, "Kokoro's voice", self._progress)
                # Only once it's used, since loading it takes a moment that the chat would wait for as it starts.
                import kokoro_onnx

                self._model = kokoro_onnx.Kokoro(str(paths[0]), str(paths[1]))
            audio, rate = self._model.create(text, voice=voice, lang="en-gb" if voice.startswith("b") else "en-us")
        return (numpy.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(), rate
