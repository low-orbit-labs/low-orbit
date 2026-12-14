import collections.abc
import dataclasses
import html
import json
import re


# One request to a model. Messages are {role, content}. A user's may have attachments, each {name, type, data}. Tools
# are each {name, description, parameters}. An assistant's message that calls them has calls, each {id, name,
# arguments}, and is followed by {role: "tool", results}, each result {id, name, content, failed}. The answer ends
# early once stopped() is true. A search calls searched(query, False) when it starts and searched(query, True) when it
# ends. A BackendChoice fills in who is asked, and the asker the rest.
@dataclasses.dataclass
class ModelRequest:
    provider: str
    # Who answers, as error messages name it.
    source: str
    client: object
    model: str
    effort: str | None
    info: dict | None
    instructions: str = ""
    messages: collections.abc.Sequence[dict] = ()
    search_is_allowed: bool = False
    cache: bool = False
    tools: collections.abc.Sequence[dict] = ()
    stopped: collections.abc.Callable[[], bool] | None = None
    spend: collections.abc.Callable[[int], None] | None = None
    searched: collections.abc.Callable[[str, bool], None] | None = None


# An answer as it arrives. Its text comes in pieces, each passed to show. calls are the tools it calls, each {id, name,
# arguments}, with arguments None if they weren't valid JSON. native is the provider's own form of the answer,
# {provider, model, items}, which is sent back to the same model so it keeps its thinking. truncated is whether it was
# cut at its length limit.
class ModelReply:
    def __init__(self, show: collections.abc.Callable[[str], None]):
        self._show = show
        self.pieces = []
        self.calls = []
        self.native = None
        self.truncated = False
        # Text that comes after a search starts a paragraph of its own.
        self.after_search = False

    def take(self, text: str):
        if self.after_search and self.pieces:
            text = "\n\n" + text
        self.after_search = False
        self.pieces.append(text)
        self._show(text)

    @property
    def text(self) -> str:
        return "".join(self.pieces)

    # The text with the cited pages listed at the end. sources is {address: title}.
    def cite(self, sources: dict) -> str:
        if not sources:
            return self.text
        links = []
        for url, title in sources.items():
            # Escaped, so the brackets and asterisks in it show as they are.
            title = re.sub(r"([\\`*_\[\]<>])", r"\\\1", title)
            links.append(f"- [{title}](<{url}>)")
        return self.text.rstrip() + "\n\n**Sources**\n\n" + "\n".join(links)


# A message's text and its files. Text files go into the text, each in a tag with its name. Other files, like images
# and PDFs, are given apart, since each API takes them as parts of their own.
def split(message: dict) -> tuple[str, list[dict]]:
    files = message.get("attachments") or []
    texts = [
        f'<file name="{html.escape(file["name"])}">\n{file["data"].decode()}\n</file>'
        for file in files
        if file["type"] == "text/plain"
    ]
    text = "\n\n".join([*texts, message["content"]]).strip() if texts else message["content"]
    return text, [file for file in files if file["type"] != "text/plain"]


# A call's arguments from the JSON they came as, or None if they aren't valid.
def parse_arguments(arguments: str | None) -> dict | None:
    try:
        value = json.loads(arguments or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
