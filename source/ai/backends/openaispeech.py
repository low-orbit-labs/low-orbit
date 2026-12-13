import ai.backends.wav

# The voices of OpenAI's audio API, which a custom server may have too.
VOICES = [
    "alloy",
    "ash",
    "ballad",
    "cedar",
    "coral",
    "echo",
    "fable",
    "marin",
    "nova",
    "onyx",
    "sage",
    "shimmer",
    "verse",
]


# What was said in a WAV file.
def hear(client, key: str, model: str, language: str, data: bytes) -> str:
    options = {"language": language} if language else {}
    file = ("speech.wav", data, "audio/wav")
    return client.audio.transcriptions.create(model=model, file=file, **options).text.strip()


# Text said in a voice, as mono 16-bit samples and their rate.
def say(client, key: str, model: str, voice: str, text: str) -> tuple[bytes, int]:
    spoken = client.audio.speech.create(model=model, voice=voice, input=text, response_format="wav")
    return ai.backends.wav.read(spoken.content)
