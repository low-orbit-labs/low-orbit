from PySide6.QtCore import QObject
from ai.backends.exchange import AIError, ModelRequest

import PySide6.QtCore

import ai.backends.router


# A model picked from the providers that are set up, and its effort, kept in the settings under key. An app's default
# is in the app's own table, like [chat.ai]. A tab's picked backend has its base's key, and its settings are the tab's
# own over the app's, so it follows its base until a model is picked in the tab.
class PickedBackend(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(
        self,
        accounts,
        key: str = "",
        fallback: tuple[str, str] | None = None,
        base: PickedBackend | None = None,
        settings=None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._accounts = accounts
        self._key = base._key if base is not None else key
        self._fallback = base._fallback if base is not None else fallback
        self._settings = settings if settings is not None else accounts.settings
        self._own = base is None
        accounts.changed.connect(self.changed)
        if base is not None:
            base.changed.connect(self.changed)

    @PySide6.QtCore.Property(str, notify=changed)
    def provider(self) -> str:
        provider = self._read("provider")
        return provider if provider in ai.backends.router.PROVIDERS else "anthropic"

    @PySide6.QtCore.Property(str, notify=changed)
    def model(self) -> str:
        model = self._read("model")
        if model:
            return model
        if self.provider == "anthropic":
            return self._fallback[0]
        listed = self._accounts.models.get(self.provider)
        return listed[0]["id"] if listed else ""

    @PySide6.QtCore.Property(str, notify=changed)
    def effort(self) -> str:
        return self._read("effort") or self._fallback[1]  # ty: ignore

    @PySide6.QtCore.Property(list, notify=changed)
    def efforts(self) -> list[str]:
        info = self._info
        return info["efforts"] if info else []

    # The model and the effort it's sent, as the status bar words them.
    @PySide6.QtCore.Property(str, notify=changed)
    def summary(self) -> str:
        effort = self.effort_used
        return f"{self.model} · {effort}" if effort else self.model  # ty: ignore

    @PySide6.QtCore.Slot(str, str)
    def pick(self, provider: str, model: str):
        self.write(provider=provider, model=model)

    @PySide6.QtCore.Slot(str)
    def set_effort(self, effort: str):
        self.write(effort=effort)

    @property
    def effort_used(self) -> str:
        effort = self.effort
        info = self._info
        if effort == "default" or (info is not None and effort not in info["efforts"]):
            return ""
        return effort  # ty: ignore

    # Whether the model can search the web: not a custom server's, nor an Anthropic one that says it can't.
    @property
    def can_search(self) -> bool:
        info = self._info
        return self.provider != "custom" and (info is None or info["search"])

    # How many tokens the model takes in, if its provider says.
    @property
    def context(self) -> int | None:
        info = self._info
        return info.get("context") if info else None

    # Picks the model whose id or name is words, the current provider's first, or else the only model with every
    # word in it. /model uses this. Returns whether it found one.
    def pick_model(self, words: str) -> bool:
        wanted = words.casefold()
        models = [
            (provider["id"], model["id"], model["name"])
            for provider in self._accounts.listing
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
        self.pick(found[0][0], found[0][1])
        return True

    # Sets provider, model or effort. None clears one, so it falls back to the default.
    def write(self, **values: str | None):
        for name, value in values.items():
            self._settings.set(f"{self._key}.{name}", value, own=self._own)
        self.changed.emit()

    def prepare_request(self, thinking: bool = True) -> ModelRequest:
        accounts = self._accounts
        provider = self.provider
        client = accounts.connect(provider)
        if not self.model:
            raise AIError("No model is picked. Pick one from the model in the status bar.")
        effort, info = self.effort_used, self._info
        # Without thinking, the model gets the lowest effort it takes and no adaptive thinking.
        if not thinking:
            efforts = [level for level in (info["efforts"] if info else []) if level != "default"]
            effort = efforts[0] if efforts else None
            info = info and info | {"adaptive": False}
        source = ai.backends.router.PROVIDER_COMPANIES[provider]  # ty: ignore
        return ModelRequest(provider, source, client, self.model, effort, info)  # ty: ignore

    @property
    def _info(self) -> dict | None:
        return next(
            (entry for entry in self._accounts.models.get(self.provider, []) if entry["id"] == self.model), None
        )

    def _read(self, name: str):
        return self._settings.get(f"{self._key}.{name}")
