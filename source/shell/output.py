from collections.abc import Callable, Iterator
from pyte import ByteStream, Screen
from pyte.screens import Char

import collections
import html
import itertools
import re
import socket
import urllib.parse

# The private modes by which programs like vim switch to a screen of their own, and back when they quit.
ALTERNATE_SCREEN = {47, 1047, 1049}

# A link a program prints with OSC 8. It lasts until the program prints a link to nothing.
LINK = re.compile(rb"\x1b\]8;[^;\x07\x1b]*;([^\x07\x1b]*)(?:\x07|\x1b\\)")
# A web address printed as text. The punctuation that ends its sentence, or a bracket around it, isn't part of it.
URL = re.compile(r"https?://(?:[^\s<>\"'`()]|\([^\s<>\"'`()]*\))+(?<![.,;:!?])")

# pyte's cell with one more field, the link it's part of.
Cell = collections.namedtuple("Cell", (*Char._fields, "link"), defaults=(*Char._field_defaults.values(), ""))


def make_palette(theme) -> dict[str, str]:
    colors = {
        "foreground": theme.get_color("text").name(),
        "background": theme.get_color("surface").name(),
        "link": theme.get_color("accent").name(),
    }
    pyte_names = ("black", "red", "green", "brown", "blue", "magenta", "cyan", "white")
    for name, color in zip(pyte_names, theme.ansi):
        colors[name] = colors["bright" + name] = color.name()
    return colors


class Output(Screen):
    def __init__(self, columns: int, lines: int, colors: dict[str, str], reply: Callable[[str], None]):
        super().__init__(columns, lines)
        self._stream = ByteStream(self)
        self._colors = colors
        self._reply = reply
        # Every showing lays out all of these, so older lines are dropped.
        self._scrolled = collections.deque(maxlen=5000)
        # The output's own lines, set aside while a program shows its own screen, and None otherwise.
        self._main = None
        self._unread = b""

    @property
    def application_keys(self) -> bool:
        return 1 << 5 in self.mode

    @property
    def alternate(self) -> bool:
        return self._main is not None

    @property
    def default_char(self):
        return Cell(*super().default_char)  # ty: ignore

    def reset(self):
        super().reset()
        # pyte's cursor starts with pyte's kind of cell, which has no link.
        self.cursor.attrs = self.default_char

    def feed(self, data: bytes):

        def follow(link: bytes):
            # ls --hyperlink names this machine in a file's link, and the link opens here only without the name.
            url = urllib.parse.urlsplit(link.decode(errors="replace"))
            if url.scheme == "file" and url.hostname in (socket.gethostname().lower(), "localhost"):
                url = url._replace(netloc="")
            self.cursor.attrs = self.cursor.attrs._replace(link=url.geturl())  # ty: ignore

        data = self._unread + data
        # A link can be split between reads, so what may be the start of one waits for the next.
        start = data.rfind(b"\x1b]8;")
        if start == -1 or re.search(rb"\x07|\x1b\\", data[start:]):
            start = next((len(data) - n for n in (3, 2, 1) if data.endswith(b"\x1b]8;"[:n])), len(data))
        data, self._unread = data[:start], data[start:]
        position = 0
        for link in LINK.finditer(data):
            self._stream.feed(data[position : link.start()])
            position = link.end()
            follow(link[1])
        self._stream.feed(data[position:])

    def render_html(self, cursor: bool = False) -> str:
        lines = [
            self._render_line(
                self.buffer[y], self.cursor.x if cursor and y == self.cursor.y and not self.cursor.hidden else None
            )
            for y in range(self.lines)
        ]
        if self._main is None:
            lines = [*self._scrolled, *lines]
            while lines and not lines[-1]:
                lines.pop()
        # Qt paints only the paragraphs in view, so long output is split into several.
        paragraphs = ["<br>".join(batch) for batch in itertools.batched(lines, 500)]
        markup = "".join(f'<div style="white-space: pre-wrap">{paragraph}</div>' for paragraph in paragraphs)
        return markup

    def index(self):
        top, bottom = self.margins or (0, self.lines - 1)
        if self.cursor.y == bottom and self._main is None:
            self._scrolled.append(self._render_line(self.buffer[top]))
        super().index()

    def set_mode(self, *modes: int, **kwargs):
        if kwargs.get("private") and ALTERNATE_SCREEN.intersection(modes) and self._main is None:
            self.save_cursor()
            self._main = dict(self.buffer)
            self.buffer.clear()
        super().set_mode(*modes, **kwargs)

    def reset_mode(self, *modes: int, **kwargs):
        if kwargs.get("private") and ALTERNATE_SCREEN.intersection(modes) and self._main is not None:
            self.buffer.clear()
            self.buffer.update(self._main)
            self._main = None
            self.restore_cursor()
        super().reset_mode(*modes, **kwargs)

    def write_process_input(self, data: str):
        self._reply(data)

    # pyte passes private=True to every handler of a CSI ? sequence, but only some of its handlers take it. Programs
    # like vim send private sequences pyte doesn't support, such as to ask how keys are reported, so these ignore them.
    def select_graphic_rendition(self, *attrs: int, private: bool = False):
        if not private:
            # A link lasts until the program ends it, whatever colors it changes.
            link = self.cursor.attrs.link  # ty: ignore
            super().select_graphic_rendition(*attrs)
            self.cursor.attrs = self.cursor.attrs._replace(link=link)  # ty: ignore

    def report_device_status(self, mode: int, private: bool = False):
        if not private:
            super().report_device_status(mode)

    def set_margins(self, top: int | None = None, bottom: int | None = None, private: bool = False):
        if not private:
            super().set_margins(top, bottom)

    def _render_line(self, line: dict, cursor: int | None = None) -> str:

        def get_style(cell: Cell) -> tuple:
            return (
                cell.fg,
                cell.bg,
                cell.bold,
                cell.italics,
                cell.underscore,
                cell.strikethrough,
                cell.reverse,
                cell.link,
            )

        def make_span(style: tuple, text: str) -> str:

            def get_color(name: str) -> str:
                # Colors past the sixteen named ones come as hex codes without the #.
                return self._colors.get(name, "#" + name)

            foreground, background, bold, italics, underscore, strikethrough, reverse, link = style
            # A link is underlined, in the color of links unless the program gave it one.
            if link:
                underscore = True
                if foreground == "default":
                    foreground = "link"
            if reverse:
                foreground, background = (
                    "background" if background == "default" else background,
                    "foreground" if foreground == "default" else foreground,
                )
            css = []
            if foreground != "default":
                css.append(f"color: {get_color(foreground)}")
            if background != "default":
                css.append(f"background-color: {get_color(background)}")
            if bold:
                css.append("font-weight: bold")
            if italics:
                css.append("font-style: italic")
            decorations = ["underline"] * underscore + ["line-through"] * strikethrough
            if decorations:
                css.append("text-decoration: " + " ".join(decorations))
            text = html.escape(text)
            return f'<span style="{"; ".join(css)}">{text}</span>' if css else text

        def link_cells(link: str, cells: Iterator[Cell]) -> str:
            text = "".join(
                make_span(style, "".join(cell.data for cell in run))
                for style, run in itertools.groupby(cells, get_style)
            )
            return f'<a href="{html.escape(link)}">{text}</a>' if link else text

        cells = [line[x] for x in range(self.columns)]
        if cursor is not None:
            # The cursor shows as a reversed cell. Past the last column, it shows on the last one.
            x = min(cursor, self.columns - 1)
            cells[x] = cells[x]._replace(reverse=not cells[x].reverse)
        # Blank cells at the end of a line are the screen's, not the output's.
        while cells and cells[-1].data in (" ", "") and cells[-1].bg == "default" and not cells[-1].reverse:
            cells.pop()
        text = "".join(cell.data for cell in cells)
        # The cell each character of the text is in. A wide character's second cell holds no character.
        owners = [x for x, cell in enumerate(cells) for _ in cell.data]
        for url in URL.finditer(text):
            for x in range(owners[url.start()], owners[url.end() - 1] + 1):
                if not cells[x].link:
                    cells[x] = cells[x]._replace(link=url[0])
        return "".join(link_cells(link, run) for link, run in itertools.groupby(cells, lambda cell: cell.link))
