import PySide6.QtCore

import ai.llm
import harness.transcript

# What the assistant is told, to judge whether a message sent while the agent works is given to it at once, or waits
# for its work to end.
JUDGING = (
    "An agent is working on a request, and the user sent another message while it works. Reply with only now if the "
    "message is about the work in progress, like a correction, a change of plan, more detail or a question about it, "
    "so the agent should see it right away; or with only wait if it's a separate request, for once the agent is done."
)
# A message waiting's button, Codicons' send, which gives it to the agent at once.
SEND_NOW = {"name": "send", "icon": "\uec0f", "tip": "Send now", "shown": True}


# The messages you sent while the agent works, which wait for it, each as {text, attached, included, send}: send is
# whether it's given to the agent with its calls' next results, as the assistant judges or you choose, or None until
# that's judged. They show as the last blocks, in order. Working gives the turn the agent works on, or None.
class Queue(PySide6.QtCore.QObject):
    def __init__(self, blocks, choice, working, parent=None):
        super().__init__(parent)
        self._blocks = blocks
        self._working = working
        self.items = []
        # Judges them one at a time: the one it's judging. One it can't judge waits.
        self.judge = ai.llm.LLM(choice, JUDGING, self)
        self.judge.answered.connect(lambda answer: self._take_judgment(answer.strip().lower().startswith("now")))
        self.judge.failed.connect(lambda error: self._take_judgment(False))
        self._judging = None

    # The row of the first, which every other block comes before.
    @property
    def start(self):
        return self._blocks.rowCount() - len(self.items)

    # Entry is the message's block.
    def add(self, text, attached, included, entry):
        self.items.append({"text": text, "attached": attached, "included": included, "send": None})
        actions = [SEND_NOW] if self._working() is not None else []
        self._blocks.append(entry | {"command_actions": actions})
        self._judge_next()

    # The agent started on a turn, so they can now be given to it.
    def offer(self):
        for position in range(len(self.items)):
            self._blocks.update(self.start + position, "command_actions", [SEND_NOW])
        self._judge_next()

    # The message at row is to be sent now, as its button says.
    def send(self, row):
        position = row - self.start
        if self._working() is not None and 0 <= position < len(self.items):
            self._mark(self.items[position], True)

    # Takes out those to be sent now, their blocks moved up above the rest, and gives each with its row.
    def take_sent(self):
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

    # The agent's turn ended, so they're judged again in the next.
    def hold(self):
        self.judge.cancel()
        self._judging = None
        for position, item in enumerate(self.items):
            item["send"] = None
            self._blocks.update(self.start + position, "command_actions", [])

    # Takes out the first, to start a turn, and gives it with its row.
    def pop(self):
        row = self.start
        self._blocks.update(row, "status", 0)
        return self.items.pop(0), row

    # Takes them all out, with their blocks, and gives them.
    def clear(self):
        waiting, self.items = self.items, []
        self.judge.cancel()
        self._judging = None
        if waiting:
            self._blocks.keep(range(self._blocks.rowCount() - len(waiting)))
        return waiting

    # Asks the assistant whether the first that isn't judged yet is to be sent now, from what the agent was asked and
    # said last.
    def _judge_next(self):
        turn = self._working()
        if self._judging is not None or turn is None:
            return
        item = next((item for item in self.items if item["send"] is None), None)
        if item is None:
            return
        self._judging = item
        said = harness.transcript.last_text(turn)
        parts = [f"The request:\n\n{turn['message']}"]
        if said:
            parts.append(f"What the agent said last:\n\n{said[-2000:]}")
        parts.append(f"The new message:\n\n{item['text']}")
        self.judge.ask([{"role": "user", "content": "\n\n".join(parts)}])

    def _take_judgment(self, now):
        item, self._judging = self._judging, None
        if item is not None:
            self._mark(item, now)

    # One to be sent now has no Send now button.
    def _mark(self, item, now):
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
