from pathlib import Path

import collections
import re

import shell.shell

# A history expansion, like !! or !$, or !python for the last command that starts with python.
HISTORY = r"!(?:[!$^*#]|-?\d+|\?[^?\n]*\??|[^\s!=()|&;<>:'\"`$]+)"

# Each shell the terminal can run. listing is the command that lists its aliases, functions, builtins and commands, for
# coloring. piped is whether its completion script reads requests from a pipe, not as pastes. fish is whether it has
# fish's syntax. history matches its history expansions, or is None if it has none. Its completion script is
# completions/completion.<name>, and shell.shell.build_startup starts the shell.
ShellKind = collections.namedtuple("ShellKind", ("listing", "piped", "fish", "history"))
SHELL_KINDS = {
    "zsh": ShellKind(
        "print -rl -- ${(k)aliases} ${(k)functions} ${(k)builtins} ${(k)commands}", False, False, re.compile(HISTORY)
    ),
    # bash leaves the ! of a glob like [!a] alone.
    "bash": ShellKind("compgen -c", True, False, re.compile(rf"(?<!\[){HISTORY}")),
    "fish": ShellKind(
        "builtin -n; functions -a -n; abbr --list; "
        "for dir in $PATH; set -l files $dir/*; string replace -r -- '.*/' '' $files; end",
        True,
        True,
        None,
    ),
}


def get_kind(program: str) -> ShellKind:
    return SHELL_KINDS[shell.shell.get_kind(program)]


def get_completion(program: str) -> Path:
    name = shell.shell.get_kind(program)
    return Path(__file__).parent / "completions" / f"completion.{name}"
