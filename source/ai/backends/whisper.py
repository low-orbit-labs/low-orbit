from threading import Lock
from numpy import ndarray
from ai.backends.exchange import AIError

import os
import re

import numpy

import ai.backends.local

MODEL_FILE = "ggml-small.bin"


# Whisper's small model, kept loaded once it's used.
class Whisper:
    def __init__(self):
        self._lock = Lock()
        self._model = None

    def transcribe(self, language: str, samples: ndarray) -> str:
        with self._lock:
            segments = self._load_model().transcribe(samples.astype(numpy.float32), language=language or "auto")
        texts = [segment.text.strip() for segment in segments]
        # Whisper marks what isn't speech in brackets, like [BLANK_AUDIO] or (music).
        return " ".join(text for text in texts if text and not re.fullmatch(r"[\[(*♪].*[\])*♪]", text))

    def prepare(self):
        with self._lock:
            self._load_model()

    def _load_model(self):
        if self._model is None:
            # Given a path that isn't a file, pywhispercpp would take it for a model's name and download it.
            path = ai.backends.local.find_model_path("whisper", MODEL_FILE, "Whisper's model")
            # Imported on first use, since loading it would slow every app's start.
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
                raise AIError(f"Whisper's model couldn't be loaded. {ai.backends.local.REPAIR}") from None
        return self._model
