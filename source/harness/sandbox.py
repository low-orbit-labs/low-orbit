import dataclasses
import fnmatch
import os
import pathlib
import re
import sys

import gui.folders
import harness.bubblewrap
import shell.shell

# What enforces the policy on commands. Another backend, like nono, gives the same three functions: available(),
# layers(workspace, folder) and command(policy, program).
BACKEND = harness.bubblewrap

# Folders that listing and searching skip, which hold what tools made, not what was written.
SKIPPED = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "target",
}
# The system's folders, read-only. Those that are links, like /bin to usr/bin on most systems, stay links.
SYSTEM = ["/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc", "/opt", "/nix", "/sys"]
# Folders in the home folder where tools are kept, read-only, and where they keep caches, writable. Settings can replace
# either list, as harness.sandbox.read and harness.sandbox.write.
READ = [
    ".local/bin",
    ".local/share/uv",
    ".local/share/pnpm",
    ".cargo/bin",
    ".rustup",
    ".pyenv",
    ".nvm",
    ".bun",
    ".deno",
    "go",
    ".sdkman",
]
WRITE = [".cargo/registry", ".npm"]
# Secrets, never seen, even in a workspace that has them, like the home folder.
HIDDEN = [
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".config/gcloud",
    ".vault-token",
    ".terraform.d",
    ".netrc",
    ".git-credentials",
    ".password-store",
    ".local/share/keyrings",
    ".docker/config.json",
    ".kube/config",
    ".mozilla",
    ".thunderbird",
    ".config/google-chrome",
    ".config/chromium",
    ".config/BraveSoftware",
    ".zsh_history",
    ".bash_history",
]
# Never seen outside the workspace, as outside mode reaches: the system's views of processes and devices, which hold
# other programs' secrets.
SYSTEM_HIDDEN = [pathlib.Path("/proc"), pathlib.Path("/sys"), pathlib.Path("/dev"), pathlib.Path("/run")]
# What runs code later is read-only too, by its path in the home folder: shell startup files, autostart, programs, git's
# settings, the tools' folders and the app.
RUNS_CODE = [
    ".bashrc",
    ".bash_profile",
    ".bash_login",
    ".bash_logout",
    ".profile",
    ".zshrc",
    ".zshenv",
    ".zprofile",
    ".zlogin",
    ".zlogout",
    ".xprofile",
    ".xinitrc",
    ".xsession",
    ".pam_environment",
    ".config/fish",
    ".config/autostart",
    ".config/systemd",
    ".config/environment.d",
    ".config/plasma-workspace",
    ".local/share/applications",
    ".local/bin",
    ".local/lib",
    ".bin",
    ".gitconfig",
    ".config/git",
    ".config/low-orbit",
    # Each workspace's own settings, among its sessions and their scratchpads.
    ".local/share/low-orbit/harness",
]
APP = [pathlib.Path(__file__).resolve().parents[1], pathlib.Path(sys.prefix).resolve()]
# The same on Windows, where commands aren't sandboxed yet, so only the file tools keep to these.
if sys.platform == "win32":
    HIDDEN += [
        "AppData/Roaming/gcloud",
        "AppData/Roaming/Microsoft/Credentials",
        "AppData/Roaming/Microsoft/Protect",
        "AppData/Local/Microsoft/Credentials",
        "AppData/Roaming/Mozilla",
        "AppData/Roaming/Thunderbird",
        "AppData/Local/Google/Chrome/User Data",
        "AppData/Local/Microsoft/Edge/User Data",
        "AppData/Local/BraveSoftware",
    ]
    RUNS_CODE += [
        "Documents/PowerShell",
        "Documents/WindowsPowerShell",
        "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup",
    ]
    APP += [gui.folders.CONFIG, gui.folders.DATA / "harness"]
# Files in a workspace kept read-only: git's, since you do git, and among them its hooks and config, which run commands
# later, outside the sandbox, as .envrc does. Those deeper in it are too, like a submodule's.
PROTECTED = [".git", ".envrc"]
# Secrets in a workspace, by their names, which neither the file tools nor commands ever see, but for examples of them.
SECRET_FILES = [
    # Environment files, direnv's among them.
    ".env",
    ".env.*",
    ".envrc",
    # Private keys and key stores.
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.p8",
    "*.ppk",
    "*.jks",
    "*.keystore",
    "*.keytab",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "id_ecdsa_sk",
    "id_ed25519_sk",
    "master.key",
    # Passwords and tokens for tools and services.
    ".netrc",
    ".git-credentials",
    ".pypirc",
    ".npmrc",
    ".pgpass",
    ".my.cnf",
    ".htpasswd",
    ".vault-token",
    ".dockercfg",
    "kubeconfig",
    "*.ovpn",
    # Cloud credentials, and files named for secrets.
    "credentials.json",
    "client_secret*.json",
    "service-account*.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "secrets.toml",
    # Terraform's state, which holds secrets as they are.
    "*.tfstate",
    "*.tfstate.backup",
]
EXAMPLES = [".env.example", ".env.sample", ".env.template", ".env.dist"]
# Environment variables that hold secrets, or lead to the session bus and with it the keyring.
SECRET_VARIABLES = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH", re.IGNORECASE)
UNSET = ["DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "GPG_AGENT_INFO"]
# The sandbox's own caches, in place of the home folder's, so nothing it caches is used outside it.
CACHE = pathlib.Path.home() / ".cache" / "low-orbit" / "sandbox"


@dataclasses.dataclass
class Policy:
    workspace: pathlib.Path
    home: pathlib.Path
    system: list
    read: list
    write: list
    hidden: list
    protected: list
    unset: list
    network: bool = True
    # Folders mounted in place of others, as {inside: outside}, like the sandbox's caches.
    replaced: dict = dataclasses.field(default_factory=dict)
    # A layer over the workspace, as its folders (upper, work): with one, what's written in the workspace goes to it
    # instead, for the harness to apply once the command ends.
    layer: tuple = None
    # Folders added besides the workspace, as /add-dir adds them, which commands and the file tools reach as they do
    # the workspace; and a layer over each, by its folder, as layer is over the workspace.
    added: list = dataclasses.field(default_factory=list)
    added_layers: dict = dataclasses.field(default_factory=dict)
    # Variables set in the sandbox, as {name: value}, and the folder it starts in, the workspace if None.
    variables: dict = dataclasses.field(default_factory=dict)
    directory: pathlib.Path = None
    # Whether it's confined to the workspace; one that isn't, as once /sandbox turns it off, reaches everything you
    # can, and only has a layer over the workspace.
    confined: bool = True
    # The tab's scratchpad, which commands and the file tools reach as they do the workspace, but for what's written
    # there being the agent's own, or None; and whether commands in it reach the network.
    scratch: pathlib.Path = None
    scratch_network: bool = False
    # The session's artifacts, which commands, in the scratchpad too, and the file tools reach as they do the
    # scratchpad.
    artifacts: pathlib.Path = None
    # Whether the workspace and the folders added can only be read, as by a command in the scratchpad.
    read_only: bool = False


# The policy for commands in a workspace, with the folders added besides it, and the tab's scratchpad, unless it's in
# one of them. Settings is gui.settings.Settings, or None for the defaults.
def policy(workspace, settings=None, added=(), scratch=None, artifacts=None):
    home = pathlib.Path.home()
    workspace = pathlib.Path(workspace).resolve()
    added = [pathlib.Path(folder).resolve() for folder in added]

    def setting(name, default):
        value = settings.get(f"harness.sandbox.{name}") if settings is not None else None
        return [str(entry) for entry in value] if isinstance(value, list) else default

    # The shell integration, which the agent's zsh starts from, is read like the system's.
    extra = [str(shell.shell.INTEGRATION.resolve())]
    variables = [name for name in os.environ if secret(name)]
    network = settings.get("harness.sandbox.network", True) is not False if settings is not None else True
    if scratch is not None and any(scratch.is_relative_to(folder) for folder in [workspace, *added]):
        scratch = None
    if artifacts is not None and any(artifacts.is_relative_to(folder) for folder in [workspace, *added]):
        artifacts = None
    return Policy(
        workspace=workspace,
        home=home,
        system=[*SYSTEM, *extra, *resolver()],
        read=[home / entry for entry in setting("read", READ)],
        write=[home / entry for entry in setting("write", WRITE)],
        # The session bus and the keyring's socket lead to the keyring, so they're secrets too.
        hidden=[*(home / entry for entry in HIDDEN), *runtime_secrets()],
        protected=[folder / entry for folder in [workspace, *added] for entry in PROTECTED],
        unset=sorted(set(variables)),
        network=network,
        replaced={home / ".cache": CACHE},
        added=added,
        scratch=scratch,
        scratch_network=network and settings is not None and settings.get("harness.sandbox.scratch.network") is True,
        artifacts=artifacts,
    )


# The policy for commands with the sandbox off, from a workspace's: confined to nothing and protecting nothing, but
# still hiding secrets, so it's only good with a layer, which keeps a record of what they change in the workspace.
def unconfined(policy):
    return dataclasses.replace(policy, confined=False, protected=[])


# The policy for a command in the scratchpad, from a workspace's: confined even with the sandbox off, it writes only the
# scratchpad and the artifacts, and only reads the workspace, the folders added and the tools' caches. Its home folder,
# caches and all, and its /tmp are its own, and go with it; it starts in the scratchpad, carries nothing from other
# commands, and reaches the network only if the settings say.
def in_scratch(policy):
    return dataclasses.replace(
        policy,
        confined=True,
        read_only=True,
        read=[*policy.read, *policy.write],
        write=[],
        network=policy.scratch_network,
        replaced={},
        layer=None,
        added_layers={},
        variables={},
        directory=policy.scratch,
    )


# The policy for a workspace on another machine. Its commands are sandboxed there only if it has bubblewrap; the file
# tools keep to the workspace either way.
def remote(workspace, home, settings=None):
    workspace, home = pathlib.Path(workspace), pathlib.Path(home)

    def setting(name, default):
        value = settings.get(f"harness.sandbox.{name}") if settings is not None else None
        return [str(entry) for entry in value] if isinstance(value, list) else default

    return Policy(
        workspace=workspace,
        home=home,
        # Where systemd's resolver keeps the name lookups' settings, which /etc/resolv.conf may lead to.
        system=[*SYSTEM, "/run/systemd/resolve"],
        read=[home / entry for entry in setting("read", READ)],
        write=[home / entry for entry in setting("write", WRITE)],
        hidden=[home / entry for entry in HIDDEN],
        protected=[workspace / entry for entry in PROTECTED],
        unset=[],
        network=settings.get("harness.sandbox.network", True) is not False if settings is not None else True,
    )


# Whether a variable holds secrets, or leads to the session bus and with it the keyring, so the sandbox unsets it.
def secret(name):
    return bool(SECRET_VARIABLES.search(name)) or name in UNSET


# The folder the system's name lookups are set up in, when /etc/resolv.conf leads outside /etc, like to systemd's.
def resolver():
    found = pathlib.Path("/etc/resolv.conf").resolve()
    return [str(found.parent)] if found.exists() and not found.is_relative_to("/etc") else []


# A name in a path as the file system takes it: on Windows, in any case, and without the dots, spaces and stream's name
# that it drops from the end, so .GIT. is .git.
def named(part):
    if sys.platform != "win32" or part.endswith(("\\", "/")):
        return part
    return part.partition(":")[0].rstrip(". ").lower() or part


# Whether path is one the agent mustn't see, or else mustn't change, as a path that's already resolved.
def hidden(policy, path):
    return any(path == entry or path.is_relative_to(entry) for entry in [*policy.hidden, *SYSTEM_HIDDEN])


def protected(policy, path):
    path = path.with_segments(*(named(part) for part in path.parts))
    if any(path == entry or path.is_relative_to(entry) for entry in policy.protected):
        return True
    if not policy.confined:
        return False
    # In the workspace, or a folder added, only git's and direnv's files.
    for folder in [policy.workspace, *policy.added]:
        if path.is_relative_to(folder):
            return any(part in PROTECTED for part in path.relative_to(folder).parts)
    kept = [*(policy.home / entry for entry in RUNS_CODE), *policy.read, *policy.write, *APP]
    if any(part in PROTECTED for part in path.parts):
        return True
    # The tab's scratchpad and artifacts are its own, though they're among the app's files.
    if any(folder is not None and path.is_relative_to(folder) for folder in (policy.scratch, policy.artifacts)):
        return False
    return any(path == entry or path.is_relative_to(entry) for entry in kept)


# Whether a file holds secrets by its name, like .env or a private key, which the file tools never show.
def secret_file(path):
    name = named(pathlib.PurePath(path).name)
    return name not in EXAMPLES and any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_FILES)


# Why folder can't be worked in, if it can't: the home folder, or one it's in, would put your shell's startup files
# and the app's own settings, the sandbox's among them, in reach.
def unusable(folder):
    folder = pathlib.Path(folder).resolve()
    if pathlib.Path.home().resolve().is_relative_to(folder):
        return f"{folder} holds your home folder, so it can't be worked in. Pick a folder inside it."
    return None


def available():
    if sys.platform == "win32":
        return "Commands can't be sandboxed on Windows yet."
    return BACKEND.available()


# Whether commands in workspace can write to a layer kept in folder.
def layers(workspace, folder):
    return BACKEND.layers(workspace, folder)


# The secrets of the user's runtime folder: the session bus, and the keyring's socket.
def runtime_secrets():
    if sys.platform == "win32":
        return []
    runtime = pathlib.Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    return [runtime / "bus", runtime / "keyring"]


# The files in the workspace and the folders added that hold secrets by their names, as a command's sandbox covers
# them when it starts; but not those in the folders of what tools made, like node_modules, nor links.
def secret_files(policy):
    found = []
    for folder in [policy.workspace, *policy.added]:
        for top, folders, files in os.walk(folder):
            folders[:] = [name for name in folders if name not in SKIPPED]
            for name in files:
                path = pathlib.Path(top, name)
                if secret_file(path) and not path.is_symlink():
                    found.append(path)
    return found


# A command never sees secrets, sandboxed or not: those of its policy, and the files in its folders that hold them.
def command(policy, program):
    return BACKEND.command(dataclasses.replace(policy, hidden=[*policy.hidden, *secret_files(policy)]), program)


# The arguments that confine zsh on another machine to its policy, for shell.ssh.Host.program.
def remote_command(policy):
    return BACKEND.remote(policy)
