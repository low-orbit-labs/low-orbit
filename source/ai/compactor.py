from typing import Final
from PySide6.QtCore import QObject
from ai.backend_accounts import BackendAccounts
from ai.llm import LLM
from ai.picked_backend import PickedBackend

import PySide6.QtCore

# Compaction is due once the last request used this share of the context window: its custom size if the settings give
# one, or else the model's, or CONTEXT_TOKENS when the provider doesn't say how big the window is.
COMPACT_AT = 0.8
CONTEXT_TOKENS = 128_000


# Compacts a conversation: the assistant summarizes its turns, and the summary is then sent in place of them.
# summary_cutoff is how many turns it covers.
class Compactor(QObject):
    compacting_finished = PySide6.QtCore.Signal()
    # How many turns it was compacting, and why it couldn't.
    compacting_failed = PySide6.QtCore.Signal(int, str)

    def __init__(
        self,
        picked_backend: PickedBackend,
        picked_assistant_backend: PickedBackend,
        accounts: BackendAccounts,
        instructions: str,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._picked_backend = picked_backend
        self._accounts = accounts
        self.summarizer: Final = LLM(picked_assistant_backend, instructions, self)
        self.summarizer.answered.connect(self._on_summarizer_answered)
        self.summarizer.answering_failed.connect(self._on_answering_failed)
        self.summary = None
        self.summary_cutoff: int = 0
        self._count = None
        # How many turns there were when it last failed, so it isn't tried again until there's another turn.
        self._failed = None

    def _on_summarizer_answered(self, text: str):
        self.summary, self.summary_cutoff = text, self._count  # ty: ignore
        self._count = None
        self.compacting_finished.emit()

    def _on_answering_failed(self, error: str):
        self._failed, self._count = self._count, None
        self.compacting_failed.emit(self._failed, error)

    @property
    def running(self) -> bool:
        return self._count is not None

    def restore(self, summary: str | None, cutoff: int):
        self.summary, self.summary_cutoff = (summary, cutoff) if summary else (None, 0)
        self._failed = None

    def forget(self):
        self.summary, self.summary_cutoff = None, 0

    def get_saved_summary(self, count: int) -> tuple[str | None, int]:
        return (self.summary, self.summary_cutoff) if self.summary_cutoff <= count else (None, 0)

    # What the instructions end with once the conversation is compacted. what names the conversation, like "chat".
    def format_summary(self, what: str) -> str:
        return f"\n\nThe {what} so far was compacted to this summary:\n\n{self.summary}" if self.summary else ""

    # Whether to compact automatically before the next turn. count is how many turns there are, and tokens is what the
    # last one took.
    def is_due(self, count: int, tokens: int) -> bool:
        limit = COMPACT_AT * (self._accounts.context_tokens or self._picked_backend.context or CONTEXT_TOKENS)  # ty: ignore
        return self._accounts.auto_compact and count > self.summary_cutoff and tokens >= limit and count != self._failed  # ty: ignore

    # Parts are the turns since the summary, up to count, as text.
    def start(self, count: int, parts: list[str]):
        before = [f"The summary so far:\n\n{self.summary}"] if self.summary else []
        self._count = count
        self.summarizer.ask([{"role": "user", "content": "\n\n---\n\n".join([*before, *parts])}])

    # Returns how many turns it was compacting.
    def cancel(self) -> int | None:
        self.summarizer.cancel()
        count, self._count = self._count, None
        return count
