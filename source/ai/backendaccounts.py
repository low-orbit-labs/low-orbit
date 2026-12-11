import threading

import keyring
import keyring.errors
import PySide6.QtCore

import ai.backendchoice
import ai.backends.router
import ai.llm

SERVICE = "low-orbit"


# Your accounts with the providers set up in the app: their keys, a custom server's address, and the models each has.
# It has what new tabs start with too: the app's default models, and whether they search the web and compact by
# themselves.
class Accounts(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    _listed = PySide6.QtCore.Signal(str, object, object, str)

    # Each app's default model is in its own table, like [terminal.ai], with [ai] for what no app picked. One with an
    # assistant has a default for that too, and a stronger main model to start with.
    def __init__(self, settings, app, assistant=False, parent=None):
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
        self._main = ai.backendchoice.Choice(self, "ai", main, parent=self)
        self._assistant = (
            ai.backendchoice.Choice(self, "ai.assistant", ("claude-haiku-5-5", "low"), parent=self)
            if assistant
            else None
        )
        self.refresh()

    @PySide6.QtCore.Property(list, constant=True)
    def catalog(self):
        return [{"id": provider, "name": name} for provider, name in ai.backends.router.PROVIDERS.items()]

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
                "loading": provider not in self.models,
                "models": [{"id": entry["id"], "name": entry["name"]} for entry in self.models.get(provider, [])],
            }
            for provider, name in ai.backends.router.PROVIDERS.items()
            if self.configured(provider)
        ]

    @PySide6.QtCore.Property(str, notify=changed)
    def url(self):
        return self.settings.get("ai.custom_url", "")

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
        return self.settings.get("ai.search", True) is True

    @PySide6.QtCore.Slot(bool)
    def set_search(self, search):
        self.settings.set("ai.search", search, own=True)
        self.changed.emit()

    # Whether the assistant compacts a chat by itself as it grows long; on unless it's turned off.
    @PySide6.QtCore.Property(bool, notify=changed)
    def auto_compact(self):
        return self.settings.get("ai.auto_compact") is not False

    @PySide6.QtCore.Slot(bool)
    def set_auto_compact(self, on):
        self.settings.set("ai.auto_compact", on, own=True)
        self.changed.emit()

    @PySide6.QtCore.Slot(str, str)
    def set_key(self, provider, key):
        if self._store(provider, key.strip()):
            self._adopt(provider)

    @PySide6.QtCore.Slot(str)
    def set_url(self, url):
        url = url.strip()
        if url != self.url:
            self.settings.set("ai.custom_url", url or None)
            self._forget("custom")
            self._adopt("custom")

    @PySide6.QtCore.Slot()
    def refresh(self):
        def work(provider, client):
            try:
                self._listed.emit(provider, client, ai.backends.router.list_models(provider, client), "")
            except ai.llm.AIError as error:
                self._listed.emit(provider, client, None, str(error))

        for provider in ai.backends.router.PROVIDERS:
            if self.configured(provider) and provider not in self.models and provider not in self._listing:
                self._listing.add(provider)
                self._problems.pop(provider, None)
                threading.Thread(target=work, args=(provider, self.client(provider)), daemon=True).start()
        self.changed.emit()

    # A tab's own model, or its own assistant's, which follows the app's default until one is picked in the tab: the
    # default as the settings given have it, if they are, like a workspace's own over the shared ones.
    def tab_choice(self, parent, assistant=False, settings=None):
        return ai.backendchoice.Choice(
            self, base=self._assistant if assistant else self._main, settings=settings, parent=parent
        )

    def configured(self, provider):
        return bool(self.url if provider == "custom" else self._keys[provider])

    def client(self, provider):
        if provider not in self._clients:
            self._clients[provider] = ai.backends.router.client(provider, self._keys[provider], self.url)
        return self._clients[provider]

    # The client of a provider that's set up, or else why it can't be used.
    def connect(self, provider):
        if not self.configured(provider):
            missing = "server address" if provider == "custom" else f"{ai.backends.router.PROVIDERS[provider]} API key"
            raise ai.llm.AIError(f"No {missing} was given. Add one under AI, in the gear menu.")
        return self.client(provider)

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
        self.models.pop(provider, None)
        self._problems.pop(provider, None)
        self._listing.discard(provider)

    # A provider just set up is used by the defaults, in place of one that isn't.
    def _adopt(self, provider):
        for choice in (self._main, self._assistant):
            if choice is not None and self.configured(provider) and not self.configured(choice.provider):
                choice.write(provider=provider, model=None)
        self.refresh()

    def _take_models(self, provider, client, models, problem):
        if self._clients.get(provider) is not client:
            return
        self._listing.discard(provider)
        if models is None:
            self._problems[provider] = problem
        else:
            self.models[provider] = models
        self.changed.emit()
