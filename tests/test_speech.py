from ai.backends.exchange import AIError

import struct

import pytest

import ai.backends.local
import ai.backends.wav
import ai.output_speech


def test_wav_files_are_read_as_mono_samples():
    pcm = struct.pack("<4h", 1, -2, 3, -4)
    assert ai.backends.wav.read(ai.backends.wav.pack(pcm, 16000)) == (pcm, 16000)
    # A server may stream stereo with no sizes in the header. Only the first channel is kept.
    header = (b"RIFF", 0xFFFFFFFF, b"WAVE", b"fmt ", 16, 1, 2, 24000, 96000, 4, 16, b"data", 0xFFFFFFFF)
    stereo = struct.pack("<4sI4s4sIHHIIHH4sI", *header) + struct.pack("<4h", 1, 9, 3, 9)
    assert ai.backends.wav.read(stereo) == (struct.pack("<2h", 1, 3), 24000)


def test_replies_are_read_without_code_math_or_addresses():
    reply = (
        "# Title\n\nSee [the docs](https://example.com) and $x^2$. Then:\n\n- one\n- **two**\n1. `three` is it\n\n"
        "```python\nprint(1)\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n$$\ny = x\n$$\nDone! Really? Yes.\n\n---\n"
        "> Quoted"
    )
    assert ai.output_speech.split_pieces(reply) == [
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


def test_code_still_coming_is_not_read():
    assert ai.output_speech.split_pieces("It goes:\n\n```python\nprint(") == ["It goes:"]


def test_prices_and_comparisons_are_read():
    reply = "Pay $20 now, or $35 later. Keep it when x < 5 and y > 3."
    assert ai.output_speech.split_pieces(reply) == ["Pay $20 now, or $35 later.", "Keep it when x < 5 and y > 3."]


def test_a_missing_model_says_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ai.backends.local, "MODELS_FOLDER", tmp_path)
    with pytest.raises(AIError, match=r"Whisper's model is missing\. .*buildtools/fetch\.py"):
        ai.backends.local.find_model_path("whisper", "ggml-small.bin", "Whisper's model")
    model = tmp_path / "whisper" / "ggml-small.bin"
    model.parent.mkdir()
    model.write_bytes(b"model")
    assert ai.backends.local.find_model_path("whisper", "ggml-small.bin", "Whisper's model") == model
