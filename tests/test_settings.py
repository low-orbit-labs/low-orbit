import keyring

import ai.backend_accounts
import gui.settings


# The settings file has its tables in the order of the Settings page's blocks, then the app's own, whose tables follow
# the same order. Comments stay, and a table whose last setting is removed goes too.
def test_the_file_follows_the_blocks(tmp_path):
    path = tmp_path / "settings.toml"
    path.write_text(
        '# Mine\n\n[keys]\nclose_tab = "Alt+-"  # Short\n\n[chat.ai]\nmodel = "m"\n\n[sound]\nenabled = true\n'
    )
    settings = gui.settings.Settings(path, "chat")
    settings.set("appearance.theme", "penumbra")
    settings.set("general.auto_delete", True, own=True)
    settings.set("providers.custom_url", "http://localhost")
    settings.set("providers.custom_url", None)
    assert path.read_text() == (
        '# Mine\n\n[appearance]\ntheme = "penumbra"\n\n[sound]\nenabled = true\n\n[keys]\nclose_tab = "Alt+-"  # Short\n\n'
        '[chat.general]\nauto_delete = true\n\n[chat.ai]\nmodel = "m"\n'
    )


# Settings over others read what they don't have from those, and write only their own file. Kept in memory until
# they're moved to a file, like a chat's before it's saved, they can be copied too, like a fork's. A setting below its
# block's table is a dotted key in it. A setting removed falls back to the one under it, and a file with no settings
# left is removed.
def test_settings_over_others_write_only_their_own(tmp_path):
    shared = gui.settings.Settings(tmp_path / "settings.toml", "chat")
    shared.set("ai.model", "default", own=True)
    own = shared.override_with(None)
    own.set("ai.model", "picked")
    assert own.get("ai.model") == "picked" and shared.get("ai.model") == "default"
    own.move_to(tmp_path / "chat" / "settings.toml")
    own.copy_to(tmp_path / "fork" / "settings.toml")
    own.set("ai.search", False)
    own.set("ai.assistant.model", "small")
    expected = '[ai]\nmodel = "picked"\nsearch = false\nassistant.model = "small"\n'
    assert (tmp_path / "chat" / "settings.toml").read_text() == expected
    assert (tmp_path / "fork" / "settings.toml").read_text() == '[ai]\nmodel = "picked"\n'
    for key in ("ai.model", "ai.search", "ai.assistant.model"):
        own.set(key, None)
    assert own.get("ai.model") == "default" and not (tmp_path / "chat" / "settings.toml").exists()


def test_a_custom_address_that_isnt_valid_says_so(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(keyring, "get_password", lambda service, provider: None)
    settings = gui.settings.Settings(tmp_path / "settings.toml", "chat")
    settings.set("providers.custom_url", "http://localhost:abc/v1")
    accounts = ai.backend_accounts.BackendAccounts(settings)
    qtbot.waitUntil(lambda: "custom" in accounts.problems)
    assert accounts.problems["custom"] == "The server address isn't valid: Invalid port: 'abc'"
