import base64

import harness.saved_sessions

STOPPED = "The user stopped this."


# A session's turns, each a harness.saved_sessions.Turn, and the one the agent is working on.
class Conversation:
    def __init__(self):
        self.turns = []
        # The index of the turn being worked on, and the text step coming in.
        self.replying = None
        self.text = None

    @property
    def turn(self) -> harness.saved_sessions.Turn | None:
        return None if self.replying is None else self.turns[self.replying]

    def load(self, turns: list[harness.saved_sessions.Turn]):
        self.turns = turns

    # Adds a turn, which keeps its attached and included files as they were when it was sent. Returns its index.
    def begin_turn(
        self,
        text: str,
        attached: list[harness.saved_sessions.Attachment],
        included: list[harness.saved_sessions.Attachment],
        note: bool = False,
    ) -> int:
        turn = harness.saved_sessions.Turn(note=note, message=text, attached=attached, included=included)
        self.turns.append(turn)
        return len(self.turns) - 1

    # The agent starts on the turn at index. What an earlier try at it produced is cleared.
    def start_turn(self, index: int):
        turn = self.turns[index]
        turn.steps = []
        turn.messages = []
        turn.error = None
        turn.duration = ""
        turn.model = ""
        turn.tokens = 0
        turn.truncated = False
        turn.context = 0
        self.replying = index
        self.text = None

    # say, search and answer each return the step they changed or made, or None.
    def say(self, piece: str) -> dict | None:
        if self.replying is None or (self.text is None and not piece.strip()):
            return None
        step = self._start_text()
        step["text"] += piece
        return step

    def search(self, query: str, finished: bool) -> dict | None:
        if self.replying is None:
            return None
        step = self._start_text()
        searches = step["searches"]
        if not finished:
            searches.append({"query": query, "at": len(step["text"]), "searching": True})
        elif searches:
            searches[-1]["searching"] = False
            if query:
                searches[-1]["query"] = query
        return step

    # Ends the text step with the answer's final content. That lacks the leading whitespace the streamed text had, so
    # the searches' positions move back by as much.
    def answer(self, content: str) -> dict | None:
        step, self.text = self.text, None
        if step is None:
            return None
        lead = len(step["text"]) - len(step["text"].lstrip())
        for search in step["searches"]:
            search["at"] = max(0, search["at"] - lead)
            search.pop("searching", None)
        step["text"] = content
        return step

    # Adds an answer's calls, each {id, name, arguments}, as steps, and returns the steps.
    def call(self, calls: list[dict]) -> list[dict]:
        if self.replying is None:
            return []
        steps = [
            {
                "kind": "call",
                "id": call["id"],
                "name": call["name"],
                "arguments": call["arguments"],
                "state": "waiting",
                "content": "",
                "failed": False,
                "duration": "",
            }
            for call in calls
        ]
        self.turn.steps += steps
        return steps

    # Adds a message given to the agent while it works. user is whether the user sent it, rather than the harness.
    def tell(
        self,
        text: str,
        attached: list[harness.saved_sessions.Attachment],
        included: list[harness.saved_sessions.Attachment],
        user: bool,
    ) -> dict:
        step = {"kind": "message", "text": text, "attached": attached, "included": included, "user": user}
        self.turn.steps.append(step)
        return step

    # Adds a request's tokens to the turn's. The latest request's count is how much of the model's context is filled.
    def spend_tokens(self, count: int):
        if self.replying is not None:
            self.turn.tokens += count
            self.turn.context = count

    def truncate(self):
        if self.replying is not None:
            self.turn.truncated = True

    # Ends the turn being worked on, with an error if it failed, and returns it. sent is the messages exchanged with
    # the agent since the turn started, and batch is the steps of its last answer's calls. A call that didn't run, as
    # when the turn was stopped, gets STOPPED as its result, so the conversation can go on from there.
    def end_turn(
        self, error: str | None, took: str, model: str, sent: list[dict], batch: list[dict]
    ) -> harness.saved_sessions.Turn:
        turn = self.turn
        self.replying = None
        # The messages are kept without their attachments, since the message steps keep those.
        messages = [{key: value for key, value in message.items() if key != "attachments"} for message in sent]
        if self.text is not None and self.text["text"].strip():
            messages.append({"role": "assistant", "content": self.text["text"].strip()})
        self.text = None
        if messages and messages[-1]["role"] == "assistant" and messages[-1].get("calls"):
            ran = {step["id"]: step for step in batch if step["state"] in ("done", "failed")}
            results = [
                {
                    "id": call["id"],
                    "name": call["name"],
                    "content": ran[call["id"]]["content"] if call["id"] in ran else STOPPED,
                    "failed": ran[call["id"]]["failed"] if call["id"] in ran else True,
                }
                for call in messages[-1]["calls"]
            ]
            messages.append({"role": "tool", "results": results})
        turn.messages = messages
        turn.error = error
        turn.duration = took
        turn.model = model
        return turn

    # The files changed by the turns from index on, as {path: {before, after}}: each file's content before its first
    # change and after its last.
    def collect_changes(self, index: int = 0) -> dict[str, dict]:
        changes = {}
        for turn in self.turns[index:]:
            for path, change in turn.changes.items():
                changes.setdefault(path, {"before": change["before"]})["after"] = change.get("after")
        return changes

    @property
    def last_output(self) -> str:
        for turn in reversed(self.turns):
            for step in reversed(turn.steps):
                if step["kind"] == "text" and step["text"]:
                    return step["text"]
        return ""

    @property
    def last_error(self) -> str | None:
        return next((turn.error for turn in reversed(self.turns) if turn.error), None)

    # The message of the turn at index joined with those the user sent while the agent worked, and all their files, as
    # (message, attached, included).
    def merge_messages(
        self, index: int
    ) -> tuple[str, list[harness.saved_sessions.Attachment], list[harness.saved_sessions.Attachment]]:
        turn = self.turns[index]
        sent = [step for step in turn.steps if step["kind"] == "message" and step.get("user")]
        message = "\n\n".join(filter(None, [turn.message, *(step["text"] for step in sent)]))
        attached = [*turn.attached, *(file for step in sent for file in step["attached"])]
        included = [*turn.included, *(file for step in sent for file in step["included"])]
        return message, attached, included

    # The messages the agent is sent to start the turn at index: those of the turns from start up to it, then its own
    # message, if that turn exists yet.
    def build_messages(self, start: int, index: int) -> list[dict]:
        def decode_files(items: list[harness.saved_sessions.Attachment]) -> list[dict]:
            files = [{"name": item.name, "type": item.type, "data": base64.b64decode(item.data)} for item in items]
            return files

        def build_user_message(earlier: harness.saved_sessions.Turn) -> dict:
            attachments = decode_files([*earlier.attached, *earlier.included])
            return {"role": "user", "content": earlier.message, "attachments": attachments}

        # An earlier turn's messages. Those sent while the agent worked get their attachments back from their steps.
        def build_followups(earlier: harness.saved_sessions.Turn) -> list[dict]:
            sent = iter(step for step in earlier.steps if step["kind"] == "message")
            messages = []
            for message in earlier.messages:
                if message["role"] == "user" and (step := next(sent, None)) is not None:
                    message = message | {"attachments": decode_files([*step["attached"], *step["included"]])}
                messages.append(message)
            return messages

        messages = []
        for earlier in self.turns[start:index]:
            if earlier.messages:
                messages += [build_user_message(earlier), *build_followups(earlier)]
        if index < len(self.turns):
            messages.append(build_user_message(self.turns[index]))
        return messages

    def _start_text(self) -> dict:
        if self.text is None:
            self.text = {"kind": "text", "text": "", "searches": []}
            self.turn.steps.append(self.text)
        return self.text
