import re

# The app's notices and errors are Markdown. These are what would start formatting, HTML or math anywhere in a line;
# an underscore inside a word starts nothing.
SPECIAL = re.compile(r"[\\`*~\[<&$]|(?<!\w)_|_(?!\w)")
# What would make a line a heading, a quote or a list item at its start. A list item's number stays before the escape.
LEADING = re.compile(r"\A(\d{1,9}(?=[.)](?:\s|$))|(?=>|(?:#{1,6}|[-+])(?:\s|$)))")


# Text from elsewhere, like a provider's error, as Markdown that shows it as it is, on one line.
def escape(text: str) -> str:
    text = SPECIAL.sub(r"\\\g<0>", " ".join(text.splitlines()))
    return LEADING.sub(r"\1\\", text, count=1)


# A name from elsewhere, like a file's, as a code span that shows it as it is. Its fence is longer than any run of
# backticks in it, and a backtick at either end is kept off the fence by a space, which Markdown drops.
def make_code_span(text: str) -> str:
    text = " ".join(text.splitlines())
    fence = "`" * (max(map(len, re.findall("`+", text)), default=0) + 1)
    space = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{space}{text}{space}{fence}"
