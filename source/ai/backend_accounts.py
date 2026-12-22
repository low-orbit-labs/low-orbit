from threading import Thread
from keyring.errors import KeyringError
from PySide6.QtCore import QObject
from ai.backends.exchange import AIError
from ai.picked_backend import PickedBackend

import keyring
import PySide6.QtCore

import ai.backends.router
import ai.markdown

SERVICE = "low-orbit"


# The user's accounts with the providers: their keys, a custom server's address, and each provider's models. It also
# holds what new tabs start with: the app's default models, and whether tabs search the web and compact automatically.
class BackendAccounts(QObject):
    changed = PySide6.QtCore.Signal()
    _listed = PySide6.QtCore.Signal(str, object, object, object, str)

    # Each app keeps its default model in its own table, like [terminal.ai], and falls back to [ai]. An app with an
    # assistant has a default model for it too, and starts with a stronger main model.
    def __init__(self, settings, assistant: bool = False, parent: QObject | None = None):
        super().__init__(parent)
        self.settings = settings
        self._keys = {}
        self._problems = {}
        self._clients = {}
        self.models = {}
        # Each provider whose models are being listed, with a token for that listing. A result whose token is gone, like
        # after the key changed, is stale.
        self._listing = {}
        self._listed.connect(self._on_listed)
        for provider in ai.backends.router.PROVIDERS:
            try:
                self._keys[provider] = keyring.get_password(SERVICE, provider) or ""
            except KeyringError as error:
                self._keys[provider] = ""
                self._problems[provider] = f"Couldn't read the system keyring: {ai.markdown.escape(str(error))}"
        main = ("claude-sonnet-5-5", "medium") if assistant else ("claude-haiku-5-5", "low")
        self._main = PickedBackend(self, "ai", main, parent=self)
        self._assistant = (
            PickedBackend(self, "ai.assistant", ("claude-haiku-5-5", "low"), parent=self) if assistant else None
        )
        self.refresh()

    @PySide6.QtCore.Property(list, constant=True)
    def catalog(self) -> list[dict]:
        return [{"id": provider, "name": name} for provider, name in ai.backends.router.PROVIDERS.items()]

    @PySide6.QtCore.Property(dict, notify=changed)
    def keys(self) -> dict[str, str]:
        return dict(self._keys)

    @PySide6.QtCore.Property(dict, notify=changed)
    def problems(self) -> dict[str, str]:
        return self._problems

    # Each provider that's set up, as {id, name, problem, loading, models}. problem is "" for none, loading is true
    # while its models are being listed, and models are each {id, name}.
    @PySide6.QtCore.Property(list, notify=changed)
    def listing(self) -> list[dict]:
        return [
            {
                "id": provider,
                "name": name,
                "problem": self._problems.get(provider, ""),
                "loading": provider not in self.models,
                "models": [{"id": entry["id"], "name": entry["name"]} for entry in self.models.get(provider, [])],
            }
            for provider, name in ai.backends.router.PROVIDERS.items()
            if self.is_configured(provider)
        ]

    @PySide6.QtCore.Property(str, notify=changed)
    def url(self) -> str:
        return self.settings.get("providers.custom_url", "")

    # The app's default model, which new tabs start with.
    @PySide6.QtCore.Property(QObject, constant=True)
    def main(self) -> PickedBackend:
        return self._main

    # The default model of the app's assistant, which does work like naming chats, or None for an app without one.
    @PySide6.QtCore.Property(QObject, constant=True)
    def assistant(self) -> PickedBackend | None:
        return self._assistant

    # Whether new tabs search the web, on by default. /search turns it on or off in a tab.
    @PySide6.QtCore.Property(bool, notify=changed)
    def search_is_allowed(self) -> bool:
        return self.settings.get("ai.search", True) is True

    @PySide6.QtCore.Slot(bool)
    def set_search_is_allowed(self, search_is_allowed: bool):
        self.settings.set("ai.search", search_is_allowed, own=True)
        self.changed.emit()

    # Whether the assistant compacts a long chat automatically, on by default.
    @PySide6.QtCore.Property(bool, notify=changed)
    def auto_compact(self) -> bool:
        return self.settings.get("ai.auto_compact") is not False

    @PySide6.QtCore.Slot(bool)
    def set_auto_compact(self, on: bool):
        self.settings.set("ai.auto_compact", on, own=True)
        self.changed.emit()

    # Whether the context window has a custom size, in place of the model's. Off by default.
    @PySide6.QtCore.Property(bool, notify=changed)
    def custom_context(self) -> bool:
        return self.settings.get("ai.custom_context") is True

    @PySide6.QtCore.Slot(bool)
    def set_custom_context(self, on: bool):
        self.settings.set("ai.custom_context", on, own=True)
        self.changed.emit()

    # The context window's custom size, or 0 while that's off or empty. Turning it off keeps the size.
    @PySide6.QtCore.Property(int, notify=changed)
    def context_tokens(self) -> int:
        return self.settings.get("ai.context_tokens", 0) if self.custom_context else 0

    @PySide6.QtCore.Slot(str)
    def set_context_tokens(self, text: str):
        tokens = int(text or 0)
        self.settings.set("ai.context_tokens", tokens or None, own=True)
        self.changed.emit()

    @PySide6.QtCore.Slot(str, str)
    def set_key(self, provider: str, key: str):

        def store(key: str) -> bool:
            try:
                if key:
                    keyring.set_password(SERVICE, provider, key)
                elif keyring.get_password(SERVICE, provider) is not None:
                    keyring.delete_password(SERVICE, provider)
            except KeyringError as error:
                self._problems[provider] = f"Couldn't save to the system keyring: {error}"
                self.changed.emit()
                return False
            self._keys[provider] = key
            self._forget(provider)
            return True

        if store(key.strip()):
            self._adopt(provider)

    @PySide6.QtCore.Slot(str)
    def set_url(self, url: str):
        url = url.strip()
        if url != self.url:
            self.settings.set("providers.custom_url", url or None)
            self._forget("custom")
            self._adopt("custom")

    @PySide6.QtCore.Slot()
    def refresh(self):

        # The client is made here, not on the main thread: making it imports its provider's library, which would hold up
        # the app's start.
        def work(provider: str, token: object, key: str, url: str):
            try:
                client = ai.backends.router.make_client(provider, key, url)
                self._listed.emit(provider, token, client, ai.backends.router.list_models(provider, client), "")
            except AIError as error:
                self._listed.emit(provider, token, None, None, str(error))

        for provider in ai.backends.router.PROVIDERS:
            if self.is_configured(provider) and provider not in self.models and provider not in self._listing:
                token = object()
                self._listing[provider] = token
                self._problems.pop(provider, None)
                Thread(target=work, args=(provider, token, self._keys[provider], self.url), daemon=True).start()
        self.changed.emit()

    def _on_listed(self, provider: str, token: object, client, models: list[dict] | None, problem: str):
        if self._listing.get(provider) is not token:
            return
        del self._listing[provider]
        if models is None:
            self._problems[provider] = problem
        else:
            self.models[provider] = models
            # A request may have made the provider's client already.
            self._clients.setdefault(provider, client)
        self.changed.emit()

    # A tab's model, or its assistant's, which follows the app's default until one is picked in the tab. It's picked in
    # settings, the tab's own, like a chat's, or else in memory over the app's.
    def make_tab_picked_backend(self, parent: QObject, assistant: bool = False, settings=None) -> PickedBackend:
        settings = settings if settings is not None else self.settings.override_with(None)
        return PickedBackend(self, base=self._assistant if assistant else self._main, settings=settings, parent=parent)

    def is_configured(self, provider: str) -> bool:
        return bool(self.url if provider == "custom" else self._keys[provider])

    def get_client(self, provider: str):
        if provider not in self._clients:
            self._clients[provider] = ai.backends.router.make_client(provider, self._keys[provider], self.url)  # ty: ignore
        return self._clients[provider]

    # A provider's client. Raises AIError if the provider isn't set up.
    def connect(self, provider: str):  # ty: ignore
        if not self.is_configured(provider):
            missing = "server address" if provider == "custom" else f"{ai.backends.router.PROVIDERS[provider]} API key"
            raise AIError(f"No {missing} was given. Add one under Settings, in the gear menu.")
        return self.get_client(provider)

    def _forget(self, provider: str):
        self._clients.pop(provider, None)
        self.models.pop(provider, None)
        self._problems.pop(provider, None)
        self._listing.pop(provider, None)

    # A default whose provider isn't set up switches to the provider that just was.
    def _adopt(self, provider: str):
        for picked_backend in (self._main, self._assistant):
            if (
                picked_backend is not None
                and self.is_configured(provider)
                and not self.is_configured(picked_backend.provider)  # ty: ignore
            ):
                picked_backend.write(provider=provider, model=None)
        self.refresh()
