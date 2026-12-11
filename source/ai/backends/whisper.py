import os
import re
import threading

import numpy

import ai.backends.local
import ai.llm

MODEL = "ggml-small.bin"


# Whisper's small model, kept loaded once it's used.
class Whisper:
    def __init__(self):
        self._lock = threading.Lock()
        self._model = None

    def transcribe(self, language, samples):
        with self._lock:
            segments = self._load().transcribe(samples.astype(numpy.float32), language=language or "auto")
        texts = [segment.text.strip() for segment in segments]
        # It marks what isn't speech in brackets, like [BLANK_AUDIO] or (music).
        return " ".join(text for text in texts if text and not re.fullmatch(r"[\[(*♪].*[\])*♪]", text))

    def prepare(self):
        with self._lock:
            self._load()

    def _load(self):
        if self._model is None:
            # Given a path that isn't a file, pywhispercpp would take it for a model's name and download it.
            path = ai.backends.local.model_path("whisper", MODEL, "Whisper's model")
            # Only once it's used, since loading it takes a moment that every app would wait for as it starts.
            import pywhispercpp.model

            try:
                self._model = pywhispercpp.model.Model(
                    str(path),
                    redirect_whispercpp_logs_to=None,
                    print_progress=False,
                    print_realtime=False,
                    n_threads=min(8, os.cpu_count() or 4),
                )
            except RuntimeError:
                raise ai.llm.AIError(f"Whisper's model couldn't be loaded. {ai.backends.local.REPAIR}") from None
        return self._model
