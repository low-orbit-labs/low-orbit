from dataclasses import dataclass
from pathlib import Path
from tomllib import TOMLDecodeError

import functools
import os
import sys
import time
import tomllib

import places

_listings = {}


@dataclass(frozen=True)
class Toolchain:
    name: str
    symbol: str
    style: str
    pattern: str | None
    folder: Path
    command: tuple[str, ...] | None


@functools.cache
def load_toolchains() -> dict[str, dict]:
    with (Path(__file__).parent / "toolchains.toml").open("rb") as file:
        table = tomllib.load(file)
    your_file = places.CONFIG / "toolchains.toml"
    try:
        with your_file.open("rb") as file:
            yours = tomllib.load(file)
    except FileNotFoundError:
        yours = {}
    except TOMLDecodeError as error:
        print(f"{your_file} isn't valid TOML, so it's ignored: {error}", file=sys.stderr)
        yours = {}
    for name, entry in yours.items():
        if isinstance(entry, dict):
            table[name] = table.get(name, {}) | entry
    return {name: entry for name, entry in table.items() if not entry.get("disabled")}


def find_toolchains(folder: Path, root: Path | None) -> list[Toolchain]:

    def list_contents(folder: Path) -> tuple[set[str], set[str], set[str]]:
        changed = folder.stat().st_mtime_ns
        listing = _listings.get(folder)
        if listing is not None and listing[0] == changed:
            return listing[1]
        files, extensions, folders = set(), set(), set()
        deadline = time.monotonic() + 0.03
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_dir():
                    folders.add(entry.name)
                else:
                    files.add(entry.name)
                    name = entry.name.lstrip(".")
                    if "." in name:
                        extensions.add(name.rsplit(".", 1)[1])
                        extensions.add(name.split(".", 1)[1])
                if time.monotonic() > deadline:
                    break
        _listings[folder] = (changed, (files, extensions, folders))
        return files, extensions, folders

    def is_shown(entry: dict, contents: tuple[set[str], set[str], set[str]]) -> bool:
        keys = ("files", "extensions", "folders")
        names = [(name, present) for key, present in zip(keys, contents) for name in entry.get(key, ())]
        hidden = any(name.startswith("!") and name[1:] in present for name, present in names)
        shown = any(name in present for name, present in names)
        return shown and not hidden

    chain = [folder]
    if root is not None:
        chain += [parent for parent in folder.parents if parent.is_relative_to(root)]
    listings = []
    for place in chain:
        try:
            listings.append((place, list_contents(place)))
        except OSError:
            pass
    found = []
    for name, entry in load_toolchains().items():
        where = next((place for place, contents in listings if is_shown(entry, contents)), None)
        if where is None:
            continue
        command = tuple(entry["version"]) if entry.get("version") else None
        paths = [place / program for program in entry.get("local", ()) for place in chain]
        local_program = next((path for path in paths if path.is_file()), None)
        if command and local_program is not None:
            command = (str(local_program), *command[1:])
        toolchain = Toolchain(
            name=name,
            symbol=entry.get("symbol", ""),
            style=entry.get("style", "text"),
            pattern=entry.get("pattern"),
            folder=where,
            command=command,
        )
        found.append(toolchain)
    return found
