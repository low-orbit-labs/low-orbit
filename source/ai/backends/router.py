from collections.abc import Callable
from httpx2 import InvalidURL, TransportError
from ai.backends.exchange import AIError, ModelReply, ModelRequest

import importlib

import ai.backends.anthropic
import ai.backends.completions
import ai.backends.gemini
import ai.backends.openaispeech
import ai.backends.responses
import ai.backends.xai
import ai.markdown

PROVIDERS = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Gemini", "grok": "Grok", "custom": "Custom"}
# The backend that asks each provider's models. OpenAI and xAI use the Responses API, and a custom server uses Chat
# Completions. Each backend has make_client, list_models and ask.
BACKENDS = {
    "anthropic": ai.backends.anthropic,
    "openai": ai.backends.responses,
    "gemini": ai.backends.gemini,
    "grok": ai.backends.responses,
    "custom": ai.backends.completions,
}
# The backend that hears and speaks for each provider. OpenAI and a custom server use OpenAI's audio API, and Grok
# uses xAI's own. Each backend has hear and say.
SPEECH_BACKENDS = {
    "openai": ai.backends.openaispeech,
    "gemini": ai.backends.gemini,
    "grok": ai.backends.xai,
    "custom": ai.backends.openaispeech,
}
BASE_URLS = {"openai": "https://api.openai.com/v1", "grok": "https://api.x.ai/v1"}
# Who answers for each provider, as error messages name it.
PROVIDER_COMPANIES = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "gemini": "Google",
    "grok": "xAI",
    "custom": "the server",
}


# Runs a function that calls a provider, and turns what goes wrong into an AIError that names the provider.
def call(provider: str, function: Callable):
    source = PROVIDER_COMPANIES[provider]
    starting = source[:1].upper() + source[1:]
    # Imported on first use, since loading them would slow every app's start. A provider's calls raise only its own
    # library's errors, so the others aren't loaded.
    if provider == "gemini":
        import google.genai.errors

        try:
            return function()
        # Google answers a wrong key with a 400, like any request it can't take, so the error shows Google's own
        # message.
        except google.genai.errors.APIError as error:
            if error.code == 429:
                raise AIError(f"{starting}'s rate limit was reached. Try again shortly.") from None
            raise AIError(
                f"{starting} returned an error ({error.code}): {ai.markdown.escape(str(error.message or error.status))}"
            ) from None
        # Google's library doesn't wrap connection errors.
        except TransportError:
            raise AIError(f"Couldn't reach {source}. Check the internet connection.") from None
    # OpenAI's library names its errors like Anthropic's.
    name = "anthropic" if provider == "anthropic" else "openai"
    library = importlib.import_module(name)
    try:
        return function()
    except library.AuthenticationError:
        raise AIError(f"{starting} rejected the API key.") from None
    except library.RateLimitError:
        raise AIError(f"{starting}'s rate limit was reached. Try again shortly.") from None
    except library.APIStatusError as error:
        # An error partway through a streamed answer comes with the answer's status, 200.
        status = f" ({error.status_code})" if error.status_code != 200 else ""
        raise AIError(f"{starting} returned an error{status}: {ai.markdown.escape(error.message)}") from None
    except library.APIConnectionError:
        raise AIError(f"Couldn't reach {source}. Check the internet connection.") from None
    # OpenAI's errors partway through a streamed answer have no status at all.
    except library.APIError as error:
        raise AIError(f"{starting} returned an error: {ai.markdown.escape(error.message)}") from None


# A provider's client, made with its key. url is a custom server's address.
def make_client(provider: str, key: str, url: str):
    try:
        client = BACKENDS[provider].make_client(key, BASE_URLS.get(provider, url))
    except InvalidURL as error:
        raise AIError(f"The server address isn't valid: {ai.markdown.escape(str(error))}") from None
    return client


# A provider's models, each {id, name, efforts, adaptive, search}, with context where the provider gives it.
def list_models(provider: str, client) -> list[dict]:
    return call(provider, lambda: BACKENDS[provider].list_models(client))


# What was said in a WAV file, as a provider's model hears it. key is for a provider that's called without its client.
def hear(provider: str, client, key: str, model: str, language: str, data: bytes) -> str:
    return call(provider, lambda: SPEECH_BACKENDS[provider].hear(client, key, model, language, data))


# Text said by a provider's model in a voice, as mono 16-bit samples and their rate.
def say(provider: str, client, key: str, model: str, voice: str, text: str) -> tuple[bytes, int]:
    return call(provider, lambda: SPEECH_BACKENDS[provider].say(client, key, model, voice, text))


# Sends request to its provider's model, and returns the answer. The answer streams in, and each piece is passed to
# show as it comes.
def answer(request: ModelRequest, show: Callable[[str], None]) -> ModelReply:
    info = request.info
    # Only Anthropic's models say whether they can read images and PDFs.
    mime_types = {file["mime_type"] for message in request.messages for file in message.get("attachments") or []}
    if info and not info.get("images", True) and any(mime_type.startswith("image/") for mime_type in mime_types):
        raise AIError("The model picked can't read images. Pick another from the model in the status bar.")
    if info and not info.get("pdfs", True) and "application/pdf" in mime_types:
        raise AIError("The model picked can't read PDFs. Pick another from the model in the status bar.")
    reply = ModelReply(show)
    call(request.provider, lambda: BACKENDS[request.provider].ask(request, reply))
    if not reply.content and not reply.calls:
        raise AIError("The answer was empty.")
    return reply
