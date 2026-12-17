from threading import Lock

import numpy

import ai.backends.local

# Kokoro's model at half precision, which is about as fast as the full one at half the size, and its voices file.
MODEL_FILE = "kokoro-v1.0.fp16.onnx"
VOICES_FILE = "voices-v1.0.bin"
# Kokoro's English voices as {id: listed name}: the 20 its makers grade best, with lower-graded men included to balance
# the women. An id starts with a for American or b for British, then f or m.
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
DEFAULT_VOICE = "af_heart"


# Kokoro, which speaks on this computer with the model bundled with the chat.
class Kokoro:
    def __init__(self):
        self._lock = Lock()
        self._model = None

    # Says text in the voice, or in the default one if Kokoro doesn't have it, as mono 16-bit samples and their rate.
    # It's called on another thread.
    def synthesize(self, voice: str, text: str) -> tuple[bytes, int]:
        if voice not in VOICES:
            voice = DEFAULT_VOICE
        with self._lock:
            if self._model is None:
                paths = [
                    ai.backends.local.find_model_path("kokoro", name, "Kokoro's model")
                    for name in (MODEL_FILE, VOICES_FILE)
                ]
                # Imported on first use, since loading it would slow the chat's start.
                import kokoro_onnx

                self._model = kokoro_onnx.Kokoro(str(paths[0]), str(paths[1]))
            audio, rate = self._model.create(text, voice=voice, lang="en-gb" if voice.startswith("b") else "en-us")
        return (numpy.clip(audio, -1, 1) * 32767).astype("<i2").tobytes(), rate
