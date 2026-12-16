from collections.abc import Callable
from httpx2 import Response, TransportError
from ai.backends.exchange import AIError

import base64

import httpx2

import ai.backends.wav
import ai.markdown

URL = "https://api.x.ai/v1"


# Sends a request straight to xAI, since OpenAI's library doesn't cover xAI's speech, and returns the response.
def call(send: Callable[[], Response]) -> Response:
    try:
        response = send()
    except TransportError:
        raise AIError("Couldn't reach xAI. Check the internet connection.") from None
    if response.status_code in (401, 403):
        raise AIError("xAI rejected the API key.")
    if response.status_code == 429:
        raise AIError("xAI's rate limit was reached. Try again shortly.")
    if response.status_code >= 400:
        try:
            message = response.json().get("error") or response.text
        except ValueError:
            message = response.text
        raise AIError(f"xAI returned an error ({response.status_code}): {ai.markdown.escape(str(message)[:300])}")
    return response


VOICES = [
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
]


# What was said in a WAV file.
def hear(client, key: str, model: str, language: str, data: bytes) -> str:
    # xAI needs the file to come last, and it does: the fields are sent before it.
    fields = {"model": model} | ({"language": language} if language else {})
    response = call(
        lambda: httpx2.post(
            f"{URL}/stt",
            headers={"Authorization": f"Bearer {key}"},
            data=fields,
            files={"file": ("speech.wav", data, "audio/wav")},
            timeout=60,
        )
    )
    return str(response.json().get("text", "")).strip()


# Text said in a voice, as mono 16-bit samples and their rate.
def say(client, key: str, model: str, voice: str, text: str) -> tuple[bytes, int]:
    response = call(
        lambda: httpx2.post(
            f"{URL}/tts",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "text": text,
                "voice_id": voice,
                "language": "auto",
                "output_format": {"codec": "wav", "sample_rate": 24000},
            },
            timeout=60,
        )
    )
    # The sound comes as the WAV file itself, or else inside JSON.
    if response.headers.get("content-type", "").startswith("application/json"):
        return ai.backends.wav.read(base64.b64decode(response.json().get("audio", "")))
    return ai.backends.wav.read(response.content)
