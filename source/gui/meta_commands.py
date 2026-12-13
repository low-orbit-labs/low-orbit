import os
import re

import PySide6.QtCore
import PySide6.QtGui

import gui.fonts
import gui.sounds
import gui.tabs
import gui.theme

# Each meta-command as (usage, what it does), in the order they're listed. An app adds its own when it starts.
COMMANDS = {
    "clear": ("/clear", "Clear the tab"),
    "close": ("/close", "Close the tab"),
    "rename": ("/rename <name>", "Rename the tab"),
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


# Meta-commands work the same in every app's tabs. They act through the tab's session, which provides clear,
# last_output, rename, kill, choice, popup, run_command and history.
class MetaCommands(PySide6.QtCore.QObject):
    def __init__(self, tabs: gui.tabs.Tabs, sounds: gui.sounds.Sounds, parent: PySide6.QtCore.QObject | None = None):
        super().__init__(parent)
        self._tabs = tabs
        self._sounds = sounds

    # Runs text if it's a meta-command, which prints nothing and only acts. Returns "done", or "other" if text isn't
    # one. Returns "failed" if it couldn't be done, like /rename with no name, or if the app has no such meta-command,
    # like /voice outside the chat. The tab keeps failed text in the input to fix.
    @PySide6.QtCore.Slot(PySide6.QtCore.QObject, str, result=str)
    def run(self, session, text: str) -> str:
        text = text.strip()
        if find_name_span(text) is None:
            return "other" if find_command_name(text) is None else "failed"
        session.history.add(text)
        return self._run(session, text)

    # Runs the meta-command bound to a key, as if typed but kept out of the history. A failure does nothing. One that
    # needs an argument, like /rename, isn't run: its text is returned for the user to finish in the input box.
    @PySide6.QtCore.Slot(PySide6.QtCore.QObject, str, result=str)
    def press(self, session, name: str) -> str:
        if "<" in COMMANDS[name][0]:
            return f"/{name} "
        self._run(session, f"/{name}")
        return ""

    def _run(self, session, text: str) -> str:
        name, *arguments = text[1:].split()
        if name == "clear":
            session.clear()
        elif name == "close":
            self._sounds.play("closed")
            # Later, so the tab isn't removed while the key that submitted this is still being handled.
            PySide6.QtCore.QTimer.singleShot(0, lambda: self._tabs.close(self._tabs.sessions.index(session)))
        elif name == "rename" and arguments:
            session.rename(" ".join(arguments))
        elif name == "copy" and (output := session.last_output):
            PySide6.QtGui.QGuiApplication.clipboard().setText(output)
        elif name == "stop":
            if not session.kill():
                return "failed"
        elif name == "model" and arguments:
            if not session.choice.pick_model(" ".join(arguments)):
                return "failed"
        elif name == "effort" and arguments:
            if arguments[0] not in session.choice.efforts:
                return "failed"
            session.choice.set_effort(arguments[0])
        # With no argument, both open the status bar's model picker, which has the efforts too.
        elif name in ("model", "effort"):
            session.popup.emit("model", "")
        # When this turns sound on, a sound plays to confirm it.
        elif name == "sound":
            self._sounds.set_enabled(not self._sounds.enabled)
            self._sounds.play("done")
        # Anything else is the app's own, like the chat's /retry. The session runs it with the text after the name and
        # returns whether it could.
        elif name in ("rename", "copy") or not session.run_command(name, text[1 + len(name) :].strip()):
            return "failed"
        return "done"


# Colors a meta-command's name green in the input. A name no meta-command has turns red once none starts with it, so
# not while one is still being typed. A subclass colors any other input in highlight_input, which gets the line's text
# and the whole input's.
class MetaCommandHighlighter(PySide6.QtGui.QSyntaxHighlighter):
    # Pass fonts for an input box in the prose font, so meta-commands and code show in the code font.
    def __init__(
        self,
        theme: gui.theme.Theme,
        parent: PySide6.QtCore.QObject | None = None,
        fonts: gui.fonts.Fonts | None = None,
    ):
        super().__init__(parent)
        self._theme = theme
        self._fonts = fonts
        theme.changed.connect(self.rehighlight)
        if fonts is not None:
            fonts.changed.connect(self.rehighlight)

    # The format for code: the code font, or no change without fonts.
    def make_code_format(self) -> PySide6.QtGui.QTextCharFormat:
        if self._fonts is None:
            return PySide6.QtGui.QTextCharFormat()
        return gui.fonts.make_char_format(self._fonts.code)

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


# Completes meta-commands on Tab, and shows a single match as ghost text. Everything else, even a meta-command's
# arguments, is left to the session's own completion.
class MetaCommandCompletion(PySide6.QtCore.QObject):
    ghost_changed = PySide6.QtCore.Signal()
    options_changed = PySide6.QtCore.Signal()
    # Asks the input box to show this text, with its cursor at this position.
    replace = PySide6.QtCore.Signal(str, int)

    def __init__(self, parent: PySide6.QtCore.QObject | None = None):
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

    session = PySide6.QtCore.Property(PySide6.QtCore.QObject, _get_session, _set_session)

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
            names = [name for name in COMMANDS if name.startswith(typing.group(1))]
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
