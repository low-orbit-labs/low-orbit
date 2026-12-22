from types import SimpleNamespace
from shell.shell import Shell
from terminal.command_completer import CommandCompleter

import re
import shutil

import pytest

import terminal.command_completer
import terminal.command_highlighter
import terminal.shells

SHELLS = [
    pytest.param(name, marks=pytest.mark.skipif(not shutil.which(name), reason=f"{name} isn't installed"))
    for name in ("bash", "fish")
]


# A home with none of the user's own setup, and a folder to complete in.
@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "project" / "src").mkdir(parents=True)
    (home / "project" / "My Documents").mkdir()
    (home / "project" / "src" / "foo.py").write_text("")
    (home / "project" / "src" / "fob.py").write_text("")
    (home / "project" / "My Documents" / "a b.txt").write_text("")
    (home / ".bashrc").write_text("")
    monkeypatch.setenv("HOME", str(home))
    # The system's bashrc adds VTE's own marks when the tests run from a VTE terminal.
    monkeypatch.delenv("VTE_VERSION", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    return home


# What a shell printed, without the escape sequences that style it or name the window, like the title and colors fish
# sets at the start of each command.
def strip_escapes(printed):
    return re.sub(rb"\x1b\][^\x07]*\x07|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[()].", b"", printed)


def run(qtbot, running, command):
    output = []
    running.output.connect(output.append)
    with qtbot.waitSignal(running.command_finished, timeout=10000) as finished:
        running.run(command)
    printed = strip_escapes(b"".join(output))
    return printed.decode(), finished.args[0]


@pytest.mark.parametrize("name", SHELLS)
def test_commands_are_marked_with_their_status_and_folder(qtbot, home, name):
    running = Shell(home, program=shutil.which(name))
    folders = []
    running.moved.connect(folders.append)
    try:
        output, status = run(qtbot, running, "echo one; echo two")
        assert output.replace("\r", "").splitlines()[-2:] == ["one", "two"] and status == 0
        assert run(qtbot, running, "false")[1] == 1
        run(qtbot, running, "cd project")
        qtbot.waitUntil(lambda: folders and folders[-1] == str(home / "project"), timeout=5000)
    finally:
        running.close()


@pytest.mark.parametrize("name", SHELLS)
def test_a_killed_command_stops_its_line(qtbot, home, name):
    running = Shell(home, program=shutil.which(name))
    output = []
    running.output.connect(output.append)
    try:
        with qtbot.waitSignal(running.started, timeout=10000):
            running.run("sleep 5; echo after")
        # The command starts a moment after the shell says so.
        qtbot.wait(300)
        with qtbot.waitSignal(running.command_finished, timeout=5000):
            running.kill()
        assert b"after" not in strip_escapes(b"".join(output))
    finally:
        running.close()


@pytest.mark.parametrize("name", SHELLS)
@pytest.mark.parametrize(
    ("typed", "completed"),
    [
        ("ls sr", "ls src/"),
        ("ls src/f", "ls src/fo"),
        ("ls My", "ls My\\ Documents/"),
        ("ls My\\ Documents/a", "ls My\\ Documents/a\\ b.txt "),
        ('ls "My Documents/a', 'ls "My Documents/a b.txt" '),
    ],
)
def test_tab_completes_files(qtbot, home, name, typed, completed):
    completer = CommandCompleter(home / "project", shutil.which(name), None)
    try:
        completer.on_input_changed(typed, len(typed))
        with qtbot.waitSignal(completer.replace_requested, timeout=10000) as replaced:
            completer.on_tab_pressed()
        assert replaced.args == [completed, len(completed)]
    finally:
        completer.close()


# On Windows the completer asks bash over a connection. That works anywhere, so the test fakes the platform.
@pytest.mark.skipif(not shutil.which("bash"), reason="bash isn't installed")
def test_bash_completes_over_a_connection(qtbot, home, monkeypatch):
    monkeypatch.setattr(terminal.command_completer, "sys", SimpleNamespace(platform="win32"))
    completer = CommandCompleter(home / "project", shutil.which("bash"), None)
    try:
        completer.on_input_changed("ls sr", 5)
        with qtbot.waitSignal(completer.replace_requested, timeout=10000) as replaced:
            completer.on_tab_pressed()
        assert replaced.args == ["ls src/", 7]
        completer.on_input_changed("ls src/fo", 9)
        with qtbot.waitSignal(completer.options_changed, timeout=10000):
            completer.on_tab_pressed()
        assert [option["word"] for option in completer.options] == ["fob.py", "foo.py"]
    finally:
        completer.close()


@pytest.mark.parametrize("name", SHELLS)
def test_tab_lists_the_options_and_picks_one(qtbot, home, name):
    completer = CommandCompleter(home / "project", shutil.which(name), None)
    try:
        completer.on_input_changed("ls src/fo", 9)
        with qtbot.waitSignal(completer.options_changed, timeout=10000):
            completer.on_tab_pressed()
        assert [option["word"] for option in completer.options] == ["fob.py", "foo.py"]
        with qtbot.waitSignal(completer.replace_requested, timeout=10000) as replaced:
            completer.pick(1)
        assert replaced.args[0] == "ls src/foo.py "
    finally:
        completer.close()


@pytest.mark.parametrize("name", ["zsh", *SHELLS])
def test_comments_are_ignored_and_a_command_of_only_them_ends(qtbot, home, name):
    running = Shell(home, program=shutil.which(name))
    try:
        output, status = run(qtbot, running, "echo one # two")
        assert output.replace("\r", "").splitlines()[-1] == "one" and status == 0
        run(qtbot, running, "false")
        output, status = run(qtbot, running, "# only")
        assert output.strip() == "" and status == 0
        assert run(qtbot, running, "echo three")[0].strip() == "three"
    finally:
        running.close()


# zsh expands even the ! of a glob like [!a].
@pytest.mark.parametrize(
    ("name", "expanded"), [("zsh", ["!a]", "!git", "!Next"]), ("bash", ["!git", "!Next"]), ("fish", [])]
)
def test_only_what_the_shell_expands_is_colored_as_history(name, expanded):
    text = 'ls [!a] !git "Done!Next"'
    spans = terminal.command_highlighter.find_spans(
        text, lambda word, plain: None, lambda word: False, terminal.shells.SHELL_KINDS[name]
    )
    assert [text[start:end] for start, end, style in spans if style == "history-expansion"] == expanded
