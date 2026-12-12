import base64
import copy

STOPPED = "The user stopped this."


# A new turn with its default fields, overridden by the given ones.
def new_turn(**fields):
    turn = {"note": False, "message": "", "steps": [], "messages": [], "error": None, "duration": "", "model": ""}
    turn |= {"tokens": 0, "truncated": False, "changes": {}, "attached": [], "included": [], "context": 0}
    return turn | fields


# A session's turns, and the one the agent is working on. A turn is {message, steps, messages, error, duration, model,
# tokens, truncated, changes, attached, included, context, note}. Its messages are what later turns send the agent,
# and its changes are {path: {before, after}}. A step is {kind: "text", text, searches}, {kind: "call", id, name,
# arguments, state, content, failed, reason, duration} or {kind: "message", text, attached, included, user}, which is
# a message given to the agent with the calls' results.
class Conversation:
    def __init__(self):
        self.turns = []
        # The index of the turn being worked on, and the text step coming in.
        self.replying = None
        self.text = None

    @property
    def turn(self):
        return None if self.replying is None else self.turns[self.replying]

    def load(self, turns):
        self.turns = [new_turn(**turn) for turn in turns if isinstance(turn, dict)]

    # Adds a turn, which keeps its attached and included files as they were when it was sent. Returns its index.
    def begin(self, text, attached, included, note=False):
        self.turns.append(new_turn(note=note, message=text, attached=attached, included=included))
        return len(self.turns) - 1

    # The agent starts on the turn at index. What an earlier try at it produced is cleared.
    def start(self, index):
        self.turns[index].update(
            steps=[], messages=[], error=None, duration="", model="", tokens=0, truncated=False, context=0
        )
        self.replying = index
        self.text = None

    # say, search and answer each return the step they changed or made, or None.
    def say(self, piece):
        if self.replying is None or (self.text is None and not piece.strip()):
            return None
        step = self._start_text()
        step["text"] += piece
        return step

    def search(self, query, finished):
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
    def answer(self, content):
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
    def call(self, calls):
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
        self.turn["steps"] += steps
        return steps

    # Adds a message given to the agent while it works. user is whether the user sent it, rather than the harness.
    def tell(self, text, attached, included, user):
        step = {"kind": "message", "text": text, "attached": attached, "included": included, "user": user}
        self.turn["steps"].append(step)
        return step

    # Adds a request's tokens to the turn's. The latest request's count is how much of the model's context is filled.
    def spend(self, count):
        if self.replying is not None:
            self.turn["tokens"] += count
            self.turn["context"] = count

    def truncate(self):
        if self.replying is not None:
            self.turn["truncated"] = True

    # Ends the turn being worked on, with an error if it failed, and returns it. sent is the messages exchanged with
    # the agent since the turn started, and batch is the steps of its last answer's calls. A call that didn't run, as
    # when the turn was stopped, gets STOPPED as its result, so the conversation can go on from there.
    def end(self, error, took, model, sent, batch):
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
        turn.update(messages=messages, error=error, duration=took, model=model)
        return turn

    # The files changed by the turns from index on, as {path: {before, after}}: each file's content before its first
    # change and after its last.
    def changes(self, index=0):
        changes = {}
        for turn in self.turns[index:]:
            for path, change in turn["changes"].items():
                changes.setdefault(path, {"before": change["before"]})["after"] = change.get("after")
        return changes

    def last_output(self):
        for turn in reversed(self.turns):
            for step in reversed(turn["steps"]):
                if step["kind"] == "text" and step["text"]:
                    return step["text"]
        return ""

    def last_error(self):
        return next((turn["error"] for turn in reversed(self.turns) if turn["error"]), None)

    # The message of the turn at index joined with those the user sent while the agent worked, and all their files, as
    # (message, attached, included).
    def merged(self, index):
        turn = self.turns[index]
        sent = [step for step in turn["steps"] if step["kind"] == "message" and step.get("user")]
        message = "\n\n".join(filter(None, [turn["message"], *(step["text"] for step in sent)]))
        attached = [*turn["attached"], *(file for step in sent for file in step["attached"])]
        included = [*turn["included"], *(file for step in sent for file in step["included"])]
        return message, attached, included

    # A copy of the given turns, for saving.
    def saved(self, turns):
        return copy.deepcopy(turns)

    # The messages the agent is sent to start the turn at index: those of the turns from start up to it, then its own
    # message, if that turn exists yet.
    def messages(self, start, index):
        def files(items):
            return [
                {"name": item["name"], "type": item["type"], "data": base64.b64decode(item["data"])} for item in items
            ]

        def asked(earlier):
            attachments = files([*earlier["attached"], *earlier["included"]])
            return {"role": "user", "content": earlier["message"], "attachments": attachments}

        # An earlier turn's messages. Those sent while the agent worked get their attachments back from their steps.
        def followed(earlier):
            sent = iter(step for step in earlier["steps"] if step["kind"] == "message")
            messages = []
            for message in earlier["messages"]:
                if message["role"] == "user" and (step := next(sent, None)) is not None:
                    message = message | {"attachments": files([*step["attached"], *step["included"]])}
                messages.append(message)
            return messages

        messages = []
        for earlier in self.turns[start:index]:
            if earlier["messages"]:
                messages += [asked(earlier), *followed(earlier)]
        if index < len(self.turns):
            messages.append(asked(self.turns[index]))
        return messages

    def _start_text(self):
        if self.text is None:
            self.text = {"kind": "text", "text": "", "searches": []}
            self.turn["steps"].append(self.text)
        return self.text
