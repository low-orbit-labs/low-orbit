import collections.abc
import pathlib

import PySide6.QtCore
import PySide6.QtGui

# Size limits in bytes. FILE_LIMIT applies to any file before it's read. An image whose longer side passes LONGEST
# pixels is scaled down to it.
TEXT_LIMIT = 1_000_000
IMAGE_LIMIT = 5_000_000
PDF_LIMIT = 30_000_000
FILE_LIMIT = 50_000_000
LONGEST = 2048
# The image formats models take, by Qt's name for each. Other formats are converted to PNG.
IMAGE_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
SUFFIXES = {
    "text/plain": ".txt",
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}


class AttachmentError(Exception):
    pass


# Codicons' file-media, file-pdf and file.
def get_icon(kind: str) -> str:
    return "" if kind.startswith("image/") else "" if kind == "application/pdf" else ""


# Returns the MIME type and data to send. An image may be scaled down or re-encoded. Raises AttachmentError for a file
# that can't be attached.
def prepare_file(name: str, data: bytes) -> tuple[str, bytes]:
    if data.startswith(b"%PDF-"):
        if len(data) > PDF_LIMIT:
            raise AttachmentError(f"{name} is too big to attach: PDFs can be up to 30 MB.")
        return "application/pdf", data
    buffer = PySide6.QtCore.QBuffer()
    buffer.setData(data)
    buffer.open(PySide6.QtCore.QIODevice.OpenModeFlag.ReadOnly)
    reader = PySide6.QtGui.QImageReader(buffer)
    form = bytes(reader.format().data()).decode()
    # An SVG is attached as text, not as an image.
    if reader.canRead() and form != "svg":
        size = reader.size()
        if form in IMAGE_TYPES and max(size.width(), size.height()) <= LONGEST and len(data) <= IMAGE_LIMIT:
            return IMAGE_TYPES[form], data
        image = reader.read()
        if image.isNull():
            raise AttachmentError(f"{name} can't be read as an image.")
        if max(image.width(), image.height()) > LONGEST:
            image = image.scaled(
                LONGEST,
                LONGEST,
                PySide6.QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                PySide6.QtCore.Qt.TransformationMode.SmoothTransformation,
            )
        # A JPEG stays a JPEG. Anything else becomes a PNG, or a JPEG if the PNG is too big.
        encodings = [("image/png", "PNG", -1)] if form != "jpeg" else []
        for kind, encoding, quality in [*encodings, ("image/jpeg", "JPEG", 90)]:
            encoded = PySide6.QtCore.QByteArray()
            output = PySide6.QtCore.QBuffer(encoded)
            output.open(PySide6.QtCore.QIODevice.OpenModeFlag.WriteOnly)
            image.save(output, encoding, quality)
            if encoded.size() <= IMAGE_LIMIT:
                return kind, bytes(encoded.data())
        raise AttachmentError(f"{name} is too big to attach, even made smaller.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = None
    if text is None or "\0" in text:
        raise AttachmentError(f"{name} can't be attached: only text files, images and PDFs can.")
    if len(data) > TEXT_LIMIT:
        raise AttachmentError(f"{name} is too long to attach: text files can be up to 1 MB.")
    return "text/plain", text.encode()


# Attachments as chips for a block or the input, each {name, icon}. Each attachment has a name and a type.
def make_chips(items: collections.abc.Sequence) -> list[dict]:
    return [{"name": item.name, "icon": get_icon(item.type)} for item in items]


# The attachments for the next message, which a tab shows and changes. keep(name, type, data) returns each one as its
# conversation stores it.
class PendingAttachments(PySide6.QtCore.QObject):
    changed = PySide6.QtCore.Signal()
    # Why something couldn't be attached.
    failed = PySide6.QtCore.Signal(str)

    def __init__(
        self,
        keep: collections.abc.Callable,
        parent: PySide6.QtCore.QObject | None = None,
    ):
        super().__init__(parent)
        self._keep = keep
        self.items = []

    @PySide6.QtCore.Property(list, notify=changed)
    def chips(self) -> list[dict]:
        return make_chips(self.items)

    def add(self, name: str, data: bytes):
        kind, data = prepare_file(name, data)
        self.items.append(self._keep(name, kind, data))
        self.changed.emit()

    # Returns why it couldn't be attached, or None.
    def add_file(self, path: pathlib.Path) -> str | None:
        try:
            if path.stat().st_size > FILE_LIMIT:
                raise AttachmentError(f"{path.name} is too big to attach.")
            self.add(path.name, path.read_bytes())
        except OSError as error:
            return f"Couldn't read {path.name}: {error.strerror}"
        except AttachmentError as error:
            return str(error)
        return None

    # Attaches files, like those dropped on the tab or picked. Any that can't be attached emits failed.
    @PySide6.QtCore.Slot(list)
    def attach(self, urls: list):
        for url in urls:
            url = PySide6.QtCore.QUrl(url)
            if not url.isLocalFile():
                self.failed.emit(f"Only files on this computer can be attached, not {url.toString()}")
            elif (error := self.add_file(pathlib.Path(url.toLocalFile()))) is not None:
                self.failed.emit(error)

    # Attaches the copied files or image, like a screenshot, and returns whether there were any. If not, the input
    # pastes the text as usual.
    @PySide6.QtCore.Slot(result=bool)
    def paste(self) -> bool:
        copied = PySide6.QtGui.QGuiApplication.clipboard().mimeData()
        files = [url for url in copied.urls() if url.isLocalFile()] if copied.hasUrls() else []
        if files:
            self.attach(files)
            return True
        if not copied.hasImage() or copied.hasText():
            return False
        encoded = PySide6.QtCore.QByteArray()
        output = PySide6.QtCore.QBuffer(encoded)
        output.open(PySide6.QtCore.QIODevice.OpenModeFlag.WriteOnly)
        PySide6.QtGui.QImage(copied.imageData()).save(output, "PNG")
        try:
            self.add("Pasted image.png", bytes(encoded.data()))
        except AttachmentError as error:
            self.failed.emit(str(error))
        return True

    @PySide6.QtCore.Slot(int)
    def detach(self, index: int):
        if 0 <= index < len(self.items):
            del self.items[index]
            self.changed.emit()

    def take(self) -> list:
        items, self.items = self.items, []
        if items:
            self.changed.emit()
        return items

    def put_back(self, items: list):
        if items:
            self.items = [*items, *self.items]
            self.changed.emit()
