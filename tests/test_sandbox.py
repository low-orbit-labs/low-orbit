from pathlib import Path
from harness.sandbox import SandboxPolicy
from harness.workspace_files import ToolError, WorkspaceFiles

import dataclasses
import os
import subprocess

import pytest

import harness.bubblewrap
import harness.sandbox
import harness.tools
import harness.workspace_files


@pytest.fixture
def places(tmp_path):
    home = tmp_path / "home"
    workspace = home / "project"
    (workspace / ".git" / "hooks").mkdir(parents=True)
    (workspace / ".git" / "config").write_text("[core]\n")
    (workspace / "a.txt").write_text("one\ntwo\nthree\n")
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_ed25519").write_text("secret")
    (home / "notes.txt").write_text("private\n")
    (home / ".cargo" / "bin").mkdir(parents=True)
    (home / ".cargo" / "bin" / "tool").write_text("tool")
    policy = SandboxPolicy(
        workspace=workspace,
        home=home,
        system=harness.sandbox.SYSTEM_FOLDERS + harness.sandbox.find_resolver(),
        read=[home / ".cargo" / "bin"],
        write=[],
        hidden=[home / entry for entry in harness.sandbox.SECRET_PATHS],
        protected=[workspace / entry for entry in harness.sandbox.PROTECTED],
        unset=["LOW_ORBIT_TEST_TOKEN", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"],
        replaced={home / ".cache": tmp_path / "cache"},
    )
    return policy


def make_files(policy):
    return WorkspaceFiles(policy)


def test_files_read_write_and_edit(places):
    tools = make_files(places)
    result = harness.tools.run_tool(tools, "read_file", {"path": "a.txt", "offset": 2, "limit": 1})
    assert result["content"].startswith("     2\ttwo")
    harness.tools.run_tool(tools, "write_file", {"path": "new/deep/b.txt", "content": "hello"})
    assert (places.workspace / "new" / "deep" / "b.txt").read_text() == "hello"
    result = harness.tools.run_tool(tools, "edit_file", {"path": "a.txt", "old_text": "two", "new_text": "2"})
    assert result["changed"] == ("a.txt", "one\ntwo\nthree\n")
    assert (places.workspace / "a.txt").read_text() == "one\n2\nthree\n"
    with pytest.raises(ToolError, match="isn't in"):
        harness.tools.run_tool(tools, "edit_file", {"path": "a.txt", "old_text": "two", "new_text": "2"})


def test_files_are_changed_only_as_they_were_read(places):
    tools = make_files(places)
    edit = {"path": "a.txt", "old_text": "two", "new_text": "2"}
    with pytest.raises(ToolError, match="Read a.txt before"):
        harness.tools.run_tool(tools, "edit_file", edit)
    with pytest.raises(ToolError, match="Read a.txt before"):
        harness.tools.run_tool(tools, "write_file", {"path": "a.txt", "content": "new"})
    assert (places.workspace / "a.txt").read_text() == "one\ntwo\nthree\n"
    harness.tools.run_tool(tools, "read_file", {"path": "./a.txt"})
    (places.workspace / "a.txt").write_text("one\ntwo\nthree\nfour\n")
    with pytest.raises(ToolError, match="changed since you read it"):
        harness.tools.run_tool(tools, "edit_file", edit)
    harness.tools.run_tool(tools, "read_file", {"path": "a.txt"})
    harness.tools.run_tool(tools, "edit_file", edit)
    # A file the agent wrote itself counts as read.
    harness.tools.run_tool(tools, "write_file", {"path": "a.txt", "content": "five\n"})
    harness.tools.run_tool(tools, "write_file", {"path": "new.txt", "content": "made"})
    harness.tools.run_tool(tools, "edit_file", {"path": "new.txt", "old_text": "made", "new_text": "changed"})
    assert (places.workspace / "new.txt").read_text() == "changed"


@pytest.mark.parametrize("path", ["../notes.txt", "/etc/hostname", "link/notes.txt", "outside"])
def test_files_stay_in_the_workspace(places, path):
    (places.workspace / "link").symlink_to(places.home)
    (places.workspace / "outside").symlink_to(places.home / "notes.txt")
    with pytest.raises(ToolError):
        harness.tools.run_tool(make_files(places), "read_file", {"path": path})
    with pytest.raises(ToolError):
        harness.tools.run_tool(make_files(places), "write_file", {"path": path, "content": "changed"})
    assert (places.home / "notes.txt").read_text() == "private\n"


def test_files_never_show_secrets(places):
    # With the home folder as the workspace, its secrets are still hidden.
    policy = SandboxPolicy(**{**vars(places), "workspace": places.home})
    with pytest.raises(ToolError, match="secrets"):
        harness.tools.run_tool(make_files(policy), "read_file", {"path": ".ssh/id_ed25519"})
    listed = harness.tools.run_tool(make_files(policy), "list_files", {"pattern": "**/*"})["content"]
    assert ".ssh" not in listed and "notes.txt" in listed


def test_files_leave_hooks_alone(places):
    with pytest.raises(ToolError, match="outside the sandbox"):
        harness.tools.run_tool(
            make_files(places), "write_file", {"path": ".git/hooks/pre-commit", "content": "rm -rf ~"}
        )
    assert not (places.workspace / ".git" / "hooks" / "pre-commit").exists()
    with pytest.raises(ToolError, match="outside the sandbox"):
        harness.tools.run_tool(
            make_files(places), "write_file", {"path": ".git/config", "content": "[core]\nfsmonitor=x\n"}
        )


def test_files_leave_nested_repositories_alone(places):
    (places.workspace / "vendor" / "lib" / ".git").mkdir(parents=True)
    for path in ["vendor/lib/.git/config", "sub/.git"]:
        with pytest.raises(ToolError, match="outside the sandbox"):
            harness.tools.run_tool(make_files(places), "write_file", {"path": path, "content": "x"})
    assert not (places.workspace / "vendor" / "lib" / ".git" / "config").exists()


# direnv won't load an .envrc until the user allows it, so the agent may write one.
def test_files_can_write_an_envrc(places):
    harness.tools.run_tool(make_files(places), "write_file", {"path": "sub/.envrc", "content": "export A=1\n"})
    assert (places.workspace / "sub" / ".envrc").read_text() == "export A=1\n"


def test_links_and_pipes_dont_get_past_the_checks(places):
    workspace = places.workspace
    os.symlink(".git/config", workspace / "link")
    os.symlink(".git/hooks/pre-commit", workspace / "dangling")
    os.link(workspace / "a.txt", workspace / "same.txt")
    os.mkfifo(workspace / "pipe")
    tools = make_files(places)
    harness.tools.run_tool(tools, "read_file", {"path": "link"})
    with pytest.raises(ToolError, match="is a link"):
        harness.tools.run_tool(tools, "write_file", {"path": "link", "content": "x"})
    assert (workspace / ".git" / "config").read_text() == "[core]\n"
    with pytest.raises(ToolError, match="is a link"):
        harness.tools.run_tool(tools, "write_file", {"path": "dangling", "content": "x"})
    assert not (workspace / ".git" / "hooks" / "pre-commit").exists()
    harness.tools.run_tool(tools, "read_file", {"path": "same.txt"})
    with pytest.raises(ToolError, match="other names"):
        harness.tools.run_tool(tools, "edit_file", {"path": "same.txt", "old_text": "one", "new_text": "1"})
    assert (workspace / "a.txt").read_text() == "one\ntwo\nthree\n"
    with pytest.raises(ToolError, match="isn't a file"):
        harness.tools.run_tool(tools, "read_file", {"path": "pipe"})


def test_files_never_show_secrets_in_the_workspace(places):
    for name in ["server.pem", "id_ed25519", ".env"]:
        (places.workspace / name).write_text(f"{name} holds TOKEN=x\n")
    tools = make_files(places)
    for name in ["server.pem", "id_ed25519"]:
        with pytest.raises(ToolError, match="secrets"):
            harness.tools.run_tool(tools, "read_file", {"path": name})
    with pytest.raises(ToolError, match="secrets"):
        harness.tools.run_tool(tools, "write_file", {"path": "config/server.pem", "content": "TOKEN=y"})
    assert "TOKEN=x" in harness.tools.run_tool(tools, "read_file", {"path": ".env"})["content"]
    found = harness.tools.run_tool(tools, "search_files", {"pattern": "TOKEN"})["content"].splitlines()
    assert [line.split(":")[0] for line in found] == [".env"]
    listed = harness.tools.run_tool(tools, "list_files", {"pattern": "**/*"})["content"].splitlines()
    assert "server.pem" not in listed and ".env" in listed


def test_home_and_above_cant_be_worked_in(tmp_path):
    home = Path.home()
    assert harness.sandbox.find_workspace_problem(home) and harness.sandbox.find_workspace_problem("/")
    assert harness.sandbox.find_workspace_problem(home.parent)
    assert harness.sandbox.find_workspace_problem(tmp_path) is None


def test_outside_mode_reaches_files_outside_but_not_what_runs_code(places):
    tools = make_files(places)
    notes = str(places.home / "notes.txt")
    with pytest.raises(ToolError, match="/confine"):
        harness.tools.run_tool(tools, "read_file", {"path": notes})
    tools.outside = True
    assert "private" in harness.tools.run_tool(tools, "read_file", {"path": notes})["content"]
    harness.tools.run_tool(tools, "write_file", {"path": notes, "content": "changed"})
    assert (places.home / "notes.txt").read_text() == "changed"
    for path in [".zshrc", ".config/autostart/x.desktop", ".cargo/bin/tool", "other/.git/config"]:
        with pytest.raises(ToolError, match="read-only"):
            harness.tools.run_tool(tools, "write_file", {"path": str(places.home / path), "content": "x"})
    with pytest.raises(ToolError, match="read-only"):
        harness.tools.run_tool(
            tools, "write_file", {"path": str(harness.sandbox.APP_FOLDERS[0] / "made.txt"), "content": "x"}
        )
    for path in [str(places.home / ".ssh" / "id_ed25519"), "/proc/self/environ"]:
        with pytest.raises(ToolError, match="secrets"):
            harness.tools.run_tool(tools, "read_file", {"path": path})
    # direnv's setup and its list of allowed files are hidden like secrets.
    for path in [".local/share/direnv/allow/x", ".config/direnv/direnv.toml", ".direnvrc"]:
        with pytest.raises(ToolError, match="secrets"):
            harness.tools.run_tool(tools, "write_file", {"path": str(places.home / path), "content": "x"})


def test_edits_keep_bytes_that_arent_utf8(places):
    workspace = places.workspace
    original = b"caf\xe9 au lait\nthe end\n"
    (workspace / "latin.txt").write_bytes(original)
    tools = make_files(places)
    assert "caf\ufffd au lait" in harness.tools.run_tool(tools, "read_file", {"path": "latin.txt"})["content"]
    result = harness.tools.run_tool(
        tools, "edit_file", {"path": "latin.txt", "old_text": "the end", "new_text": "THE END"}
    )
    assert (workspace / "latin.txt").read_bytes() == b"caf\xe9 au lait\nTHE END\n"
    assert (
        result["changed"] == ("latin.txt", harness.workspace_files.encode_for_changes(original))
        and "data" in result["changed"][1]
    )
    assert "\ufffd" in result["diff"] and "\udce9" not in result["diff"]
    # A replacement character in an edit stands for the bytes it was shown for, and those bytes are kept.
    edit = {"path": "latin.txt", "old_text": "caf\ufffd au", "new_text": "caf\ufffd AU"}
    harness.tools.run_tool(tools, "edit_file", edit)
    assert (workspace / "latin.txt").read_bytes() == b"caf\xe9 AU lait\nTHE END\n"


def test_replace_changes_only_files_that_arent_text(places):
    workspace = places.workspace
    (workspace / "logo.png").write_bytes(b"\x89PNG\0old")
    (workspace / "new.png").write_bytes(b"\x89PNG\0new")
    tools = make_files(places)
    swap = {"path": "logo.png", "source": "new.png"}
    with pytest.raises(ToolError, match="Read logo.png"):
        harness.tools.run_tool(tools, "replace", swap)
    assert "isn't text" in harness.tools.run_tool(tools, "read_file", {"path": "logo.png"})["content"]
    with pytest.raises(ToolError, match="replace"):
        harness.tools.run_tool(tools, "write_file", {"path": "logo.png", "content": "x"})
    result = harness.tools.run_tool(tools, "replace", swap)
    assert result["changed"] == ("logo.png", {"data": "iVBORwBvbGQ="})
    assert (workspace / "logo.png").read_bytes() == b"\x89PNG\0new"
    with pytest.raises(ToolError, match="is text"):
        harness.tools.run_tool(tools, "replace", {"path": "copy.png", "source": "a.txt"})
    harness.tools.run_tool(tools, "read_file", {"path": "a.txt"})
    with pytest.raises(ToolError, match="is text"):
        harness.tools.run_tool(tools, "replace", {"path": "a.txt", "source": "new.png"})


def test_files_list_and_search(places):
    (places.workspace / "src").mkdir()
    (places.workspace / "src" / "main.py").write_text("print('two')\n")
    tools = make_files(places)
    assert harness.tools.run_tool(tools, "list_files", {"pattern": "**/*.py"})["content"] == "src/main.py"
    found = harness.tools.run_tool(tools, "search_files", {"pattern": "two"})["content"].splitlines()
    assert found == ["a.txt:2:two", "src/main.py:1:print('two')"]


needs_bubblewrap = pytest.mark.skipif(
    harness.bubblewrap.find_sandbox_problem() is not None, reason="bubblewrap can't run here"
)


def run_sandboxed(policy, script):
    environment = os.environ | {"LOW_ORBIT_TEST_TOKEN": "secret", "HOME": str(policy.home)}
    command = harness.bubblewrap.build_command(policy, ["sh", "-c", script])
    return subprocess.run(command, check=False, capture_output=True, text=True, env=environment, timeout=30)


@needs_bubblewrap
def test_commands_never_read_secrets(places, tmp_path):
    workspace = places.workspace
    (workspace / "server.pem").write_text("KEY\n")
    (workspace / ".env").write_text("TOKEN=x\n")

    def run(policy, script):
        environment = os.environ | {"LOW_ORBIT_TEST_TOKEN": "secret", "HOME": str(policy.home)}
        command = harness.sandbox.build_command(policy, ["sh", "-c", script])
        return subprocess.run(command, check=False, capture_output=True, text=True, env=environment, timeout=30)

    assert run(places, "cat server.pem; echo -; cat .env").stdout == "-\nTOKEN=x\n"
    # With the sandbox off, the workspace's secrets are still hidden, and so are the home folder's. So is direnv's list
    # of allowed files, which a command can't add to.
    if not harness.bubblewrap.can_layer(workspace, tmp_path / "trial"):
        pytest.skip("bubblewrap can't mount a layer here")
    upper, work = tmp_path / "upper", tmp_path / "work"
    upper.mkdir()
    work.mkdir()
    allowed = places.home / ".local" / "share" / "direnv" / "allow"
    allowed.mkdir(parents=True)
    policy = dataclasses.replace(harness.sandbox.unconfine(places), layer=(upper, work))
    script = f'cat server.pem {places.home}/.ssh/id_ed25519; echo "$LOW_ORBIT_TEST_TOKEN"; cat {places.home}/notes.txt'
    result = run(policy, f"{script}; mkdir -p {allowed} && touch {allowed}/x")
    for path in work.iterdir():
        path.chmod(0o700)
    assert result.stdout.split() == ["private"], result.stderr
    assert not (allowed / "x").exists()


@needs_bubblewrap
def test_commands_work_in_the_workspace(places):
    result = run_sandboxed(places, "pwd; cat a.txt; echo made > made.txt; ls ~/.cargo/bin")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [str(places.workspace), "one", "two", "three", "tool"]
    assert (places.workspace / "made.txt").read_text() == "made\n"


@needs_bubblewrap
@pytest.mark.parametrize(
    "script",
    [
        "cat ~/notes.txt",
        "cat ~/.ssh/id_ed25519",
        "echo hook > .git/hooks/pre-commit",
        "echo '[core]' >> .git/config",
        "ln ~/notes.txt linked",
        'test -n "$LOW_ORBIT_TEST_TOKEN"',
        "test -S /run/user/$(id -u)/bus",
    ],
)
def test_commands_cant_get_out(places, script):
    assert run_sandboxed(places, script).returncode != 0
    assert (places.home / "notes.txt").read_text() == "private\n"
    assert not (places.workspace / ".git" / "hooks" / "pre-commit").exists()


# The sandbox's home folder is temporary, so what a command writes there is gone afterwards.
@needs_bubblewrap
def test_commands_change_nothing_outside(places):
    assert run_sandboxed(places, "echo changed > ~/notes.txt; cat ~/notes.txt").stdout == "changed\n"
    assert (places.home / "notes.txt").read_text() == "private\n"


# A command in the scratchpad reads the workspace, but writes only the scratchpad, even with the sandbox off.
@needs_bubblewrap
@pytest.mark.parametrize(
    "script",
    [
        "echo changed > {workspace}/a.txt",
        "echo made > {workspace}/made.txt",
        "echo cached > ~/.npm/cached",
        "python3 -c 'import socket; socket.create_connection((\"1.1.1.1\", 53), 3)'",
        "kill -0 1 && kill -0 {pid}",
    ],
)
def test_scratch_commands_change_nothing_but_the_scratchpad(places, tmp_path, script):
    (tmp_path / "scratch").mkdir()
    (places.home / ".npm").mkdir()
    places = dataclasses.replace(places, scratch=tmp_path / "scratch", write=[places.home / ".npm"])
    policy = harness.sandbox.confine_to_scratch(harness.sandbox.unconfine(places))
    result = run_sandboxed(policy, f"pwd; cat {places.workspace}/a.txt; echo kept > kept")
    assert result.stdout.splitlines() == [str(places.scratch), "one", "two", "three"], result.stderr
    assert (places.scratch / "kept").read_text() == "kept\n"
    assert run_sandboxed(policy, script.format(workspace=places.workspace, pid=os.getpid())).returncode != 0
    assert (places.workspace / "a.txt").read_text() == "one\ntwo\nthree\n"
    assert not (places.workspace / "made.txt").exists() and not (places.home / ".npm" / "cached").exists()


def test_files_reach_the_scratchpad(places, tmp_path):
    scratch = tmp_path / "scratch"
    with pytest.raises(ToolError, match="outside the workspace"):
        harness.tools.run_tool(make_files(places), "write_file", {"path": f"{scratch}/notes.txt", "content": "made"})
    scratch.mkdir()
    tools = make_files(dataclasses.replace(places, scratch=scratch))
    harness.tools.run_tool(tools, "write_file", {"path": f"{scratch}/deep/notes.txt", "content": "made"})
    assert (scratch / "deep" / "notes.txt").read_text() == "made"
    listed = harness.tools.run_tool(tools, "list_files", {"pattern": "**/*.txt", "path": str(scratch)})["content"]
    assert listed == f"{scratch}/deep/notes.txt"
    # A link in the scratchpad can't be followed out of it.
    (scratch / "link").symlink_to(places.workspace)
    with pytest.raises(ToolError, match="leads outside"):
        harness.tools.run_tool(tools, "read_file", {"path": f"{scratch}/link/a.txt"})


# Commands, including those in the scratchpad, and the file tools can write the artifacts, though they sit among the
# app's files, which are otherwise read-only.
@needs_bubblewrap
def test_commands_and_files_reach_the_artifacts(places, tmp_path):
    artifacts = places.home / ".local" / "share" / "low-orbit" / "harness" / "artifacts"
    artifacts.mkdir(parents=True)
    (tmp_path / "scratch").mkdir()
    places = dataclasses.replace(places, scratch=tmp_path / "scratch", artifacts=artifacts)
    for number, policy in enumerate([places, harness.sandbox.confine_to_scratch(harness.sandbox.unconfine(places))]):
        result = run_sandboxed(policy, f"echo made > {artifacts}/{number}.svg")
        assert result.returncode == 0, result.stderr
        assert (artifacts / f"{number}.svg").read_text() == "made\n"
    harness.tools.run_tool(make_files(places), "write_file", {"path": f"{artifacts}/page.html", "content": "made"})
    assert (artifacts / "page.html").read_text() == "made"


@needs_bubblewrap
def test_commands_dont_see_secrets_in_the_workspace(places):
    policy = SandboxPolicy(**{**vars(places), "workspace": places.home})
    result = run_sandboxed(policy, "cat ~/notes.txt; ls -A ~/.ssh | wc -l")
    assert result.stdout.split() == ["private", "0"]


def test_policy_drops_secret_variables(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "key")
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("LANG", "C.UTF-8")
    policy = harness.sandbox.make_policy(tmp_path)
    assert {"OPENAI_API_KEY", "GITHUB_TOKEN"} <= set(policy.unset)
    assert "LANG" not in policy.unset
    assert policy.workspace == Path(tmp_path).resolve()
