import html
import itertools

import pyte

import gui.theme

# The private modes by which programs like vim switch to a screen of their own, and back when they quit.
ALTERNATE_SCREEN = {47, 1047, 1049}


def palette(theme):
    colors = {"foreground": theme.color("text").name(), "background": theme.color("surface").name()}
    pyte_names = ("black", "red", "green", "brown", "blue", "magenta", "cyan", "white")
    for name, theme_name in zip(pyte_names, gui.theme.ANSI_NAMES):
        colors[name] = colors["bright" + name] = theme.color(theme_name).name()
    return colors


# A file's text shown as output is, with the runs that gui.code.file_colors gives it in the theme's colors. Tabs are
# expanded as a terminal shows them only once it's colored, since some languages, like make's, are known by their tabs.
def file_html(text, runs, theme):
    def expand(part):
        nonlocal column
        lines = part.split("\n")
        for index, line in enumerate(lines):
            if index:
                column = 0
            if "\t" in line:
                line = (" " * column + line).expandtabs(8)[column:]
            column += len(line)
            lines[index] = html.escape(line)
        return "<br>".join(lines)

    # Blank lines at the end aren't shown, as a command's aren't.
    text = text.rstrip("\n")
    column = 0
    colors = {}
    pieces = []
    position = 0
    for start, end, name in runs:
        if name not in colors:
            colors[name] = theme.color(name).name()
        pieces.append(expand(text[position:start]))
        pieces.append(f'<span style="color: {colors[name]}">{expand(text[start:end])}</span>')
        position = end
    pieces.append(expand(text[position:]))
    return '<div style="white-space: pre-wrap">' + "".join(pieces) + "</div>" if text else ""


class Output(pyte.Screen):
    def __init__(self, columns, lines, colors, reply):
        super().__init__(columns, lines)
        self._stream = pyte.ByteStream(self)
        self._colors = colors
        self._reply = reply
        self._scrolled = []
        # The output's own lines while a program shows its own screen.
        self._main = None

    @property
    def application_keys(self):
        return 1 << 5 in self.mode

    @property
    def alternate(self):
        return self._main is not None

    def feed(self, data):
        self._stream.feed(data)

    def html(self, cursor=False):
        lines = [
            self._line_html(
                self.buffer[y], self.cursor.x if cursor and y == self.cursor.y and not self.cursor.hidden else None
            )
            for y in range(self.lines)
        ]
        if self._main is None:
            lines = self._scrolled + lines
            while lines and not lines[-1]:
                lines.pop()
        return '<div style="white-space: pre-wrap">' + "<br>".join(lines) + "</div>" if lines else ""

    def index(self):
        top, bottom = self.margins or (0, self.lines - 1)
        if self.cursor.y == bottom and self._main is None:
            self._scrolled.append(self._line_html(self.buffer[top]))
        super().index()

    def set_mode(self, *modes, **kwargs):
        if kwargs.get("private") and ALTERNATE_SCREEN.intersection(modes) and self._main is None:
            self.save_cursor()
            self._main = dict(self.buffer)
            self.buffer.clear()
        super().set_mode(*modes, **kwargs)

    def reset_mode(self, *modes, **kwargs):
        if kwargs.get("private") and ALTERNATE_SCREEN.intersection(modes) and self._main is not None:
            self.buffer.clear()
            self.buffer.update(self._main)
            self._main = None
            self.restore_cursor()
        super().reset_mode(*modes, **kwargs)

    def write_process_input(self, data):
        self._reply(data)

    # pyte passes private=True to every handler of a CSI ? sequence, but only some take it. Programs like vim send
    # others, such as to ask how keys are reported, which pyte doesn't support, so they're ignored.
    def select_graphic_rendition(self, *attrs, private=False):
        if not private:
            super().select_graphic_rendition(*attrs)

    def report_device_status(self, mode, private=False):
        if not private:
            super().report_device_status(mode)

    def set_margins(self, top=None, bottom=None, private=False):
        if not private:
            super().set_margins(top, bottom)

    def _line_html(self, line, cursor=None):
        def style_of(cell):
            return cell.fg, cell.bg, cell.bold, cell.italics, cell.underscore, cell.strikethrough, cell.reverse

        def span(style, text):
            def color(name):
                # Colors past the sixteen come as hex codes.
                return self._colors.get(name, "#" + name)

            foreground, background, bold, italics, underscore, strikethrough, reverse = style
            if reverse:
                foreground, background = (
                    "background" if background == "default" else background,
                    "foreground" if foreground == "default" else foreground,
                )
            css = []
            if foreground != "default":
                css.append(f"color: {color(foreground)}")
            if background != "default":
                css.append(f"background-color: {color(background)}")
            if bold:
                css.append("font-weight: bold")
            if italics:
                css.append("font-style: italic")
            decorations = ["underline"] * underscore + ["line-through"] * strikethrough
            if decorations:
                css.append("text-decoration: " + " ".join(decorations))
            text = html.escape(text)
            return f'<span style="{"; ".join(css)}">{text}</span>' if css else text

        cells = [line[x] for x in range(self.columns)]
        if cursor is not None:
            # The cursor shows as a reversed cell. After the last column, it waits on it.
            x = min(cursor, self.columns - 1)
            cells[x] = cells[x]._replace(reverse=not cells[x].reverse)
        # Blank cells at the end of a line are the screen's, not the output's.
        while cells and cells[-1].data in (" ", "") and cells[-1].bg == "default" and not cells[-1].reverse:
            cells.pop()
        return "".join(
            span(style, "".join(cell.data for cell in run)) for style, run in itertools.groupby(cells, style_of)
        )
