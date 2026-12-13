import PySide6.QtCore

import ai.backend_choice


def make_segment(icon: str, text: str, style: str, action: str = "") -> dict[str, str]:
    return {"icon": icon, "text": text, "style": style, "action": action}


# A row of a list, like a status bar popup's or a start page's. kind is "heading", "note" or "item", and style names a
# theme color. expanded is whether a tree folder is open, None for other rows. Extras are passed back on a click.
def make_row(
    kind: str,
    text: str,
    icon: str = "",
    style: str = "",
    chosen: bool = False,
    current: bool = False,
    depth: int = 0,
    expanded: bool | None = None,
    **extra,
) -> dict:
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
def format_count(number: int) -> str:
    for size, suffix in ((1_000_000, "M"), (1_000, "k")):
        if number >= size:
            return f"{number / size:.1f}".removesuffix(".0") + suffix
    return str(number)


# The usage segments: the assistant's summary, if the app has an assistant, then the model with its effort, then the
# tokens used.
def build_usage(
    choice: ai.backend_choice.BackendChoice, tokens: int, assistant: ai.backend_choice.BackendChoice | None = None
) -> list[dict[str, str]]:
    effort = choice.effort_used
    text = f"{choice.model} · {effort}" if effort else choice.model
    # Codicons' sparkle for the assistant, and Material Design's robot for the model.
    segments = (
        [make_segment("\uec10", assistant.summary, "muted", "assistant")] if assistant and assistant.summary else []
    )
    return [
        *segments,
        make_segment("\U000f06a9", text, "accent2", "model"),
        make_segment("", f"{format_count(tokens)} tokens", "muted"),
    ]


class Segments(PySide6.QtCore.QAbstractListModel):
    ROLES = ("icon", "text", "style", "action")
    FIRST_ROLE = int(PySide6.QtCore.Qt.ItemDataRole.UserRole)

    def __init__(self, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._segments = []

    def roleNames(self):
        return {self.FIRST_ROLE + i: role.encode() for i, role in enumerate(self.ROLES)}

    def rowCount(self, parent: PySide6.QtCore.QModelIndex | PySide6.QtCore.QPersistentModelIndex | None = None) -> int:
        return len(self._segments)

    def data(
        self,
        index: PySide6.QtCore.QModelIndex | PySide6.QtCore.QPersistentModelIndex,
        role: int = PySide6.QtCore.Qt.ItemDataRole.DisplayRole,
    ):
        number = role - self.FIRST_ROLE
        if not 0 <= number < len(self.ROLES):
            return None
        return self._segments[index.row()][self.ROLES[number]]

    def show(self, segments: list[dict[str, str]]):
        if len(segments) != len(self._segments):
            self.beginResetModel()
            self._segments = list(segments)
            self.endResetModel()
            return
        for row, (old, new) in enumerate(zip(self._segments, segments)):
            if old != new:
                self._segments[row] = new
                self.dataChanged.emit(self.index(row), self.index(row))
