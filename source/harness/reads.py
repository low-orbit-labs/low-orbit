import re
import shlex

# Commands that only read, so Auto mode runs them unchecked, each with the options that would make it do more. Git's
# are listed by subcommand. sed may only print lines, like sed -n 1,20p, and uniq may only read what's piped to it.
READ_ONLY_COMMANDS = {
    "[": (),
    "basename": (),
    "cat": (),
    "cd": (),
    "cmp": (),
    "column": (),
    "comm": (),
    "cut": (),
    "date": ("-s", "--set"),
    "df": (),
    "diff": (),
    "dirname": (),
    "du": (),
    "echo": (),
    "false": (),
    "fd": ("-x", "-X", "--exec", "--exec-batch"),
    "file": ("-C", "--compile"),
    "find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fls", "-fprint", "-fprint0", "-fprintf"),
    "grep": (),
    "head": (),
    "id": (),
    "jq": (),
    "ls": (),
    "md5sum": (),
    "nl": (),
    "nproc": (),
    "od": (),
    "paste": (),
    "printf": (),
    "ps": (),
    "pwd": (),
    "readlink": (),
    "realpath": (),
    "rev": (),
    "rg": ("--pre",),
    "sed": (),
    "seq": (),
    "sha1sum": (),
    "sha256sum": (),
    "sort": ("-o", "--output", "--compress-program"),
    "stat": (),
    "tac": (),
    "tail": (),
    "test": (),
    "tr": (),
    "tree": ("-o",),
    "true": (),
    "type": (),
    "uname": (),
    "uniq": (),
    "wc": (),
    "which": (),
    "whoami": (),
    "git blame": (),
    "git describe": (),
    "git diff": ("--output", "--ext-diff"),
    "git grep": ("-O", "--open-files-in-pager"),
    "git log": ("--output", "--ext-diff"),
    "git ls-files": (),
    "git rev-parse": (),
    "git shortlog": (),
    "git show": ("--output", "--ext-diff"),
    "git status": (),
}
# What joins commands, what redirects one, and the characters of both.
JOINS = ("|", "|&", "||", "&&", ";")
REDIRECTS = (">", ">>", "&>", "&>>", ">&", "<")
PUNCTUATION = set("();<>|&")


# Whether a command line runs only commands that read. Each must be in READ_ONLY_COMMANDS, without the options that
# would make it do more, and nothing may be written except to /dev/null.
def is_cleared(command) -> bool:

    # The characters the shell reads as more than text: unquoted ones, and $ in double quotes.
    def find_live() -> list[str]:
        found, quote, escaped = [], "", False
        for char in command:
            if escaped:
                escaped = False
            elif char == "\\" and quote != "'":
                escaped = True
            elif quote == "'":
                quote = "" if char == "'" else quote
            elif char in "'\"" and quote in ("", char):
                quote = "" if quote else char
            elif not quote or char == "$":
                found.append(char)
        return found

    # Each joined command's words, or None when the commands can't be told apart or something is written to a file.
    def split_commands() -> list[list[str]] | None:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        try:
            tokens = iter(list(lexer))
        except ValueError:
            return None
        commands = [[]]
        for token in tokens:
            if token in JOINS:
                commands.append([])
            elif token in REDIRECTS:
                target = next(tokens, "")
                if commands[-1] and commands[-1][-1].isdigit():
                    commands[-1].pop()
                if token == "<":
                    if not target or set(target) <= PUNCTUATION:
                        return None
                elif target != "/dev/null" and not (token == ">&" and target.isdigit()):
                    return None
            elif set(token) <= PUNCTUATION:
                return None
            else:
                commands[-1].append(token)
        return commands

    # Whether a command, given as its words, is cleared.
    def is_reading(words: list[str]) -> bool:

        # Whether a word gives an option. Long options may be shortened, and short ones given together.
        def matches_option(word: str, option: str) -> bool:
            if option.startswith("--"):
                spelled = word[2:].partition("=")[0]
                return word.startswith("--") and bool(spelled) and option[2:].startswith(spelled)
            if len(option) == 2:
                return bool(re.match(r"-[^-]", word)) and option[1] in word[1:]
            return word == option

        if words[:2] == ["git", "--no-pager"]:
            words = ["git", *words[2:]]
        name = " ".join(words[:2]) if words[0] == "git" else words[0]
        if name not in READ_ONLY_COMMANDS:
            return False
        given = words[len(name.split()) :]
        # A glob or a variable could become an option, as a file named -delete does for find.
        if (READ_ONLY_COMMANDS[name] or name in ("sed", "uniq")) and risky:
            return False
        if name == "sed":
            return (
                given[:1] == ["-n"]
                and len(given) > 1
                and bool(re.fullmatch(r"(\d+|\$)(,(\d+|\$))?p", given[1]))
                and not any(word.startswith("-") for word in given[2:])
            )
        if name == "uniq":
            return all(word.startswith("-") for word in given)
        return not any(matches_option(word, option) for word in given for option in READ_ONLY_COMMANDS[name])

    # Substitutions, and anything longer than one line, are never cleared.
    if not isinstance(command, str) or "\n" in command or re.search(r"\$[({\[]|`", command):
        return False
    risky = bool(set(find_live()) & set("$*?[{^#"))
    commands = split_commands()
    return commands is not None and any(commands) and all(is_reading(words) for words in commands if words)
