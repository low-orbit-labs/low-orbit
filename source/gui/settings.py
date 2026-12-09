import pathlib

import tomlkit


class Settings:
    def __init__(self, path):
        self._path = pathlib.Path(path)
        try:
            self._document = tomlkit.parse(self._path.read_text())
        except FileNotFoundError:
            self._document = tomlkit.document()

    def get(self, key, default=None):
        value = self._document.unwrap()
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def set(self, key, value):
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
        written.write_text(tomlkit.dumps(self._document))
        written.replace(self._path)
