from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QGuiApplication, QSyntaxHighlighter, QTextCharFormat
from gui.fonts import Fonts
from gui.sounds import Sounds
from gui.tabs import Tabs
from gui.theme import Theme

import os
import re
import typing

import PySide6.QtCore

import ai.markdown
import gui.fonts

# Each meta-command as (usage, what it does). An app adds its own when it starts. They're listed by name.
COMMANDS = {
    "close": ("/close", "Close the tab"),
    "name": ("/name <name>", "Name the tab"),
    "copy": ("/copy", "Copy the last output"),
    "stop": ("/stop", "Stop what's running, like the stop button"),
    "model": ("/model [name]", "Pick the tab's model, or use the one named"),
    "effort": ("/effort [level]", "Pick the effort the model puts in, or set it"),
    "sound": ("/sound", "Turn sound effects on or off"),
}


# The (start, end) of the meta-command's name in text, slash included, or None if text isn't a meta-command. Only exact
# names count, so a path like /usr/bin/ls is left to the session.
def find_name_span(text: str) -> tuple[int, int] | None:
    match = re.match(r"\s*(/(\S+))", text)
    return match.span(1) if match and match.group(2) in COMMANDS else None


# ((start, end), name) if text starts with what looks like a meta-command, whether or not the name is one, or else
# None. A path doesn't look like one: /usr/bin/ls has a second slash, and /tmp exists.
def find_command_name(text: str) -> tuple[tuple[int, int], str] | None:
    match = re.match(r"\s*(/([\w-]+))(?=\s|$)", text)
    if match is None or os.path.exists(match.group(1)):
        return None
    return match.span(1), match.group(2)


# Raised by a session's run_command when it can't do a meta-command, to say why: a full sentence of Markdown that names
# the meta-command as code, like "The meta-command `/compact` has nothing new to compact." The command still goes
# through, and a popup shows the reason.
class MetaCommandError(Exception):
    pass


# Raised instead when the meta-command's text is what's wrong, like a path that isn't there. The text stays in the
# input, outlined red, to fix, and the popup says why.
class MetaCommandInputError(MetaCommandError):
    pass


# Meta-commands work the same in every app's tabs. They act through the tab's session, which provides last_output,
# rename, kill, picked_backend, popup, run_command and history.
class MetaCommands(QObject):
    # Why a meta-command couldn't be done: the session and the reason, which its tab shows in a popup.
    refused = PySide6.QtCore.Signal(QObject, str)

    def __init__(self, tabs: Tabs, sounds: Sounds, theme: Theme, fonts: Fonts, parent: QObject | None = None):
        super().__init__(parent)
        self._tabs = tabs
        self._sounds = sounds
        self._theme = theme
        self._fonts = fonts

    # Runs text if it's a meta-command, which prints nothing and only acts. Returns "done", or "other" if text isn't
    # one. Returns "failed" if its text is what's wrong, like /name without a name or a meta-command the app hasn't
    # got, like /voice outside the chat: the tab keeps it in the input to fix. Returns "refused" if it can't be done,
    # like /stop with nothing running, and the text goes through. Either way, refused says why.
    @PySide6.QtCore.Slot(QObject, str, result=str)
    def run(self, session, text: str) -> str:
        text = text.strip()
        if find_name_span(text) is None:
            if (found := find_command_name(text)) is None:
                return "other"
            self.refused.emit(session, f"There's no meta-command `/{found[1]}`.")
            return "failed"
        session.history.add(text)
        return self._run(session, text)

    # Runs the meta-command bound to a key, as if typed but kept out of the history. A failure shows only its popup. One
    # that needs an argument, like /name, isn't run: its text is returned for the user to finish in the input box.
    @PySide6.QtCore.Slot(QObject, str, result=str)
    def press(self, session, name: str) -> str:
        if "<" in COMMANDS[name][0]:
            return f"/{name} "
        self._run(session, f"/{name}")
        return ""

    # The reason as Markdown with each meta-command it names as code, like `/name`, in green and the code font, as the
    # input shows it. Other code, like a file's name, is left as it is.
    @PySide6.QtCore.Slot(str, result=str)
    def color_commands(self, reason: str) -> str:

        def color(match: re.Match) -> str:
            if match.group(1) not in COMMANDS:
                return match.group(0)
            font = self._fonts.code
            style = f"color: {self._theme.get_color('green').name()}; font-family: '{font.family()}'"
            return f'<span style="{style}; font-size: {font.pointSizeF()}pt">/{match.group(1)}</span>'

        return re.sub(r"`/([\w-]+)`", color, reason)

    def _run(self, session, text: str) -> str:
        name, *arguments = text[1:].split()
        try:
            if "<" in COMMANDS[name][0] and not arguments:
                raise MetaCommandInputError(f"The meta-command `/{name}` needs an argument.")
            if name == "close":
                self._sounds.play("closed")
                # Later, so the tab isn't removed while the key that submitted this is still being handled.
                QTimer.singleShot(0, lambda: self._tabs.close(self._tabs.sessions.index(session)))
            elif name == "name":
                session.rename(" ".join(arguments))
            elif name == "copy":
                if not (output := session.last_output):
                    raise MetaCommandError("The meta-command `/copy` has nothing to copy yet.")
                QGuiApplication.clipboard().setText(output)
            elif name == "stop":
                if not session.kill():
                    raise MetaCommandError("The meta-command `/stop` found nothing running.")
            elif name == "model" and arguments:
                words = " ".join(arguments)
                if not session.picked_backend.pick_model(words):
                    raise MetaCommandInputError(
                        f"The meta-command `/model` found no single model matching {ai.markdown.make_code_span(words)}."
                    )
            elif name == "effort" and arguments:
                if not (efforts := session.picked_backend.efforts):
                    raise MetaCommandError(
                        "The meta-command `/effort` can't set an effort, since the model picked has no effort levels."
                    )
                if arguments[0] not in efforts:
                    *others, last = [f"`{effort}`" for effort in efforts]
                    listed = f"{', '.join(others)} or {last}" if others else last
                    given = ai.markdown.make_code_span(arguments[0])
                    raise MetaCommandInputError(f"The meta-command `/effort` takes {listed}, not {given}.")
                session.picked_backend.set_effort(arguments[0])
            # With no argument, both open the status bar's model picker, which has the efforts too.
            elif name in ("model", "effort"):
                session.popup.emit("model", "")
            # When this turns sound on, a sound plays to confirm it.
            elif name == "sound":
                self._sounds.set_enabled(not self._sounds.enabled)
                self._sounds.play("done")
            # Anything else is the app's own, like the chat's /retry. The session runs it with the text after the name
            # and returns whether it could.
            elif not session.run_command(name, text[1 + len(name) :].strip()):
                return "failed"
        except MetaCommandInputError as error:
            self.refused.emit(session, str(error))
            return "failed"
        except MetaCommandError as error:
            self.refused.emit(session, str(error))
            return "refused"
        return "done"


# Colors a meta-command's name green in the input. A name no meta-command has turns red once none starts with it, so
# not while one is still being typed. A subclass colors any other input in highlight_input, which gets the line's text
# and the whole input's.
class MetaCommandHighlighter(QSyntaxHighlighter):
    # Pass fonts for an input box in the prose font, so meta-commands and code show in the code font.
    def __init__(
        self,
        theme: Theme,
        parent: QObject | None = None,
        fonts: Fonts | None = None,
    ):
        super().__init__(parent)
        self._theme = theme
        self.__fonts = fonts
        theme.changed.connect(self.rehighlight)
        if fonts is not None:
            fonts.changed.connect(self.rehighlight)

    @typing.final
    def highlightBlock(self, text: str):
        document = self.document().toPlainText()
        span = find_name_span(document)
        found = find_command_name(document) if span is None else None
        if found is not None and not any(name.startswith(found[1]) for name in COMMANDS):
            span, color = found[0], "red"
        else:
            color = "green"
        if span is None:
            self.highlight_input(text, document)
        else:
            start = span[0] - self.currentBlock().position()
            if 0 <= start < len(text):
                style = self.make_code_format()
                style.setForeground(self._theme.get_color(color))
                self.setFormat(start, span[1] - span[0], style)
        # A change can recolor the lines after it, like when it opens a quote or makes the input a meta-command. Qt
        # goes on to them only if this line's state changes, so the state is a hash of the whole input.
        self.setCurrentBlockState(hash(document) & 0x7FFFFFFF)

    def highlight_input(self, text: str, document: str):
        pass

    # The format for code: the code font, or no change without fonts.
    @typing.final
    def make_code_format(self) -> QTextCharFormat:
        if self.__fonts is None:
            return QTextCharFormat()
        return gui.fonts.make_char_format(self.__fonts.code)


# Completes meta-commands on Tab, and shows a single match as ghost text. Everything else, even a meta-command's
# arguments, is left to the session's own completion.
class MetaCommandCompletion(QObject):
    ghost_changed = PySide6.QtCore.Signal()
    options_changed = PySide6.QtCore.Signal()
    # Asks the input box to show this text, with its cursor at this position.
    replace = PySide6.QtCore.Signal(str, int)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._session = None
        # The input box's text and cursor.
        self._text = ""
        self._cursor = 0
        # The meta-commands listed while one is being typed, and the text they were dismissed at, like by Escape. They
        # stay hidden until the text changes.
        self._options = []
        self._dismissed = None

    def _get_session(self):
        return self._session

    def _set_session(self, completion):
        signals = ("ghost_changed", "options_changed", "replace")
        if self._session is not None:
            for signal in signals:
                getattr(self._session, signal).disconnect(getattr(self, signal))
        self._session = completion
        if completion is not None:
            for signal in signals:
                getattr(completion, signal).connect(getattr(self, signal))
        self.ghost_changed.emit()
        self.options_changed.emit()

    session = PySide6.QtCore.Property(QObject, _get_session, _set_session)

    @PySide6.QtCore.Property(str, notify=ghost_changed)
    def ghost(self) -> str:
        found = self._find_matches()
        if found is None:
            return self._session.ghost if self._session is not None else ""
        start, names = found
        typed = self._text[start:]
        return names[0][len(typed) :] if len(names) == 1 else ""

    @PySide6.QtCore.Property(list, notify=options_changed)
    def options(self) -> list[dict]:
        if self._options:
            return self._options
        return self._session.options if self._session is not None else []

    @PySide6.QtCore.Slot(str, int)
    def on_input_changed(self, text: str, cursor: int):
        self._text, self._cursor = text, cursor
        if text != self._dismissed:
            self._dismissed = None
        if self._session is not None:
            self._session.on_input_changed(text, cursor)
        self._relist()
        self.ghost_changed.emit()

    @PySide6.QtCore.Slot()
    def on_tab_pressed(self):
        found = self._find_matches()
        if found is None:
            if self._session is not None:
                self._session.on_tab_pressed()
            return
        start, names = found
        if len(names) == 1:
            self._complete(start, names[0])
        elif names:
            # Like zsh, Tab fills in what the names share. It also lists them again if they were dismissed.
            self._dismissed = None
            shared = self._text[:start] + os.path.commonprefix(names)
            if shared != self._text:
                self.replace.emit(shared, len(shared))
            self._relist()

    @PySide6.QtCore.Slot(int)
    def pick(self, index: int):
        if not self._options:
            if self._session is not None:
                self._session.pick(index)
            return
        start, names = self._find_matches()
        self._complete(start, names[index])

    @PySide6.QtCore.Slot()
    def dismiss(self):
        if self._options:
            self._dismissed = self._text
            self._relist()
        elif self._session is not None:
            self._session.dismiss()

    # (where the name starts, the names it could be) while the text is the start of a meta-command with the cursor at
    # its end. None otherwise, like once a space follows the name.
    def _find_matches(self) -> tuple[int, list[str]] | None:
        typing = re.fullmatch(r"\s*/(\S*)", self._text)
        if typing and self._cursor == len(self._text):
            names = sorted(name for name in COMMANDS if name.startswith(typing.group(1)))
            if names:
                return typing.start(1), names
        return None

    # Lists the meta-commands the text could be, from the slash on. Not once it's a whole name, so Enter runs it, and
    # not while they're dismissed.
    def _relist(self):
        found = self._find_matches() if self._text != self._dismissed else None
        options = []
        if found is not None and self._text[found[0] :] not in COMMANDS:
            options = [{"word": COMMANDS[name][0], "description": COMMANDS[name][1]} for name in found[1]]
        if options != self._options:
            self._options = options
            self.options_changed.emit()

    def _complete(self, start: int, name: str):
        text = self._text[:start] + name + " "
        self.replace.emit(text, len(text))
