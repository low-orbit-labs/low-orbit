import PySide6.QtCore

import ai.backend_accounts
import ai.backend_choice
import ai.llm

# Compaction is due once the last request used this share of the model's context window, or of CONTEXT when the
# provider doesn't say how big the window is.
COMPACT_AT = 0.8
CONTEXT = 128_000


# Compacts a conversation: the assistant summarizes its turns, and the summary's text is then sent in place of the
# turns it covers. The summary is kept as {text, turns}, where turns is how many it covers.
class Compactor(PySide6.QtCore.QObject):
    finished = PySide6.QtCore.Signal()
    # How many turns it was compacting, and why it couldn't.
    failed = PySide6.QtCore.Signal(int, str)

    def __init__(
        self,
        choice: ai.backend_choice.BackendChoice,
        assistant_choice: ai.backend_choice.BackendChoice,
        accounts: ai.backend_accounts.BackendAccounts,
        instructions: str,
        parent: PySide6.QtCore.QObject | None = None,
    ):
        super().__init__(parent)
        self._choice = choice
        self._accounts = accounts
        self.summarizer = ai.llm.LLM(assistant_choice, instructions, self)
        self.summarizer.answered.connect(self._take_summary)
        self.summarizer.failed.connect(self._fail)
        self.summary = None
        self._count = None
        # How many turns there were when it last failed, so it isn't tried again until there's another turn.
        self._failed = None

    @property
    def running(self) -> bool:
        return self._count is not None

    @property
    def covered(self) -> int:
        return self.summary["turns"] if self.summary else 0

    def restore(self, summary: dict | None):
        self.summary = summary if isinstance(summary, dict) and summary.get("text") else None
        self._failed = None

    def forget(self):
        self.summary = None

    def get_saved_summary(self, count: int) -> dict | None:
        return self.summary if self.summary and self.covered <= count else None

    # What the instructions end with once the conversation is compacted. what names the conversation, like "chat".
    def format_summary(self, what: str) -> str:
        return f"\n\nThe {what} so far was compacted to this summary:\n\n{self.summary['text']}" if self.summary else ""

    # Whether to compact automatically before the next turn. count is how many turns there are, and tokens is what the
    # last one took.
    def is_due(self, count: int, tokens: int) -> bool:
        limit = COMPACT_AT * (self._choice.context or CONTEXT)
        return self._accounts.auto_compact and count > self.covered and tokens >= limit and count != self._failed

    # Parts are the turns since the summary, up to count, as text.
    def start(self, count: int, parts: list[str]):
        before = [f"The summary so far:\n\n{self.summary['text']}"] if self.summary else []
        self._count = count
        self.summarizer.ask([{"role": "user", "content": "\n\n---\n\n".join([*before, *parts])}])

    # Returns how many turns it was compacting.
    def cancel(self) -> int | None:
        self.summarizer.cancel()
        count, self._count = self._count, None
        return count

    def _take_summary(self, text: str):
        self.summary = {"text": text, "turns": self._count}
        self._count = None
        self.finished.emit()

    def _fail(self, error: str):
        self._failed, self._count = self._count, None
        self.failed.emit(self._failed, error)
