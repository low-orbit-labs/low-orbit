import functools
import re
import threading

import anthropic
import keyring
import keyring.errors
import openai
import PySide6.QtCore

import ai.llm
import gui.status

SERVICE = "low-orbit"
PROVIDERS = {"anthropic": "Anthropic", "openai": "OpenAI", "grok": "Grok", "custom": "Custom"}
URLS = {"openai": "https://api.openai.com/v1", "grok": "https://api.x.ai/v1"}
ANTHROPIC_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Their APIs don't say which models take an effort, so "default" sends none.
OTHER_EFFORTS = ["default", "low", "medium", "high"]


def _call(provider, function):
    source = {"anthropic": "Anthropic", "openai": "OpenAI", "grok": "xAI", "custom": "the server"}[provider]
    starting = source[:1].upper() + source[1:]
    try:
        return function()
    except anthropic.AuthenticationError, openai.AuthenticationError:
        raise ai.llm.AIError(f"{starting} rejected the API key.") from None
    except anthropic.RateLimitError, openai.RateLimitError:
        raise ai.llm.AIError(f"{starting}'s rate limit was reached. Try again shortly.") from None
    except (anthropic.APIStatusError, openai.APIStatusError) as error:
        raise ai.llm.AIError(f"{starting} returned an error ({error.status_code}): {error.message}") from None
    except anthropic.APIConnectionError, openai.APIConnectionError:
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
            models.append({"id": info.id, "name": info.display_name, "efforts": efforts, "adaptive": adaptive})
        return models

    def other_models():
        # OpenAI and xAI list every model, including those for images, speech and embeddings, and dated copies.
        unusable = re.compile(
            r"audio|realtime|tts|transcribe|whisper|image|dall-e|sora|embed|moderation|search|computer-use|"
            r"codex|instruct|davinci|babbage|-pro\b|-\d{4}-\d{2}-\d{2}$"
        )
        # Some servers, like LM Studio, don't say when a model was made.
        listed = sorted(client.models.list(), key=lambda model: getattr(model, "created", 0) or 0, reverse=True)
        return [
            {"id": model.id, "name": model.id, "efforts": OTHER_EFFORTS, "adaptive": False}
            for model in listed
            if provider == "custom" or not unusable.search(model.id)
        ]

    return _call(provider, anthropic_models if provider == "anthropic" else other_models)


def answer(provider, client, model, effort, info, instructions, request, spend):
    def ask_anthropic():
        arguments = {}
        if effort:
            arguments["output_config"] = {"effort": effort}
        if info and info["adaptive"]:
            arguments["thinking"] = {"type": "adaptive"}
        response = client.messages.create(
            model=model,
            max_tokens=16000,
            system=instructions,
            messages=[{"role": "user", "content": request}],
            **arguments,
        )
        used = response.usage
        spend(
            used.input_tokens
            + used.output_tokens
            + (used.cache_creation_input_tokens or 0)
            + (used.cache_read_input_tokens or 0)
        )
        if response.stop_reason == "refusal":
            raise ai.llm.AIError("The request was declined.")
        return "".join(block.text for block in response.content if block.type == "text")

    def ask_other():
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": instructions}, {"role": "user", "content": request}],
            **({"reasoning_effort": effort} if effort else {}),
        )
        spend(response.usage.total_tokens if response.usage else 0)
        message = response.choices[0].message
        if message.refusal:
            raise ai.llm.AIError("The request was declined.")
        return message.content or ""

    text = _call(provider, ask_anthropic if provider == "anthropic" else ask_other).strip()
    if not text:
        raise ai.llm.AIError("The answer was empty.")
    return text


class Providers(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    _listed = PySide6.QtCore.Signal(str, object, object, str)

    def __init__(self, settings, parent=None):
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
        self.refresh()

    @PySide6.QtCore.Property(list, constant=True)
    def catalog(self):
        return [{"id": provider, "name": name} for provider, name in PROVIDERS.items()]

    @PySide6.QtCore.Property(dict, notify=changed)
    def saved(self):
        return {provider: bool(key) for provider, key in self._keys.items()}

    @PySide6.QtCore.Property(dict, notify=changed)
    def problems(self):
        return self._problems

    @PySide6.QtCore.Property(str, notify=changed)
    def url(self):
        return self._settings.get("ai.custom_url", "")

    @PySide6.QtCore.Property(str, notify=changed)
    def provider(self):
        provider = self._settings.get("ai.provider")
        return provider if provider in PROVIDERS else "anthropic"

    @PySide6.QtCore.Property(str, notify=changed)
    def model(self):
        model = self._settings.get("ai.model")
        if model:
            return model
        if self.provider == "anthropic":
            return "claude-haiku-5-5"
        listed = self._models.get(self.provider)
        return listed[0]["id"] if listed else ""

    @PySide6.QtCore.Property(str, notify=changed)
    def effort(self):
        return self._settings.get("ai.effort", "low")

    @PySide6.QtCore.Property(list, notify=changed)
    def efforts(self):
        info = self._info()
        return info["efforts"] if info else []

    # The model picker's rows: a heading for each provider that's set up, then its models, or a note while there are none.
    @PySide6.QtCore.Property(list, notify=changed)
    def choices(self):
        row = gui.status.popup_row
        current = (self.provider, self.model)
        rows = []
        for provider, name in PROVIDERS.items():
            if not self._configured(provider):
                continue
            rows.append(row("heading", name))
            if provider in self._problems:
                rows.append(row("note", self._problems[provider], style="red"))
            elif provider not in self._models:
                rows.append(row("note", "Loading models…", style="muted"))
            elif not self._models[provider]:
                rows.append(row("note", "It has no models.", style="muted"))
            else:
                rows += [
                    row(
                        "item",
                        entry["name"],
                        chosen=(provider, entry["id"]) == current,
                        provider=provider,
                        model=entry["id"],
                    )
                    for entry in self._models[provider]
                ]
        return rows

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

    @PySide6.QtCore.Slot(str, str)
    def choose(self, provider, model):
        self._settings.set("ai.provider", provider)
        self._settings.set("ai.model", model)
        self.changed.emit()

    @PySide6.QtCore.Slot(str)
    def set_effort(self, effort):
        self._settings.set("ai.effort", effort)
        self.changed.emit()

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

    def effort_used(self):
        effort = self.effort
        info = self._info()
        if effort == "default" or (info is not None and effort not in info["efforts"]):
            return ""
        return effort

    def prepare(self):
        provider = self.provider
        if not self._configured(provider):
            missing = "server address" if provider == "custom" else f"{PROVIDERS[provider]} API key"
            raise ai.llm.AIError(f"No {missing} was given. Add one under AI Provider, in the gear menu.")
        if not self.model:
            raise ai.llm.AIError("No model is picked. Pick one from the model in the status bar.")
        return functools.partial(answer, provider, self._client(provider), self.model, self.effort_used(), self._info())

    def _configured(self, provider):
        return bool(self.url if provider == "custom" else self._keys[provider])

    def _info(self):
        return next((entry for entry in self._models.get(self.provider, []) if entry["id"] == self.model), None)

    def _client(self, provider):
        if provider not in self._clients:
            key = self._keys[provider]
            if provider == "anthropic":
                self._clients[provider] = anthropic.Anthropic(api_key=key, timeout=60.0)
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

    # A provider just set up is used, in place of one that isn't.
    def _adopt(self, provider):
        if self._configured(provider) and not self._configured(self.provider):
            self._settings.set("ai.provider", provider)
            self._settings.set("ai.model", None)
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
