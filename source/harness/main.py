import argparse
import pathlib
import shlex
import sys

import PySide6.QtCore
import PySide6.QtQml

import gui.app
import harness.diffs
import harness.hosts
import harness.sandbox
import harness.session
import harness.sessions
import harness.subagents
import shell.ssh


def main():
    parser = argparse.ArgumentParser(
        prog="low-orbit-harness", description="An AI agent that works in a folder of your choice."
    )
    parser.add_argument(
        "directory",
        nargs="?",
        type=pathlib.Path,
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
        help="open the session saved in the directory with these words in its name, or pick one, as /resume does",
    )
    parser.add_argument(
        "-m",
        "--model",
        metavar="WORDS",
        help="the model to work with, by its id, its name or words of it, as /model takes",
    )
    parser.add_argument(
        "--mode",
        choices=list(harness.session.MODES),
        help="how much the agent may do without asking (default: the AI page's)",
    )
    parser.add_argument(
        "--add-dir",
        action="append",
        default=[],
        type=pathlib.Path,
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
        help='work on another machine, logged in to with these ssh arguments, like "-p 2222 me@box"; the directory, '
        "an absolute path, is then one there, and commands run there without a sandbox",
    )
    given = parser.parse_args()
    directory = given.directory
    options = (given.last, given.resume, given.model, given.mode, given.add_dir, given.search, given.no_sandbox)
    if directory is None and given.ssh is None and any(option not in (None, False, []) for option in options):
        directory = pathlib.Path.cwd()
    if given.add_dir and given.ssh is not None:
        parser.error("--add-dir works only on this machine")
    for added in given.add_dir:
        if not added.is_dir():
            parser.error(f"{added} is not a directory")
        if problem := harness.sandbox.unusable(added):
            parser.error(problem)
    if given.ssh is not None:
        try:
            arguments = shlex.split(given.ssh)
        except ValueError as error:
            parser.error(f"--ssh: {error}")
        if not arguments or directory is None or not directory.is_absolute():
            parser.error("--ssh needs ssh's arguments and the absolute path of a directory on the machine")
        workspace = shell.ssh.target(arguments, directory)
        folder = PySide6.QtCore.QUrl(workspace)
    else:
        if directory is not None and not directory.is_dir():
            parser.error(f"{directory} is not a directory")
        if directory is not None and (problem := harness.sandbox.unusable(directory)):
            parser.error(problem)
        workspace = None if directory is None else str(directory.resolve())
        folder = None if directory is None else PySide6.QtCore.QUrl.fromLocalFile(workspace)
    # Made first, as it moves sessions saved where they once were, and the tabs kept open with them.
    sessions = harness.sessions.Sessions()
    # The folder opens the saved sessions it had open in tabs when the harness last quit, those that can still be read,
    # or else a new one.
    targets = []
    if workspace is not None:
        kept = harness.sessions.reopened(workspace)
        targets = [target for target in kept if sessions.load(target.toLocalFile()) is not None] or [folder]
    # The session continued or resumed opens alone, as does a new one for a prompt. Resuming with no words, or words
    # that several sessions have, picks one from the list of them, shown in a new one.
    resumed = None
    picking = None
    if given.last or given.resume:
        where = harness.sessions.shown(workspace)
        found = [
            PySide6.QtCore.QUrl(row["target"])
            for row in sessions.find(workspace, given.resume or "")
            if row.get("target")
        ]
        if not found:
            parser.error(
                f"no session saved in {where} has {given.resume!r} in its name"
                if given.resume
                else f"no session is saved in {where} yet"
            )
        if given.last:
            found = [max(found, key=lambda target: pathlib.Path(target.toLocalFile()).stat().st_mtime)]
        if len(found) == 1:
            resumed = found[0]
        else:
            picking = given.resume
    elif given.resume is not None:
        picking = ""
    if picking is not None and given.prompt is not None:
        parser.error("a prompt needs one session to resume, not a pick of them")
    if resumed is not None:
        targets = [resumed]
    elif picking is not None or given.prompt is not None:
        targets = [folder]
    made = {}

    def setup(settings, providers):
        PySide6.QtQml.qmlRegisterSingletonInstance(harness.sessions.Sessions, "harness", 1, 0, "Sessions", sessions)
        defaults = harness.session.Defaults(settings)
        PySide6.QtQml.qmlRegisterSingletonInstance(harness.session.Defaults, "harness", 1, 0, "Harness", defaults)
        hosts = harness.hosts.Hosts()
        PySide6.QtQml.qmlRegisterSingletonInstance(harness.hosts.Hosts, "harness", 1, 0, "Hosts", hosts)
        diff_apps = harness.diffs.DiffApps(settings)
        PySide6.QtQml.qmlRegisterSingletonInstance(harness.diffs.DiffApps, "harness", 1, 0, "DiffApps", diff_apps)
        made.update(settings=settings, sessions=sessions, defaults=defaults, diff_apps=diff_apps, hosts=hosts)

    # A tab opens a folder or a saved session, which may be on another machine. With neither, or a folder that can't be
    # used, there's no session.
    def new_session(target, theme, fonts, providers, parent):
        # A subagent's transcript, while its tab's session has it.
        if target.scheme() == "subagent":
            return harness.subagents.SUBAGENTS.get(target.path())
        sessions = made["sessions"]
        workspace = None
        path = None
        if target.scheme() == "ssh":
            workspace = target.toString(PySide6.QtCore.QUrl.ComponentFormattingOption.FullyEncoded)
        elif target.isLocalFile():
            local = pathlib.Path(target.toLocalFile())
            if local.is_dir():
                workspace = str(local)
            elif (saved := sessions.load(local)) is not None:
                path = local
                workspace = saved["workspace"]
        if workspace is None:
            return None
        settings = made["settings"]
        if (remote := shell.ssh.parse(workspace)) is not None:
            host = shell.ssh.Host(remote[0])
            try:
                folder = host.connect(remote[1])
            except OSError as error:
                print(f"low-orbit-harness: {error}", file=sys.stderr)
                return None
            return harness.session.Session(sessions, folder, path, settings, theme, fonts, providers, parent, host=host)
        folder = pathlib.Path(workspace)
        if not folder.is_dir() or harness.sandbox.unusable(folder):
            return None
        return harness.session.Session(sessions, folder, path, settings, theme, fonts, providers, parent)

    starting = {target.toString() for target in targets}

    # The tabs the harness opens with take the options it was given.
    def opened(target, theme, fonts, providers, parent):
        session = new_session(target, theme, fonts, providers, parent)
        if session is None or target.toString() not in starting:
            return session
        starting.discard(target.toString())
        if given.mode is not None:
            session.set_permissions(given.mode)
        if given.search and not session.search:
            session.command("search", "")
        # Without bubblewrap, its commands run outside a sandbox already.
        if given.no_sandbox and not session.unsandboxed:
            session.command("sandbox", "")
        for added in given.add_dir:
            if not session.command("add-dir", str(added.resolve())):
                print(
                    f"low-orbit-harness: {added} is the directory, in it or holds it, or added already", file=sys.stderr
                )
        waiting = False

        # Once the tab is up, and has the model given, which can be picked only once the providers have listed theirs,
        # the prompt is sent, or the sessions to resume are shown.
        def begin():
            nonlocal waiting
            picked = given.model is None or session.choice.pick(given.model)
            if not picked and any(provider["loading"] and not provider["problem"] for provider in providers.listing):
                if not waiting:
                    providers.changed.connect(begin)
                    waiting = True
                return
            if waiting:
                providers.changed.disconnect(begin)
            if not picked:
                print(f"low-orbit-harness: no model matches {given.model!r}", file=sys.stderr)
            # A prompt isn't sent to a model that wasn't asked for, but left in the input to send.
            if given.prompt is not None and picked:
                session.submit(given.prompt)
            elif given.prompt is not None:
                session.fill.emit(given.prompt)
            if picking is not None:
                session.popup.emit("sessions", picking)

        PySide6.QtCore.QTimer.singleShot(0, begin)
        return session

    # The saved sessions open in its tabs are kept by their folders, a subagent's transcript not among them.
    def quitting(open_sessions):
        tabs = {}
        for session in open_sessions:
            if isinstance(session, harness.session.Session) and session.target.isLocalFile():
                tabs.setdefault(session.key, []).append(session.target.toLocalFile())
        made["sessions"].keep_tabs(tabs)

    return gui.app.run(
        "Low-Orbit Harness",
        "harness",
        pathlib.Path(__file__).parent,
        opened,
        harness.session.COMMANDS,
        targets=targets,
        assistant=True,
        popup_keys={"toggle_sessions": ("Toggle sessions", "Ctrl+O", "sessions")},
        setup=setup,
        quitting=quitting,
    )


if __name__ == "__main__":
    sys.exit(main())
