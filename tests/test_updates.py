from gui.updater import Updater
from gui.updates import ReleaseInstaller

import importlib.metadata

import gui.updater
import gui.updates
import places

# A release as GitHub's API gives it, with the chat app's installers for Linux and Windows.
RELEASE = {
    "tag_name": "v0.10.0",
    "assets": [
        {"name": "install-lo-chat.sh", "browser_download_url": "https://example.com/chat.sh", "digest": "sha256:ab12"},
        {"name": "install-lo-chat.exe", "browser_download_url": "https://example.com/chat.exe", "digest": "sha256:cd3"},
    ],
}


# A newer release offers the app's installer. One that isn't newer, comparing versions as numbers, offers none, and
# neither does one without the app's installer or with a tag that isn't a version.
def test_a_newer_release_offers_the_apps_installer():
    installer = gui.updates.find_installer(RELEASE, "0.9.2", "install-lo-chat.sh")
    assert installer == ReleaseInstaller(version="0.10.0", url="https://example.com/chat.sh", digest="ab12")
    assert gui.updates.find_installer(RELEASE, "0.10.0", "install-lo-chat.sh") is None
    assert gui.updates.find_installer(RELEASE, "0.11.0", "install-lo-chat.sh") is None
    assert gui.updates.find_installer(RELEASE, "0.9.2", "install-lo-terminal.sh") is None
    assert gui.updates.find_installer(RELEASE | {"tag_name": "nightly"}, "0.9.2", "install-lo-chat.sh") is None


# An installer downloaded before the app quit is ready when it starts again, so it isn't downloaded again. One that
# isn't newer than the app has run, and part of a download was given up, so both are deleted.
def test_a_downloaded_update_stays_ready(qtbot, tmp_path, monkeypatch):
    # The updater acts only in an installed app, which Nuitka marks with __compiled__.
    monkeypatch.setattr(gui.updater, "__compiled__", True, raising=False)
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "0.9.2")
    monkeypatch.setattr(places, "CACHE", tmp_path)
    folder = tmp_path / "updates"
    folder.mkdir()
    ready = folder / "install-lo-chat-0.10.0.sh"
    ran = folder / "install-lo-chat-0.9.2.sh"
    part = folder / "install-lo-chat.sh.part"
    for file in (ready, ran, part):
        file.touch()
    updater = Updater("chat", tmp_path)
    assert updater.available and updater.downloaded
    assert ready.exists() and not ran.exists() and not part.exists()
