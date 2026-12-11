import base64

import httpx2

import ai.backends.wav
import ai.llm

URL = "https://api.x.ai/v1"


# Sends a request to xAI by itself, since OpenAI's library doesn't know its speech, and gives its response.
def call(send):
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
def hear(client, key, model, language, data):
    # The file has to come last, which it does, after the fields.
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
def say(client, key, model, voice, text):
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
    # It comes as the file itself, or else in JSON.
    if response.headers.get("content-type", "").startswith("application/json"):
        return ai.backends.wav.read(base64.b64decode(response.json().get("audio", "")))
    return ai.backends.wav.read(response.content)
