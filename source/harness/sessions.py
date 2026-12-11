import contextlib
import json
import pathlib

import PySide6.QtCore

import gui.saved
import gui.status
import harness.sandbox
import shell.ssh

FOLDER = pathlib.Path.home() / ".local" / "share" / "low-orbit" / "harness"
# The folders worked in, the last first, which the start screen lists.
RECENT = pathlib.Path.home() / ".local" / "state" / "low-orbit" / "harness-folders.json"
RECENT_COUNT = 12
# The saved sessions open in tabs in each folder when the harness last quit with a tab there, as their paths, by the
# folder as they're saved with it. Opening the harness on the folder opens them again.
TABS = pathlib.Path.home() / ".local" / "state" / "low-orbit" / "harness-tabs.json"


def kept_tabs():
    try:
        kept = json.loads(TABS.read_text())
    except OSError, ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


# The saved sessions folder had open, as targets, those still there.
def reopened(folder):
    paths = kept_tabs().get(folder)
    paths = [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []
    return [PySide6.QtCore.QUrl.fromLocalFile(path) for path in paths if pathlib.Path(path).is_file()]


def shown(folder):
    # A folder on another machine, by its target, as host:folder.
    if (remote := shell.ssh.parse(str(folder))) is not None:
        arguments, folder = remote
        return f"{shell.ssh.Host(arguments).name}:{folder}"
    folder = pathlib.Path(folder)
    home = pathlib.Path.home()
    if folder == home:
        return "~"
    return "~/" + str(folder.relative_to(home)) if folder.is_relative_to(home) else str(folder)


# The saved sessions, as gui.saved keeps them, each with the folder it worked in and its turns; and the folders worked
# in last.
class Sessions(gui.saved.Saved):
    # The sessions or the folders changed, for folders, since a property can't be told of by a signal of the class it
    # comes from.
    folders_changed = PySide6.QtCore.Signal()

    def __init__(self, parent=None):
        self._workspaces = {}
        super().__init__(FOLDER, parent)
        self.changed.connect(self.folders_changed)
        try:
            recent = json.loads(RECENT.read_text())
        except OSError, ValueError:
            recent = []
        self._recent = [folder for folder in recent if isinstance(folder, str)] if isinstance(recent, list) else []
        # The folders this window had tabs in.
        self._visited = set()

    def valid(self, session):
        return (
            super().valid(session)
            and isinstance(session.get("workspace"), str)
            and isinstance(session.get("turns"), list)
        )

    def loaded(self, path, session):
        self._workspaces[path] = session["workspace"]

    def forgotten(self, path):
        self._workspaces.pop(path, None)

    # The folders worked in last that are still there, and can still be worked in, and those on other machines, as rows
    # for the start screen.
    @PySide6.QtCore.Property(list, notify=folders_changed)
    def folders(self):
        rows = []
        for folder in self._recent:
            # One on another machine, as its target, which the start page logs in to first.
            if shell.ssh.parse(folder) is not None:
                # Font Awesome's globe.
                rows.append(gui.status.popup_row("item", shown(folder), "\uf0ac", "yellow", target=folder, remote=True))
            elif pathlib.Path(folder).is_dir() and not harness.sandbox.unusable(folder):
                target = PySide6.QtCore.QUrl.fromLocalFile(folder).toString()
                # Codicons' folder.
                rows.append(gui.status.popup_row("item", shown(folder), "", "accent", target=target))
        return rows

    # Why a folder picked can't be worked in, or else "".
    @PySide6.QtCore.Slot(PySide6.QtCore.QUrl, result=str)
    def problem(self, folder):
        return harness.sandbox.unusable(folder.toLocalFile()) or ""

    def visit(self, folder):
        folder = str(folder)
        self._visited.add(folder)
        self._recent = [folder, *(other for other in self._recent if other != folder)][:RECENT_COUNT]
        with contextlib.suppress(OSError):
            RECENT.parent.mkdir(parents=True, exist_ok=True)
            RECENT.write_text(json.dumps(self._recent))
        self.changed.emit()

    # Tabs are the saved sessions open at quit, as paths by folder. A folder whose tabs were all closed opens none
    # again; another window's are left.
    def keep_tabs(self, tabs):
        kept = {folder: paths for folder, paths in kept_tabs().items() if folder not in self._visited}
        with contextlib.suppress(OSError):
            TABS.parent.mkdir(parents=True, exist_ok=True)
            TABS.write_text(json.dumps(kept | tabs))

    # The sessions saved in folder with every word of the query in their names, as rows with their targets, the pinned
    # first, and the tab's own, current, marked.
    def find(self, folder, query="", current=""):
        words = query.casefold().split()
        rows = []
        for path in self.paths():
            if self._workspaces[path] != str(folder) or not all(word in self.name(path).casefold() for word in words):
                continue
            target = PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString()
            # Codicons' history.
            rows.append(self.row(path, "", "muted", current=target == current))
        if rows:
            return rows
        return [gui.status.popup_row("note", "No sessions match." if words else "No sessions are saved here yet.")]
