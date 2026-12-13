import collections
import pathlib

import shell.shell

# Each shell the terminal can run. listing is the command that lists its aliases, functions, builtins and commands, for
# coloring. piped is whether its completion script reads requests from a pipe, not as pastes. fish is whether it has
# fish's syntax. Its completion script is completions/completion.<name>, and shell.shell.build_startup starts the shell.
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


def get_kind(program: str) -> Kind:
    return KINDS[shell.shell.get_kind(program)]


def get_completion(program: str) -> pathlib.Path:
    name = shell.shell.get_kind(program)
    return pathlib.Path(__file__).parent / "completions" / f"completion.{name}"
