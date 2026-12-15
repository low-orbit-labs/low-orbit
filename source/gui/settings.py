from pathlib import Path
from tomlkit import TOMLDocument

import tomlkit


# The settings all the apps share, as one app reads them. A setting in the app's own table, like [terminal] or
# [terminal.keys], overrides the shared one.
class Settings:
    def __init__(self, path: Path, app: str, base: Settings | None = None):
        self._path = Path(path)
        self._app = app
        # The settings these override, or None, like the shared settings under a workspace's own. A setting these don't
        # have is read from the base, and changed there.
        self._base = base
        self._document = self._read()

    def _read(self) -> TOMLDocument:
        try:
            return tomlkit.parse(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return tomlkit.document()

    def _find_value(self, key: str):
        value = self._document.unwrap()
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value

    def get(self, key: str, default=None):
        value = self._find_value(f"{self._app}.{key}")
        if value is None:
            value = self._find_value(key)
        if value is None and self._base is not None:
            return self._base.get(key, default)
        return default if value is None else value

    # Whether the app's own table has the setting.
    def is_overridden(self, key: str) -> bool:
        own = self._find_value(f"{self._app}.{key}") is not None
        return own or (self._base is not None and self._base.is_overridden(key))

    # These settings overridden by another file's, like a workspace's own.
    def override_with(self, path: Path) -> Settings:
        return Settings(path, self._app, self)

    # Writes a setting where it's read from: the app's own table or the shared settings. With own, it goes in the app's
    # own table either way, like the app's model.
    def set(self, key: str, value, own: bool = False):
        # Read again first, since another app may have written the shared file.
        self._document = self._read()
        if self._base is not None and self._find_value(f"{self._app}.{key}") is None and self._find_value(key) is None:
            self._base.set(key, value, own)
            return
        if own or self._find_value(f"{self._app}.{key}") is not None:
            key = f"{self._app}.{key}"
        *tables, name = key.split(".")
        table = self._document
        for part in tables:
            if part not in table:
                table[part] = tomlkit.table()
            table = table[part]
        if value is None:
            table.pop(name, None)
        else:
            table[name] = value
        self._path.parent.mkdir(parents=True, exist_ok=True)
        written = self._path.with_name(self._path.name + ".new")
        written.write_text(tomlkit.dumps(self._document), encoding="utf-8")
        written.replace(self._path)
