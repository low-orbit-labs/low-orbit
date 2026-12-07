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
    _finished = PySide6.QtCore.Signal(int, str, bool)

    def __init__(self, key, instructions, parent=None):
        super().__init__(parent)
        self._client = anthropic.Anthropic(api_key=key, timeout=60.0) if key else None
        self._instructions = instructions
        self._current = 0
        self._finished.connect(self._finish)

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
                model="claude-haiku-5-5",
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

        if response.stop_reason == "refusal":
            raise AIError("The request was declined.")
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        if not text:
            raise AIError("The answer was empty.")
        return text

    @PySide6.QtCore.Slot(int, str, bool)
    def _finish(self, number, text, succeeded):
        if number != self._current:
            return
        if succeeded:
            self.answered.emit(text)
        else:
            self.failed.emit(text)
