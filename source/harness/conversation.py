import base64
import copy

STOPPED = "The user stopped this."


# A turn as it starts, with these of its fields.
def new_turn(**fields):
    turn = {"note": False, "message": "", "steps": [], "messages": [], "error": None, "duration": "", "model": ""}
    turn |= {"tokens": 0, "truncated": False, "changes": {}, "attached": [], "included": [], "context": 0}
    return turn | fields


# A session's turns, and the one the agent works on. A turn is {message, steps, messages, error, duration, model,
# tokens, truncated, changes, attached, included, context, note}: messages are what later turns are sent, changes are
# {path: {before, after}}. A step is {kind: "text", text, searches}, {kind: "call", id, name, arguments, state, content,
# failed, reason, duration}, or {kind: "message", text, attached, included, user}, a message given with the calls'
# results.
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

    # A turn keeps what it was sent with: the files attached, and those its message includes, as they were then. Gives
    # its index.
    def begin(self, text, attached, included, note=False):
        self.turns.append(new_turn(note=note, message=text, attached=attached, included=included))
        return len(self.turns) - 1

    # The agent starts on the turn at index, in place of what came of it before.
    def start(self, index):
        self.turns[index].update(
            steps=[], messages=[], error=None, duration="", model="", tokens=0, truncated=False, context=0
        )
        self.replying = index
        self.text = None

    # Each of these gives the step it changed, or made, if it did.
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

    # An answer's text ends as it was given, which lacks the space it came with at its start, so its searches move up
    # as much.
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

    # The calls of an answer, each as {id, name, arguments}, as their steps.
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

    # A message given to the agent while it works: yours, or else the harness's note.
    def tell(self, text, attached, included, user):
        step = {"kind": "message", "text": text, "attached": attached, "included": included, "user": user}
        self.turn["steps"].append(step)
        return step

    # Each request's tokens, which the last of says how much of the model's context the session fills.
    def spend(self, count):
        if self.replying is not None:
            self.turn["tokens"] += count
            self.turn["context"] = count

    def truncate(self):
        if self.replying is not None:
            self.turn["truncated"] = True

    # Ends the turn being worked on, with an error if it failed, and gives it. Sent is what the agent was sent and
    # answered since it started; batch is its last answer's calls. An answer whose calls didn't all run, as when it
    # was stopped, is given that, so the conversation can go on from it.
    def end(self, error, took, model, sent, batch):
        turn = self.turn
        self.replying = None
        # The messages sent while it worked are kept without their files, which their steps keep.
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

    # The files the turns from index on changed, each as {before, after}: what it had before the first, and after the
    # last.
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

    # The message of the turn at index with those sent while it worked, and all their files, as (message, attached,
    # included).
    def merged(self, index):
        turn = self.turns[index]
        sent = [step for step in turn["steps"] if step["kind"] == "message" and step.get("user")]
        message = "\n\n".join(filter(None, [turn["message"], *(step["text"] for step in sent)]))
        attached = [*turn["attached"], *(file for step in sent for file in step["attached"])]
        included = [*turn["included"], *(file for step in sent for file in step["included"])]
        return message, attached, included

    # These of its turns as they're saved.
    def saved(self, turns):
        return copy.deepcopy(turns)

    # The messages the agent starts the turn at index on: the turns from start that came before it, and then its own
    # message, if it has one yet.
    def messages(self, start, index):
        def files(items):
            return [
                {"name": item["name"], "type": item["type"], "data": base64.b64decode(item["data"])} for item in items
            ]

        def asked(earlier):
            attachments = files([*earlier["attached"], *earlier["included"]])
            return {"role": "user", "content": earlier["message"], "attachments": attachments}

        # What came of an earlier turn, with the files of the messages sent while it worked, which their steps keep.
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
