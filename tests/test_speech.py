import struct

import pytest

import ai.backends.local
import ai.backends.wav
import ai.llm
import ai.outputspeech


def test_wav_files_are_read_as_mono_samples():
    pcm = struct.pack("<4h", 1, -2, 3, -4)
    assert ai.backends.wav.read(ai.backends.wav.pack(pcm, 16000)) == (pcm, 16000)
    # Stereo, streamed with no sizes, as a server may give it: only the first channel is kept.
    header = (b"RIFF", 0xFFFFFFFF, b"WAVE", b"fmt ", 16, 1, 2, 24000, 96000, 4, 16, b"data", 0xFFFFFFFF)
    stereo = struct.pack("<4sI4s4sIHHIIHH4sI", *header) + struct.pack("<4h", 1, 9, 3, 9)
    assert ai.backends.wav.read(stereo) == (struct.pack("<2h", 1, 3), 24000)


def test_replies_are_read_without_code_math_or_addresses():
    reply = (
        "# Title\n\nSee [the docs](https://example.com) and $x^2$. Then:\n\n- one\n- **two**\n1. `three` is it\n\n"
        "```python\nprint(1)\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n$$\ny = x\n$$\nDone! Really? Yes.\n\n---\n"
        "> Quoted"
    )
    assert ai.outputspeech.pieces(reply) == [
        "Title.",
        "See the docs and.",
        "Then:",
        "one.",
        "two.",
        "three is it.",
        "a, b.",
        "1, 2.",
        "Done!",
        "Really?",
        "Yes.",
        "Quoted.",
    ]


# Code that has only started to come isn't read.
def test_code_still_coming_is_not_read():
    assert ai.outputspeech.pieces("It goes:\n\n```python\nprint(") == ["It goes:"]


def test_a_missing_model_says_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ai.backends.local, "MODELS", tmp_path)
    with pytest.raises(ai.llm.AIError, match=r"Whisper's model is missing\. .*buildtools/fetch\.py"):
        ai.backends.local.model_path("whisper", "ggml-small.bin", "Whisper's model")
    model = tmp_path / "whisper" / "ggml-small.bin"
    model.parent.mkdir()
    model.write_bytes(b"model")
    assert ai.backends.local.model_path("whisper", "ggml-small.bin", "Whisper's model") == model
