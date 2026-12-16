from PySide6.QtCore import QObject
from PySide6.QtGui import QColor, QTextDocument
from harness.includes import IncludeCompleter, IncludeHighlighter
from harness.sandbox import SandboxPolicy
from harness.workspace_files import WorkspaceFiles

import functools

import PySide6.QtCore
import pytest

import gui.saved_dialogues
import harness.includes


@pytest.fixture
def files(tmp_path):
    workspace = tmp_path / "project"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "main.py").write_text("print('hi')\n")
    (workspace / "notes file.md").write_text("Notes.")
    (workspace / ".ssh").mkdir()
    (workspace / ".ssh" / "key").write_text("secret")
    policy = SandboxPolicy(
        workspace=workspace,
        home=workspace,
        system=[],
        read=[],
        write=[],
        hidden=[workspace / ".ssh"],
        protected=[],
        unset=[],
    )
    return WorkspaceFiles(policy)


def test_collect_reads_files_and_folders(files, tmp_path):
    keep = functools.partial(gui.saved_dialogues.keep_attachment, tmp_path)
    text = "See @[src/main.py], @[src] and @[notes file.md]."
    included, problems = harness.includes.collect_included(files, text, keep)
    assert problems == []
    assert [(item.name, item.mime_type) for item in included] == [
        ("src/main.py", "text/plain"),
        ("src/", "text/plain"),
        ("notes file.md", "text/plain"),
    ]
    assert gui.saved_dialogues.read_files(tmp_path, [included[1]])[0]["data"] == b"src/main.py"


def test_collect_says_why_it_cant(files):
    included, problems = harness.includes.collect_included(files, "@[missing.txt] @[.ssh/key] @[../outside]", None)
    assert included == []
    assert len(problems) == 3 and "secrets" in problems[1]


def test_collect_keeps_the_name_of_what_it_cant_send(files):
    (files.policy.workspace / "attached.bin").write_bytes(b"\0\1")
    _, problems = harness.includes.collect_included(files, "@[attached.bin]", None)
    assert problems == ["The file `attached.bin` isn't a text file, an image or a PDF."]


def complete(files, typed):
    completer = IncludeCompleter(files)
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
    class Theme(QObject):
        changed = PySide6.QtCore.Signal()

        def get_color(self, name):
            return QColor({"green": "#00ff00", "red": "#ff0000"}.get(name, "#808080"))

    document = QTextDocument("Read @[src/main.py] and @[nope]")
    highlighter = IncludeHighlighter(Theme(), files)
    highlighter.setDocument(document)
    highlighter.rehighlight()
    colors = {
        document.toPlainText()[span.start : span.start + span.length]: span.format.foreground().color().name()
        for span in document.begin().layout().formats()
    }
    assert colors["@[src/main.py]"] == "#00ff00" and colors["@[nope]"] == "#ff0000"
