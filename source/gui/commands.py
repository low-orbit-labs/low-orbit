import os
import re

import PySide6.QtCore
import PySide6.QtGui

import gui.font

# Each meta-command's usage and what it does, in the order they're listed. An app adds its own when it starts.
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


# Where the meta-command's name is in text, with its slash, as its start and end; None if text isn't a meta-command. Only
# their exact names count, so a path like /usr/bin/ls is still the session's.
def name_span(text):
    match = re.match(r"\s*(/(\S+))", text)
    return match.span(1) if match and match.group(2) in COMMANDS else None


# Where a name that looks like a meta-command's is in text, with its slash, as name_span gives it, and the name, whether
# it's one or not; None if text doesn't start with one. A path, like /usr/bin/ls, has another slash, and one that's
# there, like /tmp, is taken as a path.
def named(text):
    match = re.match(r"\s*(/([\w-]+))(?=\s|$)", text)
    if match is None or os.path.exists(match.group(1)):
        return None
    return match.span(1), match.group(2)


# Meta-commands work the same in every app's tabs. What a tab holds is its session's, which gives clear, last_output,
# notice, rename, kill, choice and popup for them.
class Commands(PySide6.QtCore.QObject):
    def __init__(self, tabs, sounds, parent=None):
        super().__init__(parent)
        self._tabs = tabs
        self._sounds = sounds

    # Runs the text if it's a meta-command, which says nothing, but only acts. Gives "other" if it isn't one; "failed" if it
    # couldn't be done, like /rename with no name, or only looks like one the app doesn't have, like /voice outside the
    # chat, which the tab keeps to fix; or else "done".
    @PySide6.QtCore.Slot(PySide6.QtCore.QObject, str, result=str)
    def run(self, session, text):
        text = text.strip()
        if name_span(text) is None:
            return "other" if named(text) is None else "failed"
        session.history.add(text)
        return self._run(session, text)

    # Runs a meta-command by the keys bound to it, as if typed, but kept out of the history; one that couldn't be done
    # does nothing. One that needs more, like /rename's name, isn't run: it gives the text to finish in the input box.
    @PySide6.QtCore.Slot(PySide6.QtCore.QObject, str, result=str)
    def press(self, session, name):
        if "<" in COMMANDS[name][0]:
            return f"/{name} "
        self._run(session, f"/{name}")
        return ""

    def _run(self, session, text):
        name, *arguments = text[1:].split()
        if name == "clear":
            session.clear()
        elif name == "close":
            self._sounds.play("closed")
            # Later, so the tab isn't removed while the key that submitted this is still being handled.
            PySide6.QtCore.QTimer.singleShot(0, lambda: self._tabs.close(self._tabs.sessions.index(session)))
        elif name == "rename" and arguments:
            session.rename(" ".join(arguments))
        elif name == "copy" and (output := session.last_output()):
            PySide6.QtGui.QGuiApplication.clipboard().setText(output)
        elif name == "stop":
            if not session.kill():
                return "failed"
        elif name == "model" and arguments:
            if not session.choice.pick(" ".join(arguments)):
                return "failed"
        elif name == "effort" and arguments:
            if arguments[0] not in session.choice.efforts:
                return "failed"
            session.choice.set_effort(arguments[0])
        # With nothing given, the status bar's model picker, which has the efforts too.
        elif name in ("model", "effort"):
            session.popup.emit("model", "")
        # Turned on, one plays, to hear it's on.
        elif name == "sound":
            self._sounds.set_enabled(not self._sounds.enabled)
            self._sounds.play("done")
        # Or one of the app's own, like the chat's /retry, which its session runs with the text after the name, and says
        # whether it could.
        elif name in ("rename", "copy") or not session.command(name, text[1 + len(name) :].strip()):
            return "failed"
        return "done"


# Colors a meta-command's name green in the input, and red a name no meta-command has, once none starts with it, so
# not while one's still being typed. A session colors the rest in highlight_input, which gets the line's text and the
# whole input's.
class Highlighter(PySide6.QtGui.QSyntaxHighlighter):
    # Fonts, where given, put meta-commands and code in the code font, for an input box in the prose font.
    def __init__(self, theme, parent=None, fonts=None):
        super().__init__(parent)
        self._theme = theme
        self._fonts = fonts
        theme.changed.connect(self.rehighlight)
        if fonts is not None:
            fonts.changed.connect(self.rehighlight)

    # How code shows: as the rest, without fonts.
    def code(self):
        if self._fonts is None:
            return PySide6.QtGui.QTextCharFormat()
        return gui.font.char_format(self._fonts.code)

    def highlightBlock(self, text):
        document = self.document().toPlainText()
        span = name_span(document)
        found = named(document) if span is None else None
        if found is not None and not any(name.startswith(found[1]) for name in COMMANDS):
            span, color = found[0], "red"
        else:
            color = "green"
        if span is None:
            self.highlight_input(text, document)
        else:
            start = span[0] - self.currentBlock().position()
            if 0 <= start < len(text):
                style = self.code()
                style.setForeground(self._theme.color(color))
                self.setFormat(start, span[1] - span[0], style)
        # A change can recolor the lines after it, as when it opens a quote or makes the input a meta-command; a new
        # state makes Qt go on to them.
        self.setCurrentBlockState(hash(document) & 0x7FFFFFFF)

    def highlight_input(self, text, document):
        pass


# Completes meta-commands on Tab, and offers a lone one as ghost text. The rest, even a meta-command's arguments, is
# left to the session's own completion.
class Completion(PySide6.QtCore.QObject):
    ghost_changed = PySide6.QtCore.Signal()
    options_changed = PySide6.QtCore.Signal()
    # Asks the input box to show this text, with its cursor at this position.
    replace = PySide6.QtCore.Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._session = None
        # The input box's text and cursor.
        self._text = ""
        self._cursor = 0
        # The meta-commands listed while a slash starts one, and the text they were dismissed for, as by Escape, which
        # hides them until it changes.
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
    def ghost(self):
        found = self._matches()
        if found is None:
            return self._session.ghost if self._session is not None else ""
        start, names = found
        typed = self._text[start:]
        return names[0][len(typed) :] if len(names) == 1 else ""

    @PySide6.QtCore.Property(list, notify=options_changed)
    def options(self):
        if self._options:
            return self._options
        return self._session.options if self._session is not None else []

    @PySide6.QtCore.Slot(str, int)
    def changed(self, text, cursor):
        self._text, self._cursor = text, cursor
        if text != self._dismissed:
            self._dismissed = None
        if self._session is not None:
            self._session.changed(text, cursor)
        self._relist()
        self.ghost_changed.emit()

    @PySide6.QtCore.Slot()
    def tab(self):
        found = self._matches()
        if found is None:
            if self._session is not None:
                self._session.tab()
            return
        start, names = found
        if len(names) == 1:
            self._complete(start, names[0])
        elif names:
            # Like zsh, it fills in as much as they share; they're listed already, unless they were dismissed.
            self._dismissed = None
            shared = self._text[:start] + os.path.commonprefix(names)
            if shared != self._text:
                self.replace.emit(shared, len(shared))
            self._relist()

    @PySide6.QtCore.Slot(int)
    def pick(self, index):
        if not self._options:
            if self._session is not None:
                self._session.pick(index)
            return
        start, names = self._matches()
        self._complete(start, names[index])

    @PySide6.QtCore.Slot()
    def dismiss(self):
        if self._options:
            self._dismissed = self._text
            self._relist()
        elif self._session is not None:
            self._session.dismiss()

    # While the text is the start of a meta-command, with the cursor at its end: where the name starts, after the slash,
    # and the names it could be. None while the text is the session's, as it is once past a whole name.
    def _matches(self):
        typing = re.fullmatch(r"\s*/(\S*)", self._text)
        if typing and self._cursor == len(self._text):
            names = [name for name in COMMANDS if name.startswith(typing.group(1))]
            if names:
                return typing.start(1), names
        return None

    # Lists the meta-commands it could be as soon as a slash starts one, but not once it's a whole name, so Enter runs it,
    # nor while they're dismissed.
    def _relist(self):
        found = self._matches() if self._text != self._dismissed else None
        options = []
        if found is not None and self._text[found[0] :] not in COMMANDS:
            options = [{"word": COMMANDS[name][0], "description": COMMANDS[name][1]} for name in found[1]]
        if options != self._options:
            self._options = options
            self.options_changed.emit()

    def _complete(self, start, name):
        text = self._text[:start] + name + " "
        self.replace.emit(text, len(text))
