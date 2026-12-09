import pathlib
import tomllib


def load():
    path = pathlib.Path.home() / ".config" / "low-orbit-terminal" / "settings.toml"
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except FileNotFoundError:
        return {}
