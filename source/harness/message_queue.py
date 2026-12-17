from collections.abc import Callable
from typing import Final
from PySide6.QtCore import QObject
from ai.llm import LLM
from ai.picked_backend import PickedBackend
from gui.dialogues import Attachment
from gui.response_blocks import ResponseBlocks
from harness.sessions import SessionTurn

import harness.transcript

# The assistant's instructions for judging whether a message sent while the agent works is given to the agent at once
# or waits for the work to end.
JUDGING_INSTRUCTIONS = (
    "An agent is working on a request, and the user sent another message while it works. Reply with only now if the "
    "message is about the work in progress, like a correction, a change of plan, more detail or a question about it, "
    "so the agent should see it right away; or with only wait if it's a separate request, for once the agent is done."
)
# The button on a waiting message that gives it to the agent at once. Its icon is Codicons' send.
SEND_NOW_BUTTON = {"name": "send", "icon": "\uec0f", "tip": "Send now", "shown": True}


# The messages the user sent while the agent works, which wait, each {text, attached, included, send}. send is whether
# the message goes to the agent with its calls' next results, as the assistant judged or the user picked, or None until
# it's judged. Their blocks are the last ones, in order. working() returns the turn the agent is working on, or None.
class MessageQueue(QObject):
    def __init__(
        self,
        blocks: ResponseBlocks,
        picked_backend: PickedBackend,
        working: Callable[[], SessionTurn | None],
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._blocks = blocks
        self._working = working
        self.items = []
        # Judges the messages one at a time. _judging is the one being judged. A message it can't judge waits.
        self.judge: Final = LLM(picked_backend, JUDGING_INSTRUCTIONS, self)
        self.judge.answered.connect(lambda answer: self._take_judgment(answer.strip().lower().startswith("now")))
        self.judge.answering_failed.connect(lambda error: self._take_judgment(False))
        self._judging = None

    # The row of the first waiting message. Every other block comes before it.
    @property
    def start(self) -> int:
        return self._blocks.rowCount() - len(self.items)

    # Entry is the message's block.
    def add(
        self,
        text: str,
        attached: list[Attachment],
        included: list[Attachment],
        entry: dict,
    ):
        self.items.append({"text": text, "attached": attached, "included": included, "send": None})
        actions = [SEND_NOW_BUTTON] if self._working() is not None else []
        self._blocks.append(entry | {"command_actions": actions})
        self._judge_next()

    # The agent started on a turn, so the waiting messages can now be given to it.
    def offer(self):
        for position in range(len(self.items)):
            self._blocks.update(self.start + position, "command_actions", [SEND_NOW_BUTTON])
        self._judge_next()

    # The message at row is to be sent now, as its button says.
    def send(self, row: int):
        position = row - self.start
        if self._working() is not None and 0 <= position < len(self.items):
            self._mark(self.items[position], True)

    # Every waiting message is to be sent now, as the Send now keybinding asks.
    def send_all(self):
        if self._working() is None:
            return
        self.judge.cancel()
        self._judging = None
        for position, item in enumerate(self.items):
            item["send"] = True
            self._blocks.update(self.start + position, "command_actions", [])

    # Removes the messages to be sent now, moving their blocks above the rest, and returns each as (item, row).
    def take_sent(self) -> list[tuple[dict, int]]:
        sent = []
        for item in [item for item in self.items if item["send"]]:
            start = self.start
            position = next(position for position, queued in enumerate(self.items) if queued is item)
            del self.items[position]
            self._blocks.move(start + position, start)
            self._blocks.update(start, "status", 0)
            self._blocks.update(start, "command_actions", [])
            sent.append((item, start))
        return sent

    # The agent's turn ended, so the waiting messages are judged again in the next one.
    def hold(self):
        self.judge.cancel()
        self._judging = None
        for position, item in enumerate(self.items):
            item["send"] = None
            self._blocks.update(self.start + position, "command_actions", [])

    # Removes the first waiting message, to start a turn with it, and returns (item, row).
    def pop(self) -> tuple[dict, int]:
        row = self.start
        self._blocks.update(row, "status", 0)
        return self.items.pop(0), row

    # Removes all the waiting messages, with their blocks, and returns the messages.
    def clear(self) -> list[dict]:
        waiting, self.items = self.items, []
        self.judge.cancel()
        self._judging = None
        if waiting:
            self._blocks.keep(range(self._blocks.rowCount() - len(waiting)))
        return waiting

    # Asks the assistant whether the first message not yet judged should be sent now, given what the agent was asked
    # and what it said last.
    def _judge_next(self):
        turn = self._working()
        if self._judging is not None or turn is None:
            return
        item = next((item for item in self.items if item["send"] is None), None)
        if item is None:
            return
        self._judging = item
        said = harness.transcript.get_last_text(turn)
        parts = [f"The request:\n\n{turn.message}"]
        if said:
            parts.append(f"What the agent said last:\n\n{said[-2000:]}")
        parts.append(f"The new message:\n\n{item['text']}")
        self.judge.ask([{"role": "user", "content": "\n\n".join(parts)}])

    def _take_judgment(self, now: bool):
        item, self._judging = self._judging, None
        if item is not None:
            self._mark(item, now)

    # A message to be sent now loses its Send now button.
    def _mark(self, item: dict, now: bool):
        position = next((position for position, queued in enumerate(self.items) if queued is item), None)
        if position is None:
            return
        item["send"] = now
        if now:
            self._blocks.update(self.start + position, "command_actions", [])
        if self._judging is item:
            self.judge.cancel()
            self._judging = None
        self._judge_next()
