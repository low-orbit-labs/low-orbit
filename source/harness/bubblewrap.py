from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

import functools
import os
import shutil
import subprocess

import ai.markdown


# Why bubblewrap can't run here, worded for the status bar, or None if it can.
@functools.cache
def find_sandbox_problem() -> str | None:
    if shutil.which("bwrap") is None:
        return "bubblewrap isn't installed, so commands can't be sandboxed."
    try:
        result = subprocess.run(
            ["bwrap", "--ro-bind", "/", "/", "--unshare-pid", "true"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except OSError, TimeoutExpired:
        return "bubblewrap couldn't start, so commands can't be sandboxed."
    if result.returncode != 0:
        reason = result.stderr.strip().removeprefix("bwrap: ")
        return f"bubblewrap couldn't start, so commands can't be sandboxed: {ai.markdown.escape(reason)}"
    return None


# Whether commands in workspace can write to a layer kept in folder. An overlay needs bubblewrap 0.9 or later, and a
# kernel and folders that allow one, so this tries a mount.
@functools.cache
def can_layer(workspace: Path, folder: Path) -> bool:
    if find_sandbox_problem() is not None:
        return False
    # The trial goes in the nearest folder that exists, so none is made for it.
    there = next(parent for parent in [folder, *folder.parents] if parent.is_dir())
    with TemporaryDirectory(dir=there) as trial:
        upper = Path(trial) / "upper"
        work = Path(trial) / "work"
        upper.mkdir()
        work.mkdir()
        overlay = ["--overlay-src", str(workspace), "--overlay", str(upper), str(work), str(workspace)]
        try:
            result = subprocess.run(
                ["bwrap", "--ro-bind", "/", "/", *overlay, "touch", str(workspace / ".low-orbit-trial")],
                check=False,
                capture_output=True,
                timeout=10,
            )
        except OSError, TimeoutExpired:
            return False
        made = result.returncode == 0 and (upper / ".low-orbit-trial").exists()
        # The overlay leaves an unreadable folder in work, which would stop the trial from being deleted.
        for path in work.iterdir():
            path.chmod(0o700)
        return made


# The command line that runs program, a list of its arguments, under the policy.
def build_command(policy, program: list[str]) -> list[str]:

    # The arguments that confine a command to the policy. The sandbox starts empty and each mount covers what came
    # before, so hiding the secrets and making the protected files read-only come last.
    def build_confined() -> list[str]:
        arguments = ["--unshare-ipc", "--unshare-uts"]
        if not policy.network:
            arguments.append("--unshare-net")
        system = list(map(Path, policy.system))
        # System folders inside the home folder, like the app's when it runs from there, are mounted after the empty
        # home.
        for folder in [folder for folder in system if not folder.is_relative_to(policy.home)]:
            if folder.is_symlink():
                arguments += ["--symlink", os.readlink(folder), str(folder)]
            elif folder.exists():
                arguments += ["--ro-bind", str(folder), str(folder)]
        arguments += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/var/tmp"]
        arguments += ["--tmpfs", str(policy.home)]
        for folder in [folder for folder in system if folder.is_relative_to(policy.home) and folder.exists()]:
            arguments += ["--ro-bind", str(folder), str(folder)]
        for folder in policy.read:
            if folder.exists():
                arguments += ["--ro-bind", str(folder), str(folder)]
        for folder in policy.write:
            if folder.exists():
                arguments += ["--bind", str(folder), str(folder)]
        for inside, outside in policy.replaced.items():
            outside.mkdir(parents=True, exist_ok=True)
            arguments += ["--bind", str(outside), str(inside)]
        for folder in (policy.scratch, policy.artifacts):
            if folder is not None:
                arguments += ["--bind", str(folder), str(folder)]
        bind = "--ro-bind" if policy.read_only else "--bind"
        if policy.layer is not None:
            upper, work = policy.layer
            arguments += [
                "--overlay-src",
                str(policy.workspace),
                "--overlay",
                str(upper),
                str(work),
                str(policy.workspace),
            ]
        else:
            arguments += [bind, str(policy.workspace), str(policy.workspace)]
        # Each added folder is mounted like the workspace, with its layer over it if it has one.
        for folder in policy.added:
            if folder in policy.added_layers:
                upper, work = policy.added_layers[folder]
                arguments += ["--overlay-src", str(folder), "--overlay", str(upper), str(work), str(folder)]
            else:
                arguments += [bind, str(folder), str(folder)]
        seen = [policy.workspace, *policy.added, *policy.read, *policy.write]
        for path in policy.hidden:
            if not any(path.is_relative_to(folder) for folder in seen) or not (path.exists() or path.is_symlink()):
                continue
            if path.is_dir() and not path.is_symlink():
                arguments += ["--tmpfs", str(path)]
            else:
                arguments += ["--ro-bind", "/dev/null", str(path)]
        for path in policy.protected:
            if path.exists() and not path.is_symlink():
                arguments += ["--ro-bind", str(path), str(path)]
        return arguments

    arguments = ["bwrap", "--die-with-parent", "--unshare-pid"]
    if policy.confined:
        arguments += build_confined()
    else:
        # The command sees everything except secrets. Writes to the workspace and the added folders go to their layers,
        # but git's files are written directly, so a layer never holds them.
        arguments += ["--dev-bind", "/", "/", "--proc", "/proc"]
        for folder, (upper, work) in [(policy.workspace, policy.layer), *policy.added_layers.items()]:
            arguments += ["--overlay-src", str(folder), "--overlay", str(upper), str(work), str(folder)]
            git = folder / ".git"
            if git.exists() and not git.is_symlink():
                arguments += ["--bind", str(git), str(git)]
        # Secrets are still covered, at their real paths, since a link to one leads there.
        for path in policy.hidden:
            real = path.resolve()
            if real.is_dir():
                arguments += ["--tmpfs", str(real)]
            elif real.exists():
                arguments += ["--ro-bind", "/dev/null", str(real)]
    # Variables are set first, so one that holds secrets stays unset.
    for name, value in policy.variables.items():
        arguments += ["--setenv", name, value]
    for name in policy.unset:
        arguments += ["--unsetenv", name]
    arguments += ["--chdir", str(policy.directory or policy.workspace), "--"]
    return [*arguments, *program]


# Like the confined arguments build_command makes, but for another machine, so no file is checked here: bubblewrap
# skips a mount whose folder is missing there. Its home folder stays empty.
def build_remote(policy) -> list[str]:
    arguments = ["--die-with-parent", "--unshare-pid", "--unshare-ipc", "--unshare-uts"]
    if not policy.network:
        arguments.append("--unshare-net")
    for folder in policy.system:
        arguments += ["--ro-bind-try", str(folder), str(folder)]
    arguments += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/var/tmp"]
    arguments += ["--tmpfs", str(policy.home)]
    for folder in policy.read:
        arguments += ["--ro-bind-try", str(folder), str(folder)]
    for folder in policy.write:
        arguments += ["--bind-try", str(folder), str(folder)]
    arguments += ["--bind", str(policy.workspace), str(policy.workspace)]
    for path in policy.protected:
        arguments += ["--ro-bind-try", str(path), str(path)]
    return arguments
