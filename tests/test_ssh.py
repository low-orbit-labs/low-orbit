from pathlib import Path, PurePosixPath
from PySide6.QtCore import QUrl
from fakes import BackendAccounts, Fonts, Settings, Theme
from harness.hosts import Hosts
from harness.recent_workspaces import RecentWorkspaces
from harness.tab import HarnessTab
from harness.workspace_files import Missing, RemoteFiles, ToolError, WorkspaceFiles
from shell.ssh import SshHost

import os
import subprocess

import pytest

import fakes
import harness.prompts
import harness.sandbox
import shell.ssh

# Stands in for ssh. It runs the remote command with sh, in a home folder of its own and without this machine's zsh
# setup, as a login on another machine would. The shared login's commands do nothing, except that its check fails for
# the destination in FAKE_ENDED.
FAKE_SSH = """#!/bin/sh
for last; do :; done
for argument; do
    case $argument in
    -Ocheck) [ "$last" != "$FAKE_ENDED" ]; exit ;;
    -fN) exit 0 ;;
    esac
done
unset ZDOTDIR LOW_ORBIT_ZDOTDIR
[ -n "$FAKE_PATH" ] && PATH=$FAKE_PATH:$PATH
HOME=$FAKE_HOME
export HOME
cd "$HOME" || exit 255
exec /bin/sh -c "$last"
"""


@pytest.fixture
def host(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "ssh").write_text(FAKE_SSH)
    (folder / "ssh").chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".zshrc").write_text("")
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_HOME", str(home))
    monkeypatch.setattr(shell.ssh, "SOCKETS_FOLDER", tmp_path / "sockets")
    return SshHost(["-p", "2222", "me@box"])


def test_targets_name_a_folder_and_how_to_reach_it():
    target = shell.ssh.make_target(["-p", "2222", "me@box"], "/home/me/my project")
    passed = QUrl(target).toString(QUrl.ComponentFormattingOption.FullyEncoded)
    assert shell.ssh.parse_target(passed) == (["-p", "2222", "me@box"], PurePosixPath("/home/me/my project"))
    assert shell.ssh.parse_target("/home/me") is None


def test_the_file_tools_work_on_the_host(tmp_path, host):
    workspace = tmp_path / "project"
    (workspace / ".git").mkdir(parents=True)
    (workspace / "node_modules").mkdir()
    (workspace / "node_modules" / "skipped.js").write_text("")
    (workspace / "server.pem").write_text("KEY=1")
    (tmp_path / "outside.txt").write_text("outside")
    (workspace / "out").symlink_to(tmp_path)
    real = host.connect(workspace)
    assert real == PurePosixPath(workspace.resolve())
    files = RemoteFiles(harness.sandbox.make_remote_policy(real, host.home), host)

    files.write("a/b.txt", "hi")
    assert (workspace / "a" / "b.txt").read_text() == "hi"
    assert files.read_text("a/b.txt") == "hi"
    assert files.get_kind("a") == ("folder", 0) and files.get_kind("a/b.txt") == ("file", 2)
    files.write("data.bin", b"\0\1\2")
    assert files.read_data("data.bin") == b"\0\1\2"
    assert files.read_data("missing.txt") is None
    with pytest.raises(Missing):
        files.get_kind("missing.txt")
    local = WorkspaceFiles(harness.sandbox.make_policy(workspace))
    assert list(files.walk()) == list(local.walk()) == ["data.bin", "a/b.txt"]
    for path, said in (("../outside.txt", "outside"), ("out/outside.txt", "outside"), ("server.pem", "secrets")):
        with pytest.raises(ToolError, match=said):
            files.read_text(path)
    with pytest.raises(ToolError, match="read-only"):
        files.write(".git/config", "changed")
    files.delete("a/b.txt")
    assert not (workspace / "a" / "b.txt").exists()


def test_instructions_come_from_the_host(tmp_path, host):
    repository = tmp_path / "repository"
    workspace = repository / "project"
    workspace.mkdir(parents=True)
    (repository / ".git").mkdir()
    (repository / "AGENTS.md").write_text("Use tabs.")
    (workspace / "CLAUDE.md").write_text("Be brief.")
    host.connect(workspace)
    told = harness.prompts.build_instructions(Path(workspace), host)
    assert told.index("Use tabs.") < told.index("Be brief.")
    assert f"Instructions from box:{repository}/AGENTS.md" in told


# Runs a harness session on the stand-in host: the agent runs command, then reads where.txt. Returns the session and
# the scripted model, which holds what it was told.
def work_on(qtbot, workspace, host, command, mode=None):
    answers = [
        fakes.make_reply("", fakes.make_call(1, "run", command=command)),
        fakes.make_reply("", fakes.make_call(2, "read_file", path="where.txt")),
        fakes.make_reply("Done."),
    ]
    accounts = BackendAccounts(answers)
    settings = Settings({"harness.permissions": "auto"})
    folder = host.connect(workspace)
    session = HarnessTab(
        RecentWorkspaces(Settings({})),
        folder,
        None,
        settings,
        Theme(),
        Fonts(),
        accounts,
        host=host,
    )
    if mode is not None:
        session.set_permissions(mode)
    with qtbot.waitSignal(session.response_finished, timeout=30000):
        session.send_input("Where are you?")
    session.close()
    return session, accounts.picked_backend


def test_the_harness_works_on_a_host_that_cant_sandbox(qtbot, places, host, tmp_path, monkeypatch):
    failing = tmp_path / "failing"
    failing.mkdir()
    (failing / "bwrap").write_text("#!/bin/sh\necho 'bwrap: No permissions to create a new namespace' >&2\nexit 1\n")
    (failing / "bwrap").chmod(0o755)
    monkeypatch.setenv("FAKE_PATH", str(failing))
    (tmp_path / "home" / "secret.txt").write_text("reached")
    session, _ = work_on(qtbot, places, host, "pwd > where.txt; cat ~/secret.txt >> where.txt", "dangerous")
    assert session._commands.problem == (
        "bubblewrap couldn't start on box, so commands can't be sandboxed: No permissions to create a new namespace"
    )
    assert (places / "where.txt").read_text().split() == [str(places.resolve()), "reached"]


def test_a_password_is_given_to_ssh_once(host):
    program, secret = shell.ssh.build_login(["me@box"], "it's secret")
    assert "SSH_ASKPASS_REQUIRE=force" in program and "-oNumberOfPasswordPrompts=1" in program
    assert "it's secret" not in " ".join(program) and Path(secret).stat().st_mode & 0o777 == 0o600
    askpass = shell.ssh.SOCKETS_FOLDER / "askpass"
    given = subprocess.run([askpass, "Password:"], env={"LOW_ORBIT_PASSWORD": secret}, capture_output=True, check=False)
    assert given.stdout == b"it's secret" and not Path(secret).exists()
    # Without a password, ssh never prompts: it logs in with keys or not at all.
    program, secret = shell.ssh.build_login(["me@box"])
    assert secret is None and "-oBatchMode=yes" in program


def test_the_login_box_gives_ssh_its_arguments():
    assert shell.ssh.build_arguments("me", "box") == ["me@box"]
    assert shell.ssh.build_arguments(" ", "box:2222") == ["-p", "2222", "box"]
    assert shell.ssh.build_arguments("me", "fe80::1") == ["me@fe80::1"]
    for user, server in [("me", " "), ("me and you", "box")]:
        with pytest.raises(ValueError):
            shell.ssh.build_arguments(user, server)
    assert shell.ssh.describe_host(["-p", "2222", "box"]) == "box:2222"


def test_connections_last_as_long_as_their_logins(host, monkeypatch):
    shell.ssh.remember(["me@box"])
    shell.ssh.remember(["-p", "2222", "me@gone"])
    monkeypatch.setenv("FAKE_ENDED", "me@gone")
    assert shell.ssh.list_connections() == [["me@box"]]
    # A forgotten connection isn't found again, even once its machine answers.
    monkeypatch.delenv("FAKE_ENDED")
    assert shell.ssh.list_connections() == [["me@box"]]


def test_the_start_page_opens_a_folder_on_a_host(qtbot, tmp_path, host):
    (tmp_path / "home" / "project").mkdir()
    hosts = Hosts()
    with qtbot.waitSignal(hosts.opened, timeout=10000) as opened:
        assert hosts.open("me", "box:2222", "", "project")
    folder = PurePosixPath((tmp_path / "home" / "project").resolve())
    assert shell.ssh.parse_target(opened.args[0]) == (["-p", "2222", "me@box"], folder)
    assert hosts.get_fields(opened.args[0]) == {"user": "me", "server": "box:2222", "folder": str(folder)}
    assert not hosts.open("me", " ", "", "") and hosts.problem == "It needs a server."
