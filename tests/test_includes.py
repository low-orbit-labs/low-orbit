import base64

import PySide6.QtCore
import PySide6.QtGui
import pytest

import harness.includes
import harness.sandbox
import harness.workspace_files


@pytest.fixture
def files(tmp_path):
    workspace = tmp_path / "project"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "main.py").write_text("print('hi')\n")
    (workspace / "notes file.md").write_text("Notes.")
    (workspace / ".ssh").mkdir()
    (workspace / ".ssh" / "key").write_text("secret")
    policy = harness.sandbox.SandboxPolicy(
        workspace=workspace,
        home=workspace,
        system=[],
        read=[],
        write=[],
        hidden=[workspace / ".ssh"],
        protected=[],
        unset=[],
    )
    return harness.workspace_files.WorkspaceFiles(policy)


def test_collect_reads_files_and_folders(files):
    included, problems = harness.includes.collect_included(files, "See @[src/main.py], @[src] and @[notes file.md].")
    assert problems == []
    assert [(item.name, item.type) for item in included] == [
        ("src/main.py", "text/plain"),
        ("src/", "text/plain"),
        ("notes file.md", "text/plain"),
    ]
    assert base64.b64decode(included[1].data) == b"src/main.py"


def test_collect_says_why_it_cant(files):
    included, problems = harness.includes.collect_included(files, "@[missing.txt] @[.ssh/key] @[../outside]")
    assert included == []
    assert len(problems) == 3 and "secrets" in problems[1]


def complete(files, typed):
    completer = harness.includes.IncludeCompleter(files)
    replaced = []
    completer.replace.connect(lambda text, cursor: replaced.append(text))
    completer.on_input_changed(typed, len(typed))
    return completer, replaced


def test_at_lists_files_and_goes_into_folders(files):
    completer, replaced = complete(files, "look at @")
    assert [option["word"] for option in completer.options] == ["src/", "notes file.md"]
    completer, replaced = complete(files, "look at @sr")
    assert completer.options[0] == {"word": "src/", "description": "folder"}
    completer.pick(0)
    assert replaced == ["look at @src/"]
    completer.on_input_changed("look at @src/", len("look at @src/"))
    assert [option["word"] for option in completer.options] == ["src/", "src/main.py"]
    completer.pick(1)
    assert replaced[-1] == "look at @[src/main.py] "
    # A name with a space is put in brackets.
    completer, replaced = complete(files, "@not")
    completer.pick(0)
    assert replaced == ["@[notes file.md] "]


def test_an_email_isnt_completed(files):
    completer, _ = complete(files, "write to me@src")
    assert completer.options == []


def test_includes_are_colored(qtbot, files):
    class Theme(PySide6.QtCore.QObject):
        changed = PySide6.QtCore.Signal()

        def get_color(self, name):
            return PySide6.QtGui.QColor({"green": "#00ff00", "red": "#ff0000"}.get(name, "#808080"))

    document = PySide6.QtGui.QTextDocument("Read @[src/main.py] and @[nope]")
    highlighter = harness.includes.IncludeHighlighter(Theme(), files)
    highlighter.setDocument(document)
    highlighter.rehighlight()
    colors = {
        document.toPlainText()[span.start : span.start + span.length]: span.format.foreground().color().name()
        for span in document.begin().layout().formats()
    }
    assert colors["@[src/main.py]"] == "#00ff00" and colors["@[nope]"] == "#ff0000"
