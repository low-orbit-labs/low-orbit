import pathlib

import tomlkit


# The settings all the apps share, as the app reads them: a setting in its own table, like [terminal] or
# [terminal.keys], is used in place of the shared one.
class Settings:
    def __init__(self, path, app, base=None):
        self._path = pathlib.Path(path)
        self._app = app
        # The settings these go over, if they do, as a workspace's own go over the shared ones: what these don't set is
        # read from those, and changed there.
        self._base = base
        self._document = self._read()

    def _read(self):
        try:
            return tomlkit.parse(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return tomlkit.document()

    def _find(self, key):
        value = self._document.unwrap()
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value

    def get(self, key, default=None):
        value = self._find(f"{self._app}.{key}")
        if value is None:
            value = self._find(key)
        if value is None and self._base is not None:
            return self._base.get(key, default)
        return default if value is None else value

    # Whether the app's own table has the setting.
    def overridden(self, key):
        own = self._find(f"{self._app}.{key}") is not None
        return own or (self._base is not None and self._base.overridden(key))

    # These settings with those of another file over them, like a workspace's own.
    def with_overrides(self, path):
        return Settings(path, self._app, self)

    # It's written where it's read from, the app's own table or the shared settings, or with own, in the app's own
    # table either way, as for the app's own model.
    def set(self, key, value, own=False):
        # Read again first, since another app may have written the file since; they all share it.
        self._document = self._read()
        if self._base is not None and self._find(f"{self._app}.{key}") is None and self._find(key) is None:
            self._base.set(key, value, own)
            return
        if own or self._find(f"{self._app}.{key}") is not None:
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
