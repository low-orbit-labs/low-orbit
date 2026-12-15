from PySide6.QtCore import QObject
from ai.backends.exchange import AIError, ModelRequest

import dataclasses

import PySide6.QtCore

import ai.backends.router


# What a tab picked for itself, in place of its base's. Each is None until it's picked.
@dataclasses.dataclass(frozen=True)
class PickedModel:
    provider: str | None = None
    model: str | None = None
    effort: str | None = None

    # What a saved file's data holds of them, without whatever isn't as expected.
    @classmethod
    def parse(cls, data) -> PickedModel:
        data = data if isinstance(data, dict) else {}
        names = [field.name for field in dataclasses.fields(cls)]
        picked = cls(**{name: data[name] for name in names if isinstance(data.get(name), str)})
        return picked


# A model picked from the providers that are set up, and its effort. An app's default is kept in the settings under
# key. A tab's picked backend follows its base until a model is picked in the tab.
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
        self._key = key
        self._fallback = base._fallback if base is not None else fallback
        self._base = base
        # The settings a tab's default is read from, in place of the app's.
        self._settings = settings
        # What was picked in the tab, if it has a base.
        self._picked = PickedModel()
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
        return self._read("effort") or self._fallback[1]

    @PySide6.QtCore.Property(list, notify=changed)
    def efforts(self) -> list[str]:
        info = self._info
        return info["efforts"] if info else []

    # The model and the effort it's sent, as the status bar words them.
    @PySide6.QtCore.Property(str, notify=changed)
    def summary(self) -> str:
        effort = self.effort_used
        return f"{self.model} · {effort}" if effort else self.model

    @PySide6.QtCore.Slot(str, str)
    def pick(self, provider: str, model: str):
        self.write(provider=provider, model=model)

    @PySide6.QtCore.Slot(str)
    def set_effort(self, effort: str):
        self.write(effort=effort)

    # What was picked in the tab, for a chat to save and restore.
    @property
    def picked(self) -> PickedModel:
        return self._picked

    @property
    def effort_used(self) -> str:
        effort = self.effort
        info = self._info
        if effort == "default" or (info is not None and effort not in info["efforts"]):
            return ""
        return effort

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

    @property
    def _info(self) -> dict | None:
        return next(
            (entry for entry in self._accounts.models.get(self.provider, []) if entry["id"] == self.model), None
        )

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

    def restore(self, picked: PickedModel):
        self._picked = picked
        self.changed.emit()

    # Sets provider, model or effort. None clears one, so it falls back to the default.
    def write(self, **values: str | None):
        if self._base is not None:
            self._picked = dataclasses.replace(self._picked, **values)
        else:
            for name, value in values.items():
                self._accounts.settings.set(f"{self._key}.{name}", value, own=True)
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
        source = ai.backends.router.SOURCES[provider]
        return ModelRequest(provider, source, client, self.model, effort, info)

    def _read(self, name: str, settings=None):
        if self._base is not None:
            return getattr(self._picked, name) or self._base._read(name, self._settings)
        return (settings or self._accounts.settings).get(f"{self._key}.{name}")
