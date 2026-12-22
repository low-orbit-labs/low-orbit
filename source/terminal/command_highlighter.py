from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from PySide6.QtCore import QObject, QProcess
from PySide6.QtGui import QFont, QTextCharFormat
from gui.meta_commands import MetacommandHighlighter
from gui.theme import Theme
from terminal.shells import ShellKind

import itertools
import os
import re
import sys

import terminal.shells


# How the input shows one kind of span. color is the name of one of the theme's colors.
@dataclass(frozen=True)
class _HighlightStyle:
    color: str | None = None
    bold: bool = False
    underline: bool = False

    def make_format(self, theme: Theme) -> QTextCharFormat:
        style = QTextCharFormat()
        if self.color:
            style.setForeground(theme.get_color(self.color))
        if self.bold:
            style.setFontWeight(QFont.Weight.Bold)
        if self.underline:
            style.setFontUnderline(True)
        return style


# zsh-syntax-highlighting's default styles, in the theme's terminal colors. Its comments are bold black, which terminals
# show as grey, so they take the theme's muted grey.
HIGHLIGHT_STYLES = {
    "unknown-token": _HighlightStyle("red", bold=True),
    "reserved-word": _HighlightStyle("yellow"),
    "precommand": _HighlightStyle("green", underline=True),
    "arg0": _HighlightStyle("green"),
    "path": _HighlightStyle(underline=True),
    "globbing": _HighlightStyle("blue"),
    "history-expansion": _HighlightStyle("blue"),
    "delimiter": _HighlightStyle("purple"),  # Of `$(…)`, `<(…)`, `>(…)` and backticks.
    "quoted": _HighlightStyle("yellow"),  # '…', "…" and $'…'.
    "dollar-double-quoted": _HighlightStyle("cyan"),  # `$name` and `${…}` inside "…".
    "back-double-quoted": _HighlightStyle("cyan"),  # `\"` and the like inside "…".
    "redirection": _HighlightStyle("yellow"),
    "comment": _HighlightStyle("muted", bold=True),
}


def find_spans(
    text: str,
    command_style: Callable[[str, bool], str | None],
    is_path: Callable[[str], bool],
    shell_kind: ShellKind,
) -> list[tuple[int, int, str]]:
    scanner = _Scanner(text, command_style, is_path, shell_kind)
    scanner.scan_commands(0, None)
    return scanner.spans


class _Scanner:
    def __init__(
        self,
        text: str,
        command_style: Callable[[str, bool], str | None],
        is_path: Callable[[str], bool],
        shell_kind: ShellKind,
    ):
        self.text = text
        self.command_style: Final = command_style
        self.is_path: Final = is_path
        self.fish: Final = shell_kind.fish
        self.history: Final = shell_kind.history
        self.spans = []

    def add(self, start: int, end: int, style: str):
        end = min(end, len(self.text))
        if start < end:
            self.spans.append((start, end, style))

    def scan_commands(self, i: int, closer: str | None) -> int:

        def has_argument(option: str, letters: str) -> bool:
            if option.startswith("--"):
                return False
            for index, letter in enumerate(option[1:], 1):
                if letter in letters:
                    return index == len(option) - 1
            return False

        # Styles the word at i for its place in the command, and returns where it ends.
        def style_word(i: int) -> int:
            nonlocal command, first, options, skip
            start = i
            i, plain = self.scan_word(i, closer)
            i = max(i, start + 1)
            word = text[start:i]
            if skip or not command:
                keyword = (first in ("case", "for", "foreach", "select") and word == "in") or (
                    first == "[[" and word == "]]"
                )
                if keyword and not skip:
                    self.add(start, i, "reserved-word")
                elif plain and self.is_path(word):
                    self.add(start, i, "path")
                skip = False
            elif options is not None and word.startswith("-"):
                skip = has_argument(word, precommands[options])
            elif assignment.match(word):
                pass
            elif word in reserved:
                self.add(start, i, "reserved-word")
                command, first, options = word in leads, word, None
            elif word in precommands:
                self.add(start, i, "precommand")
                options = word
            else:
                # A word that isn't plain is quoted or expanded, like "$EDITOR". command_style may give it no style.
                style = self.command_style(word, plain)
                if style:
                    self.add(start, i, style)
                command, first, options = False, word, None
            return i

        reserved = {
            "!", "{", "}", "[[", "case", "coproc", "do", "done", "elif", "else", "esac", "fi", "for", "foreach",
            "function", "if", "repeat", "select", "then", "time", "until", "while",
        }  # fmt: skip
        leads = {"!", "{", "coproc", "do", "elif", "else", "if", "then", "time", "until", "while"}
        if self.fish:
            reserved = {
                "!", "and", "begin", "break", "case", "continue", "else", "end", "for", "function", "if", "not", "or",
                "return", "switch", "time", "while",
            }  # fmt: skip
            leads = {"!", "and", "begin", "else", "if", "not", "or", "time", "while"}
        precommands = {
            "builtin": "", "command": "", "doas": "Cu", "env": "CSu", "exec": "a", "nice": "n", "nocorrect": "",
            "noglob": "", "nohup": "", "setsid": "", "stdbuf": "eio", "sudo": "CDghpRrTtUu",
        }  # fmt: skip
        separator = re.compile(r"\|\||&&|;;|\|&|[|;&\n]")
        redirection = re.compile(r"\d*(?:&>>|&>|>>|>\||>&|<&|<<<|<<-?|<>|>|<)(?!\()")
        assignment = re.compile(r"[A-Za-z_]\w*(?:\[[^]]*\])?\+?=")
        text = self.text
        command = True  # The next word is a command.
        first = None  # The command's first word, as in `for` or `[[`.
        options = None  # The precommand whose options may come next.
        skip = False  # The next word is an option's argument or a redirection's target.
        while i < len(text):
            c = text[i]
            if closer and text.startswith(closer, i):
                return i
            if c in " \t":
                i += 1
            elif c == "#":
                end = text.find("\n", i)
                end = len(text) if end == -1 else end
                self.add(i, end, "comment")
                i = end
            elif c == "(" and command:
                i = min(self.scan_commands(i + 1, ")") + 1, len(text))
                command = False
            elif c == ")":
                # An unmatched `)`, like the one after a pattern in `case`. A command follows.
                i += 1
                command, first, options, skip = True, None, None, False
            elif match := redirection.match(text, i):
                self.add(i, match.end(), "redirection")
                i = match.end()
                skip = True
            elif match := separator.match(text, i):
                i = match.end()
                command, first, options, skip = True, None, None, False
            else:
                i = style_word(i)
        return i

    def scan_word(self, i: int, closer: str | None) -> tuple[int, bool]:
        text = self.text
        start = i
        plain = True
        depth = 0  # Of parentheses inside the word, as in the glob `*(.)`.
        while i < len(text):
            c = text[i]
            if i == start and text.startswith(("<(", ">(", "=("), i):
                i = self.scan_nested(i, 2, ")")
            elif c in " \t\n|&;<>" or (c == ")" and depth == 0) or (c == "`" and closer == "`"):
                break
            elif c == "(" and self.fish:
                i = self.scan_nested(i, 1, ")")
            elif c in "()":
                depth += 1 if c == "(" else -1
                i += 1
                continue
            elif c == "\\":
                i += 2
            elif c == "'":
                end = text.find("'", i + 1)
                end = len(text) if end == -1 else end + 1
                self.add(i, end, "quoted")
                i = end
            elif text.startswith("$'", i) and not self.fish:
                i = self.scan_dollar_quoted(i)
            elif c == '"':
                i = self.scan_double_quoted(i)
            elif c == "$":
                i = self.scan_dollar(i, quoted=False)
            elif c == "`" and not self.fish:
                i = self.scan_nested(i, 1, "`")
            elif c in "*?":
                self.add(i, i + 1, "globbing")
                i += 1
            else:
                match = self.history and self.history.match(text, i)
                if not match:
                    i += 1
                    continue
                self.add(i, match.end(), "history-expansion")
                i = match.end()
            plain = False
        return min(i, len(text)), plain

    def scan_nested(self, i: int, width: int, closer: str) -> int:
        self.add(i, i + width, "delimiter")
        i = self.scan_commands(i + width, closer)
        if i < len(self.text):
            self.add(i, i + 1, "delimiter")
            i += 1
        return i

    def scan_dollar(self, i: int, quoted: bool) -> int:

        def find_matching(text: str, i: int, opening: str, closing: str) -> int:
            depth = 0
            for j in range(i, len(text)):
                if text[j] == opening:
                    depth += 1
                elif text[j] == closing:
                    depth -= 1
                    if depth == 0:
                        return j + 1
            return len(text)

        text = self.text
        if text.startswith("$((", i):
            end = find_matching(text, i + 1, "(", ")")
        elif text.startswith("$(", i):
            return self.scan_nested(i, 2, ")")
        elif text.startswith("${", i):
            end = find_matching(text, i + 1, "{", "}")
        elif match := re.compile(r"\$(?:[A-Za-z_]\w*|[0-9@*#?$!_-])").match(text, i):
            end = match.end()
        else:
            return i + 1
        if quoted:
            self.add(i, end, "dollar-double-quoted")
        return end

    def scan_dollar_quoted(self, i: int) -> int:
        text = self.text
        start = i
        i += 2
        while i < len(text) and text[i] != "'":
            i += 2 if text[i] == "\\" else 1
        i = min(i + 1, len(text))
        self.add(start, i, "quoted")
        return i

    def scan_double_quoted(self, i: int) -> int:
        text = self.text
        start = i
        index = len(self.spans)
        i += 1
        while i < len(text) and text[i] != '"':
            c = text[i]
            if c == "\\":
                if text[i + 1 : i + 2] in ('"', "\\", "$", "`"):
                    self.add(i, i + 2, "back-double-quoted")
                i += 2
            elif c == "$":
                i = self.scan_dollar(i, quoted=True)
            elif c == "`":
                i = self.scan_nested(i, 1, "`")
            else:
                match = self.history and self.history.match(text, i)
                if match:
                    self.add(i, match.end(), "history-expansion")
                    i = match.end()
                else:
                    i += 1
        i = min(i + 1, len(text))
        # The quote's span goes before the spans inside it, so that they override its color.
        self.spans.insert(index, (start, i, "quoted"))
        return i


class CommandHighlighter(MetacommandHighlighter):
    def __init__(self, directory: Path, theme: Theme, program: str, parent: QObject):
        super().__init__(theme, parent)
        self._enabled = True
        # The shell's working directory, for telling which words are files.
        self.directory = Path(directory)
        self._names = None  # Of the shell's aliases, functions, builtins and commands, once it has listed them.
        self._shell_kind = terminal.shells.get_kind(program)
        self._text = None
        self._spans = []
        self._process = QProcess(self)
        self._process.setStandardInputFile(QProcess.nullDevice())
        self._process.finished.connect(self._on_process_finished)
        self._process.start(program, ["-i", "-c", self._shell_kind.listing])

    def _on_process_finished(self):
        output = bytes(self._process.readAllStandardOutput().data()).decode(errors="replace")
        self._names = set(output.splitlines()) or None
        # On Windows a program also runs by its name without .exe.
        if sys.platform == "win32" and self._names:
            self._names |= {name[:-4] for name in self._names if name.lower().endswith(".exe")}
        self._text = None
        self.rehighlight()

    def set_enabled(self, enabled: bool):
        if enabled != self._enabled:
            self._enabled = enabled
            self.rehighlight()

    def move(self, directory: str):
        self.directory = Path(directory)
        self._text = None
        self.rehighlight()

    # Whether text, like the AI's answer, is a shell command rather than prose: none of its commands is unknown. Quotes
    # are stripped first, so the I'm of "I'm sorry" is checked too. A command that starts with an expansion, like
    # "$EDITOR", passes.
    def is_command(self, text: str) -> bool:

        def get_command_style(word: str, plain: bool) -> str | None:
            if not plain:
                word = re.sub(r"\\(.)|['\"]", r"\1", word)
                if word.startswith(("$", "`")):
                    return None
            return self._get_command_style(word)

        found = find_spans(text, get_command_style, lambda word: False, self._shell_kind)
        return bool(text.strip()) and all(style != "unknown-token" for _, _, style in found)

    def highlight_input(self, text: str, document: str):

        def get_command_style(word: str, plain: bool) -> str | None:
            return self._get_command_style(word) if plain else None

        def is_path(word: str) -> bool:
            return (self.directory / os.path.expanduser(word)).exists()

        if not self._enabled:
            return
        if document != self._text:
            self._text = document
            # Qt counts positions in UTF-16 units, so a character outside the BMP, like an emoji, counts twice.
            offsets = list(itertools.accumulate((2 if ord(c) > 0xFFFF else 1 for c in document), initial=0))
            found = find_spans(document, get_command_style, is_path, self._shell_kind)
            self._spans = [(offsets[start], offsets[end], style) for start, end, style in found]
        block = self.currentBlock()
        first, last = block.position(), block.position() + block.length()
        for start, end, style in self._spans:
            start, end = max(start, first), min(end, last)
            if start < end:
                self.setFormat(start - first, end - start, HIGHLIGHT_STYLES[style].make_format(self._theme))

    def _get_command_style(self, word: str) -> str | None:
        if "/" in word:
            path = self.directory / os.path.expanduser(word)
            return "arg0" if path.is_file() and os.access(path, os.X_OK) else "unknown-token"
        if self._names is None:
            return None
        return "arg0" if word in self._names else "unknown-token"
