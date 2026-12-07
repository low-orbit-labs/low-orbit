import pathlib
import tomllib

PATH = pathlib.Path.home() / ".config" / "low-orbit-terminal" / "settings.toml"


def load():
    try:
        with PATH.open("rb") as file:
            return tomllib.load(file)
    except FileNotFoundError:
        return {}
