from ai.backends.exchange import AIError

import struct

import numpy


# Mono 16-bit samples as a WAV file.
def pack(pcm: bytes, rate: int) -> bytes:
    header = (b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16, b"data", len(pcm))
    return struct.pack("<4sI4s4sIHHIIHH4sI", *header) + pcm


# A WAV file's sound as mono 16-bit samples, and their rate. A server that streams the file may not fill in its sizes.
def read(data: bytes) -> tuple[bytes, int]:
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AIError("The voice came in a form that can't be played.")
    channels, rate, bits = 1, 24000, 16
    position = 12
    while position + 8 <= len(data):
        kind, size = struct.unpack_from("<4sI", data, position)
        start = position + 8
        if kind == b"fmt ":
            _, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", data, start)
        elif kind == b"data":
            if bits != 16 or not channels:
                raise AIError("The voice came in a form that can't be played.")
            pcm = data[start : start + size] if 0 < size < len(data) - start else data[start:]
            pcm = pcm[: len(pcm) // (2 * channels) * 2 * channels]
            return numpy.frombuffer(pcm, "<i2").reshape(-1, channels)[:, 0].tobytes(), rate
        position = start + size + (size & 1)
    raise AIError("The voice came with no sound.")
