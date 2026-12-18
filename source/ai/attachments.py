from collections.abc import Callable, Sequence
from pathlib import Path
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, QUrl
from PySide6.QtGui import QGuiApplication, QImage, QImageReader

import PySide6.QtCore

import ai.markdown

# Size limits in bytes. FILE_LIMIT applies to any file before it's read. An image whose longer side passes
# LONGEST_SIDE_PIXELS is scaled down to it.
TEXT_LIMIT = 1_000_000
IMAGE_LIMIT = 5_000_000
PDF_LIMIT = 30_000_000
FILE_LIMIT = 50_000_000
LONGEST_SIDE_PIXELS = 2048
# The image formats models take, by Qt's name for each. Other formats are converted to PNG.
IMAGE_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}


class AttachmentError(Exception):
    pass


# Codicons' file-media, file-pdf and file.
def get_icon(mime_type: str) -> str:
    return "" if mime_type.startswith("image/") else "" if mime_type == "application/pdf" else ""


# Returns the MIME type and data to send. An image may be scaled down or re-encoded. Raises AttachmentError for a file
# that can't be attached.
def prepare_file(name: str, data: bytes) -> tuple[str, bytes]:
    if data.startswith(b"%PDF-"):
        if len(data) > PDF_LIMIT:
            raise AttachmentError(
                f"The file {ai.markdown.make_code_span(name)} is too big because PDFs can't be over 30 MB."
            )
        return "application/pdf", data
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    form = bytes(reader.format().data()).decode()
    # An SVG is attached as text, not as an image.
    if reader.canRead() and form != "svg":
        size = reader.size()
        if form in IMAGE_TYPES and max(size.width(), size.height()) <= LONGEST_SIDE_PIXELS and len(data) <= IMAGE_LIMIT:
            return IMAGE_TYPES[form], data
        image = reader.read()
        if image.isNull():
            raise AttachmentError(f"The file {ai.markdown.make_code_span(name)} can't be read as an image.")
        if max(image.width(), image.height()) > LONGEST_SIDE_PIXELS:
            image = image.scaled(
                LONGEST_SIDE_PIXELS,
                LONGEST_SIDE_PIXELS,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        # A JPEG stays a JPEG. Anything else becomes a PNG, or a JPEG if the PNG is too big.
        encodings = [("image/png", "PNG", -1)] if form != "jpeg" else []
        for mime_type, encoding, quality in [*encodings, ("image/jpeg", "JPEG", 90)]:
            encoded = QByteArray()
            output = QBuffer(encoded)
            output.open(QIODevice.OpenModeFlag.WriteOnly)
            image.save(output, encoding, quality)  # ty: ignore
            if encoded.size() <= IMAGE_LIMIT:
                return mime_type, bytes(encoded.data())
        raise AttachmentError(f"The file {ai.markdown.make_code_span(name)} is too big, even made smaller.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = None
    if text is None or "\0" in text:
        raise AttachmentError(f"The file {ai.markdown.make_code_span(name)} isn't a text file, an image or a PDF.")
    if len(data) > TEXT_LIMIT:
        raise AttachmentError(
            f"The file {ai.markdown.make_code_span(name)} is too long because text files can't be over 1 MB."
        )
    return "text/plain", text.encode()


# Attachments as chips for a block or the input, each {name, icon}. Each attachment has a name and a mime_type.
def make_chips(items: Sequence) -> list[dict]:
    return [{"name": item.name, "icon": get_icon(item.mime_type)} for item in items]


# The attachments for the next message, which a tab shows and changes. keep(name, mime_type, data) returns each one as its
# conversation stores it.
class PendingAttachments(QObject):
    changed = PySide6.QtCore.Signal()
    # Why something couldn't be attached.
    attaching_failed = PySide6.QtCore.Signal(str)

    def __init__(
        self,
        keep: Callable,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._keep = keep
        self.items = []

    @PySide6.QtCore.Property(list, notify=changed)
    def chips(self) -> list[dict]:
        return make_chips(self.items)

    # Attaches files, like those dropped on the tab or picked. Any that can't be attached emits failed.
    @PySide6.QtCore.Slot(list)
    def attach(self, urls: list):
        for url in urls:
            url = QUrl(url)
            if not url.isLocalFile():
                self.attaching_failed.emit(
                    f"Only files on this computer can be attached, not {ai.markdown.make_code_span(url.toString())}"
                )
            elif (error := self.add_file(Path(url.toLocalFile()))) is not None:
                self.attaching_failed.emit(error)

    # Attaches the copied files or image, like a screenshot, and returns whether there were any. If not, the input
    # pastes the text as usual.
    @PySide6.QtCore.Slot(result=bool)
    def paste(self) -> bool:
        copied = QGuiApplication.clipboard().mimeData()
        files = [url for url in copied.urls() if url.isLocalFile()] if copied.hasUrls() else []
        if files:
            self.attach(files)
            return True
        if not copied.hasImage() or copied.hasText():
            return False
        encoded = QByteArray()
        output = QBuffer(encoded)
        output.open(QIODevice.OpenModeFlag.WriteOnly)
        QImage(copied.imageData()).save(output, "PNG")  # ty: ignore
        try:
            self.add("Pasted image.png", bytes(encoded.data()))
        except AttachmentError as error:
            self.attaching_failed.emit(str(error))
        return True

    @PySide6.QtCore.Slot(int)
    def detach(self, index: int):
        if 0 <= index < len(self.items):
            del self.items[index]
            self.changed.emit()

    def add(self, name: str, data: bytes):
        mime_type, data = prepare_file(name, data)
        self.items.append(self._keep(name, mime_type, data))
        self.changed.emit()

    # Returns why it couldn't be attached, or None.
    def add_file(self, path: Path) -> str | None:
        try:
            if path.stat().st_size > FILE_LIMIT:
                raise AttachmentError(f"The file {ai.markdown.make_code_span(path.name)} is too big to attach.")
            self.add(path.name, path.read_bytes())
        except OSError as error:
            return f"Couldn't read {ai.markdown.make_code_span(path.name)}: {error.strerror}"
        except AttachmentError as error:
            return str(error)
        return None

    def take(self) -> list:
        items, self.items = self.items, []
        if items:
            self.changed.emit()
        return items

    def put_back(self, items: list):
        if items:
            self.items = [*items, *self.items]
            self.changed.emit()
