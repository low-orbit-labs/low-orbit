import os

import pytest

import harness.prompts
import harness.recent_workspaces
import harness.sandbox
import harness.workspace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# Keeps the harness's saved sessions in a temporary folder, away from the user's own.
@pytest.fixture
def saved_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(harness.workspace, "WORKSPACES_FOLDER", tmp_path / "saved")
    monkeypatch.setattr(harness.recent_workspaces, "RECENT_FILE", tmp_path / "recent.json")
    monkeypatch.setattr(harness.recent_workspaces, "TABS_FILE", tmp_path / "tabs.json")


# A workspace for the harness. What the harness keeps outside it goes to a temporary folder, away from the user's own.
@pytest.fixture
def places(saved_sessions, tmp_path, monkeypatch):
    monkeypatch.setattr(harness.sandbox, "CACHE_FOLDER", tmp_path / "cache")
    monkeypatch.setattr(harness.prompts, "PERSONAL_FILE", tmp_path / "AGENTS.md")
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "AGENTS.md").write_text("Use tabs.")
    return workspace
