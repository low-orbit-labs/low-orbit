from pathlib import Path
from shell.ssh import SshHost

import os
import platform

import harness.workspace
import places
import shell.shell

INSTRUCTIONS = (
    "You're the agent in Low-Orbit Harness, a desktop app, working in the folder {workspace} on {system}. Do what "
    "you're asked with your tools: read, write and edit the folder's files, list and search them, and run commands "
    "in {shell}. Paths are relative to the folder, and nothing outside it can be reached. Commands run in a sandbox with "
    "an empty home folder. Keep going until the work is done, and then say briefly what you did. Replies are shown "
    "as Markdown.\n\n"
    "Understand what you're changing before you change it: read the code involved, and what uses it, until you know "
    "how it works and what your change will affect. Don't guess at what a file holds or how something behaves; look.\n\n"
    "Make precision changes, not whole files: change only what the work needs, with edit_file, in the style of the "
    "code around it, and leave the rest as it was. Use write_file only for new files, or when asked to rewrite one.\n\n"
    "Find files with list_files and text with search_files, not with find or grep. Read big files in parts, with "
    "offset and limit. Make calls that don't depend on each other together, in one answer. Run anything that may "
    "take a while, like tests, builds, installs and servers, in the background, and hand separate pieces of work to "
    "subagents, and go on: you're told when they end. Messages that start with (Background) come from the harness, "
    "not the user, saying that something you started has ended; carry on if there's more to do, and tell the user "
    "only what they'd care about, briefly. Never wait for it with sleep, or by checking on it again and again.\n\n"
    ".git is read-only, to commands and to the file tools: commits, branches and every other change to the "
    "repository are the user's to make, so don't try them."
)
# Instruction files, read from the workspace and each folder above it up to the repository's root, outermost first. A
# folder's CLAUDE.md is read only if it has no AGENTS.md. The personal file, for every project, comes before them all.
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
PERSONAL_FILE = places.CONFIG / "AGENTS.md"
# Added to a subagent's instructions.
SUBAGENT_INSTRUCTIONS = (
    "You're a subagent: another agent handed you this work. Do it alone, without asking the user anything, and end with "
    "a reply that gives the other agent everything it needs, since your reply is all it gets. You have no subagents of "
    "your own."
)
NAMING_INSTRUCTIONS = (
    "You name an agent's work sessions. Given how one starts, reply with only a short title for it, of two to five "
    "words, with no quotes and no ending punctuation."
)
# Put before a /btw question, which is asked within the agent's conversation.
BTW_INSTRUCTIONS = (
    "The user asks a side question with /btw, which doesn't change the work. Answer it briefly from what you already "
    "know, without calling any tools. Your answer isn't kept in the session."
)
CHAT_INSTRUCTIONS = (
    "This is Chat mode: talk it over with the user and plan. Read and search all you need, but change no files, and run "
    "commands only in your scratchpad, if you have one; the rest are turned down."
)
# The assistant's instructions for compacting a session that has grown long.
SUMMARIZING_INSTRUCTIONS = (
    "You compact an agent's work sessions. Summarize the session you're given so the work can go on without it: keep "
    "what was asked, what was found, every file changed and how, and every decision, name, number and command that "
    "later work may need, and what's still to do. Write it as notes."
)
# Added to the agent's instructions while outside mode is on.
OUTSIDE_INSTRUCTIONS = (
    "The file tools aren't confined to the folder now: they can reach files outside it too, by absolute paths or "
    "from ~, but commands still can't. What runs commands later, like shell startup files, stays read-only, and "
    "secrets stay hidden."
)
# Added to the agent's instructions while its commands aren't sandboxed.
UNSANDBOXED_INSTRUCTIONS = (
    "The sandbox is off: commands run outside it, as the user, and reach everything the user can but secrets. Take "
    "care with them."
)
# Added to the agent's instructions when it has a scratchpad.
SCRATCH_INSTRUCTIONS = (
    "Besides the folder, you have a scratchpad, {scratch}, for trying things out apart from the work, like code to see "
    "how something behaves. The file tools and commands reach it by its path. A command run with scratch set runs in "
    "it, sandboxed even when the sandbox is off: it can read the folder, but write only in the scratchpad and your "
    "artifacts, and it starts there.{network} Since it can change nothing else, it runs without the user's asking to "
    "allow it, even in Chat mode. Your subagents share it. It's kept with the session, and the user doesn't review it, "
    "so what's to be kept with the work goes in the folder."
)
ARTIFACTS_INSTRUCTIONS = (
    "To show the user what's better seen than told, like logos to pick from, a diagram or a chart, make a web page, an "
    "artifact, with make_artifact, which opens it in their browser. Your artifacts are kept in {artifacts}, with the "
    "session, and the user doesn't review them. Your subagents share them. {reach}"
)
# Added to the agent's instructions, followed by the list of its memories as the session started.
MEMORIES_INSTRUCTIONS = (
    "You keep memories of this folder for later sessions: recall searches them, remember reads one in full, memorize "
    "saves one, and forget deletes one. Each is a short Markdown note, named in a few words in lowercase joined by "
    "dashes, like tabs-not-spaces, that starts with a line summing it up, then says what to do, why, and when it "
    "applies. Memorize what a later session would need and couldn't find in the folder, like what the user prefers, a "
    "correction they made, or a decision and why; not what only this session needs, or what the folder's files or its "
    "history already say. Update a memory before saving another like it, and fix or forget one that turns out wrong. "
    "They're your own: changing them never asks the user, even in Chat mode, and isn't reviewed or undone with the "
    "work. Your subagents share them. Here they are as this session started, with their first lines; remember one in "
    "full when it bears on the work."
)
# Put before a message the user sent while the agent worked, when the agent is given it.
SENT_WHILE_WORKING = "(The user sent this while you worked. Take it into account from here on.)"


def build_instructions(workspace: Path, host: SshHost | None = None) -> str:

    # Returns the system's name, and each folder's instructions, outermost first, as (where they're from, their text).
    def read_local() -> tuple[str, list[tuple[str, str]]]:
        folders = [workspace]
        while not (folders[-1] / ".git").exists() and folders[-1].parent != folders[-1]:
            folders.append(folders[-1].parent)
        # Without a repository, only the workspace's own.
        if not (folders[-1] / ".git").exists():
            folders = [workspace]
        found = []
        for folder in reversed(folders):
            file = next((folder / name for name in INSTRUCTION_FILES if (folder / name).is_file()), None)
            try:
                if file is not None:
                    found.append(
                        (
                            harness.workspace.describe_folder(file),
                            file.read_text(encoding="utf-8", errors="replace"),
                        )
                    )
            except OSError:
                pass
        return f"{platform.system()} {platform.release()}".strip(), found

    # The same from another machine, in one round trip. The script prints the system's name, then for each folder from
    # the workspace up: whether it's a repository's root, and its instructions' path and text.
    def read_remote() -> tuple[str, list[tuple[str, str]]]:
        names = " ".join(INSTRUCTION_FILES)
        script = (
            "uname -sr | tr -d '\\n'; printf '\\0'\n"
            "for folder; do\n"
            "    if [ -e \"$folder/.git\" ]; then printf '1\\0'; else printf '0\\0'; fi\n"
            f'    found=; for name in {names}; do [ -f "$folder/$name" ] && {{ found=$folder/$name; break; }}; done\n'
            "    printf '%s\\0' \"$found\"; [ -n \"$found\" ] && tr -d '\\0' < \"$found\"; printf '\\0'\n"
            "done\n"
        )
        folders = [workspace, *workspace.parents]
        parts = os.fsdecode(host.run(script, *map(str, folders)).stdout).split("\0")
        entries = [parts[index : index + 3] for index in range(1, 3 * len(folders) + 1, 3)]
        top = next((index for index, entry in enumerate(entries) if entry[:1] == ["1"]), 0)
        found = [
            (f"{host.name}:{entry[1]}", entry[2])
            for entry in reversed(entries[: top + 1])
            if len(entry) == 3 and entry[1]
        ]
        return parts[0], found

    system, found = read_local() if host is None else read_remote()
    # Another machine's shell is always zsh.
    named = shell.shell.get_kind(shell.shell.find_default()) if host is None else "zsh"
    texts = [INSTRUCTIONS.format(workspace=workspace, system=system, shell=named)]
    try:
        found.insert(
            0,
            (
                harness.workspace.describe_folder(PERSONAL_FILE),
                PERSONAL_FILE.read_text(encoding="utf-8", errors="replace"),
            ),
        )
    except OSError:
        pass
    for where, text in found:
        if text.strip():
            texts.append(f"Instructions from {where}:\n\n{text.strip()}")
    return "\n\n".join(texts)
