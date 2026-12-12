import contextlib
import json
import pathlib
import re

import PySide6.QtCore

import gui.saved
import gui.status
import harness.pending
import harness.review
import harness.sandbox
import places
import shell.ssh

# Holds a folder for each workspace, named by workspace_folder.
FOLDER = places.DATA / "harness"
# The folders worked in, most recent first, for the start screen.
RECENT = places.STATE / "harness-folders.json"
RECENT_COUNT = 12
# The saved sessions each folder had open in tabs when the harness last quit, as {folder: [path]}. Opening the harness
# on the folder opens them again.
TABS = places.STATE / "harness-tabs.json"


def kept_tabs():
    try:
        kept = json.loads(TABS.read_text())
    except OSError, ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


# The saved sessions a folder had open, as targets, if their files still exist.
def reopened(folder):
    paths = kept_tabs().get(folder)
    paths = [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []
    return [PySide6.QtCore.QUrl.fromLocalFile(path) for path in paths if pathlib.Path(path).is_file()]


def shown(folder):
    # A folder on another machine shows as host:folder.
    if (remote := shell.ssh.parse(str(folder))) is not None:
        arguments, folder = remote
        return f"{shell.ssh.Host(arguments).name}:{folder}"
    folder = pathlib.Path(folder)
    home = pathlib.Path.home()
    if folder == home:
        return "~"
    return "~/" + str(folder.relative_to(home)) if folder.is_relative_to(home) else str(folder)


# A workspace's own folder. It holds sessions, with a folder per session for its scratchpad and layers, the agents'
# memories, and a settings.toml that overrides the shared settings in its sessions. It's named for the workspace's
# path, and for the host too if the workspace is on another machine.
def workspace_folder(key):
    name = shown(key) if shell.ssh.parse(key) is not None else key
    return FOLDER / (re.sub(r"[^\w.@]+", "-", name).strip("-") or "root")


# The key a workspace's sessions are saved under, from the target a tab opens it by. For a workspace on another
# machine, the key is what shell.ssh.target writes, which can differ from the target's text.
def key_of(target):
    if target.isLocalFile():
        return target.toLocalFile()
    found = shell.ssh.parse(target.toString(PySide6.QtCore.QUrl.ComponentFormattingOption.FullyEncoded))
    return shell.ssh.target(*found) if found is not None else target.toString()


# A session's scratchpad, given the file the session is or will be saved in.
def scratchpad(path):
    return path.parent / "scratch"


def artifacts(path):
    return path.parent / "artifacts"


# Where a workspace's agents keep memories for later sessions. The folder is made with the first memory.
def memories(key):
    return workspace_folder(key) / "memories"


# The saved sessions, each kept in its workspace's folder with its workspace and turns, and the folders worked in last.
class Sessions(gui.saved.Saved):
    # The notify signal for folders, emitted with changed. A property can't use a signal of the base class for that.
    folders_changed = PySide6.QtCore.Signal()

    def __init__(self, parent=None):
        self._workspaces = {}
        super().__init__(FOLDER, parent, "*/sessions/*/session.json")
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

    # Where a new session in a workspace is saved: in a folder of its own, named for when it started.
    def new_path(self, key):
        return super().new_path(workspace_folder(key) / "sessions").with_suffix("") / "session.json"

    # The recent folders as rows for the start screen: those on this machine that can still be worked in, and all those
    # on other machines.
    @PySide6.QtCore.Property(list, notify=folders_changed)
    def folders(self):
        rows = []
        for folder in self._recent:
            # A folder on another machine, which the start screen logs in to first.
            if shell.ssh.parse(folder) is not None:
                # Font Awesome's globe.
                rows.append(gui.status.row("item", shown(folder), "\uf0ac", "yellow", target=folder, remote=True))
            elif pathlib.Path(folder).is_dir() and not harness.sandbox.unusable(folder):
                target = PySide6.QtCore.QUrl.fromLocalFile(folder).toString()
                # Codicons' folder.
                rows.append(gui.status.row("item", shown(folder), "", "accent", target=target))
        return rows

    # Why a picked folder can't be worked in, or "".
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

    # tabs is the saved sessions open at quit, as {folder: [path]}. It replaces what was kept for every folder this
    # window had tabs in, so a folder whose tabs were all closed reopens none. Other windows' folders are left alone.
    def keep_tabs(self, tabs):
        kept = {folder: paths for folder, paths in kept_tabs().items() if folder not in self._visited}
        with contextlib.suppress(OSError):
            TABS.parent.mkdir(parents=True, exist_ok=True)
            TABS.write_text(json.dumps(kept | tabs))

    # The sessions saved in folder whose names have every word of the query, as rows with their targets, the pinned
    # first. current is the target of the tab's own session, whose row is marked. With no query, a last row deletes
    # all but the pinned.
    def find(self, folder, query="", current=""):
        words = query.casefold().split()
        rows = []
        for path in self.paths():
            if self._workspaces[path] != str(folder) or not all(word in self.name(path).casefold() for word in words):
                continue
            target = PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString()
            # Codicons' history.
            rows.append(self.row(path, "", "muted", current=target == current))
        if not rows:
            return [gui.status.row("note", "No sessions match." if words else "No sessions are saved here yet.")]
        here = [path for path in self.paths() if self._workspaces[path] == str(folder)]
        if not words and not all(self.pinned(path) for path in here):
            some = any(self.pinned(path) for path in here)
            text = "Delete all but the pinned" if some else "Delete all"
            question = "Delete every session here that isn't pinned?" if some else "Delete every session here?"
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            row = gui.status.row("item", text, "\uea81", "red", action="delete_all", confirm=confirm)
            rows.append(row | {"workspace": str(folder)})
        return rows

    # find for the start screen, which has a workspace's target instead of its key.
    @PySide6.QtCore.Slot(PySide6.QtCore.QUrl, str, result=list)
    def saved_in(self, target, query):
        return self.find(key_of(target), query)

    # A button in a list of sessions was clicked. For delete_all, target is the workspace's key, and pinned sessions
    # are kept. Deleting a session deletes its folder, with its scratchpad and its commands' pending changes, and then
    # the workspace's folder if nothing's left in it. Nothing else deletes them.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name, target):
        if name == "delete_all":
            paths = [path for path in self.paths() if self._workspaces[path] == target and not self.pinned(path)]
        elif name == "delete":
            path = pathlib.Path(PySide6.QtCore.QUrl(target).toLocalFile())
            paths = [path] if path in self._workspaces else []
        else:
            super().act(name, target)
            return
        for path in paths:
            self.delete(path)
            self.deleted.emit(PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString())
            harness.review.forget(path.parent)
            harness.pending.remove(path.parent)
            for empty in (path.parent.parent, path.parent.parent.parent):
                with contextlib.suppress(OSError):
                    empty.rmdir()
