import PySide6.QtCore
import PySide6.QtGui

# The most of each kind that can be attached, in bytes, and of any file before it's read. An image bigger than LONGEST
# pixels on its longer side is scaled down to it.
TEXT_LIMIT = 1_000_000
IMAGE_LIMIT = 5_000_000
PDF_LIMIT = 30_000_000
FILE_LIMIT = 50_000_000
LONGEST = 2048
# The image formats models take, by Qt's name for them; others are made PNGs.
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
def icon(kind):
    return "" if kind.startswith("image/") else "" if kind == "application/pdf" else ""


# A file as it's sent: its MIME type and its data, which for an image may be scaled down or made a PNG. Raises
# AttachmentError for one that can't be attached.
def prepare(name, data):
    if data.startswith(b"%PDF-"):
        if len(data) > PDF_LIMIT:
            raise AttachmentError(f"{name} is too big to attach: PDFs can be up to 30 MB.")
        return "application/pdf", data
    buffer = PySide6.QtCore.QBuffer()
    buffer.setData(data)
    buffer.open(PySide6.QtCore.QIODevice.OpenModeFlag.ReadOnly)
    reader = PySide6.QtGui.QImageReader(buffer)
    form = bytes(reader.format().data()).decode()
    # An SVG is read as the text it is.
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
        # A photo stays a JPEG; anything else is a PNG, unless that's too big.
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
