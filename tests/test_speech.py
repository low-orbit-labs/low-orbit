import struct

import ai.speech


def test_wav_files_are_read_as_mono_samples():
    pcm = struct.pack("<4h", 1, -2, 3, -4)
    assert ai.speech.read_wav(ai.speech.wav(pcm, 16000)) == (pcm, 16000)
    # Stereo, streamed with no sizes, as a server may give it: only the first channel is kept.
    header = (b"RIFF", 0xFFFFFFFF, b"WAVE", b"fmt ", 16, 1, 2, 24000, 96000, 4, 16, b"data", 0xFFFFFFFF)
    stereo = struct.pack("<4sI4s4sIHHIIHH4sI", *header) + struct.pack("<4h", 1, 9, 3, 9)
    assert ai.speech.read_wav(stereo) == (struct.pack("<2h", 1, 3), 24000)


def test_replies_are_read_without_code_math_or_addresses():
    reply = (
        "# Title\n\nSee [the docs](https://example.com) and $x^2$. Then:\n\n- one\n- **two**\n1. `three` is it\n\n"
        "```python\nprint(1)\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n$$\ny = x\n$$\nDone! Really? Yes.\n\n---\n"
        "> Quoted"
    )
    assert ai.speech.pieces(reply) == [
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
    assert ai.speech.pieces("It goes:\n\n```python\nprint(") == ["It goes:"]


# A model the app came with is used before one downloaded, or one to download.
def test_models_the_app_came_with_come_first(tmp_path, monkeypatch):
    monkeypatch.setattr(ai.speech, "BUNDLED", tmp_path / "app" / "models")
    monkeypatch.setattr(ai.speech, "DOWNLOADED", tmp_path / "data")
    assert ai.speech.model_path("whisper", "ggml-small.bin") == tmp_path / "data" / "whisper" / "ggml-small.bin"
    bundled = tmp_path / "app" / "models" / "whisper" / "ggml-small.bin"
    bundled.parent.mkdir(parents=True)
    bundled.write_bytes(b"model")
    assert ai.speech.model_path("whisper", "ggml-small.bin") == bundled
