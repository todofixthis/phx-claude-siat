"""Reading and writing a ledger directory, and syncing one through a Git clone.

ADR 048: no ledger file is rewritten after the run that created it, a Git ledger is reached
only through a clone made for one sync and then deleted, and `git add` is never forced
past a `.gitignore`. Every function takes its directories and its environment as
arguments, so no test can reach a real ledger or the session's own repository.
"""

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from location import FORMAT, REASON_UNREACHABLE, Location, NoLedger
from records import (
    Alias,
    Invalid,
    Pattern,
    SessionRecord,
    format_of,
    from_json,
    to_json,
    validate_key,
)

ALIASES_DIR = "aliases"
PATTERNS_DIR = "patterns"
SESSIONS_DIR = "sessions"

FILE_SUFFIX = ".json"
SESSION_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"

COMMIT_EMAIL = "noreply@phx.invalid"
COMMIT_MESSAGE = "Record reflection ledger entries"
COMMIT_NAME = "phx reflection"
GIT_TIMEOUT_SECONDS = 120
PUSH_ATTEMPTS = 3
SLOW_SYNC_SECONDS = 10.0

# ADR 048: a variable that points Git at a repository would turn a command meant for the
# clone on the session's own checkout.
GIT_REPOSITORY_VARIABLES = ("GIT_COMMON_DIR", "GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE")


class KeyTaken(Exception):
    """A pattern or alias file with that key exists. `existing` holds the file's text."""

    def __init__(self, key: str, existing: str) -> None:
        super().__init__(f"the key {key!r} is already taken")
        self.key = key
        self.existing = existing


class Ignored(Exception):
    """A .gitignore in the ledger repository ignores a ledger file.

    `rule` is the line `git check-ignore -v` printed, which names the file and the rule.
    """

    def __init__(self, rule: str) -> None:
        super().__init__(f"the ledger repository ignores a ledger file: {rule}")
        self.rule = rule


class NotPushed(Exception):
    """Every push attempt failed. `detail` is git's last message."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"the ledger could not be pushed: {detail}")
        self.detail = detail


@dataclass(frozen=True)
class Unreadable:
    """A ledger file this version cannot read: a newer format, or a damaged file."""

    kind: str
    name: str
    format: int | None


@dataclass(frozen=True)
class Ledger:
    """Everything read from one or more ledger directories."""

    patterns: tuple[Pattern, ...]
    aliases: tuple[Alias, ...]
    sessions: tuple[SessionRecord, ...]
    unreadable: tuple[Unreadable, ...]


@dataclass(frozen=True)
class Synced:
    """What one sync with a Git ledger gave."""

    ledger: Ledger
    seconds: float
    delivered: tuple[str, ...]


def read(*directories: Path) -> Ledger:
    """Return the ledger held in `directories`, merged, and never raise on a bad file.

    Only `*.json` files are read. A file under one name in two directories is read once,
    which is how a held record and its pushed copy count once. A file of a newer format, or
    one that does not parse, becomes an `Unreadable`.
    """
    found: dict[str, list] = {PATTERNS_DIR: [], ALIASES_DIR: [], SESSIONS_DIR: []}
    unreadable: list[Unreadable] = []
    kinds = ((PATTERNS_DIR, Pattern), (ALIASES_DIR, Alias), (SESSIONS_DIR, SessionRecord))
    for subdirectory, kind in kinds:
        files: dict[str, Path] = {}
        for directory in directories:
            for file in sorted((directory / subdirectory).glob(f"*{FILE_SUFFIX}")):
                files.setdefault(file.name, file)
        for name in sorted(files):
            stem = name.removesuffix(FILE_SUFFIX)
            try:
                text = files[name].read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                unreadable.append(Unreadable(subdirectory, stem, None))
                continue
            version = format_of(text)
            if version is None or version > FORMAT:
                unreadable.append(Unreadable(subdirectory, stem, version))
                continue
            try:
                found[subdirectory].append(from_json(text, kind))
            except Invalid:
                unreadable.append(Unreadable(subdirectory, stem, version))
    return Ledger(
        tuple(found[PATTERNS_DIR]),
        tuple(found[ALIASES_DIR]),
        tuple(found[SESSIONS_DIR]),
        tuple(unreadable),
    )


def _create(file: Path, text: str) -> bool:
    """Create `file` holding `text`, whole or not at all, and say whether it was created.

    The text goes to a temporary name first and is then linked to the final one. A link
    fails where the name exists, so creation is exclusive, and a killed run never leaves
    half a file under a name a reader would open.
    """
    file.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=file.parent, prefix=file.name, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        try:
            os.link(temporary, file)
        except FileExistsError:
            return False
        return True
    finally:
        os.unlink(temporary)


def session_file_name(record: SessionRecord, token: str) -> str:
    """Return a session record's file name: its UTC time to the second, and a token."""
    return f"{record.recorded_at.strftime(SESSION_STAMP_FORMAT)}-{token}{FILE_SUFFIX}"


def write_session(directory: Path, record: SessionRecord, token: str) -> Path:
    """Write a session record into the ledger at `directory` and return its path.

    A retry after a push whose acknowledgement was lost meets its own file, so an existing
    file with identical text counts as written.
    """
    file = directory / SESSIONS_DIR / session_file_name(record, token)
    text = to_json(record)
    if not _create(file, text) and file.read_text(encoding="utf-8") != text:
        raise FileExistsError(f"{file} exists with other content")
    return file


def write_pattern(directory: Path, pattern: Pattern) -> Path:
    """Register a pattern in the ledger at `directory`, raising KeyTaken where the key is."""
    validate_key(pattern.key)
    file = directory / PATTERNS_DIR / f"{pattern.key}{FILE_SUFFIX}"
    if not _create(file, to_json(pattern)):
        raise KeyTaken(pattern.key, file.read_text(encoding="utf-8"))
    return file


def write_alias(directory: Path, alias: Alias) -> Path:
    """Retire one key in favour of another in the ledger at `directory`.

    The replacement must be a key the ledger holds, as a pattern or as an alias, so that an
    alias never points at nothing.
    """
    validate_key(alias.retired)
    validate_key(alias.replacement)
    if alias.retired == alias.replacement:
        raise Invalid("a key cannot be an alias of itself")
    name = f"{alias.replacement}{FILE_SUFFIX}"
    if (
        not (directory / PATTERNS_DIR / name).exists()
        and not (directory / ALIASES_DIR / name).exists()
    ):
        raise Invalid(
            f"the key {alias.replacement!r} is not registered, so nothing can alias it"
        )
    file = directory / ALIASES_DIR / f"{alias.retired}{FILE_SUFFIX}"
    if not _create(file, to_json(alias)):
        raise KeyTaken(alias.retired, file.read_text(encoding="utf-8"))
    return file


def git_env(env: Mapping[str, str]) -> dict[str, str]:
    """Return the environment every Git command here runs in.

    ADR 048: the variables that name a repository are removed, so no command meant for the
    clone can act on the checkout the session runs in. Git never prompts.
    """
    cleaned = {
        name: value for name, value in env.items() if name not in GIT_REPOSITORY_VARIABLES
    }
    cleaned["GIT_TERMINAL_PROMPT"] = "0"
    return cleaned


def _git(
    arguments: list[str], cwd: Path, env: Mapping[str, str]
) -> subprocess.CompletedProcess:
    """Run one Git command in `cwd` and return its result, whatever its exit code."""
    return subprocess.run(
        ["git", *arguments],
        capture_output=True,
        check=False,
        cwd=cwd,
        env=git_env(env),
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
    )


def _message(result: subprocess.CompletedProcess) -> str:
    """Return the last line Git printed, for an error a person will read."""
    lines = [line for line in (result.stderr or result.stdout).strip().splitlines() if line]
    return lines[-1] if lines else f"git exited {result.returncode}"


def _clone(location: Location, parent: Path, env: Mapping[str, str]) -> Path:
    """Make a shallow clone of the ledger repository under `parent` and return it.

    ADR 048: the clone is made for one sync. Any failure, a missing branch and a repository
    with no commits included, means the ledger cannot be reached.
    """
    clone = parent / "clone"
    arguments = ["clone", "--depth", "1", "--no-tags", "--quiet"]
    if location.branch:
        arguments += ["--branch", location.branch]
    try:
        result = _git([*arguments, str(location.repository), str(clone)], parent, env)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise NoLedger(
            REASON_UNREACHABLE, f"git could not clone the ledger repository: {error}"
        ) from error
    if result.returncode != 0:
        raise NoLedger(
            REASON_UNREACHABLE, f"the ledger repository could not be cloned: {_message(result)}"
        )
    # An empty repository clones with exit 0 and has nothing to push onto.
    if _git(["rev-parse", "--verify", "--quiet", "HEAD"], clone, env).returncode != 0:
        raise NoLedger(
            REASON_UNREACHABLE,
            "the ledger repository has no commits; give it one before using it as a ledger",
        )
    return clone


def _refuse_ignored(clone: Path, files: list[Path], env: Mapping[str, str]) -> None:
    """Raise Ignored where the ledger repository's ignore rules cover any of `files`.

    The plain command decides, since `--verbose` also exits 0 for a rule that re-includes
    the file. `--verbose` is then asked only for the rule to show the user.
    """
    for file in files:
        path = str(file.relative_to(clone))
        if _git(["check-ignore", "--quiet", "--", path], clone, env).returncode == 0:
            rule = _git(["check-ignore", "--verbose", "--", path], clone, env).stdout.strip()
            raise Ignored(rule or path)


def _commit_and_push(clone: Path, files: list[Path], env: Mapping[str, str]) -> str | None:
    """Commit `files` in the clone and push, returning None on success or git's message.

    ADR 048: only the named ledger files are staged, never forced past an ignore rule, and
    the push names its branch so the user's `push.default` plays no part.
    """
    _refuse_ignored(clone, files, env)
    paths = [str(file.relative_to(clone)) for file in files]
    added = _git(["add", "--", *paths], clone, env)
    if added.returncode != 0:
        raise Ignored(_message(added))
    committed = _git(
        [
            "-c",
            f"user.name={COMMIT_NAME}",
            "-c",
            f"user.email={COMMIT_EMAIL}",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--quiet",
            "--message",
            COMMIT_MESSAGE,
            "--",
            *paths,
        ],
        clone,
        env,
    )
    if committed.returncode != 0:
        return _message(committed)
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], clone, env).stdout.strip()
    pushed = _git(["push", "--quiet", "origin", f"HEAD:refs/heads/{branch}"], clone, env)
    return None if pushed.returncode == 0 else _message(pushed)


def _ledger_files(directory: Path) -> list[Path]:
    """Return every ledger file under one ledger directory, sorted."""
    return sorted(
        file
        for subdirectory in (PATTERNS_DIR, ALIASES_DIR, SESSIONS_DIR)
        for file in (directory / subdirectory).glob(f"*{FILE_SUFFIX}")
    )


def sync_read(
    location: Location,
    pending: Path | None,
    env: Mapping[str, str],
    clock: Callable[[], float],
) -> Synced:
    """Clone the Git ledger, push any record held in `pending`, and return what it holds.

    A held file the repository already has is removed from `pending`. A push that fails
    here is not an error: the files stay held, and they are still counted.
    """
    started = clock()
    with tempfile.TemporaryDirectory(prefix="phx-reflection-") as parent:
        clone = _clone(location, Path(parent), env)
        ledger_directory = clone / str(location.path)
        delivered: list[str] = []
        if pending is not None:
            copied: list[tuple[Path, Path]] = []
            for held in _ledger_files(pending):
                target = ledger_directory / held.relative_to(pending)
                if target.exists():
                    held.unlink()
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(held, target)
                copied.append((held, target))
            if (
                copied
                and _commit_and_push(clone, [target for _, target in copied], env) is None
            ):
                for held, _ in copied:
                    delivered.append(held.name)
                    held.unlink()
        directories = [ledger_directory] if pending is None else [ledger_directory, pending]
        ledger = read(*directories)
    return Synced(ledger, clock() - started, tuple(delivered))


def sync_write(
    location: Location,
    write: Callable[[Path], Path],
    env: Mapping[str, str],
    clock: Callable[[], float],
) -> Synced:
    """Clone the Git ledger, let `write` create one file in it, commit that file and push.

    A failed push starts again from a new clone, since another machine may have pushed
    first, up to PUSH_ATTEMPTS times in all, and then raises NotPushed. `write` may raise
    KeyTaken, on a retry included: another machine registered the key meanwhile.
    """
    started = clock()
    detail = ""
    for _ in range(PUSH_ATTEMPTS):
        with tempfile.TemporaryDirectory(prefix="phx-reflection-") as parent:
            clone = _clone(location, Path(parent), env)
            ledger_directory = clone / str(location.path)
            file = write(ledger_directory)
            failure = _commit_and_push(clone, [file], env)
            if failure is None:
                return Synced(read(ledger_directory), clock() - started, ())
            detail = failure
    raise NotPushed(detail)
