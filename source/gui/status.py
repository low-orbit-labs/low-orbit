import PySide6.QtCore


def segment(icon, text, style):
    return {"icon": icon, "text": text, "style": style}


def usage(model, tokens):
    def count(number):
        for size, suffix in ((1_000_000, "M"), (1_000, "k")):
            if number >= size:
                return f"{number / size:.1f}".removesuffix(".0") + suffix
        return str(number)

    return [segment("\U000f06a9", model, "accent2"), segment("", f"{count(tokens)} tokens", "muted")]


class Segments(PySide6.QtCore.QAbstractListModel):
    ROLES = ("icon", "text", "style")
    FIRST_ROLE = int(PySide6.QtCore.Qt.ItemDataRole.UserRole)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._segments = []

    def roleNames(self):
        return {self.FIRST_ROLE + i: role.encode() for i, role in enumerate(self.ROLES)}

    def rowCount(self, parent=None):
        return len(self._segments)

    def data(self, index, role=PySide6.QtCore.Qt.ItemDataRole.DisplayRole):
        number = role - self.FIRST_ROLE
        if not 0 <= number < len(self.ROLES):
            return None
        return self._segments[index.row()][self.ROLES[number]]

    def show(self, segments):
        if len(segments) != len(self._segments):
            self.beginResetModel()
            self._segments = list(segments)
            self.endResetModel()
            return
        for row, (old, new) in enumerate(zip(self._segments, segments)):
            if old != new:
                self._segments[row] = new
                self.dataChanged.emit(self.index(row), self.index(row))
