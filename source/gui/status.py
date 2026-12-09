import PySide6.QtCore


def segment(icon, text, style, action=""):
    return {"icon": icon, "text": text, "style": style, "action": action}


# A row of a status bar popup: a "heading", a "note", or an "item" to click. The style names a theme color, for a note's
# text or an item's icon. A current item, like the shell's folder, stands out from the others. In a tree, a row is
# indented by its depth, and a folder's expanded is True or False for its triangle. Anything extra is passed back when
# the item or its triangle is clicked.
def popup_row(kind, text, icon="", style="", chosen=False, current=False, depth=0, expanded=None, **extra):
    return {
        "kind": kind,
        "text": text,
        "icon": icon,
        "style": style,
        "chosen": chosen,
        "current": current,
        "depth": depth,
        "expanded": expanded,
    } | extra


# A number of tokens, shortened, like 1.2k.
def count(number):
    for size, suffix in ((1_000_000, "M"), (1_000, "k")):
        if number >= size:
            return f"{number / size:.1f}".removesuffix(".0") + suffix
    return str(number)


# The assistant's model and effort, as worded, if the app has one, then the model and its effort, and the tokens used.
def usage(model, effort, tokens, assistant=""):
    text = f"{model} · {effort}" if effort else model
    # Codicons' sparkle for the assistant, and Material Design's robot.
    segments = [segment("\uec10", assistant, "muted", "assistant")] if assistant else []
    return [*segments, segment("\U000f06a9", text, "accent2", "model"), segment("", f"{count(tokens)} tokens", "muted")]


class Segments(PySide6.QtCore.QAbstractListModel):
    ROLES = ("icon", "text", "style", "action")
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
