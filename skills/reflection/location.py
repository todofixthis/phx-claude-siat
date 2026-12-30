"""Where the reflection ledger is: the user-data home, and the ledger the user configured.

Nothing here reads the process environment. Every function takes the environment as an
argument, so a test that leaves it out fails instead of reaching the developer's own ledger.
"""

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

FORMAT = 1
# ADR 049: the directory keeps this name even if the skill is renamed.
USER_DATA_DIRECTORY = "reflection"
PLUGIN_DIRECTORY = "phx"

ENV_BRANCH = "PHX_REFLECTION_LEDGER_BRANCH"
ENV_DIRECTORY = "PHX_REFLECTION_LEDGER_DIR"
ENV_PATH = "PHX_REFLECTION_LEDGER_PATH"
ENV_REPOSITORY = "PHX_REFLECTION_LEDGER_REPO"
ENV_CLOUD = "CLAUDE_CODE_REMOTE"

CONFIG_FILE = "config.json"
DEFAULT_LEDGER_DIRECTORY = "ledger"
DEFAULT_REPOSITORY_PATH = "reflection-ledger"
PENDING_DIRECTORY = "pending"

KIND_DIRECTORY = "directory"
KIND_GIT = "git"

SOURCE_CONFIGURATION = "configuration"
SOURCE_DEFAULT = "default"
SOURCE_ENVIRONMENT = "environment"

REASON_CLOUD_DEFAULT = "cloud-without-git-location"
REASON_NEWER_CONFIG = "configuration-from-a-newer-plugin"
REASON_NO_HOME = "no-home"
REASON_UNREACHABLE = "repository-unreachable"


class NoLedger(Exception):
    """No ledger can be used. `reason` is one of the REASON_ constants."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class BadConfiguration(Exception):
    """A location variable or config.json is malformed.

    `from_file` says which: the command line exits 3 for a variable and 2 for the file.
    """

    def __init__(self, message: str, from_file: bool) -> None:
        super().__init__(message)
        self.from_file = from_file


@dataclass(frozen=True)
class Location:
    """One ledger: a plain directory, or a directory on a branch of a Git repository."""

    kind: str
    directory: Path | None
    repository: str | None
    branch: str | None
    path: str | None
    source: str
    state: Path | None


def user_data_home(env: Mapping[str, str]) -> Path | None:
    """Return the home ADR 049 gives user data, or None where the environment gives none.

    A relative `XDG_DATA_HOME` is invalid by its specification and ignored. An empty or
    relative `HOME` gives no home: a record written to a guessed place would look kept.
    """
    xdg = env.get("XDG_DATA_HOME", "")
    if xdg.startswith("/"):
        return Path(xdg) / PLUGIN_DIRECTORY
    home = env.get("HOME", "")
    if home.startswith("/"):
        return Path(home) / ".local" / "share" / PLUGIN_DIRECTORY
    return None


def is_cloud(env: Mapping[str, str]) -> bool:
    """Say whether the session is a cloud session, whose container is deleted afterwards."""
    return env.get(ENV_CLOUD) == "true"


def pending_directory(location: Location) -> Path | None:
    """Return where a record this Git location could not push is held, or None.

    The directory is keyed by repository, branch and path, so a record held for one ledger
    is never pushed to another after the user changes the location.
    """
    if location.kind != KIND_GIT or location.state is None:
        return None
    identity = "\n".join(
        [location.repository or "", location.branch or "", location.path or ""]
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return location.state / PENDING_DIRECTORY / digest


def _repository_path(value: str, from_file: bool) -> str:
    """Return a directory inside the repository, refusing one that would leave the clone."""
    parts = Path(value).parts
    if not value or value.startswith("/") or ".." in parts:
        raise BadConfiguration(
            f"the ledger's path inside the repository must be relative and stay inside it: "
            f"{value!r}",
            from_file,
        )
    return value


def _from_environment(env: Mapping[str, str], state: Path | None) -> Location | None:
    """Return the location the environment names, or None where it names none."""
    directory = env.get(ENV_DIRECTORY, "")
    repository = env.get(ENV_REPOSITORY, "")
    if directory and repository:
        raise BadConfiguration(f"set {ENV_DIRECTORY} or {ENV_REPOSITORY}, not both", False)
    if directory:
        if not directory.startswith("/"):
            raise BadConfiguration(f"{ENV_DIRECTORY} must be an absolute path", False)
        return Location(
            KIND_DIRECTORY, Path(directory), None, None, None, SOURCE_ENVIRONMENT, state
        )
    if repository:
        path = DEFAULT_REPOSITORY_PATH
        if ENV_PATH in env:
            path = _repository_path(env[ENV_PATH], False)
        return Location(
            KIND_GIT,
            None,
            repository,
            env.get(ENV_BRANCH) or None,
            path,
            SOURCE_ENVIRONMENT,
            state,
        )
    return None


def _from_configuration(state: Path) -> Location | None:
    """Return the location config.json names, or None where there is no such file."""
    file = state / CONFIG_FILE
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise BadConfiguration(f"{file} is not JSON: {error}", True) from error
    if not isinstance(data, dict) or not isinstance(data.get("format"), int):
        raise BadConfiguration(f"{file} holds no format version", True)
    if data["format"] > FORMAT:
        raise NoLedger(
            REASON_NEWER_CONFIG,
            f"{file} was written by a newer version of the phx plugin than this one. "
            "Update this plugin.",
        )
    kind = data.get("kind")
    if kind == KIND_DIRECTORY and isinstance(data.get("directory"), str):
        if not data["directory"].startswith("/"):
            raise BadConfiguration(f"{file} names a directory that is not absolute", True)
        return Location(
            KIND_DIRECTORY,
            Path(data["directory"]),
            None,
            None,
            None,
            SOURCE_CONFIGURATION,
            state,
        )
    if kind == KIND_GIT and isinstance(data.get("repository"), str):
        path = _repository_path(str(data.get("path") or DEFAULT_REPOSITORY_PATH), True)
        branch = data.get("branch")
        return Location(
            KIND_GIT,
            None,
            data["repository"],
            branch if isinstance(branch, str) and branch else None,
            path,
            SOURCE_CONFIGURATION,
            state,
        )
    raise BadConfiguration(f"{file} names no ledger this plugin understands", True)


def resolve(env: Mapping[str, str]) -> Location:
    """Return the ledger to use: the environment's, else config.json's, else the default.

    ADR 048: a cloud session records only to a Git location, since any directory in its
    container is deleted with it.
    """
    home = user_data_home(env)
    state = home / USER_DATA_DIRECTORY if home is not None else None
    location = _from_environment(env, state)
    if location is None and state is not None:
        location = _from_configuration(state)
    if location is None:
        if state is None:
            raise NoLedger(
                REASON_NO_HOME,
                f"neither XDG_DATA_HOME nor HOME names a home directory, and {ENV_DIRECTORY} "
                f"and {ENV_REPOSITORY} are unset, so there is nowhere to keep a ledger",
            )
        location = Location(
            KIND_DIRECTORY,
            state / DEFAULT_LEDGER_DIRECTORY,
            None,
            None,
            None,
            SOURCE_DEFAULT,
            state,
        )
    if is_cloud(env) and location.kind != KIND_GIT:
        raise NoLedger(
            REASON_CLOUD_DEFAULT,
            "a cloud session keeps a ledger only in a Git repository, because a directory in "
            f"its container is deleted with it. Set {ENV_REPOSITORY} in the cloud environment "
            "and attach that repository to the session.",
        )
    return location


def write_config(state: Path, location: Location | None) -> Path:
    """Write config.json for `location`, or remove it for None, and return its path.

    The file is a setting and not a ledger file, so it may be replaced. It is written whole
    to a temporary file first, so an interrupted run leaves the old one intact.
    """
    file = state / CONFIG_FILE
    if location is None:
        file.unlink(missing_ok=True)
        return file
    data: dict[str, object] = {"format": FORMAT, "kind": location.kind}
    if location.kind == KIND_DIRECTORY:
        data["directory"] = str(location.directory)
    else:
        data["branch"] = location.branch
        data["path"] = location.path
        data["repository"] = location.repository
    state.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=state, prefix=CONFIG_FILE, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
    os.replace(temporary, file)
    return file
