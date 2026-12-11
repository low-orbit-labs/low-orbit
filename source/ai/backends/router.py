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
# The backend each is asked through: OpenAI's and xAI's models through the Responses API, and a custom server's through
# Chat Completions. Each has client, models and ask.
BACKENDS = {
    "anthropic": ai.backends.anthropic,
    "openai": ai.backends.responses,
    "gemini": ai.backends.gemini,
    "grok": ai.backends.responses,
    "custom": ai.backends.completions,
}
# The backend each hears and speaks through: OpenAI and a custom server through OpenAI's audio API, and Grok through
# xAI's own. Each has hear and say.
SPEECH = {
    "openai": ai.backends.openaispeech,
    "gemini": ai.backends.gemini,
    "grok": ai.backends.xai,
    "custom": ai.backends.openaispeech,
}
URLS = {"openai": "https://api.openai.com/v1", "grok": "https://api.x.ai/v1"}
# Who answers for each provider, as its errors name it.
SOURCES = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Google", "grok": "xAI", "custom": "the server"}


# Runs what asks a provider something, and says what went wrong as an AIError that names it.
def call(provider, function):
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
    # Google says a key is wrong with a 400, as it does any request it can't take, so its message has to say so.
    except google.genai.errors.APIError as error:
        if error.code == 429:
            raise ai.llm.AIError(f"{starting}'s rate limit was reached. Try again shortly.") from None
        raise ai.llm.AIError(f"{starting} returned an error ({error.code}): {error.message or error.status}") from None
    # Google's library lets its connection's own errors through.
    except httpx2.TransportError:
        raise ai.llm.AIError(f"Couldn't reach {source}. Check the internet connection.") from None


# What a provider is asked through, with its key; url is a custom server's address.
def client(provider, key, url):
    return BACKENDS[provider].client(key, URLS.get(provider, url))


# The models a provider has to ask, each {id, name, efforts, adaptive, search}, with context where it says.
def list_models(provider, client):
    return call(provider, lambda: BACKENDS[provider].models(client))


# What was said in a WAV file, as a provider's model hears it; key is the provider's, for one asked without its client.
def hear(provider, client, key, model, language, data):
    return call(provider, lambda: SPEECH[provider].hear(client, key, model, language, data))


# Text said by a provider's model in a voice, as mono 16-bit samples and their rate.
def say(provider, client, key, model, voice, text):
    return call(provider, lambda: SPEECH[provider].say(client, key, model, voice, text))


# Asks a provider's model, as ai.backends.exchange.Request says, and gives its answer as {content, calls, native}, as
# ai.backends.exchange.Reply has them. The answer streams in, each piece given to show as it comes.
def answer(
    provider,
    client,
    model,
    effort,
    info,
    instructions,
    messages,
    search,
    show,
    stopped,
    spend,
    searched,
    truncated,
    cache=False,
    tools=(),
):
    # Only Anthropic's models say what they can read.
    kinds = {file["type"] for message in messages for file in message.get("attachments") or []}
    if info and not info.get("images", True) and any(kind.startswith("image/") for kind in kinds):
        raise ai.llm.AIError("The model picked can't read images. Pick another from the model in the status bar.")
    if info and not info.get("pdfs", True) and "application/pdf" in kinds:
        raise ai.llm.AIError("The model picked can't read PDFs. Pick another from the model in the status bar.")
    request = ai.backends.exchange.Request(
        provider=provider,
        source=SOURCES[provider],
        client=client,
        model=model,
        effort=effort,
        info=info,
        instructions=instructions,
        messages=messages,
        search=search,
        cache=cache,
        tools=tools,
        stopped=stopped,
        spend=spend,
        searched=searched,
        truncated=truncated,
    )
    reply = ai.backends.exchange.Reply(show)
    text = call(provider, lambda: BACKENDS[provider].ask(request, reply)).strip()
    if not text and not reply.calls:
        raise ai.llm.AIError("The answer was empty.")
    return {"content": text, "calls": reply.calls, "native": reply.native}
