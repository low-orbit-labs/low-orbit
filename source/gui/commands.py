import os
import re

import PySide6.QtCore
import PySide6.QtGui

# Each meta-command's usage and what it does, in the order /help lists them.
COMMANDS = {
    "help": ("/help", "List these commands"),
    "clear": ("/clear", "Clear the tab"),
    "close": ("/close", "Close the tab"),
    "rename": ("/rename <name>", "Rename the tab"),
    "copy": ("/copy", "Copy the last output"),
}


# Where the meta-command's name is in text, with its slash, as its start and end; None if text isn't a meta-command. Only
# their exact names count, so a path like /usr/bin/ls is still the session's.
def name_span(text):
    match = re.match(r"\s*(/(\S+))", text)
    return match.span(1) if match and match.group(2) in COMMANDS else None


# Meta-commands work the same in every app's tabs. What a tab holds is its session's, which gives clear, last_output,
# notice and rename for them.
class Commands(PySide6.QtCore.QObject):
    def __init__(self, tabs, parent=None):
        super().__init__(parent)
        self._tabs = tabs

    # Runs the text if it's a meta-command and says whether it was.
    @PySide6.QtCore.Slot(PySide6.QtCore.QObject, str, result=bool)
    def run(self, session, text):
        text = text.strip()
        if name_span(text) is None:
            return False
        session.history.add(text)
        name, *arguments = text[1:].split()
        if name == "help":
            width = max(len(usage) for usage, _ in COMMANDS.values())
            listing = "\n".join(f"{usage:<{width}}  {description}" for usage, description in COMMANDS.values())
            session.notice(text, listing, False)
        elif name == "clear":
            session.clear()
        elif name == "close":
            # Later, so the tab isn't removed while the key that submitted this is still being handled.
            PySide6.QtCore.QTimer.singleShot(0, lambda: self._tabs.close(self._tabs.sessions.index(session)))
        elif name == "rename":
            if arguments:
                session.rename(" ".join(arguments))
            else:
                session.notice(text, "Give the new name, like /rename build", True)
        elif name == "copy":
            output = session.last_output()
            if output:
                PySide6.QtGui.QGuiApplication.clipboard().setText(output)
            else:
                session.notice(text, "There's no output to copy", True)
        return True


# Colors a meta-command's name in the input box, in every mode. A session that colors the rest of its input, like the
# terminal's shell syntax, does that in highlight_input.
class Highlighter(PySide6.QtGui.QSyntaxHighlighter):
    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self._theme = theme
        theme.changed.connect(self.rehighlight)

    def highlightBlock(self, text):
        document = self.document().toPlainText()
        span = name_span(document)
        if span is None:
            self.highlight_input(text)
        else:
            start = span[0] - self.currentBlock().position()
            if 0 <= start < len(text):
                style = PySide6.QtGui.QTextCharFormat()
                style.setForeground(self._theme.color("accent"))
                self.setFormat(start, span[1] - span[0], style)
        # A change can recolor the lines after it, as when it opens a quote or makes the input a meta-command; a new
        # state makes Qt go on to them.
        self.setCurrentBlockState(hash(document) & 0x7FFFFFFF)

    def highlight_input(self, text):
        pass


# Completes meta-commands on Tab, listing them when several fit, and offers a lone one as ghost text, in every mode. The
# rest is left to the session's own completion, like the terminal's zsh, if it has one; but not a meta-command's
# arguments.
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
        # The meta-commands listed by Tab, and the text they're listed for.
        self._options = []
        self._listed = None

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
        if self._options and text != self._listed:
            self._options = []
            self.options_changed.emit()
        if self._session is not None:
            self._session.changed(text, cursor)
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
            # Like zsh, it fills in as much as they share, and lists them.
            self._listed = self._text[:start] + os.path.commonprefix(names)
            self._options = [{"word": COMMANDS[name][0], "description": COMMANDS[name][1]} for name in names]
            self.options_changed.emit()
            if self._listed != self._text:
                self.replace.emit(self._listed, len(self._listed))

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
            self._options = []
            self.options_changed.emit()
        elif self._session is not None:
            self._session.dismiss()

    # While the text is the start of a meta-command, with the cursor at its end: where the name starts, after the slash,
    # and the names it could be. Once past a whole name, none, since arguments aren't completed. None while the text is
    # the session's.
    def _matches(self):
        typing = re.fullmatch(r"\s*/(\S*)", self._text)
        if typing and self._cursor == len(self._text):
            names = [name for name in COMMANDS if name.startswith(typing.group(1))]
            if names:
                return typing.start(1), names
        return (0, []) if name_span(self._text) else None

    def _complete(self, start, name):
        text = self._text[:start] + name + " "
        self.replace.emit(text, len(text))
