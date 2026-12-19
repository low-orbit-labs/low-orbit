from pathlib import Path
from typing import BinaryIO
from PySide6.QtCore import QCoreApplication, QObject, QTimer, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from gui.updates import ReleaseInstaller

import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys

import PySide6.QtCore

import ai.markdown
import gui.updates
import places


# Keeps an installed app up to date with GitHub's latest release. A run from source never checks.
class Updater(QObject):
    changed = PySide6.QtCore.Signal()
    # Why the download failed, as Markdown.
    download_failed = PySide6.QtCore.Signal(str)

    def __init__(self, app_id: str, folder: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._app_id = app_id
        self._folder = folder
        self._installer_name = f"install-lo-{app_id}.exe" if sys.platform == "win32" else f"install-lo-{app_id}.sh"
        updates_folder = places.CACHE / "updates"
        self._part_file = updates_folder / f"{self._installer_name}.part"
        # The downloaded installer, named with its version, which runs when the app quits to restart.
        self._installer_file: Path | None = None
        installed = "__compiled__" in globals()
        # Nuitka swaps this call for the version when it compiles the app, which has no package metadata.
        self._version = importlib.metadata.version("low-orbit") if installed else ""
        self._installer: ReleaseInstaller | None = None
        # The download's progress in percent, or -1 while there's no download.
        self._progress = -1
        self._restarting = False
        self._written: BinaryIO | None = None
        self._hash = hashlib.sha256()
        self._network = QNetworkAccessManager(self)
        if not installed:
            return
        self._part_file.unlink(missing_ok=True)
        # An installer downloaded before is still ready while it's newer than the app. Any other has run, or the app was
        # updated another way.
        name = Path(self._installer_name)
        for file in updates_folder.glob(f"{name.stem}-*{name.suffix}"):
            version = file.stem.removeprefix(f"{name.stem}-")
            if gui.updates.is_newer(version, self._version):
                self._installer_file = file
            else:
                file.unlink()
        QCoreApplication.instance().aboutToQuit.connect(self._on_app_quit)
        # The first check waits, so it doesn't slow the window's opening.
        QTimer.singleShot(10_000, self._check_for_update)
        timer = QTimer(self)
        timer.setInterval(24 * 60 * 60 * 1000)
        timer.timeout.connect(self._check_for_update)
        timer.start()

    @PySide6.QtCore.Property(bool, notify=changed)
    def available(self) -> bool:
        return self._installer is not None or self._installer_file is not None

    @PySide6.QtCore.Property(int, notify=changed)
    def progress(self) -> int:
        return self._progress

    @PySide6.QtCore.Property(bool, notify=changed)
    def downloaded(self) -> bool:
        return self._installer_file is not None

    @PySide6.QtCore.Slot()
    def download(self):
        installer = self._installer
        if installer is None or self._progress != -1:
            return
        self._part_file.parent.mkdir(parents=True, exist_ok=True)
        self._written = self._part_file.open("wb")
        self._hash = hashlib.sha256()
        self._progress = 0
        self.changed.emit()
        reply = self._network.get(self._make_request(installer.url))
        reply.readyRead.connect(lambda: self._save_received(reply))
        reply.downloadProgress.connect(self._on_progress_changed)
        reply.finished.connect(lambda: self._on_download_ended(reply))

    # Runs the installer once the app has quit: the title bar closes the window next, which quits it.
    @PySide6.QtCore.Slot()
    def restart(self):
        self._restarting = True

    def _on_release_fetched(self, reply: QNetworkReply):
        reply.deleteLater()
        # A failed check, like one while offline, is tried again the next day.
        if reply.error() != QNetworkReply.NetworkError.NoError:
            return
        try:
            release = json.loads(bytes(reply.readAll().data()))
        except ValueError:
            return
        installer = gui.updates.find_installer(release, self._version, self._installer_name)
        if installer != self._installer:
            self._installer = installer
            self.changed.emit()

    def _on_progress_changed(self, received: int, total: int):
        progress = received * 100 // total if total > 0 else 0
        if progress != self._progress:
            self._progress = progress
            self.changed.emit()

    def _on_download_ended(self, reply: QNetworkReply):
        self._save_received(reply)
        self._written.close()
        self._written = None
        reply.deleteLater()
        self._progress = -1
        reason = ""
        if reply.error() != QNetworkReply.NetworkError.NoError:
            reason = f"The update couldn't be downloaded: {ai.markdown.escape(reply.errorString())}."
        elif self._hash.hexdigest() != self._installer.digest:
            reason = "The update's download isn't the release's installer, so it won't run."
        if reason:
            self._part_file.unlink(missing_ok=True)
            self.changed.emit()
            self.download_failed.emit(reason)
            return
        name = Path(self._installer_name)
        self._installer_file = self._part_file.with_name(f"{name.stem}-{self._installer.version}{name.suffix}")
        self._part_file.replace(self._installer_file)
        self.changed.emit()

    def _on_app_quit(self):
        if not self._restarting:
            return
        # On Windows, the installer closes the app if it's still running, and opens it again once it's done.
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            arguments = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"]
            subprocess.Popen([self._installer_file, *arguments], creationflags=flags)
            return
        # The installer replaces the app's folder, <prefix>/lib/low-orbit-<app>, so it waits until the app has exited.
        script = (
            'while kill -0 "$0" 2> /dev/null; do sleep 0.2; done; '
            'PREFIX="$1" sh "$2" > /dev/null && rm -f "$2" && exec "$3"'
        )
        prefix = self._folder.parent.parent
        program = self._folder / f"lo-{self._app_id}"
        subprocess.Popen(
            ["sh", "-c", script, str(os.getpid()), str(prefix), str(self._installer_file), str(program)],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _check_for_update(self):
        if self._progress != -1 or self._installer_file is not None:
            return
        request = self._make_request("https://api.github.com/repos/low-orbit-labs/low-orbit/releases/latest")
        reply = self._network.get(request)
        reply.finished.connect(lambda: self._on_release_fetched(reply))

    # GitHub turns away requests that don't name their program.
    def _make_request(self, url: str) -> QNetworkRequest:
        request = QNetworkRequest(QUrl(url))
        request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, "low-orbit")
        return request

    def _save_received(self, reply: QNetworkReply):
        received = reply.readAll().data()
        self._hash.update(received)
        self._written.write(received)
