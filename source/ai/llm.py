import threading

import anthropic
import PySide6.QtCore


class AIError(Exception):
    pass


def strip_fences(text):
    lines = text.strip().splitlines()
    if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return text.strip()


class LLM(PySide6.QtCore.QObject):
    answered = PySide6.QtCore.Signal(str)
    failed = PySide6.QtCore.Signal(str)
    tokens_changed = PySide6.QtCore.Signal()
    _finished = PySide6.QtCore.Signal(int, str, bool)
    _spent = PySide6.QtCore.Signal(int)

    def __init__(self, key, instructions, parent=None):
        super().__init__(parent)
        self._client = anthropic.Anthropic(api_key=key, timeout=60.0) if key else None
        self._instructions = instructions
        self._current = 0
        self._tokens = 0
        self.model = "claude-haiku-5-5"
        self._finished.connect(self._finish)
        self._spent.connect(self._add_tokens)

    @property
    def tokens(self):
        return self._tokens

    def ask(self, request):
        self._current += 1
        number = self._current

        def work():
            try:
                self._finished.emit(number, self.answer(request), True)
            except AIError as error:
                self._finished.emit(number, str(error), False)

        threading.Thread(target=work, daemon=True).start()

    def cancel(self):
        self._current += 1

    def answer(self, request):
        if self._client is None:
            raise AIError("No Anthropic API key was given.")
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=16000,
                thinking={"type": "disabled"},
                output_config={"effort": "low"},
                system=self._instructions,
                messages=[{"role": "user", "content": request}],
            )
        except anthropic.AuthenticationError:
            raise AIError("Anthropic rejected the API key.") from None
        except anthropic.RateLimitError:
            raise AIError("Anthropic's rate limit was reached. Try again shortly.") from None
        except anthropic.APIStatusError as error:
            raise AIError(f"Anthropic returned an error ({error.status_code}): {error.message}") from None
        except anthropic.APIConnectionError:
            raise AIError("Couldn't reach Anthropic. Check the internet connection.") from None

        used = response.usage
        self._spent.emit(
            used.input_tokens
            + used.output_tokens
            + (used.cache_creation_input_tokens or 0)
            + (used.cache_read_input_tokens or 0)
        )
        if response.stop_reason == "refusal":
            raise AIError("The request was declined.")
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        if not text:
            raise AIError("The answer was empty.")
        return text

    @PySide6.QtCore.Slot(int)
    def _add_tokens(self, count):
        self._tokens += count
        self.tokens_changed.emit()

    @PySide6.QtCore.Slot(int, str, bool)
    def _finish(self, number, text, succeeded):
        if number != self._current:
            return
        if succeeded:
            self.answered.emit(text)
        else:
            self.failed.emit(text)
