import functools
import os
import pathlib
import shutil
import subprocess
import tempfile


# None if bubblewrap can run here, or else why it can't, as the status bar says it.
@functools.cache
def available():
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
    except OSError, subprocess.TimeoutExpired:
        return "bubblewrap couldn't start, so commands can't be sandboxed."
    if result.returncode != 0:
        reason = result.stderr.strip().removeprefix("bwrap: ")
        return f"bubblewrap couldn't start, so commands can't be sandboxed: {reason}"
    return None


# Whether commands in workspace can write to a layer kept in folder: the workspace mounted as an overlay, which needs
# bubblewrap 0.9 or later and a kernel that lets it mount one, over a folder it can be mounted over.
@functools.cache
def layers(workspace, folder):
    if available() is not None:
        return False
    # It's tried in the nearest folder there is, so none is made for it.
    there = next(parent for parent in [folder, *folder.parents] if parent.is_dir())
    with tempfile.TemporaryDirectory(dir=there) as trial:
        upper = pathlib.Path(trial) / "upper"
        work = pathlib.Path(trial) / "work"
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
        except OSError, subprocess.TimeoutExpired:
            return False
        made = result.returncode == 0 and (upper / ".low-orbit-trial").exists()
        # The overlay leaves a folder in work that no one can read, which would stop the trial being deleted.
        for path in work.iterdir():
            path.chmod(0o700)
        return made


# The command line that runs program, a list of its arguments, under the policy.
def command(policy, program):
    arguments = ["bwrap", "--die-with-parent", "--unshare-pid"]
    if policy.confined:
        arguments += confined(policy)
    else:
        # It sees everything but secrets. The workspace and the folders added are written through their layers; git's
        # files are written as they are, so a layer never holds them.
        arguments += ["--dev-bind", "/", "/", "--proc", "/proc"]
        for folder, (upper, work) in [(policy.workspace, policy.layer), *policy.added_layers.items()]:
            arguments += ["--overlay-src", str(folder), "--overlay", str(upper), str(work), str(folder)]
            git = folder / ".git"
            if git.exists() and not git.is_symlink():
                arguments += ["--bind", str(git), str(git)]
        # Its secrets are covered all the same, where they really are, as links to them would lead there.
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


# What confines a command to the policy. The sandbox starts empty, and each mount goes over what came before, ending
# with the secrets hidden and the protected files read-only.
def confined(policy):
    arguments = ["--unshare-ipc", "--unshare-uts"]
    if not policy.network:
        arguments.append("--unshare-net")
    system = list(map(pathlib.Path, policy.system))
    # Those in the home folder, like the app's own when it runs from there, go on top of the empty home.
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
        arguments += ["--overlay-src", str(policy.workspace), "--overlay", str(upper), str(work), str(policy.workspace)]
    else:
        arguments += [bind, str(policy.workspace), str(policy.workspace)]
    # The folders added, each over its layer, if it has one, as the workspace is.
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
    # A protected file that's covered, like .envrc, stays covered.
    for path in policy.protected:
        if path.exists() and not path.is_symlink() and path not in policy.hidden:
            arguments += ["--ro-bind", str(path), str(path)]
    return arguments


# As confined, for another machine, without looking at this one's files: a mount is skipped there if its folder isn't,
# and its home stays empty.
def remote(policy):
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
