import os
import pathlib
import sys

# Where the apps keep the user's settings (CONFIG), saved data (DATA), remembered state (STATE) and caches (CACHE). On
# Windows, settings roam with the user and the rest stays on the machine.
if sys.platform == "win32":
    _home = pathlib.Path.home()
    _local = pathlib.Path(os.environ.get("LOCALAPPDATA") or _home / "AppData" / "Local") / "low-orbit"
    CONFIG = pathlib.Path(os.environ.get("APPDATA") or _home / "AppData" / "Roaming") / "low-orbit"
    DATA = _local / "data"
    STATE = _local / "state"
    CACHE = _local / "cache"
else:
    CONFIG = pathlib.Path.home() / ".config" / "low-orbit"
    DATA = pathlib.Path.home() / ".local" / "share" / "low-orbit"
    STATE = pathlib.Path.home() / ".local" / "state" / "low-orbit"
    CACHE = pathlib.Path.home() / ".cache" / "low-orbit"
