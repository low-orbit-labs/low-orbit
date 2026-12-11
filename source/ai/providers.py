import functools
import re
import threading

import anthropic
import google.genai
import google.genai.errors
import google.genai.types
import httpx2
import keyring
import keyring.errors
import openai
import PySide6.QtCore

import ai.anthropic_api
import ai.completions_api
import ai.exchange
import ai.gemini_api
import ai.llm
import ai.responses_api

SERVICE = "low-orbit"
PROVIDERS = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Gemini", "grok": "Grok", "custom": "Custom"}
URLS = {"openai": "https://api.openai.com/v1", "grok": "https://api.x.ai/v1"}
ANTHROPIC_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Their APIs don't say which models take an effort, or which of Google's levels a model takes, so "default" sends none.
OTHER_EFFORTS = ["default", "low", "medium", "high"]
GEMINI_EFFORTS = ["default", "minimal", "low", "medium", "high", "xhigh"]
# Who answers for each provider, as its errors name it.
SOURCES = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Google", "grok": "xAI", "custom": "the server"}


def _call(provider, function):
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


def list_models(provider, client):
    def anthropic_models():
        models = []
        for info in client.models.list(limit=1000):
            if info.lifecycle in ("deprecated", "retired"):
                continue
            capabilities = info.capabilities
            effort = capabilities.effort if capabilities else None
            efforts = [
                level
                for level in ANTHROPIC_EFFORTS
                if effort and effort.supported and getattr(effort, level) and getattr(effort, level).supported
            ]
            adaptive = bool(capabilities and capabilities.thinking.types.adaptive.supported)
            search = bool(capabilities and capabilities.server_tools.web_search.supported)
            models.append(
                {
                    "id": info.id,
                    "name": info.display_name,
                    "efforts": efforts,
                    "adaptive": adaptive,
                    "search": search,
                    "context": info.max_input_tokens,
                    "output": info.max_tokens,
                    "images": bool(capabilities and capabilities.image_input.supported),
                    "pdfs": bool(capabilities and capabilities.pdf_input.supported),
                }
            )
        return models

    def other_models():
        # OpenAI and xAI list every model, including those for images, speech and embeddings, and dated copies.
        unusable = re.compile(
            r"audio|realtime|tts|transcribe|whisper|image|dall-e|sora|embed|moderation|search|computer-use|"
            r"codex|instruct|davinci|babbage|-pro\b|-\d{4}-\d{2}-\d{2}$"
        )
        # Some servers, like LM Studio, don't say when a model was made.
        listed = sorted(client.models.list(), key=lambda model: getattr(model, "created", 0) or 0, reverse=True)
        # They don't say which models can search; one that can't fails when it's asked to.
        search = provider != "custom"
        return [
            {"id": model.id, "name": model.id, "efforts": OTHER_EFFORTS, "adaptive": False, "search": search}
            for model in listed
            if provider == "custom" or not unusable.search(model.id)
        ]

    def gemini_models():
        # Google lists models for images, speech, music, video and embeddings too, and pinned copies of others. Gemma's
        # take no instructions, which every question is sent.
        unusable = re.compile(r"image|veo|lyria|tts|audio|live|embed|aqa|robotics|computer-use|gemma|-\d{3}$")
        # Google doesn't say when a model was made, so the newest are found by their version, like the 3.1 in
        # gemini-3.1-pro.
        version = re.compile(r"-(\d+(?:\.\d+)?)-")
        listed = sorted(
            client.models.list(),
            key=lambda info: float(found[1]) if (found := version.search(info.name or "")) else 0,
            reverse=True,
        )
        models = []
        for info in listed:
            model = (info.name or "").removeprefix("models/")
            if "generateContent" not in (info.supported_actions or []) or unusable.search(model):
                continue
            # Gemini 2.5 and older are given a budget of tokens to think with, not a level, so they're sent none.
            levels = info.thinking and not re.match(r"gemini-[12]\.", model)
            models.append(
                {
                    "id": model,
                    "name": info.display_name or model,
                    "efforts": GEMINI_EFFORTS if levels else [],
                    "adaptive": False,
                    "search": True,
                    "context": info.input_token_limit,
                }
            )
        return models

    listing = {"anthropic": anthropic_models, "gemini": gemini_models}.get(provider, other_models)
    return _call(provider, listing)


# Asks a provider's model, as ai.exchange.Request says, and gives its answer as {content, calls, native}, as
# ai.exchange.Reply has them. The answer streams in, each piece given to show as it comes.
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
    request = ai.exchange.Request(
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
    reply = ai.exchange.Reply(show)
    # OpenAI's and xAI's models are asked through the Responses API.
    apis = {"anthropic": ai.anthropic_api, "gemini": ai.gemini_api, "custom": ai.completions_api}
    api = apis.get(provider, ai.responses_api)
    text = _call(provider, lambda: api.ask(request, reply)).strip()
    if not text and not reply.calls:
        raise ai.llm.AIError("The answer was empty.")
    return {"content": text, "calls": reply.calls, "native": reply.native}


class Providers(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    _listed = PySide6.QtCore.Signal(str, object, object, str)

    # Each app's default model is in its own table, like [terminal.ai], with [ai] for what no app picked. One with an
    # assistant has a default for that too, and a stronger main model to start with.
    def __init__(self, settings, app, assistant=False, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._keys = {}
        self._problems = {}
        self._clients = {}
        self._models = {}
        self._listing = set()
        self._listed.connect(self._take_models)
        for provider in PROVIDERS:
            try:
                self._keys[provider] = keyring.get_password(SERVICE, provider) or ""
            except keyring.errors.KeyringError as error:
                self._keys[provider] = ""
                self._problems[provider] = f"Couldn't read the system keyring: {error}"
        # Keys were once kept in the settings file.
        legacy = settings.get("anthropic_api_key")
        if legacy and not self._keys["anthropic"] and self._store("anthropic", legacy):
            settings.set("anthropic_api_key", None)
        # The app's choices were once kept under ai, like [ai.terminal].
        if isinstance(legacy := settings.get(f"ai.{app}"), dict):
            for name, value in legacy.items():
                settings.set(f"ai.{name}", value, own=True)
            settings.set(f"ai.{app}", None)
        main = ("claude-sonnet-5-5", "medium") if assistant else ("claude-haiku-5-5", "low")
        self._main = Choice(self, "ai", main, parent=self)
        self._assistant = Choice(self, "ai.assistant", ("claude-haiku-5-5", "low"), parent=self) if assistant else None
        self.refresh()

    @PySide6.QtCore.Property(list, constant=True)
    def catalog(self):
        return [{"id": provider, "name": name} for provider, name in PROVIDERS.items()]

    @PySide6.QtCore.Property(dict, notify=changed)
    def keys(self):
        return dict(self._keys)

    @PySide6.QtCore.Property(dict, notify=changed)
    def problems(self):
        return self._problems

    # Each provider that's set up, as {id, name, problem, loading, models}: its problem, or "" if it has none, and
    # whether its models are still being listed, then its models, each {id, name}.
    @PySide6.QtCore.Property(list, notify=changed)
    def listing(self):
        return [
            {
                "id": provider,
                "name": name,
                "problem": self._problems.get(provider, ""),
                "loading": provider not in self._models,
                "models": [{"id": entry["id"], "name": entry["name"]} for entry in self._models.get(provider, [])],
            }
            for provider, name in PROVIDERS.items()
            if self._configured(provider)
        ]

    @PySide6.QtCore.Property(str, notify=changed)
    def url(self):
        return self._settings.get("ai.custom_url", "")

    # The app's default model, which new tabs start with.
    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def main(self):
        return self._main

    # The default model of the app's assistant, which does work like naming chats, or None for an app without one.
    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def assistant(self):
        return self._assistant

    # Whether new tabs search the web, as they do until it's turned off; /search turns it on or off in each.
    @PySide6.QtCore.Property(bool, notify=changed)
    def search(self):
        return self._settings.get("ai.search", True) is True

    @PySide6.QtCore.Slot(bool)
    def set_search(self, search):
        self._settings.set("ai.search", search, own=True)
        self.changed.emit()

    # Whether the assistant compacts a chat by itself as it grows long; on unless it's turned off.
    @PySide6.QtCore.Property(bool, notify=changed)
    def auto_compact(self):
        return self._settings.get("ai.auto_compact") is not False

    @PySide6.QtCore.Slot(bool)
    def set_auto_compact(self, on):
        self._settings.set("ai.auto_compact", on, own=True)
        self.changed.emit()

    @PySide6.QtCore.Slot(str, str)
    def set_key(self, provider, key):
        if self._store(provider, key.strip()):
            self._adopt(provider)

    @PySide6.QtCore.Slot(str)
    def set_url(self, url):
        url = url.strip()
        if url != self.url:
            self._settings.set("ai.custom_url", url or None)
            self._forget("custom")
            self._adopt("custom")

    @PySide6.QtCore.Slot()
    def refresh(self):
        def work(provider, client):
            try:
                self._listed.emit(provider, client, list_models(provider, client), "")
            except ai.llm.AIError as error:
                self._listed.emit(provider, client, None, str(error))

        for provider in PROVIDERS:
            if self._configured(provider) and provider not in self._models and provider not in self._listing:
                self._listing.add(provider)
                self._problems.pop(provider, None)
                threading.Thread(target=work, args=(provider, self._client(provider)), daemon=True).start()
        self.changed.emit()

    # A tab's own model, or its own assistant's, which follows the app's default until one is picked in the tab: the
    # default as the settings given have it, if they are, like a workspace's own over the shared ones.
    def tab_choice(self, parent, assistant=False, settings=None):
        return Choice(self, base=self._assistant if assistant else self._main, settings=settings, parent=parent)

    def _configured(self, provider):
        return bool(self.url if provider == "custom" else self._keys[provider])

    def _client(self, provider):
        if provider not in self._clients:
            key = self._keys[provider]
            if provider == "anthropic":
                self._clients[provider] = anthropic.Anthropic(api_key=key, timeout=60.0)
            elif provider == "gemini":
                # Its timeout is in milliseconds.
                self._clients[provider] = google.genai.Client(
                    api_key=key, vertexai=False, http_options={"timeout": 60_000}
                )
            else:
                url = self.url if provider == "custom" else URLS[provider]
                # A server that needs no key still has to be sent one.
                self._clients[provider] = openai.OpenAI(api_key=key or "none", base_url=url, timeout=60.0)
        return self._clients[provider]

    def _store(self, provider, key):
        try:
            if key:
                keyring.set_password(SERVICE, provider, key)
            elif keyring.get_password(SERVICE, provider) is not None:
                keyring.delete_password(SERVICE, provider)
        except keyring.errors.KeyringError as error:
            self._problems[provider] = f"Couldn't save to the system keyring: {error}"
            self.changed.emit()
            return False
        self._keys[provider] = key
        self._forget(provider)
        return True

    def _forget(self, provider):
        self._clients.pop(provider, None)
        self._models.pop(provider, None)
        self._problems.pop(provider, None)
        self._listing.discard(provider)

    # A provider just set up is used by the defaults, in place of one that isn't.
    def _adopt(self, provider):
        for choice in (self._main, self._assistant):
            if choice is not None and self._configured(provider) and not self._configured(choice.provider):
                choice.write(provider=provider, model=None)
        self.refresh()

    def _take_models(self, provider, client, models, problem):
        if self._clients.get(provider) is not client:
            return
        self._listing.discard(provider)
        if models is None:
            self._problems[provider] = problem
        else:
            self._models[provider] = models
        self.changed.emit()


# A model picked from the providers set up, and its effort. An app's default is in the settings under key; a tab's
# follows its base until one is picked in the tab.
class Choice(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, providers, key="", fallback=None, base=None, settings=None, parent=None):
        super().__init__(parent)
        self._providers = providers
        self._key = key
        self._fallback = base._fallback if base is not None else fallback
        self._base = base
        # The settings a tab's default is read from, in place of the app's.
        self._settings = settings
        # What was picked in the tab, if it has a base.
        self._picked = {}
        providers.changed.connect(self.changed)
        if base is not None:
            base.changed.connect(self.changed)

    @PySide6.QtCore.Property(str, notify=changed)
    def provider(self):
        provider = self._read("provider")
        return provider if provider in PROVIDERS else "anthropic"

    @PySide6.QtCore.Property(str, notify=changed)
    def model(self):
        model = self._read("model")
        if model:
            return model
        if self.provider == "anthropic":
            return self._fallback[0]
        listed = self._providers._models.get(self.provider)
        return listed[0]["id"] if listed else ""

    @PySide6.QtCore.Property(str, notify=changed)
    def effort(self):
        return self._read("effort") or self._fallback[1]

    @PySide6.QtCore.Property(list, notify=changed)
    def efforts(self):
        info = self._info()
        return info["efforts"] if info else []

    # The model and the effort it's sent, as the status bar words them.
    @PySide6.QtCore.Property(str, notify=changed)
    def summary(self):
        effort = self.effort_used()
        return f"{self.model} · {effort}" if effort else self.model

    @PySide6.QtCore.Slot(str, str)
    def choose(self, provider, model):
        self.write(provider=provider, model=model)

    @PySide6.QtCore.Slot(str)
    def set_effort(self, effort):
        self.write(effort=effort)

    # Chooses the model with this id or name, its own provider's first, or else the only one with every word, as
    # /model does. Gives whether it found one.
    def pick(self, words):
        wanted = words.casefold()
        models = [
            (provider["id"], model["id"], model["name"])
            for provider in self._providers.listing
            for model in provider["models"]
        ]
        models.sort(key=lambda model: model[0] != self.provider)
        found = [model for model in models if wanted in (model[1].casefold(), model[2].casefold())][:1]
        if not found:
            found = [
                model for model in models if all(word in f"{model[1]} {model[2]}".casefold() for word in wanted.split())
            ]
        if len(found) != 1:
            return False
        self.choose(found[0][0], found[0][1])
        return True

    # What was picked in the tab, to save with it, as a chat does, and to pick again once it's opened.
    @property
    def picked(self):
        return dict(self._picked)

    def restore(self, picked):
        self._picked = {name: value for name, value in picked.items() if name in ("provider", "model", "effort")}
        self.changed.emit()

    # Picks, with None for what falls back.
    def write(self, **values):
        for name, value in values.items():
            if self._base is None:
                self._providers._settings.set(f"{self._key}.{name}", value, own=True)
            elif value is None:
                self._picked.pop(name, None)
            else:
                self._picked[name] = value
        self.changed.emit()

    def effort_used(self):
        effort = self.effort
        info = self._info()
        if effort == "default" or (info is not None and effort not in info["efforts"]):
            return ""
        return effort

    # Whether the model can search the web: not a custom server's, nor an Anthropic one that says it can't.
    def can_search(self):
        info = self._info()
        return self.provider != "custom" and (info is None or info["search"])

    # How many tokens the model takes in, if its provider says.
    def context(self):
        info = self._info()
        return info.get("context") if info else None

    def prepare(self, thinking=True):
        providers = self._providers
        provider = self.provider
        if not providers._configured(provider):
            missing = "server address" if provider == "custom" else f"{PROVIDERS[provider]} API key"
            raise ai.llm.AIError(f"No {missing} was given. Add one under AI, in the gear menu.")
        if not self.model:
            raise ai.llm.AIError("No model is picked. Pick one from the model in the status bar.")
        client = providers._client(provider)
        effort, info = self.effort_used(), self._info()
        # Without thinking, it's asked with the least effort the model takes, and no adaptive thinking.
        if not thinking:
            efforts = [level for level in (info["efforts"] if info else []) if level != "default"]
            effort = efforts[0] if efforts else None
            info = info and info | {"adaptive": False}
        return functools.partial(answer, provider, client, self.model, effort, info)

    def _read(self, name, settings=None):
        if self._base is not None:
            return self._picked.get(name) or self._base._read(name, self._settings)
        return (settings or self._providers._settings).get(f"{self._key}.{name}")

    def _info(self):
        return next(
            (entry for entry in self._providers._models.get(self.provider, []) if entry["id"] == self.model), None
        )
