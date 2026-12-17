from collections.abc import Callable
from pathlib import Path
from typing import Final
from PySide6.QtCore import QObject, QTimer
from gui.dialogues import Attachment
from gui.fonts import Fonts
from gui.markdown import CallLine
from gui.response_blocks import ResponseBlocks
from gui.theme import Theme
from harness.conversation import Conversation
from harness.sessions import MessageStep, TextStep, ToolCallStep
from harness.workspace_files import WorkspaceFiles

import time

import PySide6.QtCore

import ai.attachments
import gui.markdown
import gui.response_blocks
import harness.subagents
import harness.tools
import harness.transcript

# A waiting call's buttons, with Codicons' check and close, and a message's, with refresh, discard and repo-forked.
APPROVE_BUTTON = {"name": "approve", "icon": "\ueab2", "tip": "Allow", "shown": True, "style": "green"}
DENY_BUTTON = {"name": "deny", "icon": "\uea76", "tip": "Don't allow", "shown": True, "style": "red"}
TURN_BUTTONS = [
    {"name": "retry", "icon": "", "tip": "Retry"},
    {"name": "rewind", "icon": "", "tip": "Rewind this message"},
    {"name": "fork", "icon": "", "tip": "Fork from here"},
]
# Codicons' chevrons, after a line whose details can be shown, pointing down while they are.
CHEVRON = "\ueab6"
CHEVRON_OPEN = "\ueab4"
# Shown above the first message after the session was compacted, and while it's being compacted.
COMPACTED_DIVIDER = "Compacted conversation"
COMPACTING_DIVIDER = "Compacting conversation…"
BLOCK_FIELDS = (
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


def make_block(command: str = "", output: str = "", status: int = 0, **fields) -> dict:
    empty = {field: "" for field in BLOCK_FIELDS} | {"command_actions": [], "output_actions": [], "attachments": []}
    return empty | {"command": command, "output": output, "status": status} | fields


# A conversation as a tab's blocks: one block for each turn's message, then one for each reply, which shows the steps
# that came between two of the user's messages. start() returns the row of the first message waiting to be sent,
# which every other block comes before. printed(step) returns what the step's command has printed so far, or None if
# that isn't known.
class ConversationView(QObject):
    # Why compacting failed when no block shows it, as Markdown.
    compacting_failed = PySide6.QtCore.Signal(str)

    def __init__(
        self,
        conversation: Conversation,
        files: WorkspaceFiles,
        theme: Theme,
        fonts: Fonts,
        start: Callable[[], int],
        printed: Callable[[ToolCallStep], bytes | None],
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._conversation = conversation
        self._files = files
        self._theme = theme
        self._fonts = fonts
        self._start = start
        self._printed = printed
        self.blocks: Final = ResponseBlocks(BLOCK_FIELDS, self)
        # The row of each turn's block.
        self.rows = []
        # Where each step shows, as {id(step): {step, row, expanded}}. row is its block's row, or None for a step that
        # shows nowhere, like the harness's notes. expanded is whether its details show. A call that waited to be
        # allowed has preview too.
        self._places = {}
        # _compact_row is the row of a /compact while it compacts. _divider_row is the row of the /compact that last
        # compacted the session, which shows the divider in place of the next message.
        self._compact_row = None
        self._divider_row = None
        # When the turn being worked on was asked, by time.monotonic.
        self._asked = 0.0
        # The steps that changed since they were last shown, as {id(step): step}. What a command prints can come
        # faster than it can be shown.
        self._unshown = {}
        self._show_timer = QTimer(self, singleShot=True)
        self._show_timer.timeout.connect(self._show_unshown)
        self._clock_timer = QTimer(self, interval=100)
        self._clock_timer.timeout.connect(self._show_duration)
        theme.changed.connect(self._show_replies)
        fonts.changed.connect(self._show_replies)

    # Adds a block above those of the waiting messages, and returns its row.
    def add(self, entry: dict) -> int:
        row = self._start()
        self.blocks.insert(row, entry)
        return row

    # Shows the conversation from its start, as when a session is opened. The first summary_cutoff turns are compacted.
    def open(self, summary_cutoff: int):
        self._divider_row = None
        self._places = {}
        self._unshown = {}
        self.rows = []
        self.blocks.keep([])
        for turn in self._conversation.turns:
            self.rows.append(self.blocks.rowCount())
            # A note's turn has no message block: its row is its reply.
            if turn.note:
                self.blocks.append(make_block())
                reply = self.rows[-1]
            else:
                chips = ai.attachments.make_chips([*turn.attached, *turn.included])
                status = 1 if turn.error else 0
                self.blocks.append(make_block(turn.message, status=status, duration=turn.duration, attachments=chips))
                self.blocks.update(self.rows[-1], "command_actions", TURN_BUTTONS)
                reply = None
            for step in turn.steps:
                row = reply
                if isinstance(step, MessageStep) and step.user:
                    row = self.blocks.rowCount()
                    chips = ai.attachments.make_chips([*step.attached, *step.included])
                    self.blocks.append(make_block(step.text, attachments=chips))
                    reply = None
                elif isinstance(step, MessageStep):
                    row = None
                elif reply is None:
                    row = reply = self.blocks.rowCount()
                    self.blocks.append(make_block())
                self._places[id(step)] = {"step": step, "row": row, "expanded": False}
            for row in {self._places[id(step)]["row"] for step in turn.steps if not isinstance(step, MessageStep)}:
                self._show_reply(row)
            if turn.error:
                self.blocks.append(
                    make_block(output=gui.markdown.render(turn.error, self._theme, self._fonts), status=1)
                )
        if 0 < summary_cutoff < len(self.rows):
            self.blocks.update(self.rows[summary_cutoff], "divider", COMPACTED_DIVIDER)

    # The agent started on the turn at index, asked at this time, by time.monotonic.
    def start_turn(self, index: int, asked: float):
        self._forget_places()
        self._asked = asked
        row = self.rows[index]
        self.blocks.update(row, "status", -1)
        self.blocks.update(row, "duration", "")
        self.blocks.update(row, "command_actions", [])
        self._clock_timer.start()

    # Gives a new step of the turn being worked on its place: the reply block of the step before it, or a new block
    # if the step follows a message of the user's.
    def place(self, step: TextStep | ToolCallStep):
        if id(step) in self._places:
            return
        turn = self._conversation.turn
        before = turn.steps[: next(index for index, other in enumerate(turn.steps) if other is step)]
        # The user's messages break a reply. The harness's notes don't.
        steps = [other for other in before if not isinstance(other, MessageStep) or other.user]
        if steps and not isinstance(steps[-1], MessageStep):
            row = self._places[id(steps[-1])]["row"]
        elif turn.note and not steps:
            row = self.rows[self._conversation.replying]
        else:
            row = self.add(make_block())
        self._places[id(step)] = {"step": step, "row": row, "expanded": False}

    # A message given to the agent while it works shows in the block at row, or nowhere if row is None.
    def place_message(self, step: MessageStep, row: int | None):
        self._places[id(step)] = {"step": step, "row": row, "expanded": False}

    # Shows a step as it is now, if it still has a place.
    def show(self, step: TextStep | ToolCallStep):
        self._unshown.pop(id(step), None)
        place = self._places.get(id(step))
        if place is not None and place["row"] is not None:
            self._show_reply(place["row"])

    # Shows a step as it is now, or a moment later if steps were shown only just now.
    def show_soon(self, step: TextStep | ToolCallStep):
        self._unshown[id(step)] = step
        if not self._show_timer.isActive():
            self._show_unshown()

    # The call with the id key that shows in the block at row, or None.
    def find_call(self, row: int, key: str) -> ToolCallStep | None:
        steps = [place["step"] for place in self._places.values() if place["row"] == row]
        return next((step for step in steps if isinstance(step, ToolCallStep) and step.id == key), None)

    # The call waiting to be allowed in the block at row, if one is.
    def find_asking(self, row: int) -> ToolCallStep | None:
        steps = [place["step"] for place in self._places.values() if place["row"] == row]
        return next((step for step in steps if isinstance(step, ToolCallStep) and step.state == "asking"), None)

    # Shows a call's details, or hides them.
    def toggle_details(self, step: ToolCallStep):
        place = self._places[id(step)]
        place["expanded"] = not place["expanded"]
        self._show_reply(place["row"])

    # The turn at index ended. Its block shows how, and the replies that hold the given steps are shown again.
    def end_turn(self, index: int, steps: list[TextStep | ToolCallStep]):
        self._clock_timer.stop()
        self._show_timer.stop()
        self._unshown = {}
        for row in {self._places[id(step)]["row"] for step in steps}:
            self._show_reply(row)
        turn = self._conversation.turns[index]
        row = self.rows[index]
        # A note's turn row is its reply, which an error mustn't color red.
        if turn.note:
            self.blocks.update(row, "status", 0)
        else:
            self.blocks.update(row, "status", 1 if turn.error else 0)
            self.blocks.update(row, "duration", turn.duration)
            self.blocks.update(row, "command_actions", TURN_BUTTONS)
        if turn.error:
            self.add(make_block(output=gui.markdown.render(turn.error, self._theme, self._fonts), status=1))

    # Shows the files of the user's messages again, as after one was deleted.
    def show_attachments(self):

        def show(row: int, files: list[Attachment]):
            chips = ai.attachments.make_chips(files)
            if self.blocks.get(row, "attachments") != chips:
                self.blocks.update(row, "attachments", chips)

        for turn, row in zip(self._conversation.turns, self.rows):
            if not turn.note:
                show(row, [*turn.attached, *turn.included])
            for step in turn.steps:
                place = self._places.get(id(step))
                if isinstance(step, MessageStep) and step.user and place is not None and place["row"] is not None:
                    show(place["row"], [*step.attached, *step.included])

    # The turn at index is asked again, with this message and these chips. The blocks after its own are removed.
    def retry_turn(self, index: int, message: str, chips: list[dict]):
        row = self.rows[index]
        self.blocks.keep(range(row + 1))
        self.blocks.update(row, "command", message)
        self.blocks.update(row, "attachments", chips)

    # Keeps only the first count turns, as the conversation now has, with the blocks that came before the next turn's,
    # like a notice.
    def drop_turns(self, count: int):
        if count < len(self.rows):
            if self._divider_row is not None and self._divider_row >= self.rows[count]:
                self._divider_row = None
            self.blocks.keep(range(self.rows[count]))
            del self.rows[count:]
        self._forget_places()

    # The turns up to count are being compacted. If a /compact asked for it, a block of its own says so. Otherwise the
    # message that waits for it does.
    def show_compacting(self, count: int, asked: bool):
        self._compact_row = self.add(make_block(status=-1, divider=COMPACTING_DIVIDER)) if asked else None
        if not asked and count < len(self.rows):
            self.blocks.update(self.rows[count], "divider", COMPACTING_DIVIDER)

    # Shows how compacting ended. The block of a /compact that asked for it becomes the divider, or shows why it
    # failed. Compacting that started by itself shows a notice only if it failed, since the waiting message shows the
    # divider.
    def end_compacting(self, count: int, text: str, status: int):
        if status == 0:
            self._divider_row = None
            if count < len(self.rows):
                self.blocks.update(self.rows[count], "divider", COMPACTED_DIVIDER)
        row, self._compact_row = self._compact_row, None
        if row is not None and status == 0:
            self.blocks.update(row, "status", 0)
            self.blocks.update(row, "divider", COMPACTED_DIVIDER)
            self._divider_row = row
        elif row is not None:
            self.blocks.update(row, "divider", "")
            self.blocks.update(row, "output", gui.markdown.render(text, self._theme, self._fonts))
            self.blocks.update(row, "status", status)
        elif status:
            if count < len(self.rows):
                self.blocks.update(self.rows[count], "divider", "")
            self.compacting_failed.emit(text)

    # The summary of the first summary_cutoff turns no longer stands, so nothing shows the divider.
    def forget_summary(self, summary_cutoff: int):
        if summary_cutoff < len(self.rows):
            self.blocks.update(self.rows[summary_cutoff], "divider", "")
        if self._divider_row is not None and self._divider_row < self.blocks.rowCount():
            self.blocks.update(self._divider_row, "divider", "")
        self._divider_row = None

    # Forgets the places of the steps the conversation no longer has.
    def _forget_places(self):
        kept = {id(step) for turn in self._conversation.turns for step in turn.steps}
        self._places = {key: place for key, place in self._places.items() if key in kept}

    # Shows the changed steps that are visible: a reply's text as it comes, and what a command prints while its details
    # show.
    def _show_unshown(self):
        start = time.perf_counter()
        rows = set()
        for key, step in self._unshown.items():
            place = self._places.get(key)
            if place is not None and (isinstance(step, TextStep) or place["expanded"]):
                rows.add(place["row"])
        self._unshown = {}
        for row in rows:
            self._show_reply(row)
        self._show_timer.start(max(50, round((time.perf_counter() - start) * 5000)))

    def _show_duration(self):
        if self._conversation.replying is not None:
            took = gui.response_blocks.format_duration(time.monotonic() - self._asked)
            self.blocks.update(self.rows[self._conversation.replying], "duration", took)

    # Shows the reply block at row as it is now: the text of its steps, with its calls as lines among the text, and the
    # details of the calls that were clicked or wait to be allowed. A call that waits gives the block its buttons.
    def _show_reply(self, row: int):

        # A call's line, at the end of the markdown so far. It's red if the call failed, and yellow while it waits to
        # be allowed. printed and preview are as build_details takes them, and shown is whether the line's details
        # show, which its chevron reflects.
        def build_line(step: ToolCallStep, printed: bytes | None, preview: str | None, shown: bool) -> CallLine:
            arguments = step.arguments or {}
            state = step.state
            name = step.name
            tool = harness.tools.find_tool(name)
            doing, done, subject = tool.doing, tool.done, arguments.get(tool.subject, "")
            # kind is how the subject is shown, as code unless set otherwise. after is the text that follows the
            # subject, and ended is the text that follows that once the call is done.
            kind, after, ended = "code", "", ""
            if tool.edits and step.diff:
                diff_lines = step.diff.split("\n")
                added = sum(line.startswith("+") for line in diff_lines)
                removed = sum(line.startswith("-") for line in diff_lines)
                ended = f"  +{added} −{removed}"
            elif name == "run":
                subject = " ".join(str(subject).split())
                subject = subject if len(subject) <= 80 else subject[:79] + "…"
                after = " in the scratchpad" if arguments.get("scratch") is True else ""
                if arguments.get("background"):
                    doing = done = "Started"
                    after += " in the background"
                    if step.code is not None:
                        ended = " · it ended" + (f", exit {step.code}" if step.code else "")
                else:
                    ended += f" · {step.duration}" if step.duration else ""
                    ended += f" · exit {step.code}" if step.code else ""
            elif name == "task":
                kind = "prose"
                if step.reply is not None:
                    ended = " · done"
            elif name == "recall":
                kind = "prose"
                # recall without a query lists every memory.
                if not subject:
                    doing, done = "Recalling memories", "Recalled memories"
            # A call that the checker turned down or couldn't check says why.
            if state == "asking":
                verb, note, style = tool.asks, f" — {step.doubt}" if step.doubt else "", "yellow"
            elif state in ("waiting", "checking", "running"):
                verb, note, style = doing, "…", ""
            elif step.failed:
                verb, note, style = done, f"{ended} — {step.reason}".rstrip(" —"), "red"
            else:
                verb, note, style = done, ended, ""
            if name == "task":
                href = (
                    f"action:transcript:{step.id}"
                    if step.subagent in harness.subagents.SUBAGENTS
                    else f"action:details:{step.id}"
                )
            elif step.artifact:
                href = Path(step.artifact).as_uri()
            else:
                href = f"action:details:{step.id}" if harness.transcript.build_details(step, printed, preview) else ""
            parts = [
                (f"{tool.icon} ", "icon"),
                (f"{verb} " if subject else verb, "prose"),
                (subject, kind),
                (after + note, "prose"),
            ]
            if href.startswith("action:details:"):
                parts += [(" ", "prose"), (CHEVRON_OPEN if shown else CHEVRON, "icon")]
            return CallLine(parts, len(markdown), style, href)

        places = [place for place in self._places.values() if place["row"] == row]
        places = [place for place in places if not isinstance(place["step"], MessageStep)]
        turn = next(
            (
                turn
                for turn in self._conversation.turns
                if places and any(step is places[0]["step"] for step in turn.steps)
            ),
            None,
        )
        if turn is None:
            return
        markdown = ""
        lines: list[CallLine] = []
        for place in places:
            step = place["step"]
            if markdown:
                markdown += "\n\n"
            if isinstance(step, TextStep):
                searching = step is self._conversation.text and self._conversation.searching
                lines += gui.markdown.build_search_lines(step.searches, len(markdown), searching)
                markdown += step.text
                continue
            # What a call waiting to be allowed would change is read once, as it starts to wait.
            if "preview" not in place and step.state == "asking" and harness.tools.find_tool(step.name).edits:
                place["preview"] = harness.tools.preview(self._files, step.name, step.arguments or {})
            printed, preview = self._printed(step), place.get("preview")
            shown = place["expanded"] or step.state == "asking"
            lines.append(build_line(step, printed, preview, shown))
            if shown:
                markdown += harness.transcript.build_details(step, printed, preview)
        last = turn.truncated and self._conversation.replying is None and turn.steps[-1] is places[-1]["step"]
        output = gui.markdown.render(markdown, self._theme, self._fonts, lines, last) if lines or markdown else ""
        asking = any(isinstance(place["step"], ToolCallStep) and place["step"].state == "asking" for place in places)
        self.blocks.update(row, "output", output)
        self.blocks.update(row, "output_actions", [APPROVE_BUTTON, DENY_BUTTON] if asking else [])

    # Replies are rendered again when the theme or the fonts change.
    def _show_replies(self):
        rows = {place["row"] for place in self._places.values() if not isinstance(place["step"], MessageStep)}
        for row in rows:
            self._show_reply(row)
