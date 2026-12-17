from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePath
from gui.settings import Settings

import dataclasses
import fnmatch
import os
import re
import sys

import ai.markdown
import harness.bubblewrap
import places
import shell.shell

# What enforces the policy on commands. Another backend, like nono, must offer the same functions: find_sandbox_problem,
# can_layer, build_command and build_remote.
BACKEND = harness.bubblewrap

# Folders of generated files, which listing and searching skip.
GENERATED_FOLDERS = {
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
SYSTEM_FOLDERS = ["/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc", "/opt", "/nix", "/sys"]
# Home folders the sandbox can read, which hold tools, and write, which hold their caches. The settings
# harness.sandbox.read and harness.sandbox.write replace these lists.
READABLE_FOLDERS = [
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
WRITABLE_FOLDERS = [".cargo/registry", ".npm"]
# Secrets in the home folder, hidden from commands and the file tools even when the workspace contains them.
SECRET_PATHS = [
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
    # direnv's setup and its list of allowed .envrc files, hidden even with the sandbox off so the agent can't allow
    # one. It may still write an .envrc, which direnv won't load until the user allows it.
    ".config/direnv",
    ".direnvrc",
    ".local/share/direnv",
]
# Hidden from the file tools when they reach outside the workspace: the system's views of processes and devices, which
# expose other programs' secrets.
SYSTEM_HIDDEN = [Path("/proc"), Path("/sys"), Path("/dev"), Path("/run")]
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
APP_FOLDERS = [Path(__file__).resolve().parents[1], Path(sys.prefix).resolve()]
# The same for Windows. Commands aren't sandboxed there yet, so only the file tools keep to these.
if sys.platform == "win32":
    SECRET_PATHS += [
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
    APP_FOLDERS += [places.CONFIG, places.DATA / "harness"]
# Read-only at any depth in a workspace. The user does the git work, and git's hooks and config run commands later,
# outside the sandbox.
PROTECTED = [".git"]
# Names of files that hold secrets. Neither the file tools nor commands see them.
SECRET_FILES = [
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
# Environment variables the sandbox unsets: those named like secrets, and those that lead to the session bus and so to
# the keyring.
SECRET_VARIABLES = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH", re.IGNORECASE)
UNSET_VARIABLES = ["DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "GPG_AGENT_INFO"]
# The sandbox gets its own ~/.cache, so nothing cached inside it is used outside.
CACHE_FOLDER = Path.home() / ".cache" / "low-orbit" / "sandbox"


@dataclass
class SandboxPolicy:
    workspace: Path
    home: Path
    system: list[str]
    read: list[Path]
    write: list[Path]
    hidden: list[Path]
    protected: list[Path]
    unset: list[str]
    network: bool = True
    # Folders mounted over others, as {inside: outside}.
    replaced: dict[Path, Path] = dataclasses.field(default_factory=dict)
    # An overlay's (upper, work) folders. With a layer, writes to the workspace go to it instead, and the harness
    # applies them once the command ends.
    layer: tuple[Path, Path] | None = None
    # Folders added by /add-dir, reached like the workspace, and their layers as {folder: (upper, work)}.
    added: list[Path] = dataclasses.field(default_factory=list)
    added_layers: dict[Path, tuple] = dataclasses.field(default_factory=dict)
    # Environment variables to set, as {name: value}, and the folder a command starts in, the workspace if None.
    variables: dict[str, str] = dataclasses.field(default_factory=dict)
    directory: Path | None = None
    # False once /sandbox turns the sandbox off. Commands then reach everything the user can, except secrets.
    confined: bool = True
    # The tab's scratchpad, or None. It's reached like the workspace, but what's written there is the agent's own.
    # scratch_network is whether commands in it reach the network.
    scratch: Path | None = None
    scratch_network: bool = False
    # The session's artifacts folder, reached like the scratchpad.
    artifacts: Path | None = None
    # Whether the workspace and the added folders are read-only, as they are for a command in the scratchpad.
    read_only: bool = False


# The policy for commands in a workspace. settings is a gui.settings.Settings, or None for the defaults. A scratchpad
# or artifacts folder inside the workspace or an added folder is treated as part of it.
def make_policy(
    workspace: Path,
    settings: Settings | None = None,
    added: Iterable[Path] = (),
    scratch: Path | None = None,
    artifacts: Path | None = None,
) -> SandboxPolicy:

    # The session bus and the keyring's socket, in the user's runtime folder.
    def find_runtime_secrets() -> list[Path]:
        if sys.platform == "win32":
            return []
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
        return [runtime / "bus", runtime / "keyring"]

    home = Path.home()
    workspace = Path(workspace).resolve()
    added = [Path(folder).resolve() for folder in added]

    def get_setting(name: str, default: list[str]) -> list[str]:
        value = settings.get(f"harness.sandbox.{name}") if settings is not None else None
        return [str(entry) for entry in value] if isinstance(value, list) else default

    # The agent's zsh starts from the shell integration, so it's readable like a system folder.
    extra = [str(shell.shell.INTEGRATION_FOLDER.resolve())]
    variables = [name for name in os.environ if is_secret(name)]
    network = settings.get("harness.sandbox.network", True) is not False if settings is not None else True
    if scratch is not None and any(scratch.is_relative_to(folder) for folder in [workspace, *added]):
        scratch = None
    if artifacts is not None and any(artifacts.is_relative_to(folder) for folder in [workspace, *added]):
        artifacts = None
    return SandboxPolicy(
        workspace=workspace,
        home=home,
        system=[*SYSTEM_FOLDERS, *extra, *find_resolver()],
        read=[home / entry for entry in get_setting("read", READABLE_FOLDERS)],
        write=[home / entry for entry in get_setting("write", WRITABLE_FOLDERS)],
        # The session bus and the keyring's socket lead to the keyring, so they're hidden too.
        hidden=[*(home / entry for entry in SECRET_PATHS), *find_runtime_secrets()],
        protected=[folder / entry for folder in [workspace, *added] for entry in PROTECTED],
        unset=sorted(set(variables)),
        network=network,
        replaced={home / ".cache": CACHE_FOLDER},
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
def make_remote_policy(workspace: Path, home: PurePath, settings: Settings | None = None) -> SandboxPolicy:
    workspace, home = Path(workspace), Path(home)

    def get_setting(name: str, default: list[str]) -> list[str]:
        value = settings.get(f"harness.sandbox.{name}") if settings is not None else None
        return [str(entry) for entry in value] if isinstance(value, list) else default

    return SandboxPolicy(
        workspace=workspace,
        home=home,
        # /etc/resolv.conf may link into systemd's resolver folder.
        system=[*SYSTEM_FOLDERS, "/run/systemd/resolve"],
        read=[home / entry for entry in get_setting("read", READABLE_FOLDERS)],
        write=[home / entry for entry in get_setting("write", WRITABLE_FOLDERS)],
        hidden=[home / entry for entry in SECRET_PATHS],
        protected=[workspace / entry for entry in PROTECTED],
        unset=[],
        network=settings.get("harness.sandbox.network", True) is not False if settings is not None else True,
    )


# Whether the sandbox unsets an environment variable.
def is_secret(name: str) -> bool:
    return bool(SECRET_VARIABLES.search(name)) or name in UNSET_VARIABLES


# The folder /etc/resolv.conf links into, when that's outside /etc, like systemd's resolver folder.
def find_resolver() -> list[str]:
    found = Path("/etc/resolv.conf").resolve()
    return [str(found.parent)] if found.exists() and not found.is_relative_to("/etc") else []


# A path part as Windows' file system reads it: in lowercase, without the trailing dots, spaces and stream name that
# it ignores, so .GIT. is .git. Other systems read it as it is.
def normalize_part(part: str) -> str:
    if sys.platform != "win32" or part.endswith(("\\", "/")):
        return part
    return part.partition(":")[0].rstrip(". ").lower() or part


# Whether the agent mustn't see a path (is_hidden) or mustn't change it (is_protected). The path is already resolved.
def is_hidden(policy: SandboxPolicy, path: Path) -> bool:
    return any(path == entry or path.is_relative_to(entry) for entry in [*policy.hidden, *SYSTEM_HIDDEN])


def is_protected(policy: SandboxPolicy, path: Path) -> bool:
    path = path.with_segments(*(normalize_part(part) for part in path.parts))
    if any(path == entry or path.is_relative_to(entry) for entry in policy.protected):
        return True
    if not policy.confined:
        return False
    # In the workspace or an added folder, only git's files are protected.
    for folder in [policy.workspace, *policy.added]:
        if path.is_relative_to(folder):
            return any(part in PROTECTED for part in path.relative_to(folder).parts)
    kept = [*(policy.home / entry for entry in RUNS_CODE), *policy.read, *policy.write, *APP_FOLDERS]
    if any(part in PROTECTED for part in path.parts):
        return True
    # The scratchpad and artifacts are the agent's to change, though they sit among the app's files.
    if any(folder is not None and path.is_relative_to(folder) for folder in (policy.scratch, policy.artifacts)):
        return False
    return any(path == entry or path.is_relative_to(entry) for entry in kept)


# Whether a file's name says it holds secrets, like a private key.
def is_secret_file(path: Path) -> bool:
    name = normalize_part(PurePath(path).name)
    return any(fnmatch.fnmatch(name, pattern) for pattern in SECRET_FILES)


# Why a folder can't be a workspace, or None if it can. The home folder, or a folder that contains it, would put the
# shell's startup files and the app's settings within the agent's reach.
def find_workspace_problem(folder: Path | str) -> str | None:
    folder = Path(folder).resolve()
    if Path.home().resolve().is_relative_to(folder):
        name = ai.markdown.make_code_span(str(folder))
        return f"The folder {name} holds your home folder, so it can't be worked in. Pick a folder inside it."
    return None


def find_sandbox_problem() -> str | None:
    if sys.platform == "win32":
        return "Commands can't be sandboxed on Windows yet."
    return BACKEND.find_sandbox_problem()


# Whether commands in workspace can write to a layer kept in folder.
def can_layer(workspace: Path, folder: Path) -> bool:
    return BACKEND.can_layer(workspace, folder)


# Sandboxed or not, a command never sees its policy's hidden paths or the secret files in its folders.
def build_command(policy: SandboxPolicy, program: list[str]) -> list[str]:

    # The secret files in the workspace and the added folders, for a command's sandbox to hide. Skips links and
    # GENERATED_FOLDERS.
    def find_secret_files() -> list[Path]:
        found = []
        for folder in [policy.workspace, *policy.added]:
            for top, folders, files in os.walk(folder):
                folders[:] = [name for name in folders if name not in GENERATED_FOLDERS]
                for name in files:
                    path = Path(top, name)
                    if is_secret_file(path) and not path.is_symlink():
                        found.append(path)
        return found

    return BACKEND.build_command(dataclasses.replace(policy, hidden=[*policy.hidden, *find_secret_files()]), program)


# The arguments that confine zsh on another machine, for shell.ssh.SshHost.build_program.
def build_remote_command(policy: SandboxPolicy) -> list[str]:
    return BACKEND.build_remote(policy)
