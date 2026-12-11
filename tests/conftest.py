import os

import pytest

import harness.prompts
import harness.sandbox
import harness.sessions

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# The harness's saved sessions, kept out of the user's own.
@pytest.fixture
def saved_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(harness.sessions, "FOLDER", tmp_path / "saved")
    monkeypatch.setattr(harness.sessions, "RECENT", tmp_path / "recent.json")
    monkeypatch.setattr(harness.sessions, "TABS", tmp_path / "tabs.json")


# A workspace for the harness, with its folders kept out of the user's own.
@pytest.fixture
def places(saved_sessions, tmp_path, monkeypatch):
    monkeypatch.setattr(harness.sandbox, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(harness.prompts, "PERSONAL", tmp_path / "AGENTS.md")
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "AGENTS.md").write_text("Use tabs.")
    return workspace
