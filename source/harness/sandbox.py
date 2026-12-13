import collections.abc
import dataclasses
import fnmatch
import os
import pathlib
import re
import sys

import gui.settings
import harness.bubblewrap
import places
import shell.shell

# What enforces the policy on commands. Another backend, like nono, must offer the same functions: find_sandbox_problem,
# can_layer, build_command and build_remote.
BACKEND = harness.bubblewrap

# Folders of generated files, which listing and searching skip.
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
# System folders, read-only in the sandbox. A link among them, like /bin to usr/bin, stays a link.
SYSTEM = ["/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc", "/opt", "/nix", "/sys"]
# Home folders the sandbox can read, which hold tools, and write, which hold their caches. The settings
# harness.sandbox.read and harness.sandbox.write replace these lists.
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
# Secrets in the home folder, hidden from commands and the file tools even when the workspace contains them.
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
# Hidden from the file tools when they reach outside the workspace: the system's views of processes and devices, which
# expose other programs' secrets.
SYSTEM_HIDDEN = [pathlib.Path("/proc"), pathlib.Path("/sys"), pathlib.Path("/dev"), pathlib.Path("/run")]
# Home paths that run code later, so the agent can't change them: shell startup files, autostart, programs, git's
# settings and the app's.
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
    # Holds each workspace's settings, beside its sessions and their scratchpads.
    ".local/share/low-orbit/harness",
]
APP = [pathlib.Path(__file__).resolve().parents[1], pathlib.Path(sys.prefix).resolve()]
# The same for Windows. Commands aren't sandboxed there yet, so only the file tools keep to these.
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
    APP += [places.CONFIG, places.DATA / "harness"]
# Read-only at any depth in a workspace. The user does the git work, and git's hooks and config run commands later,
# outside the sandbox, as .envrc does.
PROTECTED = [".git", ".envrc"]
# Names of files that hold secrets. Neither the file tools nor commands see them, except for the EXAMPLES.
SECRET_FILES = [
    # Environment files.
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
    # Cloud credentials and files named for secrets.
    "credentials.json",
    "client_secret*.json",
    "service-account*.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "secrets.toml",
    # Terraform's state, which stores secrets in plain text.
    "*.tfstate",
    "*.tfstate.backup",
]
EXAMPLES = [".env.example", ".env.sample", ".env.template", ".env.dist"]
# Environment variables the sandbox unsets: those named like secrets, and those that lead to the session bus and so to
# the keyring.
SECRET_VARIABLES = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH", re.IGNORECASE)
UNSET = ["DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "GPG_AGENT_INFO"]
# The sandbox gets its own ~/.cache, so nothing cached inside it is used outside.
CACHE = pathlib.Path.home() / ".cache" / "low-orbit" / "sandbox"


@dataclasses.dataclass
class SandboxPolicy:
    workspace: pathlib.Path
    home: pathlib.Path
    system: list[str]
    read: list[pathlib.Path]
    write: list[pathlib.Path]
    hidden: list[pathlib.Path]
    protected: list[pathlib.Path]
    unset: list[str]
    network: bool = True
    # Folders mounted over others, as {inside: outside}.
    replaced: dict[pathlib.Path, pathlib.Path] = dataclasses.field(default_factory=dict)
    # An overlay's (upper, work) folders. With a layer, writes to the workspace go to it instead, and the harness
    # applies them once the command ends.
    layer: tuple[pathlib.Path, pathlib.Path] | None = None
    # Folders added by /add-dir, reached like the workspace, and their layers as {folder: (upper, work)}.
    added: list[pathlib.Path] = dataclasses.field(default_factory=list)
    added_layers: dict[pathlib.Path, tuple] = dataclasses.field(default_factory=dict)
    # Environment variables to set, as {name: value}, and the folder a command starts in, the workspace if None.
    variables: dict[str, str] = dataclasses.field(default_factory=dict)
    directory: pathlib.Path | None = None
    # False once /sandbox turns the sandbox off. Commands then reach everything the user can, except secrets.
    confined: bool = True
    # The tab's scratchpad, or None. It's reached like the workspace, but what's written there is the agent's own.
    # scratch_network is whether commands in it reach the network.
    scratch: pathlib.Path | None = None
    scratch_network: bool = False
    # The session's artifacts folder, reached like the scratchpad.
    artifacts: pathlib.Path | None = None
    # Whether the workspace and the added folders are read-only, as they are for a command in the scratchpad.
    read_only: bool = False


# The policy for commands in a workspace. settings is a gui.settings.Settings, or None for the defaults. A scratchpad
# or artifacts folder inside the workspace or an added folder is treated as part of it.
def make_policy(
    workspace: pathlib.Path,
    settings: gui.settings.Settings | None = None,
    added: collections.abc.Iterable[pathlib.Path] = (),
    scratch: pathlib.Path | None = None,
    artifacts: pathlib.Path | None = None,
) -> SandboxPolicy:
    home = pathlib.Path.home()
    workspace = pathlib.Path(workspace).resolve()
    added = [pathlib.Path(folder).resolve() for folder in added]

    def get_setting(name: str, default: list[str]) -> list[str]:
        value = settings.get(f"harness.sandbox.{name}") if settings is not None else None
        return [str(entry) for entry in value] if isinstance(value, list) else default

    # The agent's zsh starts from the shell integration, so it's readable like a system folder.
    extra = [str(shell.shell.INTEGRATION.resolve())]
    variables = [name for name in os.environ if is_secret(name)]
    network = settings.get("harness.sandbox.network", True) is not False if settings is not None else True
    if scratch is not None and any(scratch.is_relative_to(folder) for folder in [workspace, *added]):
        scratch = None
    if artifacts is not None and any(artifacts.is_relative_to(folder) for folder in [workspace, *added]):
        artifacts = None
    return SandboxPolicy(
        workspace=workspace,
        home=home,
        system=[*SYSTEM, *extra, *find_resolver()],
        read=[home / entry for entry in get_setting("read", READ)],
        write=[home / entry for entry in get_setting("write", WRITE)],
        # The session bus and the keyring's socket lead to the keyring, so they're hidden too.
        hidden=[*(home / entry for entry in HIDDEN), *find_runtime_secrets()],
        protected=[folder / entry for folder in [workspace, *added] for entry in PROTECTED],
        unset=sorted(set(variables)),
        network=network,
        replaced={home / ".cache": CACHE},
        added=added,
        scratch=scratch,
        scratch_network=network and settings is not None and settings.get("harness.sandbox.scratch.network") is True,
        artifacts=artifacts,
    )


# A workspace's policy with the sandbox off. It still hides secrets but protects nothing, so it needs a layer to record
# what commands change in the workspace.
def unconfine(policy: SandboxPolicy) -> SandboxPolicy:
    return dataclasses.replace(policy, confined=False, protected=[])


# A workspace's policy for a command in the scratchpad. It's confined even with the sandbox off, and writes only the
# scratchpad and the artifacts. Its home folder and /tmp are temporary, and it inherits nothing from earlier commands.
def confine_to_scratch(policy: SandboxPolicy) -> SandboxPolicy:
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


# The policy for a workspace on another machine. Commands are sandboxed there only if that machine has bubblewrap. The
# file tools keep to the workspace either way.
def make_remote_policy(
    workspace: pathlib.Path, home: pathlib.PurePath, settings: gui.settings.Settings | None = None
) -> SandboxPolicy:
    workspace, home = pathlib.Path(workspace), pathlib.Path(home)

    def get_setting(name: str, default: list[str]) -> list[str]:
        value = settings.get(f"harness.sandbox.{name}") if settings is not None else None
        return [str(entry) for entry in value] if isinstance(value, list) else default

    return SandboxPolicy(
        workspace=workspace,
        home=home,
        # /etc/resolv.conf may link into systemd's resolver folder.
        system=[*SYSTEM, "/run/systemd/resolve"],
        read=[home / entry for entry in get_setting("read", READ)],
        write=[home / entry for entry in get_setting("write", WRITE)],
        hidden=[home / entry for entry in HIDDEN],
        protected=[workspace / entry for entry in PROTECTED],
        unset=[],
        network=settings.get("harness.sandbox.network", True) is not False if settings is not None else True,
    )


# Whether the sandbox unsets an environment variable.
def is_secret(name: str) -> bool:
    return bool(SECRET_VARIABLES.search(name)) or name in UNSET


# The folder /etc/resolv.conf links into, when that's outside /etc, like systemd's resolver folder.
def find_resolver() -> list[str]:
    found = pathlib.Path("/etc/resolv.conf").resolve()
    return [str(found.parent)] if found.exists() and not found.is_relative_to("/etc") else []


# A path part as Windows' file system reads it: in lowercase, without the trailing dots, spaces and stream name that
# it ignores, so .GIT. is .git. Other systems read it as it is.
def normalize_part(part: str) -> str:
    if sys.platform != "win32" or part.endswith(("\\", "/")):
        return part
    return part.partition(":")[0].rstrip(". ").lower() or part


# Whether the agent mustn't see a path (is_hidden) or mustn't change it (is_protected). The path is already resolved.
def is_hidden(policy: SandboxPolicy, path: pathlib.Path) -> bool:
    return any(path == entry or path.is_relative_to(entry) for entry in [*policy.hidden, *SYSTEM_HIDDEN])


def is_protected(policy: SandboxPolicy, path: pathlib.Path) -> bool:
    path = path.with_segments(*(normalize_part(part) for part in path.parts))
    if any(path == entry or path.is_relative_to(entry) for entry in policy.protected):
        return True
    if not policy.confined:
        return False
    # In the workspace or an added folder, only git's and direnv's files are protected.
    for folder in [policy.workspace, *policy.added]:
        if path.is_relative_to(folder):
            return any(part in PROTECTED for part in path.relative_to(folder).parts)
    kept = [*(policy.home / entry for entry in RUNS_CODE), *policy.read, *policy.write, *APP]
    if any(part in PROTECTED for part in path.parts):
        return True
    # The scratchpad and artifacts are the agent's to change, though they sit among the app's files.
    if any(folder is not None and path.is_relative_to(folder) for folder in (policy.scratch, policy.artifacts)):
        return False
    return any(path == entry or path.is_relative_to(entry) for entry in kept)


# Whether a file's name says it holds secrets, like .env or a private key.
def is_secret_file(path: pathlib.Path) -> bool:
    name = normalize_part(pathlib.PurePath(path).name)
    return name not in EXAMPLES and any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_FILES)


# Why a folder can't be a workspace, or None if it can. The home folder, or a folder that contains it, would put the
# shell's startup files and the app's settings within the agent's reach.
def find_workspace_problem(folder: pathlib.Path | str) -> str | None:
    folder = pathlib.Path(folder).resolve()
    if pathlib.Path.home().resolve().is_relative_to(folder):
        return f"{folder} holds your home folder, so it can't be worked in. Pick a folder inside it."
    return None


def find_sandbox_problem() -> str | None:
    if sys.platform == "win32":
        return "Commands can't be sandboxed on Windows yet."
    return BACKEND.find_sandbox_problem()


# Whether commands in workspace can write to a layer kept in folder.
def can_layer(workspace: pathlib.Path, folder: pathlib.Path) -> bool:
    return BACKEND.can_layer(workspace, folder)


# The session bus and the keyring's socket, in the user's runtime folder.
def find_runtime_secrets() -> list[pathlib.Path]:
    if sys.platform == "win32":
        return []
    runtime = pathlib.Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    return [runtime / "bus", runtime / "keyring"]


# The secret files in the workspace and the added folders, for a command's sandbox to hide. Skips links and the
# SKIPPED folders.
def find_secret_files(policy: SandboxPolicy) -> list[pathlib.Path]:
    found = []
    for folder in [policy.workspace, *policy.added]:
        for top, folders, files in os.walk(folder):
            folders[:] = [name for name in folders if name not in SKIPPED]
            for name in files:
                path = pathlib.Path(top, name)
                if is_secret_file(path) and not path.is_symlink():
                    found.append(path)
    return found


# Sandboxed or not, a command never sees its policy's hidden paths or the secret files in its folders.
def build_command(policy: SandboxPolicy, program: list[str]) -> list[str]:
    return BACKEND.build_command(
        dataclasses.replace(policy, hidden=[*policy.hidden, *find_secret_files(policy)]), program
    )


# The arguments that confine zsh on another machine, for shell.ssh.SshHost.build_program.
def build_remote_command(policy: SandboxPolicy) -> list[str]:
    return BACKEND.build_remote(policy)
