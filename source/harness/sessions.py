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
import shell.ssh

# Where each workspace has a folder of its own, as workspace_folder names it.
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


# A workspace's own folder: its sessions, each in a folder of its own in sessions, with its scratchpad and its tab's
# layers; its agents' memories; and its settings.toml, which goes over the shared settings in its sessions. It's named
# for the workspace's path, by its key, and one on another machine for its host too.
def workspace_folder(key):
    name = shown(key) if shell.ssh.parse(key) is not None else key
    return FOLDER / (re.sub(r"[^\w.@]+", "-", name).strip("-") or "root")


# A workspace's key, as its sessions are saved with it, from the target a tab opens it by; one on another machine's as
# shell.ssh.target writes it, which the target's text may not be.
def key_of(target):
    if target.isLocalFile():
        return target.toLocalFile()
    found = shell.ssh.parse(target.toString(PySide6.QtCore.QUrl.ComponentFormattingOption.FullyEncoded))
    return shell.ssh.target(*found) if found is not None else target.toString()


# A session's scratchpad, in its folder, by the file it's saved in, or will be.
def scratchpad(path):
    return path.parent / "scratch"


def artifacts(path):
    return path.parent / "artifacts"


# The memories a workspace's agents keep for later sessions, by its key, made with the first of them.
def memories(key):
    return workspace_folder(key) / "memories"


# The saved sessions, as gui.saved keeps them, each in its workspace's folder, with the folder it worked in and its
# turns; and the folders worked in last.
class Sessions(gui.saved.Saved):
    # The sessions or the folders changed, for folders, since a property can't be told of by a signal of the class it
    # comes from.
    folders_changed = PySide6.QtCore.Signal()

    def __init__(self, parent=None):
        self._workspaces = {}

        # Sessions were once saved all in one folder, and then as files in their workspace's, with their scratchpads in
        # one beside them; each goes to a folder of its own, its scratchpad with it, and the tabs kept open follow it.
        # A scratchpad without a session is kept all the same, in a folder of its own.
        def move_old():
            moved = {}
            for path in [*FOLDER.glob("*.json"), *FOLDER.glob("*/sessions/*.json")]:
                try:
                    workspace = json.loads(path.read_text()).get("workspace")
                except OSError, ValueError, AttributeError:
                    continue
                if isinstance(workspace, str):
                    new = workspace_folder(workspace) / "sessions" / path.stem / "session.json"
                    with contextlib.suppress(OSError):
                        new.parent.mkdir(parents=True, exist_ok=True)
                        path.replace(new)
                        moved[str(path)] = str(new)
            for folder in FOLDER.glob("*/scratch/*"):
                new = scratchpad(folder.parent.parent / "sessions" / folder.name / "session.json")
                with contextlib.suppress(OSError):
                    new.parent.mkdir(parents=True, exist_ok=True)
                    folder.replace(new)
            for folder in [*FOLDER.glob("*/scratch"), *FOLDER.glob("*/layers")]:
                with contextlib.suppress(OSError):
                    folder.rmdir()
            if moved:
                kept = {
                    folder: [moved.get(path, path) for path in paths] if isinstance(paths, list) else paths
                    for folder, paths in kept_tabs().items()
                }
                with contextlib.suppress(OSError):
                    TABS.write_text(json.dumps(kept))

        move_old()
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

    # Where a new session in a workspace is saved, by its key: in a folder of its own, named for when it started.
    def new_path(self, key):
        return super().new_path(workspace_folder(key) / "sessions").with_suffix("") / "session.json"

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
    # first, and the tab's own, current, marked. With no words, the last row deletes all but those pinned, as the
    # chatbot's list of chats does.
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
            return [gui.status.popup_row("note", "No sessions match." if words else "No sessions are saved here yet.")]
        here = [path for path in self.paths() if self._workspaces[path] == str(folder)]
        if not words and not all(self.pinned(path) for path in here):
            some = any(self.pinned(path) for path in here)
            text = "Delete all but the pinned" if some else "Delete all"
            question = "Delete every session here that isn't pinned?" if some else "Delete every session here?"
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            row = gui.status.popup_row("item", text, "\uea81", "red", action="delete_all", confirm=confirm)
            rows.append(row | {"workspace": str(folder)})
        return rows

    # The sessions saved in the workspace a tab opens by target, as find gives them, for the start screen.
    @PySide6.QtCore.Slot(PySide6.QtCore.QUrl, str, result=list)
    def saved_in(self, target, query):
        return self.find(key_of(target), query)

    # A button in a list of the sessions, or deleting all of a workspace's, by its key, but those pinned. Deleting one
    # deletes its folder, with its scratchpad and what's pending of its commands, and its workspace's once nothing's
    # left in it; nothing else deletes them.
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
