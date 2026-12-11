import collections
import pathlib

import shell.shell

# What the terminal knows of each shell it can run, by name: the command that lists its aliases, functions, builtins
# and commands, for coloring; whether its completion script reads requests from a pipe, not as pastes; and whether it
# has fish's syntax. Its completion script is terminal/completions/completion.<name>, and shell.shell.startup starts it.
Kind = collections.namedtuple("Kind", ("listing", "piped", "fish"))
KINDS = {
    "zsh": Kind("print -rl -- ${(k)aliases} ${(k)functions} ${(k)builtins} ${(k)commands}", False, False),
    "bash": Kind("compgen -c", True, False),
    "fish": Kind(
        "builtin -n; functions -a -n; abbr --list; "
        "for dir in $PATH; set -l files $dir/*; string replace -r -- '.*/' '' $files; end",
        True,
        True,
    ),
}


def of(program):
    return KINDS[shell.shell.kind(program)]


def completion(program):
    name = shell.shell.kind(program)
    return pathlib.Path(__file__).parent / "completions" / f"completion.{name}"
