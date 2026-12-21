from pathlib import Path
from tomlkit import TOMLDocument
from tomlkit.container import Container
from tomlkit.items import Table

import tomlkit

# The settings file's tables, in the order of the Settings page's blocks and then the Keybindings page. Any other table,
# like an app's own, comes after them, and the tables in it, like [chat.general], follow the same order.
SETTINGS_TABLES = ("general", "ai", "providers", "apps", "appearance", "sound", "keys")


# Settings in a file, over the settings under them: the shared settings all the apps have, as one app reads them, then a
# workspace's own over those, and a chat's or session's own on top. A setting in the app's own table, like
# [terminal.appearance] or [terminal.keys], overrides the shared one in the same file.
class Settings:
    def __init__(self, path: Path | None, app: str, base: Settings | None = None):
        # The file, or None for settings kept only in memory, like a chat's before it's saved.
        self._path = path
        self._app = app
        # The settings these are over, or None. A setting these don't have is read from them.
        self._base = base
        self._document = self._read()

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

    # Settings over these from another file, like a workspace's own, or with None kept only in memory.
    def override_with(self, path: Path | None) -> Settings:
        return Settings(path, self._app, self)

    # Writes a setting in these settings' own file, never in those under them: in the app's own table if it's read from
    # there, or with own, like the app's default model. None removes the setting, and any table that leaves empty.
    def set(self, key: str, value, own: bool = False):
        # Read again first, since another app may have written the file.
        if self._path is not None:
            self._document = self._read()
        # How many tables a new setting's get a header: its block's, like [ai], and the app's own over it, like
        # [chat.ai]. What's below them is a dotted key in the block's table, like the assistant's model in [ai].
        headed = 1
        if own or self._find_value(f"{self._app}.{key}") is not None:
            key = f"{self._app}.{key}"
            headed = 2
        *parts, name = key.split(".")
        tables = [self._document]
        for part in parts:
            if part not in tables[-1]:
                break
            tables.append(tables[-1][part])
        missing = parts[len(tables) - 1 :]
        if value is not None:
            while missing and len(tables) <= headed:
                tables[-1][missing[0]] = tomlkit.table()
                tables.append(tables[-1][missing.pop(0)])
            if missing:
                tables[-1].add(tomlkit.key([*missing, name]), value)
            else:
                tables[-1][name] = value
        elif not missing:
            tables[-1].pop(name, None)
            while parts and not tables[-1]:
                tables.pop()
                tables[-1].pop(parts.pop())
        if self._path is not None:
            self._write(self._path)

    # Keeps these settings in the file at path from now on, and writes them there, like a chat's once it's saved. With
    # None, they're kept only in memory, and the file they were in stays as it is.
    def move_to(self, path: Path | None):
        self._path = path
        if path is not None:
            self._write(path)

    # Writes these settings to the file at path as well, like a fork's.
    def copy_to(self, path: Path):
        self._write(path)

    # Reads the file again, since something else, like a list's pin button, may have changed it. Settings kept only in
    # memory stay as they are.
    def reload(self):
        if self._path is not None:
            self._document = self._read()

    def _read(self) -> TOMLDocument:
        if self._path is None:
            return tomlkit.document()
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

    # Writes the settings to the file at path: their tables, and those in an app's own table, in the order of
    # SETTINGS_TABLES, with a blank line between each. Values outside any table, which TOML has first, stay first.
    # Settings with nothing in them have no file.
    def _write(self, path: Path):

        # Puts what's in a container outside its tables, comments too, in own, and gives the names of its tables in the
        # order of SETTINGS_TABLES.
        def split(container: Container, own: Container | Table) -> list[str]:
            names = []
            for header, item in container.body:
                if not isinstance(item, Table):
                    own.append(header, item)
                elif header.key not in names:
                    names.append(header.key)
            return sorted(
                names,
                key=lambda table: SETTINGS_TABLES.index(table) if table in SETTINGS_TABLES else len(SETTINGS_TABLES),
            )

        loose = tomlkit.document()
        names = split(self._document, loose)
        texts = [tomlkit.dumps(loose)]
        for name in names:
            table = self._document[name]
            # A table that's in another part of the file too isn't one Table, so what's in it keeps its order.
            if name in SETTINGS_TABLES or not isinstance(table, Table):
                texts.append(tomlkit.dumps({name: table}))
                continue
            values = tomlkit.table()
            inner = split(table.value, values)
            texts.append(tomlkit.dumps({name: values}) if values else "")
            for part in inner:
                wrapper = tomlkit.table(is_super_table=True)
                wrapper.append(part, table[part])
                texts.append(tomlkit.dumps({name: wrapper}))
        text = "\n\n".join(text.strip() for text in texts if text.strip())
        if not text:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        written = path.with_name(path.name + ".new")
        written.write_text(text + "\n", encoding="utf-8")
        written.replace(path)
