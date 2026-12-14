import contextlib
import dataclasses
import json
import pathlib
import re

import PySide6.QtCore

import gui.saved_items
import gui.status
import harness.pending_changes
import harness.review
import harness.sandbox
import places
import shell.ssh

# Holds a folder for each workspace, named by get_workspace_folder.
FOLDER = places.DATA / "harness"
# The folders worked in, most recent first, for the start screen.
RECENT = places.STATE / "harness-folders.json"
RECENT_COUNT = 12
# The saved sessions each folder had open in tabs when the harness last quit, as {folder: [path]}. Opening the harness
# on the folder opens them again.
TABS = places.STATE / "harness-tabs.json"


def read_kept_tabs() -> dict:
    try:
        kept = json.loads(TABS.read_text())
    except OSError, ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


# The saved sessions a folder had open, as targets, if their files still exist.
def find_reopened(folder: str) -> list[PySide6.QtCore.QUrl]:
    paths = read_kept_tabs().get(folder)
    paths = [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []
    return [PySide6.QtCore.QUrl.fromLocalFile(path) for path in paths if pathlib.Path(path).is_file()]


def describe_folder(folder: pathlib.PurePath | str) -> str:
    # A folder on another machine shows as host:folder.
    if (remote := shell.ssh.parse_target(str(folder))) is not None:
        arguments, folder = remote
        return f"{shell.ssh.SshHost(arguments).name}:{folder}"
    folder = pathlib.Path(folder)
    home = pathlib.Path.home()
    if folder == home:
        return "~"
    return "~/" + str(folder.relative_to(home)) if folder.is_relative_to(home) else str(folder)


# A workspace's own folder. It holds sessions, with a folder per session for its scratchpad and layers, the agents'
# memories, and a settings.toml that overrides the shared settings in its sessions. It's named for the workspace's
# path, and for the host too if the workspace is on another machine.
def get_workspace_folder(key: str) -> pathlib.Path:
    name = describe_folder(key) if shell.ssh.parse_target(key) is not None else key
    return FOLDER / (re.sub(r"[^\w.@]+", "-", name).strip("-") or "root")


# The key a workspace's sessions are saved under, from the target a tab opens it by. For a workspace on another
# machine, the key is what shell.ssh.make_target writes, which can differ from the target's text.
def get_key(target: PySide6.QtCore.QUrl) -> str:
    if target.isLocalFile():
        return target.toLocalFile()
    found = shell.ssh.parse_target(target.toString(PySide6.QtCore.QUrl.ComponentFormattingOption.FullyEncoded))
    return shell.ssh.make_target(*found) if found is not None else target.toString()


# A session's scratchpad, given the file the session is or will be saved in.
def get_scratchpad(path: pathlib.Path) -> pathlib.Path:
    return path.parent / "scratch"


def get_artifacts(path: pathlib.Path) -> pathlib.Path:
    return path.parent / "artifacts"


# Where a workspace's agents keep memories for later sessions. The folder is made with the first memory.
def get_memories(key: str) -> pathlib.Path:
    return get_workspace_folder(key) / "memories"


# A file given with a message: one the user attached, one the message includes with @[path], or text the harness gives
# with a note. Its data is base64.
@dataclasses.dataclass(frozen=True)
class Attachment:
    name: str
    type: str
    data: str


# A message and the agent's work on it. note is whether the harness sent the message, not the user. Its messages are
# what later turns send the agent, and its changes are {path: {before, after}}. A step is {kind: "text", text,
# searches}, {kind: "call", id, name, arguments, state, content, failed, reason, duration} or {kind: "message", text,
# attached, included, user}, which is a message given to the agent with the calls' results. context is how many tokens
# its last request filled of the model's context.
@dataclasses.dataclass
class Turn:
    note: bool = False
    message: str = ""
    steps: list[dict] = dataclasses.field(default_factory=list)
    messages: list[dict] = dataclasses.field(default_factory=list)
    error: str | None = None
    duration: str = ""
    model: str = ""
    tokens: int = 0
    truncated: bool = False
    changes: dict[str, dict] = dataclasses.field(default_factory=dict)
    attached: list[Attachment] = dataclasses.field(default_factory=list)
    included: list[Attachment] = dataclasses.field(default_factory=list)
    context: int = 0


# A session as it's saved. workspace is the key its workspace's sessions are saved under. Its name is None until then.
# search_is_allowed is whether the agent can search the web, or None in a session that doesn't say. added is the
# folders /add-dir added. compaction_summary is as ai.compactor.Compactor keeps it.
@dataclasses.dataclass
class Session:
    workspace: str = ""
    name: str | None = None
    choice: dict = dataclasses.field(default_factory=dict)
    assistant_choice: dict = dataclasses.field(default_factory=dict)
    tokens: int = 0
    search_is_allowed: bool | None = None
    outside: bool = False
    unsandboxed: bool = False
    added: list[str] = dataclasses.field(default_factory=list)
    compaction_summary: dict | None = None
    turns: list[Turn] = dataclasses.field(default_factory=list)

    # The session that a saved file's data holds. The file may come from an older version or have been changed by hand,
    # so a turn or a file that isn't as expected is left out.
    @classmethod
    def parse(cls, data: dict) -> Session:
        def parse_attachments(items) -> list[Attachment]:
            attachments = []
            for item in items if isinstance(items, list) else []:
                if isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ("name", "type", "data")):
                    attachments.append(Attachment(item["name"], item["type"], item["data"]))
            return attachments

        turns = []
        for saved in data["turns"]:
            if not isinstance(saved, dict):
                continue
            known = {field.name: saved[field.name] for field in dataclasses.fields(Turn) if field.name in saved}
            turn = Turn(**known)
            turn.attached = parse_attachments(turn.attached)
            turn.included = parse_attachments(turn.included)
            # A message given to the agent while it worked keeps its files in its step.
            for step in turn.steps:
                if step["kind"] == "message":
                    step["attached"] = parse_attachments(step.get("attached"))
                    step["included"] = parse_attachments(step.get("included"))
            turns.append(turn)
        tokens = data.get("tokens")
        # Older sessions called them search and summary.
        search_is_allowed = data.get("search_is_allowed", data.get("search"))
        session = cls(
            workspace=data["workspace"],
            name=data["name"],
            choice=data.get("choice") or {},
            assistant_choice=data.get("assistant_choice") or {},
            tokens=tokens if isinstance(tokens, int) else 0,
            search_is_allowed=search_is_allowed if isinstance(search_is_allowed, bool) else None,
            outside=bool(data.get("outside", False)),
            unsandboxed=bool(data.get("unsandboxed", False)),
            added=[folder for folder in data.get("added", []) if isinstance(folder, str)],
            compaction_summary=data.get("compaction_summary", data.get("summary")),
            turns=turns,
        )
        return session

    # The session as the data its file holds.
    def dump(self) -> dict:
        return dataclasses.asdict(self)


# The saved sessions, each kept in its workspace's folder with its workspace and turns, and the folders worked in last.
class SavedSessions(gui.saved_items.SavedItems):
    # The notify signal for folders, emitted with changed. A property can't use a signal of the base class for that.
    folders_changed = PySide6.QtCore.Signal()

    def __init__(self, parent: PySide6.QtCore.QObject | None = None):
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

    def _validate(self, data) -> bool:
        return (
            super()._validate(data) and isinstance(data.get("workspace"), str) and isinstance(data.get("turns"), list)
        )

    def _on_loaded_or_saved(self, path: pathlib.Path, data: dict):
        self._workspaces[path] = data["workspace"]

    def _on_deleted(self, path: pathlib.Path):
        self._workspaces.pop(path, None)

    # The session saved at path, or None if it isn't there, can't be read or isn't valid.
    def load_session(self, path: pathlib.Path) -> Session | None:
        data = self.load(path)
        return Session.parse(data) if data is not None else None

    def save_session(self, path: pathlib.Path, session: Session, pin: bool = False):
        self.save(path, session.dump(), pin)

    # Where a new session in a workspace is saved: in a folder of its own, named for when it started.
    def make_path(self, key: str) -> pathlib.Path:
        return super().make_path(get_workspace_folder(key) / "sessions").with_suffix("") / "session.json"

    # The recent folders as rows for the start screen: those on this machine that can still be worked in, and all those
    # on other machines.
    @PySide6.QtCore.Property(list, notify=folders_changed)
    def folders(self) -> list[dict]:
        rows = []
        for folder in self._recent:
            # A folder on another machine, which the start screen logs in to first.
            if shell.ssh.parse_target(folder) is not None:
                # Font Awesome's globe.
                rows.append(
                    gui.status.make_row("item", describe_folder(folder), "\uf0ac", "yellow", target=folder, remote=True)
                )
            elif pathlib.Path(folder).is_dir() and not harness.sandbox.find_workspace_problem(folder):
                target = PySide6.QtCore.QUrl.fromLocalFile(folder).toString()
                # Codicons' folder.
                rows.append(gui.status.make_row("item", describe_folder(folder), "", "accent", target=target))
        return rows

    # Why a picked folder can't be worked in, or "".
    @PySide6.QtCore.Slot(PySide6.QtCore.QUrl, result=str)
    def find_workspace_problem(self, folder: PySide6.QtCore.QUrl) -> str:
        return harness.sandbox.find_workspace_problem(folder.toLocalFile()) or ""

    def visit(self, folder: str):
        folder = str(folder)
        self._visited.add(folder)
        self._recent = [folder, *(other for other in self._recent if other != folder)][:RECENT_COUNT]
        with contextlib.suppress(OSError):
            RECENT.parent.mkdir(parents=True, exist_ok=True)
            RECENT.write_text(json.dumps(self._recent))
        self.changed.emit()

    # tabs is the saved sessions open at quit, as {folder: [path]}. It replaces what was kept for every folder this
    # window had tabs in, so a folder whose tabs were all closed reopens none. Other windows' folders are left alone.
    def keep_tabs(self, tabs: dict[str, list[str]]):
        kept = {folder: paths for folder, paths in read_kept_tabs().items() if folder not in self._visited}
        with contextlib.suppress(OSError):
            TABS.parent.mkdir(parents=True, exist_ok=True)
            TABS.write_text(json.dumps(kept | tabs))

    # The sessions saved in folder whose names have every word of the query, as rows with their targets, the pinned
    # first. current is the target of the tab's own session, whose row is marked. With no query, a last row deletes
    # all but the pinned.
    def find_sessions(self, folder: str, query: str = "", current: str = "") -> list[dict]:
        words = query.casefold().split()
        rows = []
        for path in self.paths:
            if self._workspaces[path] != str(folder) or not all(
                word in self.get_name(path).casefold() for word in words
            ):
                continue
            target = PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString()
            # Codicons' history.
            rows.append(self.make_row(path, "", "muted", current=target == current))
        if not rows:
            return [gui.status.make_row("note", "No sessions match." if words else "No sessions are saved here yet.")]
        here = [path for path in self.paths if self._workspaces[path] == str(folder)]
        if not words and not all(self.is_pinned(path) for path in here):
            some = any(self.is_pinned(path) for path in here)
            text = "Delete all but the pinned" if some else "Delete all"
            question = "Delete every session here that isn't pinned?" if some else "Delete every session here?"
            confirm = {"text": question, "button": "Delete all"}
            # Codicons' trash.
            row = gui.status.make_row("item", text, "\uea81", "red", action="delete_all", confirm=confirm)
            rows.append(row | {"workspace": str(folder)})
        return rows

    # find_sessions for the start screen, which has a workspace's target instead of its key.
    @PySide6.QtCore.Slot(PySide6.QtCore.QUrl, str, result=list)
    def find_saved_in(self, target: PySide6.QtCore.QUrl, query: str) -> list[dict]:
        return self.find_sessions(get_key(target), query)

    # A button in a list of sessions was clicked. For delete_all, target is the workspace's key, and pinned sessions
    # are kept. Deleting a session deletes its folder, with its scratchpad and its commands' pending changes, and then
    # the workspace's folder if nothing's left in it. Nothing else deletes them.
    @PySide6.QtCore.Slot(str, str)
    def act(self, name: str, target: str):
        if name == "delete_all":
            paths = [path for path in self.paths if self._workspaces[path] == target and not self.is_pinned(path)]
        elif name == "delete":
            path = pathlib.Path(PySide6.QtCore.QUrl(target).toLocalFile())
            paths = [path] if path in self._workspaces else []
        else:
            super().act(name, target)
            return
        for path in paths:
            self.delete(path)
            self.deleted_by_user.emit(PySide6.QtCore.QUrl.fromLocalFile(str(path)).toString())
            harness.review.forget_worktrees(path.parent)
            harness.pending_changes.remove(path.parent)
            for empty in (path.parent.parent, path.parent.parent.parent):
                with contextlib.suppress(OSError):
                    empty.rmdir()
