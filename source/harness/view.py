import html
import time

import PySide6.QtCore

import ai.attachments
import gui.markdown
import gui.response_blocks
import harness.subagents
import harness.tools
import harness.transcript

# A waiting call's buttons, Codicons' check and close; and a message's, refresh and discard.
APPROVE = {"name": "approve", "icon": "", "tip": "Allow", "shown": True, "style": "green"}
DENY = {"name": "deny", "icon": "", "tip": "Don't allow", "shown": True, "style": "red"}
MESSAGE_BUTTONS = [
    {"name": "retry", "icon": "", "tip": "Retry"},
    {"name": "rewind", "icon": "", "tip": "Rewind this message"},
    {"name": "fork", "icon": "", "tip": "Fork from here"},
]
# Shown above the first message after the session was compacted, and while it's being compacted.
DIVIDER = "Compacted conversation"
COMPACTING = "Compacting conversation…"
FIELDS = (
    "command",
    "output",
    "status",
    "duration",
    "command_actions",
    "output_actions",
    "output_note",
    "divider",
    "attachments",
)


def block(command="", output="", status=0, **fields):
    empty = {field: "" for field in FIELDS} | {"command_actions": [], "output_actions": [], "attachments": []}
    return empty | {"command": command, "output": output, "status": status} | fields


# A conversation as a tab's blocks: a block for each turn's message, and after it, one for each reply, which shows the
# steps that came between your messages. Start gives the row of the first message waiting to be sent, which every
# other block comes before; printed gives what a step's command has printed so far, or None if that isn't known.
class View(PySide6.QtCore.QObject):
    def __init__(self, conversation, files, theme, fonts, start, printed, parent=None):
        super().__init__(parent)
        self._conversation = conversation
        self._files = files
        self._theme = theme
        self._fonts = fonts
        self._start = start
        self._printed = printed
        self.blocks = gui.response_blocks.ResponseBlocks(FIELDS, self)
        # The row of each turn's block.
        self.rows = []
        # Where each step shows, by its id, as {step, row, expanded}: its block's row, None for one that shows nowhere,
        # like the harness's notes, and whether its details show; and preview, for a call that waited to be allowed.
        self._places = {}
        # The row of the /compact that asked for the compacting, if one did; and the row of the /compact that compacted
        # it last, which shows the divider in place of the next message.
        self._compact_row = None
        self._divider_row = None
        # When the turn being worked on was asked, by time.monotonic.
        self._asked = 0.0
        # The steps that changed since they were shown, by their ids, as what a command prints comes faster than it
        # can be shown.
        self._unshown = {}
        self._show_timer = PySide6.QtCore.QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._clock_timer = PySide6.QtCore.QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)
        theme.changed.connect(self._show_replies)
        fonts.changed.connect(self._show_replies)

    # Adds a block above those of the messages waiting, and gives its row.
    def add(self, entry):
        row = self._start()
        self.blocks.insert(row, entry)
        return row

    def notice(self, text, failed):
        self.add(block(output=gui.response_blocks.notice(text), status=int(failed)))

    # Shows the conversation from its start, as when a session is opened. Covered is how many turns are compacted.
    def open(self, covered):
        self._divider_row = None
        self._places = {}
        self._unshown = {}
        self.rows = []
        self.blocks.keep([])
        for turn in self._conversation.turns:
            self.rows.append(self.blocks.rowCount())
            # A note's turn has no message block: its row is its reply.
            if turn.get("note"):
                self.blocks.append(block())
                reply = self.rows[-1]
            else:
                chips = ai.attachments.chips([*turn["attached"], *turn["included"]])
                status = 1 if turn["error"] else 0
                self.blocks.append(block(turn["message"], status=status, duration=turn["duration"], attachments=chips))
                self.blocks.update(self.rows[-1], "command_actions", MESSAGE_BUTTONS)
                reply = None
            for step in turn["steps"]:
                row = reply
                if step["kind"] == "message" and step.get("user"):
                    row = self.blocks.rowCount()
                    chips = ai.attachments.chips([*step["attached"], *step["included"]])
                    self.blocks.append(block(step["text"], attachments=chips))
                    reply = None
                elif step["kind"] == "message":
                    row = None
                elif reply is None:
                    row = reply = self.blocks.rowCount()
                    self.blocks.append(block())
                self._places[id(step)] = {"step": step, "row": row, "expanded": False}
            for row in {self._places[id(step)]["row"] for step in turn["steps"] if step["kind"] != "message"}:
                self._show_reply(row)
            if turn["error"]:
                self.blocks.append(block(output=html.escape(turn["error"]), status=1))
        if 0 < covered < len(self.rows):
            self.blocks.update(self.rows[covered], "divider", DIVIDER)

    # The agent started on the turn at index, asked at this time, by time.monotonic.
    def start(self, index, asked):
        self._forget()
        self._asked = asked
        row = self.rows[index]
        self.blocks.update(row, "status", -1)
        self.blocks.update(row, "duration", "")
        self.blocks.update(row, "command_actions", [])
        self._clock_timer.start()

    # Gives what the agent says or calls next its place in the turn being worked on: the reply block of the step
    # before it, unless a message came after that, which a new one follows.
    def place(self, step):
        if id(step) in self._places:
            return
        turn = self._conversation.turn
        before = turn["steps"][: next(index for index, other in enumerate(turn["steps"]) if other is step)]
        # Your messages break a reply; the harness's notes don't.
        steps = [other for other in before if other["kind"] != "message" or other.get("user")]
        if steps and steps[-1]["kind"] != "message":
            row = self._places[id(steps[-1])]["row"]
        elif turn.get("note") and not steps:
            row = self.rows[self._conversation.replying]
        else:
            row = self.add(block())
        self._places[id(step)] = {"step": step, "row": row, "expanded": False}

    # A message given to the agent while it works shows in the block at row, or nowhere, with None.
    def sent(self, step, row):
        self._places[id(step)] = {"step": step, "row": row, "expanded": False}

    # Shows a step as it is now, if it still has a place.
    def show(self, step):
        self._unshown.pop(id(step), None)
        place = self._places.get(id(step))
        if place is not None and place["row"] is not None:
            self._show_reply(place["row"])

    # Shows a step as it is now, or soon, if one was shown only just now.
    def show_soon(self, step):
        self._unshown[id(step)] = step
        if not self._show_timer.isActive():
            self._show_unshown()

    # The call with this id that shows in the block at row, if one does.
    def call_at(self, row, key):
        steps = [place["step"] for place in self._places.values() if place["row"] == row]
        return next((step for step in steps if step["kind"] == "call" and step["id"] == key), None)

    # The call waiting to be allowed in the block at row, if one is.
    def asking(self, row):
        steps = [place["step"] for place in self._places.values() if place["row"] == row]
        return next((step for step in steps if step["kind"] == "call" and step["state"] == "asking"), None)

    # Shows a call's details, or hides them.
    def toggle(self, step):
        place = self._places[id(step)]
        place["expanded"] = not place["expanded"]
        self._show_reply(place["row"])

    # The turn at index ended: its block says how, and the replies these steps are in show again.
    def end(self, index, steps):
        self._clock_timer.stop()
        self._show_timer.stop()
        self._unshown = {}
        for row in {self._places[id(step)]["row"] for step in steps}:
            self._show_reply(row)
        turn = self._conversation.turns[index]
        row = self.rows[index]
        # A note's turn row is its reply, which an error mustn't color red.
        if turn.get("note"):
            self.blocks.update(row, "status", 0)
        else:
            self.blocks.update(row, "status", 1 if turn["error"] else 0)
            self.blocks.update(row, "duration", turn["duration"])
            self.blocks.update(row, "command_actions", MESSAGE_BUTTONS)
        if turn["error"]:
            self.add(block(output=html.escape(turn["error"]), status=1))

    # The turn at index is asked again, with this message and these chips: what showed after its block goes.
    def retry(self, index, message, chips):
        row = self.rows[index]
        self.blocks.keep(range(row + 1))
        self.blocks.update(row, "command", message)
        self.blocks.update(row, "attachments", chips)

    # Keeps only the first count turns, as the conversation now has, and only what showed before the next, like a
    # notice.
    def drop(self, count):
        if count < len(self.rows):
            if self._divider_row is not None and self._divider_row >= self.rows[count]:
                self._divider_row = None
            self.blocks.keep(range(self.rows[count]))
            del self.rows[count:]
        self._forget()

    # The turns up to count are being compacted. A /compact that asked for it shows so in a block of its own; or else
    # the message waiting for it does.
    def compacting(self, count, asked):
        self._compact_row = self.add(block(status=-1, divider=COMPACTING)) if asked else None
        if not asked and count < len(self.rows):
            self.blocks.update(self.rows[count], "divider", COMPACTING)

    # Shows how compacting ended. The block of the /compact that asked becomes the divider once it's done, or else shows
    # why it isn't. One that came by itself says only if it failed, since the message waiting shows the divider.
    def end_compacting(self, count, text, status):
        if status == 0:
            self._divider_row = None
            if count < len(self.rows):
                self.blocks.update(self.rows[count], "divider", DIVIDER)
        row, self._compact_row = self._compact_row, None
        if row is not None and status == 0:
            self.blocks.update(row, "status", 0)
            self.blocks.update(row, "divider", DIVIDER)
            self._divider_row = row
        elif row is not None:
            self.blocks.update(row, "divider", "")
            self.blocks.update(row, "output", html.escape(text))
            self.blocks.update(row, "status", status)
        elif status:
            if count < len(self.rows):
                self.blocks.update(self.rows[count], "divider", "")
            self.notice(text, True)

    # The summary that covered this many turns no longer stands, so nothing shows the divider.
    def forget_summary(self, covered):
        if covered < len(self.rows):
            self.blocks.update(self.rows[covered], "divider", "")
        if self._divider_row is not None and self._divider_row < self.blocks.rowCount():
            self.blocks.update(self._divider_row, "divider", "")
        self._divider_row = None

    # Forgets the places of the steps the conversation no longer has.
    def _forget(self):
        kept = {id(step) for turn in self._conversation.turns for step in turn["steps"]}
        self._places = {key: place for key, place in self._places.items() if key in kept}

    # A reply's text shows as it comes, and a call's details while they're shown, as what it prints does.
    def _show_unshown(self):
        start = time.perf_counter()
        rows = set()
        for key, step in self._unshown.items():
            place = self._places.get(key)
            if place is not None and (step["kind"] == "text" or place["expanded"]):
                rows.add(place["row"])
        self._unshown = {}
        for row in rows:
            self._show_reply(row)
        self._show_timer.start(max(50, round((time.perf_counter() - start) * 5000)))

    def _show_duration(self):
        if self._conversation.replying is not None:
            took = gui.response_blocks.duration(time.monotonic() - self._asked)
            self.blocks.update(self.rows[self._conversation.replying], "duration", took)

    # Shows the reply block at row as it is now: the text of its steps, with its calls as lines among it, and the
    # details of those clicked, or waiting to be allowed, which it then has the buttons for.
    def _show_reply(self, row):
        places = [place for place in self._places.values() if place["row"] == row]
        places = [place for place in places if place["step"]["kind"] != "message"]
        turn = next(
            (
                turn
                for turn in self._conversation.turns
                if places and any(step is places[0]["step"] for step in turn["steps"])
            ),
            None,
        )
        if turn is None:
            return
        markdown = ""
        lines = []
        searching = False
        for place in places:
            step = place["step"]
            if markdown:
                markdown += "\n\n"
            if step["kind"] == "text":
                start = len(markdown)
                lines += [
                    {"query": search["query"], "at": start + search["at"]}
                    for search in step["searches"]
                    if "query" in search
                ]
                searching = (
                    step is self._conversation.text
                    and bool(step["searches"])
                    and step["searches"][-1].get("searching", False)
                )
                markdown += step["text"]
                continue
            # What a call waiting to be allowed would change is read once, as it starts to wait.
            if "preview" not in place and step["state"] == "asking" and step["name"] in harness.tools.EDITING:
                place["preview"] = harness.tools.preview(self._files, step["name"], step["arguments"] or {})
            printed, preview = self._printed(step), place.get("preview")
            shown = place["expanded"] or step["state"] == "asking"
            line, style, href = harness.transcript.line(step, harness.subagents.SUBAGENTS, printed, preview, shown)
            lines.append({"line": line, "style": style, "href": href, "at": len(markdown)})
            if shown:
                markdown += harness.transcript.details(step, printed, preview)
        last = turn["truncated"] and self._conversation.replying is None and turn["steps"][-1] is places[-1]["step"]
        output = (
            gui.markdown.render(markdown, self._theme, self._fonts, lines, searching, last) if lines or markdown else ""
        )
        asking = any(place["step"]["kind"] == "call" and place["step"]["state"] == "asking" for place in places)
        self.blocks.update(row, "output", output)
        self.blocks.update(row, "output_actions", [APPROVE, DENY] if asking else [])

    # Replies are shown again in a new theme's colors.
    def _show_replies(self):
        rows = {place["row"] for place in self._places.values() if place["step"]["kind"] != "message"}
        for row in rows:
            self._show_reply(row)
