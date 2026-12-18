from argparse import ArgumentParser
from pathlib import Path
from PySide6.QtCore import QObject, QTimer, QUrl
from gui.app import App
from gui.auto_delete_switch import AutoDeleteSwitch
from gui.meta_commands import MetacommandError
from harness.diffs import DiffApps
from harness.hosts import Hosts
from harness.recent_workspaces import RecentWorkspaces
from harness.tab import HarnessDefaults, HarnessTab
from shell.ssh import SshHost

import contextlib
import shlex
import sys

import PySide6.QtQml

import harness.recent_workspaces
import harness.sandbox
import harness.subagents
import harness.tab
import harness.workspace
import shell.ssh


def main() -> int:

    def make_parser() -> ArgumentParser:
        parser = ArgumentParser(prog="lo-harness", description="An AI agent that works in a folder of your choice.")
        parser.add_argument(
            "directory",
            nargs="?",
            type=Path,
            help="the directory to work in (default: open the start screen, or with any option below but --ssh, the "
            "current directory)",
        )
        parser.add_argument(
            "prompt", nargs="?", help="a first message to send the agent, in a new session unless one is resumed"
        )
        resuming = parser.add_mutually_exclusive_group()
        resuming.add_argument(
            "-c", "--continue", dest="last", action="store_true", help="open the session saved last in the directory"
        )
        resuming.add_argument(
            "-r",
            "--resume",
            nargs="?",
            const="",
            metavar="WORDS",
            help="open the session saved in the directory that has these words, or pick one, as /resume does",
        )
        parser.add_argument(
            "-m",
            "--model",
            metavar="WORDS",
            help="the model to work with, by its id, its name or words of it, as /model takes",
        )
        parser.add_argument(
            "--mode",
            choices=list(harness.tab.PERMISSION_MODES),
            help="how much the agent may do without asking (default: the settings file's)",
        )
        parser.add_argument(
            "--add-dir",
            action="append",
            default=[],
            type=Path,
            metavar="FOLDER",
            help="another folder for the agent to work in, as /add-dir adds; it can be given more than once",
        )
        parser.add_argument("--search", action="store_true", help="let the agent search the web, as /search does")
        parser.add_argument(
            "--no-sandbox", action="store_true", help="run the agent's commands outside the sandbox, as /sandbox does"
        )
        parser.add_argument(
            "--ssh",
            metavar="ARGUMENTS",
            help='work on another machine, logged in to with these ssh arguments, like "-p 2222 me@box"; the '
            "directory, an absolute path, is then one there, and commands run there without a sandbox",
        )
        return parser

    # The workspace the command line names, or None, and the tab target that opens it.
    def find_workspace() -> tuple[str | None, QUrl | None]:
        directory = given.directory
        options = (given.last, given.resume, given.model, given.mode, given.add_dir, given.search, given.no_sandbox)
        if directory is None and given.ssh is None and any(option not in (None, False, []) for option in options):
            directory = Path.cwd()
        if given.add_dir and given.ssh is not None:
            parser.error("--add-dir works only on this machine")
        for added in given.add_dir:
            if not added.is_dir():
                parser.error(f"{added} is not a directory")
            if problem := harness.sandbox.find_workspace_problem(added):
                parser.error(problem)
        if given.ssh is not None:
            try:
                arguments = shlex.split(given.ssh)
            except ValueError as error:
                parser.error(f"--ssh: {error}")
            if not arguments or directory is None or not directory.is_absolute():
                parser.error("--ssh needs ssh's arguments and the absolute path of a directory on the machine")
            workspace = shell.ssh.make_target(arguments, directory)
            folder = QUrl(workspace)
        else:
            if directory is not None and not directory.is_dir():
                parser.error(f"{directory} is not a directory")
            if directory is not None and (problem := harness.sandbox.find_workspace_problem(directory)):
                parser.error(problem)
            workspace = None if directory is None else str(directory.resolve())
            folder = None if directory is None else QUrl.fromLocalFile(workspace)  # ty: ignore
        return workspace, folder

    # The session that --continue or --resume opens, or the words to pick one by when there's no one session.
    def find_resumed() -> tuple[QUrl | None, str | None]:
        resumed = None
        picking = None
        if given.last or given.resume:
            where = harness.workspace.describe_folder(workspace)  # ty: ignore
            sessions = recent_workspaces.get_workspace(workspace).sessions  # ty: ignore
            rows = [row for row in sessions.find_dialogues(given.resume or "") if row.get("target")]
            # A session named with exactly the words is the one, even if others have them.
            named = [row for row in rows if row["text"].casefold() == (given.resume or "").casefold()]
            found = [QUrl(row["target"]) for row in named or rows]
            if not found:
                parser.error(
                    f"no session saved in {where} matches {given.resume!r}"
                    if given.resume
                    else f"no session is saved in {where} yet"
                )
            if given.last:
                found = [max(found, key=lambda target: Path(target.toLocalFile()).stat().st_mtime)]
            if len(found) == 1:
                resumed = found[0]
            else:
                picking = given.resume
        elif given.resume is not None:
            picking = ""
        return resumed, picking

    # A tab's target is a folder or a saved session, either of which may be on another machine. Returns None for
    # anything else, or for a folder that can't be used.
    def make_session(target: QUrl, parent: QObject) -> HarnessTab | None:
        # A subagent's transcript, as long as its parent session still holds it.
        if target.scheme() == "subagent":
            return harness.subagents.SUBAGENTS.get(target.path())
        workspace = None
        path = None
        if target.scheme() == "ssh":
            workspace = target.toString(QUrl.ComponentFormattingOption.FullyEncoded)
        elif target.isLocalFile():
            local = Path(target.toLocalFile())
            if local.is_dir():
                workspace = str(local)
            else:
                path = local
                workspace = harness.workspace.read_workspace(local)
        if workspace is None:
            return None
        host = None
        if (remote := shell.ssh.parse_target(workspace)) is not None:
            host = SshHost(remote[0])
            try:
                folder = host.connect(remote[1])
            except OSError as error:
                print(f"lo-harness: {error}", file=sys.stderr)
                return None
        else:
            folder = Path(workspace)
            if not folder.is_dir() or harness.sandbox.find_workspace_problem(folder):
                return None
        session = HarnessTab(
            recent_workspaces=recent_workspaces,
            workspace=folder,
            path=path,
            settings=app.settings,
            theme=app.theme,
            fonts=app.fonts,
            accounts=app.accounts,
            parent=parent,
            host=host,
        )
        return session

    # Only the tabs the harness starts with take the command line's options.
    def open_session(target: QUrl, parent: QObject) -> HarnessTab | None:
        session = make_session(target, parent)
        if session is None or target.toString() not in starting:
            return session
        starting.discard(target.toString())
        if given.mode is not None:
            session.set_permissions(given.mode)
        if given.search and not session.search_is_allowed:
            session.run_metacommand("search", "")
        # Without bubblewrap, its commands run outside a sandbox already.
        if given.no_sandbox and not session.unsandboxed:
            with contextlib.suppress(MetacommandError):
                session.run_metacommand("sandbox", "")
        for added in given.add_dir:
            try:
                session.run_metacommand("add-dir", str(added.resolve()))
            except MetacommandError as error:
                print(f"lo-harness: {error}", file=sys.stderr)
        waiting = False

        # Runs once the tab is up. The model given can be picked only after the providers have listed theirs, so this
        # waits for that before sending the prompt or showing the sessions to resume.
        def begin():
            nonlocal waiting
            picked = given.model is None or session.picked_backend.pick_model(given.model)  # ty: ignore
            if not picked and any(provider["loading"] and not provider["problem"] for provider in app.accounts.listing):  # ty: ignore
                if not waiting:
                    app.accounts.changed.connect(begin)
                    waiting = True
                return
            if waiting:
                app.accounts.changed.disconnect(begin)
            if not picked:
                print(f"lo-harness: no model matches {given.model!r}", file=sys.stderr)
            # If the model wasn't found, the prompt isn't sent to another one. It's left in the input.
            if given.prompt is not None and picked:
                session.send_input(given.prompt)
            elif given.prompt is not None:
                session.fill_requested.emit(given.prompt)
            if picking is not None:
                session.popup_requested.emit("sessions", picking)

        QTimer.singleShot(0, begin)
        return session

    parser = make_parser()
    given = parser.parse_args()
    workspace, folder = find_workspace()

    app = App("Low-Orbit Harness", "harness", Path(__file__).parent, assistant=True)

    recent_workspaces = RecentWorkspaces(app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(RecentWorkspaces, "harness", 1, 0, "RecentWorkspaces", recent_workspaces)  # ty: ignore

    auto_delete = AutoDeleteSwitch(app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(AutoDeleteSwitch, "harness", 1, 0, "AutoDeleteSwitch", auto_delete)  # ty: ignore

    defaults = HarnessDefaults(app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(HarnessDefaults, "harness", 1, 0, "Harness", defaults)  # ty: ignore

    hosts = Hosts()
    PySide6.QtQml.qmlRegisterSingletonInstance(Hosts, "harness", 1, 0, "Hosts", hosts)  # ty: ignore

    diff_apps = DiffApps(app.settings)
    PySide6.QtQml.qmlRegisterSingletonInstance(DiffApps, "harness", 1, 0, "DiffApps", diff_apps)  # ty: ignore

    # A folder reopens the saved sessions its tabs had when the harness last quit, if they can still be read, or else
    # opens a new one.
    targets = []
    if workspace is not None:
        saved = recent_workspaces.get_workspace(workspace).sessions
        kept = harness.recent_workspaces.find_reopened(workspace)
        targets = [target for target in kept if saved.load(Path(target.toLocalFile())) is not None] or [folder]
    # A continued or resumed session opens alone, and so does a new one for a prompt. --resume with no words, or with
    # words that match several sessions, opens a new session and shows the list to pick from.
    resumed, picking = find_resumed()
    if picking is not None and given.prompt is not None:
        parser.error("a prompt needs one session to resume, not a pick of them")
    if resumed is not None:
        targets = [resumed]
    elif picking is not None or given.prompt is not None:
        targets = [folder]
    starting = {target.toString() for target in targets}

    exit_code = app.run(
        open_session,
        harness.tab.METACOMMANDS,
        targets=targets,  # ty: ignore
        popup_keys={"toggle_sessions": ("Toggle sessions", "Ctrl+O", "sessions")},
        session_keys={"send_now": ("Send now", "Ctrl+Return", "send_waiting")},
        popup_files={"btw": "BtwPopup.qml"},
    )

    # Remembers the saved sessions open in tabs, by folder, to reopen next time. Subagents' transcripts aren't kept.
    tabs = {}
    for session in app.tabs.sessions:
        if isinstance(session, HarnessTab) and session.target.isLocalFile():
            tabs.setdefault(session.key, []).append(session.target.toLocalFile())
    recent_workspaces.keep_tabs(tabs)

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
