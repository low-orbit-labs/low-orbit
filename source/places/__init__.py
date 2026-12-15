from pathlib import Path

import os
import sys

# Where the apps keep the user's settings (CONFIG), saved data (DATA), remembered state (STATE) and caches (CACHE). On
# Windows, settings roam with the user and the rest stays on the machine.
if sys.platform == "win32":
    _home = Path.home()
    _local = Path(os.environ.get("LOCALAPPDATA") or _home / "AppData" / "Local") / "low-orbit"
    CONFIG = Path(os.environ.get("APPDATA") or _home / "AppData" / "Roaming") / "low-orbit"
    DATA = _local / "data"
    STATE = _local / "state"
    CACHE = _local / "cache"
else:
    CONFIG = Path.home() / ".config" / "low-orbit"
    DATA = Path.home() / ".local" / "share" / "low-orbit"
    STATE = Path.home() / ".local" / "state" / "low-orbit"
    CACHE = Path.home() / ".cache" / "low-orbit"
