from pathlib import Path
from tomllib import TOMLDecodeError

import functools
import os
import sys
import time
import tomllib

import places

_listings = {}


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


def find_toolchains(folder: Path, root: Path | None) -> list[tuple]:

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
        shown = False
        for key, present in zip(("files", "extensions", "folders"), contents):
            for name in entry.get(key, ()):
                if name.startswith("!"):
                    if name[1:] in present:
                        return False
                elif name in present:
                    shown = True
        return shown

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
        command = list(entry["version"]) if entry.get("version") else None
        for program in entry.get("local", ()):
            path = next((place / program for place in chain if (place / program).is_file()), None)
            if command and path is not None:
                command[0] = str(path)
                break
        found.append((name, entry, where, command))
    return found
