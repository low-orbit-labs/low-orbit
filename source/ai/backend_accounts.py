import threading

import keyring
import keyring.errors
import PySide6.QtCore

import ai.backend_choice
import ai.backends.router
import ai.llm

SERVICE = "low-orbit"


# The user's accounts with the providers: their keys, a custom server's address, and each provider's models. It also
# holds what new tabs start with: the app's default models, and whether tabs search the web and compact automatically.
class BackendAccounts(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    _listed = PySide6.QtCore.Signal(str, object, object, str)

    # Each app keeps its default model in its own table, like [terminal.ai], and falls back to [ai]. An app with an
    # assistant has a default model for it too, and starts with a stronger main model.
    def __init__(self, settings, app: str, assistant: bool = False, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self.settings = settings
        self._keys = {}
        self._problems = {}
        self._clients = {}
        self.models = {}
        self._listing = set()
        self._listed.connect(self._take_models)
        for provider in ai.backends.router.PROVIDERS:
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
        self._main = ai.backend_choice.BackendChoice(self, "ai", main, parent=self)
        self._assistant = (
            ai.backend_choice.BackendChoice(self, "ai.assistant", ("claude-haiku-5-5", "low"), parent=self)
            if assistant
            else None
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
        return self.settings.get("ai.custom_url", "")

    # The app's default model, which new tabs start with.
    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def main(self) -> ai.backend_choice.BackendChoice:
        return self._main

    # The default model of the app's assistant, which does work like naming chats, or None for an app without one.
    @PySide6.QtCore.Property(PySide6.QtCore.QObject, constant=True)
    def assistant(self) -> ai.backend_choice.BackendChoice | None:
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

    @PySide6.QtCore.Slot(str, str)
    def set_key(self, provider: str, key: str):
        if self._store(provider, key.strip()):
            self._adopt(provider)

    @PySide6.QtCore.Slot(str)
    def set_url(self, url: str):
        url = url.strip()
        if url != self.url:
            self.settings.set("ai.custom_url", url or None)
            self._forget("custom")
            self._adopt("custom")

    @PySide6.QtCore.Slot()
    def refresh(self):
        def work(provider: str, client):
            try:
                self._listed.emit(provider, client, ai.backends.router.list_models(provider, client), "")
            except ai.llm.AIError as error:
                self._listed.emit(provider, client, None, str(error))

        for provider in ai.backends.router.PROVIDERS:
            if self.is_configured(provider) and provider not in self.models and provider not in self._listing:
                self._listing.add(provider)
                self._problems.pop(provider, None)
                threading.Thread(target=work, args=(provider, self.get_client(provider)), daemon=True).start()
        self.changed.emit()

    # A tab's model, or its assistant's, which follows the app's default until one is picked in the tab. With settings,
    # like a workspace's own, the default is read from them instead.
    def make_tab_choice(
        self, parent: PySide6.QtCore.QObject, assistant: bool = False, settings=None
    ) -> ai.backend_choice.BackendChoice:
        return ai.backend_choice.BackendChoice(
            self, base=self._assistant if assistant else self._main, settings=settings, parent=parent
        )

    def is_configured(self, provider: str) -> bool:
        return bool(self.url if provider == "custom" else self._keys[provider])

    def get_client(self, provider: str):
        if provider not in self._clients:
            self._clients[provider] = ai.backends.router.make_client(provider, self._keys[provider], self.url)
        return self._clients[provider]

    # A provider's client. Raises AIError if the provider isn't set up.
    def connect(self, provider: str):
        if not self.is_configured(provider):
            missing = "server address" if provider == "custom" else f"{ai.backends.router.PROVIDERS[provider]} API key"
            raise ai.llm.AIError(f"No {missing} was given. Add one under AI, in the gear menu.")
        return self.get_client(provider)

    def _store(self, provider: str, key: str) -> bool:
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

    def _forget(self, provider: str):
        self._clients.pop(provider, None)
        self.models.pop(provider, None)
        self._problems.pop(provider, None)
        self._listing.discard(provider)

    # A default whose provider isn't set up switches to the provider that just was.
    def _adopt(self, provider: str):
        for choice in (self._main, self._assistant):
            if choice is not None and self.is_configured(provider) and not self.is_configured(choice.provider):
                choice.write(provider=provider, model=None)
        self.refresh()

    def _take_models(self, provider: str, client, models: list[dict] | None, problem: str):
        if self._clients.get(provider) is not client:
            return
        self._listing.discard(provider)
        if models is None:
            self._problems[provider] = problem
        else:
            self.models[provider] = models
        self.changed.emit()
