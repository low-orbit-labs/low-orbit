import PySide6.QtCore

import ai.llm

# It's due once the last request reached this much of the model's context window, or of CONTEXT when its provider
# doesn't say how big that is.
COMPACT_AT = 0.8
CONTEXT = 128_000


# Compacts a conversation: the assistant summarizes its turns, and those before the summary's are then sent only as its
# text. The summary is kept as {text, turns}, with how many turns it covers.
class Compactor(PySide6.QtCore.QObject):
    finished = PySide6.QtCore.Signal()
    # How many turns it was compacting, and why it couldn't.
    failed = PySide6.QtCore.Signal(int, str)
    tokens_changed = PySide6.QtCore.Signal()

    def __init__(self, choice, assistant_choice, providers, instructions, parent=None):
        super().__init__(parent)
        self._choice = choice
        self._providers = providers
        self._llm = ai.llm.LLM(assistant_choice, instructions, self)
        self._llm.answered.connect(self._take)
        self._llm.failed.connect(self._fail)
        self._llm.tokens_changed.connect(self.tokens_changed)
        self.summary = None
        self._count = None
        # How many turns there were when it last failed, so it isn't tried again before another.
        self._failed = None

    @property
    def tokens(self):
        return self._llm.tokens

    @property
    def running(self):
        return self._count is not None

    @property
    def covered(self):
        return self.summary["turns"] if self.summary else 0

    def restore(self, summary):
        self.summary = summary if isinstance(summary, dict) and summary.get("text") else None
        self._failed = None

    def forget(self):
        self.summary = None

    def saved(self, count):
        return self.summary if self.summary and self.covered <= count else None

    # What the instructions end with once it's compacted, for a conversation called what, like chat.
    def told(self, what):
        return f"\n\nThe {what} so far was compacted to this summary:\n\n{self.summary['text']}" if self.summary else ""

    # Whether count turns, the last of which took tokens, are compacted by themselves before the next.
    def due(self, count, tokens):
        limit = COMPACT_AT * (self._choice.context() or CONTEXT)
        return self._providers.auto_compact and count > self.covered and tokens >= limit and count != self._failed

    # Parts are the turns since the summary, up to count, as text.
    def start(self, count, parts):
        before = [f"The summary so far:\n\n{self.summary['text']}"] if self.summary else []
        self._count = count
        self._llm.ask([{"role": "user", "content": "\n\n---\n\n".join([*before, *parts])}])

    # Gives how many turns it was compacting.
    def cancel(self):
        self._llm.cancel()
        count, self._count = self._count, None
        return count

    def _take(self, text):
        self.summary = {"text": text, "turns": self._count}
        self._count = None
        self.finished.emit()

    def _fail(self, error):
        self._failed, self._count = self._count, None
        self.failed.emit(self._failed, error)
