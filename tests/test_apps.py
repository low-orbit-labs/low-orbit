from gui.meta_commands import MetaCommandError, MetaCommandInputError
from terminal.apps import Apps

import pytest

import fakes
import terminal.apps


# /editor says why when there's no editor or it can't be started. A path whose folder isn't there says why too, and
# stays in the input to fix.
def test_opening_an_editor_says_why_it_cant(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(terminal.apps.shutil, "which", lambda command: None)
    with pytest.raises(MetaCommandError, match="needs an editor, and none is set or installed"):
        Apps(fakes.Settings({})).open_editor(tmp_path)
    apps = Apps(fakes.Settings({"apps.editor": str(tmp_path / "my-editor")}))
    with pytest.raises(MetaCommandError, match="The meta-command `/editor` couldn't start `my-editor`"):
        apps.open_editor(tmp_path)
    with pytest.raises(MetaCommandInputError, match="The meta-command `/editor` found no folder at"):
        apps.open_editor(tmp_path / "nowhere" / "a.txt")
