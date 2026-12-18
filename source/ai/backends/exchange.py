from collections.abc import Callable, Sequence
from dataclasses import dataclass

import html
import json
import re


class AIError(Exception):
    pass


# One request to a model. Messages are {role, content}. A user's may have attachments, each {name, mime_type, data}. Tools
# are each {name, description, parameters}. An assistant's message that calls them has calls, each {id, name,
# arguments}, and is followed by {role: "tool", results}, each result {id, name, content, failed}. The answer ends
# early once stopped() is true. A search calls searched(query, False) when it starts and searched(query, True) when it
# ends. A PickedBackend fills in who is asked, and the asker the rest.
@dataclass
class ModelRequest:
    provider: str
    # Who answers, as error messages name it.
    source: str
    client: object
    model: str
    effort: str | None
    info: dict | None
    instructions: str = ""
    messages: Sequence[dict] = ()
    search_is_allowed: bool = False
    cache: bool = False
    tools: Sequence[dict] = ()
    stopped: Callable[[], bool] | None = None
    tokens_used: Callable[[int], None] | None = None
    searched: Callable[[str, bool], None] | None = None


# An answer as it arrives. Its text comes in pieces, each passed to show. sources are the pages it cites, as {address:
# title}. calls are the tools it calls, each {id, name, arguments}, with arguments None if they weren't valid JSON.
# native is the provider's own form of the answer, {provider, model, items}, which is sent back to the same model so it
# keeps its thinking. truncated is whether it was cut at its length limit.
class ModelReply:
    def __init__(self, show: Callable[[str], None]):
        self._show = show
        self.pieces = []
        self.sources = {}
        self.calls = []
        self.native = None
        self.truncated = False
        # Text that comes after a search starts a paragraph of its own.
        self.after_search = False

    # The whole answer's text, with the pages it cites listed at the end.
    @property
    def content(self) -> str:
        text = "".join(self.pieces)
        if self.sources:
            links = []
            for url, title in self.sources.items():
                # Escaped, so the brackets and asterisks in it show as they are.
                title = re.sub(r"([\\`*_\[\]<>])", r"\\\1", title)
                links.append(f"- [{title}](<{url}>)")
            text = text.rstrip() + "\n\n**Sources**\n\n" + "\n".join(links)
        return text.strip()

    def take(self, text: str):
        if self.after_search and self.pieces:
            text = "\n\n" + text
        self.after_search = False
        self.pieces.append(text)
        self._show(text)


# A message's text and its files. Text files go into the text, each in a tag with its name. Other files, like images
# and PDFs, are given apart, since each API takes them as parts of their own.
def split(message: dict) -> tuple[str, list[dict]]:
    files = message.get("attachments") or []
    texts = [
        f'<file name="{html.escape(file["name"])}">\n{file["data"].decode()}\n</file>'
        for file in files
        if file["mime_type"] == "text/plain"
    ]
    text = "\n\n".join([*texts, message["content"]]).strip() if texts else message["content"]
    return text, [file for file in files if file["mime_type"] != "text/plain"]


# A call's arguments from the JSON they came as, or None if they aren't valid.
def parse_arguments(arguments: str | None) -> dict | None:
    try:
        value = json.loads(arguments or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
