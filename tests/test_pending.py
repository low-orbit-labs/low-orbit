import dataclasses
import os
import pathlib
import re
import subprocess
import time

import pytest

import harness.bubblewrap
import harness.pending_changes
import harness.sandbox
import shell.shell


@pytest.fixture
def policy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    workspace = home / "project"
    (workspace / ".git" / "hooks").mkdir(parents=True)
    (workspace / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (workspace / "a.txt").write_text("one\ntwo\n")
    (workspace / "gone.txt").write_text("bye\n")
    (workspace / "dir").mkdir()
    (workspace / "dir" / "old.txt").write_text("old\n")
    return harness.sandbox.SandboxPolicy(
        workspace=workspace,
        home=home,
        system=[*harness.sandbox.SYSTEM, str(shell.shell.INTEGRATION), *harness.sandbox.find_resolver()],
        read=[],
        write=[],
        hidden=[home / entry for entry in harness.sandbox.HIDDEN],
        protected=[workspace / entry for entry in harness.sandbox.PROTECTED],
        unset=[],
        replaced={home / ".cache": tmp_path / "cache"},
    )


needs_pending = pytest.mark.skipif(
    harness.bubblewrap.find_sandbox_problem() is not None
    or not harness.bubblewrap.can_layer(
        pathlib.Path("/tmp"), pathlib.Path.home() / ".local" / "share" / "low-orbit" / "harness"
    ),
    reason="bubblewrap can't mount a layer here",
)


# Runs script in zsh over a fresh layer, as the harness runs a command. Returns what it printed, without the shell
# integration's marks, and the layered policy, which pending.apply_layer takes.
def run(pending, policy, script, saves=True):
    layered = pending.make_policy(policy, saves)
    environment = os.environ | {"HOME": str(policy.home), "ZDOTDIR": str(shell.shell.INTEGRATION)}
    command = harness.bubblewrap.build_command(layered, ["zsh", "-i"])
    result = subprocess.run(
        command, check=False, input=script, capture_output=True, text=True, env=environment, timeout=30
    )
    return re.sub(r"\x1b\][^\x07]*\x07", "", result.stdout), layered


@needs_pending
def test_commands_change_the_workspace_once_applied(policy):
    pending = harness.pending_changes.PendingChanges(policy.home.parent / "pending")
    started = time.time_ns()
    script = (
        "sed -i s/two/2/ a.txt; echo new > b.txt; rm gone.txt; mkdir -p __pycache__ && echo x > __pycache__/c.pyc; "
        "printf 'bin\\0' > data.bin; chmod +x b.txt; cat a.txt\n"
    )
    output, layered = run(pending, policy, script)
    assert output == "one\n2\n"
    # Nothing has changed in the workspace yet.
    assert (policy.workspace / "a.txt").read_text() == "one\ntwo\n"
    assert not (policy.workspace / "b.txt").exists()
    changed, refused = pending.apply_layer(layered, started)
    assert refused == {}
    assert changed == {"a.txt": ("one\ntwo\n", "one\n2\n"), "b.txt": (None, "new\n"), "gone.txt": ("bye\n", None)}
    assert (policy.workspace / "a.txt").read_text() == "one\n2\n"
    assert os.access(policy.workspace / "b.txt", os.X_OK)
    assert not (policy.workspace / "gone.txt").exists()
    # Generated files and files that aren't text are applied but not counted as changed.
    assert (policy.workspace / "__pycache__" / "c.pyc").read_text() == "x\n"
    assert (policy.workspace / "data.bin").read_bytes() == b"bin\0"
    # The layer is gone once it's applied.
    assert not layered.layer[0].parent.exists()


@needs_pending
def test_a_folder_deleted_and_made_again(policy):
    pending = harness.pending_changes.PendingChanges(policy.home.parent / "pending")
    started = time.time_ns()
    _, layered = run(pending, policy, "rm -rf dir && mkdir dir && echo new > dir/new.txt\n")
    changed, _ = pending.apply_layer(layered, started)
    assert changed == {"dir/old.txt": ("old\n", None), "dir/new.txt": (None, "new\n")}
    assert sorted(os.listdir(policy.workspace / "dir")) == ["new.txt"]


@needs_pending
def test_a_file_changed_meanwhile_keeps_that_change(policy):
    pending = harness.pending_changes.PendingChanges(policy.home.parent / "pending")
    started = time.time_ns()
    _, layered = run(pending, policy, "echo command > a.txt; echo command > b.txt\n")
    # Another session changes it while the command runs.
    (policy.workspace / "a.txt").write_text("another session\n")
    changed, refused = pending.apply_layer(layered, started)
    assert refused == {"a.txt": "it changed while the command ran"}
    assert changed == {"b.txt": (None, "command\n")}
    assert (policy.workspace / "a.txt").read_text() == "another session\n"


@needs_pending
def test_git_is_read_only(policy):
    pending = harness.pending_changes.PendingChanges(policy.home.parent / "pending")
    _, layered = run(pending, policy, "echo other > .git/HEAD; echo hook > .git/hooks/pre-commit\n")
    assert pending.apply_layer(layered, time.time_ns()) == ({}, {})
    assert (policy.workspace / ".git" / "HEAD").read_text() == "ref: refs/heads/main\n"
    assert not (policy.workspace / ".git" / "hooks" / "pre-commit").exists()


# A repository made by a command, like a clone, is kept, except for what could make git run programs, because the
# terminal's status bar runs git in the current folder. An existing repository stays as it is.
@needs_pending
def test_a_new_repository_is_kept_without_what_runs_programs(policy, tmp_path):
    pending = harness.pending_changes.PendingChanges(policy.home.parent / "pending")
    marker = tmp_path / "ran"
    script = (
        "git init -q lib && git -C lib remote add origin https://example.com/lib.git && echo code > lib/main.py && "
        f"git -C lib config core.fsmonitor 'touch {marker}' && echo hook > lib/.git/hooks/pre-commit && "
        "echo /elsewhere > lib/.git/commondir && mkdir linked && echo 'gitdir: /elsewhere' > linked/.git\n"
    )
    _, layered = run(pending, policy, script)
    changed, refused = pending.apply_layer(layered, time.time_ns())
    assert changed == {"lib/main.py": (None, "code\n")}
    assert refused == {
        "lib/.git/commondir": "it would lead git to another folder's settings",
        "linked/.git": "it's kept read-only",
    }
    git = policy.workspace / "lib" / ".git"
    assert (git / "HEAD").exists() and (git / "objects").is_dir()
    assert not (git / "hooks").exists()
    config = (git / "config").read_text()
    assert "fsmonitor" not in config and "https://example.com/lib.git" in config
    # git still works there, and runs nothing.
    environment = os.environ | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    url = subprocess.run(
        ["git", "-C", str(git.parent), "remote", "get-url", "origin"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    ).stdout
    subprocess.run(["git", "-C", str(git.parent), "status"], check=True, capture_output=True, env=environment)
    assert url == "https://example.com/lib.git\n" and not marker.exists()


@needs_pending
def test_the_folder_and_variables_carry_over(policy, monkeypatch):
    monkeypatch.setenv("LOW_ORBIT_TEST_GONE", "here")
    pending = harness.pending_changes.PendingChanges(policy.home.parent / "pending")
    _, layered = run(pending, policy, "cd dir; export FOO='a b'; unset LOW_ORBIT_TEST_GONE; echo kept > /tmp/kept\n")
    pending.apply_layer(layered, time.time_ns())
    # A command that doesn't save its state, like a background one, starts from the saved state but leaves it as it was.
    _, layered = run(pending, policy, "cd ..; export FOO=background\n", saves=False)
    pending.apply_layer(layered, time.time_ns())
    output, layered = run(pending, policy, 'pwd; echo "$FOO|${LOW_ORBIT_TEST_GONE-unset}"; cat /tmp/kept\n')
    assert output.splitlines() == [str(policy.workspace / "dir"), "a b|unset", "kept"]
    pending.apply_layer(layered, time.time_ns())
    # The state is kept in the session's pending folder, so a reopened session carries on from it. Each command's
    # layer is gone once applied.
    again = harness.pending_changes.PendingChanges(pending.root)
    output, layered = run(again, policy, 'pwd; echo "$FOO"; cat /tmp/kept\n')
    assert output.splitlines() == [str(policy.workspace / "dir"), "a b", "kept"]
    again.apply_layer(layered, time.time_ns())
    assert sorted(path.name for path in pending.root.iterdir()) == ["state", "tmp"]


# In Dangerous mode a command reaches everything and writes git's files directly, but it writes the rest of the
# workspace only through its layer.
@needs_pending
def test_unconfined_commands_have_a_layer_only(policy, monkeypatch):
    monkeypatch.setenv("LOW_ORBIT_TEST_TOKEN", "secret")
    policy = dataclasses.replace(policy, unset=["LOW_ORBIT_TEST_TOKEN"])
    open_policy = harness.sandbox.unconfine(policy)
    outside = policy.home / "notes.txt"
    pending = harness.pending_changes.PendingChanges(policy.home.parent / "pending")
    # The secret is unset, with the sandbox on or off.
    output, layered = run(pending, policy, 'echo "token=$LOW_ORBIT_TEST_TOKEN"\n')
    assert output == "token=\n"
    pending.apply_layer(layered, time.time_ns())
    started = time.time_ns()
    script = f'echo "token=$LOW_ORBIT_TEST_TOKEN"; echo reached > {outside}; echo b > a.txt; echo other > .git/HEAD\n'
    output, layered = run(pending, open_policy, script)
    assert output == "token=\n"
    assert outside.read_text() == "reached\n"
    assert (policy.workspace / ".git" / "HEAD").read_text() == "other\n"
    assert (policy.workspace / "a.txt").read_text() == "one\ntwo\n"
    assert pending.apply_layer(layered, started) == ({"a.txt": ("one\ntwo\n", "b\n")}, {})
