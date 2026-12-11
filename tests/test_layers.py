import dataclasses
import os
import pathlib
import re
import subprocess
import time

import pytest

import harness.bubblewrap
import harness.layers
import harness.sandbox
import shell.shell


@pytest.fixture
def policy(tmp_path, monkeypatch):
    monkeypatch.setattr(harness.layers, "ROOT", tmp_path / "layers")
    home = tmp_path / "home"
    workspace = home / "project"
    (workspace / ".git" / "hooks").mkdir(parents=True)
    (workspace / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (workspace / "a.txt").write_text("one\ntwo\n")
    (workspace / "gone.txt").write_text("bye\n")
    (workspace / "dir").mkdir()
    (workspace / "dir" / "old.txt").write_text("old\n")
    return harness.sandbox.Policy(
        workspace=workspace,
        home=home,
        system=[*harness.sandbox.SYSTEM, str(shell.shell.INTEGRATION), *harness.sandbox.resolver()],
        read=[],
        write=[],
        hidden=[home / entry for entry in harness.sandbox.HIDDEN],
        protected=[workspace / entry for entry in harness.sandbox.PROTECTED],
        unset=[],
        replaced={home / ".cache": tmp_path / "cache"},
    )


needs_layers = pytest.mark.skipif(
    harness.bubblewrap.available() is not None
    or not harness.bubblewrap.layers(pathlib.Path("/tmp"), pathlib.Path.home() / ".cache" / "low-orbit" / "layers"),
    reason="bubblewrap can't mount a layer here",
)


# Runs script in zsh over a fresh layer, as the harness runs a command, and gives what it printed, without the shell
# integration's marks, and the policy it was run under, which applying its layer takes.
def run(layers, policy, script, saves=True):
    layered = layers.policy(policy, saves)
    environment = os.environ | {"HOME": str(policy.home), "ZDOTDIR": str(shell.shell.INTEGRATION)}
    command = harness.bubblewrap.command(layered, ["zsh", "-i"])
    result = subprocess.run(
        command, check=False, input=script, capture_output=True, text=True, env=environment, timeout=30
    )
    return re.sub(r"\x1b\][^\x07]*\x07", "", result.stdout), layered


@needs_layers
def test_commands_change_the_workspace_once_applied(policy):
    layers = harness.layers.Layers()
    started = time.time_ns()
    script = (
        "sed -i s/two/2/ a.txt; echo new > b.txt; rm gone.txt; mkdir -p __pycache__ && echo x > __pycache__/c.pyc; "
        "printf 'bin\\0' > data.bin; chmod +x b.txt; cat a.txt\n"
    )
    output, layered = run(layers, policy, script)
    assert output == "one\n2\n"
    # Nothing has changed in the workspace yet.
    assert (policy.workspace / "a.txt").read_text() == "one\ntwo\n"
    assert not (policy.workspace / "b.txt").exists()
    changed, refused = layers.apply(layered, started)
    assert refused == {}
    assert changed == {"a.txt": ("one\ntwo\n", "one\n2\n"), "b.txt": (None, "new\n"), "gone.txt": ("bye\n", None)}
    assert (policy.workspace / "a.txt").read_text() == "one\n2\n"
    assert os.access(policy.workspace / "b.txt", os.X_OK)
    assert not (policy.workspace / "gone.txt").exists()
    # What tools make, and what isn't text, is applied but not counted as changed.
    assert (policy.workspace / "__pycache__" / "c.pyc").read_text() == "x\n"
    assert (policy.workspace / "data.bin").read_bytes() == b"bin\0"
    # The layer is gone once it's applied.
    assert not layered.layer[0].parent.exists()
    layers.close()


@needs_layers
def test_a_folder_deleted_and_made_again(policy):
    layers = harness.layers.Layers()
    started = time.time_ns()
    _, layered = run(layers, policy, "rm -rf dir && mkdir dir && echo new > dir/new.txt\n")
    changed, _ = layers.apply(layered, started)
    assert changed == {"dir/old.txt": ("old\n", None), "dir/new.txt": (None, "new\n")}
    assert sorted(os.listdir(policy.workspace / "dir")) == ["new.txt"]
    layers.close()


@needs_layers
def test_a_file_changed_meanwhile_keeps_that_change(policy):
    layers = harness.layers.Layers()
    started = time.time_ns()
    _, layered = run(layers, policy, "echo command > a.txt; echo command > b.txt\n")
    # Another session changes it while the command runs.
    (policy.workspace / "a.txt").write_text("another session\n")
    changed, refused = layers.apply(layered, started)
    assert refused == {"a.txt": "it changed while the command ran"}
    assert changed == {"b.txt": (None, "command\n")}
    assert (policy.workspace / "a.txt").read_text() == "another session\n"
    layers.close()


@needs_layers
def test_git_is_read_only(policy):
    layers = harness.layers.Layers()
    _, layered = run(layers, policy, "echo other > .git/HEAD; echo hook > .git/hooks/pre-commit\n")
    assert layers.apply(layered, time.time_ns()) == ({}, {})
    assert (policy.workspace / ".git" / "HEAD").read_text() == "ref: refs/heads/main\n"
    assert not (policy.workspace / ".git" / "hooks" / "pre-commit").exists()
    layers.close()


# A repository a command makes, as by cloning one, is kept, but for what could make git run programs, as the terminal's
# status bar runs git in the folder you're in; an existing one stays as it is.
@needs_layers
def test_a_new_repository_is_kept_without_what_runs_programs(policy, tmp_path):
    layers = harness.layers.Layers()
    marker = tmp_path / "ran"
    script = (
        "git init -q lib && git -C lib remote add origin https://example.com/lib.git && echo code > lib/main.py && "
        f"git -C lib config core.fsmonitor 'touch {marker}' && echo hook > lib/.git/hooks/pre-commit && "
        "echo /elsewhere > lib/.git/commondir && mkdir linked && echo 'gitdir: /elsewhere' > linked/.git\n"
    )
    _, layered = run(layers, policy, script)
    changed, refused = layers.apply(layered, time.time_ns())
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
    layers.close()


@needs_layers
def test_the_folder_and_variables_carry_over(policy, monkeypatch):
    monkeypatch.setenv("LOW_ORBIT_TEST_GONE", "here")
    layers = harness.layers.Layers()
    _, layered = run(layers, policy, "cd dir; export FOO='a b'; unset LOW_ORBIT_TEST_GONE; echo kept > /tmp/kept\n")
    layers.apply(layered, time.time_ns())
    # One that doesn't save its state, as in the background, starts from it, but leaves it as it was.
    _, layered = run(layers, policy, "cd ..; export FOO=background\n", saves=False)
    layers.apply(layered, time.time_ns())
    output, layered = run(layers, policy, 'pwd; echo "$FOO|${LOW_ORBIT_TEST_GONE-unset}"; cat /tmp/kept\n')
    assert output.splitlines() == [str(policy.workspace / "dir"), "a b|unset", "kept"]
    layers.apply(layered, time.time_ns())
    folder = layers._folder
    layers.close()
    assert not folder.exists()


# In Dangerous mode, it reaches everything, and git's files are written as they are, but the workspace only through its
# layer.
@needs_layers
def test_unconfined_commands_have_a_layer_only(policy, monkeypatch):
    monkeypatch.setenv("LOW_ORBIT_TEST_TOKEN", "secret")
    policy = dataclasses.replace(policy, unset=["LOW_ORBIT_TEST_TOKEN"])
    open_policy = harness.sandbox.unconfined(policy)
    outside = policy.home / "notes.txt"
    layers = harness.layers.Layers()
    # The secret is unset, with the sandbox on or off.
    output, layered = run(layers, policy, 'echo "token=$LOW_ORBIT_TEST_TOKEN"\n')
    assert output == "token=\n"
    layers.apply(layered, time.time_ns())
    started = time.time_ns()
    script = f'echo "token=$LOW_ORBIT_TEST_TOKEN"; echo reached > {outside}; echo b > a.txt; echo other > .git/HEAD\n'
    output, layered = run(layers, open_policy, script)
    assert output == "token=\n"
    assert outside.read_text() == "reached\n"
    assert (policy.workspace / ".git" / "HEAD").read_text() == "other\n"
    assert (policy.workspace / "a.txt").read_text() == "one\ntwo\n"
    assert layers.apply(layered, started) == ({"a.txt": ("one\ntwo\n", "b\n")}, {})
    layers.close()
