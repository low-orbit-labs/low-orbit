import collections.abc

import anthropic
import google.genai.errors
import httpx2
import openai

import ai.backends.anthropic
import ai.backends.completions
import ai.backends.exchange
import ai.backends.gemini
import ai.backends.openaispeech
import ai.backends.responses
import ai.backends.xai
import ai.llm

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
SPEECH = {
    "openai": ai.backends.openaispeech,
    "gemini": ai.backends.gemini,
    "grok": ai.backends.xai,
    "custom": ai.backends.openaispeech,
}
URLS = {"openai": "https://api.openai.com/v1", "grok": "https://api.x.ai/v1"}
# Who answers for each provider, as error messages name it.
SOURCES = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Google", "grok": "xAI", "custom": "the server"}


# Runs a function that calls a provider, and turns what goes wrong into an AIError that names the provider.
def call(provider: str, function: collections.abc.Callable):
    source = SOURCES[provider]
    starting = source[:1].upper() + source[1:]
    try:
        return function()
    except anthropic.AuthenticationError, openai.AuthenticationError:
        raise ai.llm.AIError(f"{starting} rejected the API key.") from None
    except anthropic.RateLimitError, openai.RateLimitError:
        raise ai.llm.AIError(f"{starting}'s rate limit was reached. Try again shortly.") from None
    except (anthropic.APIStatusError, openai.APIStatusError) as error:
        # An error partway through a streamed answer comes with the answer's status, 200.
        status = f" ({error.status_code})" if error.status_code != 200 else ""
        raise ai.llm.AIError(f"{starting} returned an error{status}: {error.message}") from None
    except anthropic.APIConnectionError, openai.APIConnectionError:
        raise ai.llm.AIError(f"Couldn't reach {source}. Check the internet connection.") from None
    # OpenAI's errors partway through a streamed answer have no status at all.
    except (anthropic.APIError, openai.APIError) as error:
        raise ai.llm.AIError(f"{starting} returned an error: {error.message}") from None
    # Google answers a wrong key with a 400, like any request it can't take, so the error shows Google's own message.
    except google.genai.errors.APIError as error:
        if error.code == 429:
            raise ai.llm.AIError(f"{starting}'s rate limit was reached. Try again shortly.") from None
        raise ai.llm.AIError(f"{starting} returned an error ({error.code}): {error.message or error.status}") from None
    # Google's library doesn't wrap connection errors.
    except httpx2.TransportError:
        raise ai.llm.AIError(f"Couldn't reach {source}. Check the internet connection.") from None


# A provider's client, made with its key. url is a custom server's address.
def make_client(provider: str, key: str, url: str):
    return BACKENDS[provider].make_client(key, URLS.get(provider, url))


# A provider's models, each {id, name, efforts, adaptive, search}, with context where the provider gives it.
def list_models(provider: str, client) -> list[dict]:
    return call(provider, lambda: BACKENDS[provider].list_models(client))


# What was said in a WAV file, as a provider's model hears it. key is for a provider that's called without its client.
def hear(provider: str, client, key: str, model: str, language: str, data: bytes) -> str:
    return call(provider, lambda: SPEECH[provider].hear(client, key, model, language, data))


# Text said by a provider's model in a voice, as mono 16-bit samples and their rate.
def say(provider: str, client, key: str, model: str, voice: str, text: str) -> tuple[bytes, int]:
    return call(provider, lambda: SPEECH[provider].say(client, key, model, voice, text))


# Sends request, an ai.backends.exchange.ModelRequest, to its provider's model, and returns the answer as {content,
# calls, native, truncated}, as in ai.backends.exchange.ModelReply. The answer streams in, and each piece is passed to
# show as it comes.
def answer(request: ai.backends.exchange.ModelRequest, show: collections.abc.Callable[[str], None]) -> dict:
    info = request.info
    # Only Anthropic's models say whether they can read images and PDFs.
    kinds = {file["type"] for message in request.messages for file in message.get("attachments") or []}
    if info and not info.get("images", True) and any(kind.startswith("image/") for kind in kinds):
        raise ai.llm.AIError("The model picked can't read images. Pick another from the model in the status bar.")
    if info and not info.get("pdfs", True) and "application/pdf" in kinds:
        raise ai.llm.AIError("The model picked can't read PDFs. Pick another from the model in the status bar.")
    reply = ai.backends.exchange.ModelReply(show)
    text = call(request.provider, lambda: BACKENDS[request.provider].ask(request, reply)).strip()
    if not text and not reply.calls:
        raise ai.llm.AIError("The answer was empty.")
    return {"content": text, "calls": reply.calls, "native": reply.native, "truncated": reply.truncated}
