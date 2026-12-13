import numpy
import PySide6.QtCore
import PySide6.QtMultimedia

import ai.input_speech


# Voice input. It listens for a tab's session from when it's toggled on until it's toggled off or Enter is pressed,
# then puts what it heard in that tab's input. Enter also sends the input. One tab listens at a time.
class Voice(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    # What was heard for the session, and whether to send the input then.
    heard = PySide6.QtCore.Signal(PySide6.QtCore.QObject, str, bool)

    def __init__(self, speech: ai.input_speech.InputSpeech, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._speech = speech
        self._owner = None
        self._state = ""
        self._send = False
        self._problem = ""
        self._source = None
        self._device = None
        self._data = bytearray()
        # Goes up with each listen and each cancel, so text that comes back for a cancelled one is dropped.
        self._count = 0

    # The session it listens for, or last listened for.
    @PySide6.QtCore.Property(PySide6.QtCore.QObject, notify=changed)
    def owner(self) -> PySide6.QtCore.QObject | None:
        return self._owner

    # "listening", "hearing" while what was said is made into text, or "" for neither.
    @PySide6.QtCore.Property(str, notify=changed)
    def state(self) -> str:
        return self._state

    # Why the last attempt to hear the owner failed, or "". Cleared when it's toggled again.
    @PySide6.QtCore.Property(str, notify=changed)
    def problem(self) -> str:
        return self._problem

    @PySide6.QtCore.Slot(PySide6.QtCore.QObject)
    def toggle(self, owner: PySide6.QtCore.QObject):
        if self._state == "listening":
            self._stop()
        elif self._state == "":
            self._listen(owner)

    # Enter, while it listens or hears, sends the input once what was said is in it.
    @PySide6.QtCore.Slot()
    def send(self):
        self._send = True
        if self._state == "listening":
            self._stop()

    # Escape drops what was said.
    @PySide6.QtCore.Slot()
    def cancel(self):
        self._count += 1
        self._close_source()
        self._state = ""
        self.changed.emit()

    def _forget_owner(self):
        self.cancel()
        self._owner = None
        self._problem = ""
        self.changed.emit()

    def _listen(self, owner: PySide6.QtCore.QObject):
        self._owner = owner
        self._send = False
        self._problem = ""
        self._count += 1
        # Once its tab is closed, nothing is put in it.
        owner.destroyed.connect(lambda: self._owner is owner and self._forget_owner())
        device = PySide6.QtMultimedia.QMediaDevices.defaultAudioInput()
        if device.isNull():
            self._fail("No microphone was found.")
            return
        heard = PySide6.QtMultimedia.QAudioFormat()
        heard.setSampleRate(ai.input_speech.RATE)
        heard.setChannelCount(1)
        heard.setSampleFormat(PySide6.QtMultimedia.QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(heard):
            heard = device.preferredFormat()
        self._data = bytearray()
        self._source = PySide6.QtMultimedia.QAudioSource(device, heard, self)
        self._device = self._source.start()
        if self._device is None:
            self._close_source()
            self._fail("The microphone couldn't be used.")
            return
        self._device.readyRead.connect(self._read_audio)
        self._state = "listening"
        self.changed.emit()
        self._speech.prepare()

    def _read_audio(self):
        if self._device is not None:
            self._data += self._device.readAll().data()

    # Converts what was recorded to mono floats from -1 to 1 at ai.input_speech.RATE, then has it transcribed.
    def _stop(self):
        self._read_audio()
        heard = self._source.format()
        self._close_source()
        Format = PySide6.QtMultimedia.QAudioFormat.SampleFormat
        kinds = {Format.UInt8: ("u1", 128, 128), Format.Int16: ("<i2", 0, 32768), Format.Int32: ("<i4", 0, 2**31)}
        kind, middle, scale = kinds.get(heard.sampleFormat(), ("<f4", 0, 1))
        channels = max(1, heard.channelCount())
        frame = heard.bytesPerSample() * channels
        data = bytes(self._data[: len(self._data) // frame * frame])
        samples = (numpy.frombuffer(data, kind).astype(numpy.float32) - middle) / scale
        samples = samples.reshape(-1, channels).mean(axis=1)
        if heard.sampleRate() != ai.input_speech.RATE and len(samples):
            times = numpy.arange(0, len(samples), heard.sampleRate() / ai.input_speech.RATE)
            samples = numpy.interp(times, numpy.arange(len(samples)), samples).astype(numpy.float32)
        # Too short to have said anything, like a toggle on and straight off.
        if len(samples) < ai.input_speech.RATE * 0.3:
            self._state = ""
            self.changed.emit()
            if self._send:
                self.heard.emit(self._owner, "", True)
            return
        self._state = "hearing"
        self.changed.emit()
        count = self._count
        self._speech.transcribe(samples, lambda text, error: self._take_text(count, text, error))

    def _take_text(self, count: int, text: str, error: str):
        if count != self._count:
            return
        self._state = ""
        if error:
            self._fail(error)
            return
        self.changed.emit()
        self.heard.emit(self._owner, text, self._send)

    # The microphone button shows why in any app. A session that shows notices, like the chat's, shows it there too.
    def _fail(self, error: str):
        self._state = ""
        self._problem = error
        self.changed.emit()
        if hasattr(self._owner, "show_notice"):
            self._owner.show_notice(error)

    def _close_source(self):
        source, self._source, self._device = self._source, None, None
        if source is not None:
            source.stop()
            source.deleteLater()
