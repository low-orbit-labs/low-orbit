import dataclasses
import html
import json
import re


# What a model is asked, for one answer. Messages are {role, content}, a user's with attachments too, each {name, type,
# data}; with tools, each {name, description, parameters}, an assistant's has calls, each {id, name, arguments},
# followed by {role: "tool", results}, each {id, name, content, failed}. The answer ends early once stopped() is true. A
# search calls searched(query, False) as it starts and searched(query, True) when it ends; an answer cut at its length
# limit calls truncated(). A model's choice fills in who is asked, and the asker the rest.
@dataclasses.dataclass
class Request:
    provider: str
    # Who answers, as its errors name it.
    source: str
    client: object
    model: str
    effort: str
    info: dict
    instructions: str = ""
    messages: list = ()
    search: bool = False
    cache: bool = False
    tools: list = ()
    stopped: object = None
    spend: object = None
    searched: object = None
    truncated: object = None


# What has come of an answer: its text, in pieces, each given to show as it comes; the tools it calls, each {id, name,
# arguments}, arguments None if they weren't valid JSON; and the provider's own answer, {provider, model, items}, which
# is sent back to the same model so it keeps its thinking.
class Reply:
    def __init__(self, show):
        self._show = show
        self.pieces = []
        self.calls = []
        self.native = None
        # Text that comes after a search starts a paragraph of its own.
        self.after_search = False

    def take(self, text):
        if self.after_search and self.pieces:
            text = "\n\n" + text
        self.after_search = False
        self.pieces.append(text)
        self._show(text)

    def text(self):
        return "".join(self.pieces)

    # The text, with the pages it cites listed at the end, from their titles by their addresses.
    def cited(self, sources):
        if not sources:
            return self.text()
        links = []
        for url, title in sources.items():
            # Escaped, so the brackets and asterisks in it show as they are.
            title = re.sub(r"([\\`*_\[\]<>])", r"\\\1", title)
            links.append(f"- [{title}](<{url}>)")
        return self.text().rstrip() + "\n\n**Sources**\n\n" + "\n".join(links)


# A message's text, with its text files in it, each in a tag with its name, and its other files, like images and PDFs,
# which each API takes as parts of their own.
def split(message):
    files = message.get("attachments") or []
    texts = [
        f'<file name="{html.escape(file["name"])}">\n{file["data"].decode()}\n</file>'
        for file in files
        if file["type"] == "text/plain"
    ]
    text = "\n\n".join([*texts, message["content"]]).strip() if texts else message["content"]
    return text, [file for file in files if file["type"] != "text/plain"]


# A call's arguments from the JSON they came as, or None if they aren't valid.
def parsed(arguments):
    try:
        value = json.loads(arguments or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
