from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices, QtAudio
from gui.settings import Settings

import numpy
import PySide6.QtCore

SAMPLE_RATE = 44100
# Each sound's notes as (frequency, start, length), with times in seconds: two rising for work done in another tab, two
# falling for a failure, one short and low for a closed tab, and one high note twice for work that waits on the user.
SOUND_NOTES = {
    "done": ((784, 0.0, 0.3), (1047, 0.09, 0.4)),
    "failed": ((392, 0.0, 0.2), (311, 0.11, 0.35)),
    "closed": ((523, 0.0, 0.15),),
    "asking": ((988, 0.0, 0.18), (988, 0.16, 0.35)),
}


# Plays mono 16-bit sound, each piece after the one before.
class SoundPlayer(QObject):
    # Once the last piece has played.
    playing_finished = PySide6.QtCore.Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.volume = 1.0
        self._waiting = []
        self._sink = None
        self._buffer = None

    # The sink is idle once it has played everything it was given, and stopped if it couldn't play it.
    def _on_sink_state_changed(self):
        State = QtAudio.State
        if self._sink is not None and self._sink.state() in (State.IdleState, State.StoppedState):
            self._play_next()

    @property
    def playing(self) -> bool:
        return self._sink is not None or bool(self._waiting)

    def play(self, pcm: bytes, rate: int):
        self._waiting.append((pcm, rate))
        if self._sink is None:
            self._play_next()

    def stop(self):
        self._waiting = []
        self._release_sink()

    def _play_next(self):
        self._release_sink()
        device = QMediaDevices.defaultAudioOutput()
        if not self._waiting or device.isNull():
            self._waiting = []
            self.playing_finished.emit()
            return
        pcm, rate = self._waiting.pop(0)
        sound = QAudioFormat()
        sound.setSampleRate(rate)
        sound.setChannelCount(1)
        sound.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self._buffer = QBuffer(self)
        self._buffer.setData(QByteArray(pcm))
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._sink = QAudioSink(device, sound, self)
        self._sink.setVolume(self.volume)
        # PySide can't pass the new state along, so _on_sink_state_changed asks the sink for it.
        self._sink.stateChanged.connect(lambda: self._on_sink_state_changed())
        self._sink.start(self._buffer)

    def _release_sink(self):
        sink, buffer = self._sink, self._buffer
        self._sink = self._buffer = None
        if sink is not None:
            sink.blockSignals(True)
            sink.stop()
            sink.deleteLater()
            buffer.deleteLater()


# The sound effects, like the one for a failed command, each made once, and their settings.
class Sounds(QObject):
    changed = PySide6.QtCore.Signal()

    def __init__(self, settings: Settings, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        self._player = SoundPlayer(self)
        self._made = {}

    @PySide6.QtCore.Property(bool, notify=changed)
    def enabled(self) -> bool:
        return self._settings.get("sound.enabled", True) is True

    @PySide6.QtCore.Slot(bool)
    def set_enabled(self, enabled: bool):
        self._settings.set("sound.enabled", enabled)
        self.changed.emit()

    # From 0 to 100.
    @PySide6.QtCore.Property(int, notify=changed)
    def volume(self) -> int:
        volume = self._settings.get("sound.volume", 50)
        return max(0, min(100, volume)) if isinstance(volume, int) else 50

    @PySide6.QtCore.Slot(int)
    def set_volume(self, volume: int):
        self._settings.set("sound.volume", volume)
        self.changed.emit()

    # Plays a sound by its name in SOUND_NOTES, cutting off any that's playing.
    @PySide6.QtCore.Slot(str)
    def play(self, name: str):
        if not self.enabled:
            return
        # Each note is a soft bell: a sine and a little of its octave, struck and dying away.
        if name not in self._made:
            notes = SOUND_NOTES[name]
            sound = numpy.zeros(int(SAMPLE_RATE * max(start + length for _, start, length in notes)))
            for frequency, start, length in notes:
                time = numpy.arange(int(SAMPLE_RATE * length)) / SAMPLE_RATE
                envelope = (
                    numpy.minimum(1, time / 0.004) * numpy.exp(-time * 9) * numpy.minimum(1, (length - time) / 0.02)
                )
                tone = numpy.sin(2 * numpy.pi * frequency * time) + 0.2 * numpy.sin(4 * numpy.pi * frequency * time)
                first = int(SAMPLE_RATE * start)
                sound[first : first + len(time)] += 0.22 * envelope * tone
            self._made[name] = (numpy.clip(sound, -1, 1) * 32767).astype("<i2").tobytes()
        Scale = QtAudio.VolumeScale
        self._player.stop()
        self._player.volume = QtAudio.convertVolume(
            self.volume / 100,  # ty: ignore
            Scale.LogarithmicVolumeScale,
            Scale.LinearVolumeScale,
        )
        self._player.play(self._made[name], SAMPLE_RATE)
