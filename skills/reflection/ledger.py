"""The reflection skill's ledger tool: record what a session saw, and count across sessions.

Standard library only, so it runs wherever `python3` does and needs no virtualenv. The
skill runs it as `python3 ${CLAUDE_SKILL_DIR}/ledger.py`:

    python3 ${CLAUDE_SKILL_DIR}/ledger.py status
    python3 ${CLAUDE_SKILL_DIR}/ledger.py patterns
    python3 ${CLAUDE_SKILL_DIR}/ledger.py counts --file PATH
    python3 ${CLAUDE_SKILL_DIR}/ledger.py register KEY --definition T --is-not T --why-new T
    python3 ${CLAUDE_SKILL_DIR}/ledger.py alias RETIRED --to KEY
    python3 ${CLAUDE_SKILL_DIR}/ledger.py record --file PATH [--model M] ...
    python3 ${CLAUDE_SKILL_DIR}/ledger.py configure --directory PATH | --repository URL | --default

Every command prints one JSON object. Exit codes: 0 done; 2 the run failed; 3 a bad
argument or a refused input, which is the caller's to correct; 4 there is no ledger to
use, which the skill treats as "reflect on this session alone" and not as a failure.

The environment, the working directory and this file's directory are read on the
`__main__` line only. Every function takes what it needs, so none can reach a ledger or
a repository the caller did not name (ADR 027).
"""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import counts
import store
from location import (
    DEFAULT_REPOSITORY_PATH,
    KIND_DIRECTORY,
    KIND_GIT,
    REASON_NO_HOME,
    SOURCE_CONFIGURATION,
    USER_DATA_DIRECTORY,
    BadConfiguration,
    Location,
    NoLedger,
    is_cloud,
    pending_directory,
    resolve,
    user_data_home,
    write_config,
)
from records import (
    TIMESTAMP_FORMAT,
    UNKNOWN,
    Alias,
    Invalid,
    Observation,
    Pattern,
    SessionRecord,
    context_from,
    parse_observations,
    validate_key,
)

EXIT_OK = 0
EXIT_FAILED = 2
EXIT_USAGE = 3
EXIT_NO_LEDGER = 4

GIT_TIMEOUT_SECONDS = 30
SUPPLIED_TAGS = ("harness", "harness_version", "model", "provider", "variant")


class Refused(Exception):
    """An input the caller must correct. `extra` is added to the JSON printed."""

    def __init__(self, message: str, extra: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.extra = extra or {}


class _Parser(argparse.ArgumentParser):
    """An argument parser whose errors are raised, so `main` chooses the exit code."""

    def error(self, message: str) -> None:
        raise Refused(message)


def _parser() -> _Parser:
    """Return the command line's parser."""
    parser = _Parser(prog="ledger.py", description="The reflection skill's ledger tool.")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    commands.add_parser("status", help="say where the ledger is")
    commands.add_parser("patterns", help="list every registered pattern with its count")

    counting = commands.add_parser(
        "counts", help="count with this session's draft observations"
    )
    counting.add_argument("--file", required=True)

    register = commands.add_parser("register", help="register a new pattern key")
    register.add_argument("key")
    register.add_argument("--definition", required=True)
    register.add_argument("--is-not", required=True)
    register.add_argument("--why-new", required=True)

    alias = commands.add_parser("alias", help="merge one pattern key into another")
    alias.add_argument("retired")
    alias.add_argument("--to", required=True)

    record = commands.add_parser("record", help="record this session's observations")
    record.add_argument("--file", required=True)
    for tag in SUPPLIED_TAGS:
        record.add_argument(f"--{tag.replace('_', '-')}")

    configure = commands.add_parser("configure", help="set where the ledger is kept")
    place = configure.add_mutually_exclusive_group(required=True)
    place.add_argument("--default", action="store_true")
    place.add_argument("--directory")
    place.add_argument("--repository")
    configure.add_argument("--branch")
    configure.add_argument("--path")
    return parser


def _run_git(arguments: list[str], cwd: Path, env: Mapping[str, str]) -> str | None:
    """Run a read-only Git command in the session's checkout and return its output, or None.

    ADR 048: the tool runs nothing in a checkout the user works in that changes it.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(cwd), *arguments],
            capture_output=True,
            check=False,
            cwd=cwd,
            env=store.git_env(env),
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def project_tag(cwd: Path, env: Mapping[str, str]) -> str:
    """Return the project a session ran in, as `owner/name`, with nothing else of its URL.

    A remote's URL can carry a token and always names a host, so only its last two path
    components are kept. With no remote, the tag is the repository's directory name.
    """
    remote = _run_git(["remote", "get-url", "origin"], cwd, env)
    if remote:
        path = remote.rsplit("@", 1)[-1].removesuffix("/").removesuffix(".git")
        parts = [part for part in path.replace(":", "/").split("/") if part]
        if len(parts) >= 2:
            return "/".join(parts[-2:])
    common = _run_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd, env)
    if common:
        directory = Path(common)
        name = directory.parent.name if directory.name == ".git" else directory.name
        return name.removesuffix(".git") or UNKNOWN
    return UNKNOWN


def plugin_version(skill_dir: Path) -> str:
    """Return the phx plugin's version, or UNKNOWN where the skill was copied without it."""
    try:
        manifest = json.loads(
            (skill_dir.parents[1] / ".claude-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError, IndexError):
        return UNKNOWN
    version = manifest.get("version") if isinstance(manifest, dict) else None
    return version if isinstance(version, str) and version else UNKNOWN


def _stamp(moment: datetime | None) -> str | None:
    """Return a timestamp as the ledger writes one, or None."""
    return moment.strftime(TIMESTAMP_FORMAT) if moment else None


def _pattern_json(item: counts.PatternCount, with_seen: bool) -> dict[str, object]:
    """Return one pattern's count as JSON, with its sightings where asked for."""
    data: dict[str, object] = {
        "declined_at": _stamp(item.declined_at),
        "definition": item.definition,
        "fix": (
            None
            if item.fix is None
            else {"file": item.fix.file, "scope": item.fix.scope, "summary": item.fix.summary}
        ),
        "is_not": item.is_not,
        "key": item.key,
        "last_seen": _stamp(item.last_seen),
        "merged": list(item.merged),
        "observed_now": item.observed_now,
        "sessions": item.sessions,
        "verdict": item.verdict,
    }
    if with_seen:
        data["seen"] = [
            {
                "cloud": seen.context.cloud,
                "covered": seen.observation.covered,
                "harness": seen.context.harness,
                "host": seen.context.host,
                "model": seen.context.model,
                "outcome": seen.observation.outcome,
                "plugin_version": seen.context.plugin_version,
                "project": seen.context.project,
                "recorded_at": _stamp(seen.recorded_at),
                "session": seen.session,
                "signal": seen.observation.signal,
                "summary": seen.observation.summary,
            }
            for seen in item.seen
        ]
    return data


def _location_json(location: Location) -> dict[str, object]:
    """Return a location as JSON."""
    return {
        "branch": location.branch,
        "directory": str(location.directory) if location.directory else None,
        "kind": location.kind,
        "path": location.path,
        "repository": location.repository,
        "source": location.source,
    }


class _Session:
    """One run of the tool against one ledger: reads, writes, and what to tell the user."""

    def __init__(
        self, location: Location, env: Mapping[str, str], clock: Callable[[], float]
    ) -> None:
        self.location = location
        self.env = env
        self.clock = clock
        self.delivered: tuple[str, ...] = ()
        self.slow = False

    def _note(self, synced: store.Synced) -> store.Ledger:
        """Remember what a sync delivered and whether it was slow, and return its ledger."""
        self.delivered += synced.delivered
        self.slow = self.slow or synced.seconds > store.SLOW_SYNC_SECONDS
        return synced.ledger

    def read(self) -> store.Ledger:
        """Return the ledger, pushing any held record first where it is a Git ledger."""
        if self.location.kind == KIND_GIT:
            pending = pending_directory(self.location)
            return self._note(store.sync_read(self.location, pending, self.env, self.clock))
        return store.read(self.location.directory)

    def write(self, write: Callable[[Path], Path]) -> store.Ledger:
        """Let `write` create one file in the ledger, and return the ledger afterwards."""
        if self.location.kind == KIND_GIT:
            return self._note(store.sync_write(self.location, write, self.env, self.clock))
        write(self.location.directory)
        return store.read(self.location.directory)

    def notices(self, ledger: store.Ledger) -> list[str]:
        """Return what the user should be told about the ledger and this run."""
        lines = list(counts.notices(ledger))
        if self.slow:
            lines.append(
                f"Syncing the ledger took more than {store.SLOW_SYNC_SECONDS:g} seconds, at "
                "which the ledger's design should be revisited: a clone made for each sync "
                "no longer suits this repository."
            )
        return lines


def _registered(ledger: store.Ledger) -> set[str]:
    """Return every key the ledger holds, an unreadable file's included: it is still taken."""
    keys = {pattern.key for pattern in ledger.patterns} | {
        alias.retired for alias in ledger.aliases
    }
    return keys | {
        item.name
        for item in ledger.unreadable
        if item.kind in (store.PATTERNS_DIR, store.ALIASES_DIR)
    }


def _refuse_unregistered(ledger: store.Ledger, observations: Sequence[Observation]) -> None:
    """Raise Refused where an observation cites a key the registry does not hold (ADR 048)."""
    missing = sorted({item.key for item in observations} - _registered(ledger))
    if missing:
        raise Refused(
            f"not registered: {', '.join(missing)}. Reuse a key from `patterns`, or register "
            "a new one first.",
            {"unregistered": missing},
        )


def _refuse_older_tool(ledger: store.Ledger) -> None:
    """Raise Refused where a key could collide with one this version cannot read (ADR 048)."""
    blocking = sorted(
        f"{item.kind}/{item.name}"
        for item in ledger.unreadable
        if item.kind in (store.PATTERNS_DIR, store.ALIASES_DIR)
    )
    if blocking:
        raise Refused(
            "this plugin is older than the one that wrote part of the registry, or a registry "
            f"file is damaged, so it registers nothing: {', '.join(blocking)}",
            {"unreadable": blocking},
        )


def _observations(file: str, cwd: Path) -> tuple[Observation, ...]:
    """Return the observations in a JSON file the agent wrote."""
    path = Path(file) if os.path.isabs(file) else cwd / file
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise Refused(f"cannot read {path}: {error.strerror}") from error
    except ValueError as error:
        raise Refused(f"{path} is not JSON: {error}") from error
    return parse_observations(payload)


def _draft(
    arguments: argparse.Namespace,
    observations: tuple[Observation, ...],
    env: Mapping[str, str],
    cwd: Path,
    skill_dir: Path,
    host: str,
) -> SessionRecord:
    """Return this session's record, stamped now."""
    supplied = {tag: getattr(arguments, tag, None) or "" for tag in SUPPLIED_TAGS}
    context = context_from(
        env, supplied, project_tag(cwd, env), host, plugin_version(skill_dir)
    )
    return SessionRecord(datetime.now(UTC).replace(microsecond=0), context, observations)


def _listing(session: _Session, ledger: store.Ledger, current: SessionRecord | None) -> dict:
    """Return the JSON `patterns` and `counts` print."""
    return {
        "delivered": list(session.delivered),
        "notices": session.notices(ledger),
        "patterns": [
            _pattern_json(item, current is not None and item.verdict != counts.VERDICT_RECORD)
            for item in counts.count(ledger, current)
        ],
        "unreadable": [
            {"format": item.format, "kind": item.kind, "name": item.name}
            for item in ledger.unreadable
        ],
    }


def _configure(arguments: argparse.Namespace, env: Mapping[str, str]) -> dict[str, object]:
    """Write or remove config.json and return what was set."""
    home = user_data_home(env)
    if home is None:
        raise NoLedger(
            REASON_NO_HOME,
            "neither XDG_DATA_HOME nor HOME names a home directory, so there is nowhere to keep "
            "the configuration",
        )
    state = home / USER_DATA_DIRECTORY
    if arguments.default:
        if arguments.branch or arguments.path:
            raise Refused("--branch and --path go with --repository")
        write_config(state, None)
        return {"configured": None}
    if arguments.directory:
        if arguments.branch or arguments.path:
            raise Refused("--branch and --path go with --repository")
        if not arguments.directory.startswith("/"):
            raise Refused("--directory must be an absolute path")
        location = Location(
            KIND_DIRECTORY,
            Path(arguments.directory),
            None,
            None,
            None,
            SOURCE_CONFIGURATION,
            state,
        )
    else:
        path = arguments.path or DEFAULT_REPOSITORY_PATH
        if path.startswith("/") or ".." in Path(path).parts:
            raise Refused("--path must be relative and stay inside the repository")
        location = Location(
            KIND_GIT,
            None,
            arguments.repository,
            arguments.branch or None,
            path,
            SOURCE_CONFIGURATION,
            state,
        )
    write_config(state, location)
    return {"configured": _location_json(location)}


def _record(
    arguments: argparse.Namespace,
    session: _Session,
    env: Mapping[str, str],
    cwd: Path,
    skill_dir: Path,
    host: str,
) -> dict[str, object]:
    """Write this session's record, holding it where a Git ledger cannot be pushed to."""
    observations = _observations(arguments.file, cwd)
    record = _draft(arguments, observations, env, cwd, skill_dir, host)
    token = secrets.token_hex(4)

    def write(directory: Path) -> Path:
        _refuse_unregistered(store.read(directory), observations)
        return store.write_session(directory, record, token)

    result: dict[str, object] = {
        "file": store.session_file_name(record, token),
        "observations": len(observations),
        "pushed": session.location.kind == KIND_GIT,
    }
    try:
        ledger = session.write(write)
    except store.NotPushed as error:
        pending = pending_directory(session.location)
        if pending is None:
            raise
        store.write_session(pending, record, token)
        result["pushed"] = False
        result["held"] = str(pending)
        result["detail"] = error.detail
        if is_cloud(env):
            result["lost_with_container"] = True
        result["notices"] = []
        return result
    result["notices"] = session.notices(ledger)
    return result


def _dispatch(
    arguments: argparse.Namespace,
    env: Mapping[str, str],
    cwd: Path,
    skill_dir: Path,
    clock: Callable[[], float],
    host: str,
) -> dict[str, object]:
    """Run one command and return the JSON it prints."""
    if arguments.command == "configure":
        return _configure(arguments, env)
    location = resolve(env)
    session = _Session(location, env, clock)

    if arguments.command == "status":
        pending = pending_directory(location)
        held = len(store.read(pending).sessions) if pending is not None else 0
        return {"cloud": is_cloud(env), "location": _location_json(location), "pending": held}

    if arguments.command == "patterns":
        return _listing(session, session.read(), None)

    if arguments.command == "counts":
        observations = _observations(arguments.file, cwd)
        ledger = session.read()
        _refuse_unregistered(ledger, observations)
        draft = _draft(arguments, observations, env, cwd, skill_dir, host)
        return _listing(session, ledger, draft)

    if arguments.command == "record":
        return _record(arguments, session, env, cwd, skill_dir, host)

    now = datetime.now(UTC).replace(microsecond=0)
    if arguments.command == "register":
        pattern = Pattern(
            validate_key(arguments.key),
            _one_line(arguments.definition, "--definition"),
            _one_line(arguments.is_not, "--is-not"),
            _one_line(arguments.why_new, "--why-new"),
            now,
        )

        def register(directory: Path) -> Path:
            ledger = store.read(directory)
            _refuse_older_tool(ledger)
            if pattern.key in {alias.retired for alias in ledger.aliases}:
                raise Refused(
                    f"the key {pattern.key!r} was merged into another and cannot be reused"
                )
            return store.write_pattern(directory, pattern)

        ledger = session.write(register)
        return {"notices": session.notices(ledger), "registered": pattern.key}

    alias = Alias(validate_key(arguments.retired), validate_key(arguments.to), now)

    def merge(directory: Path) -> Path:
        _refuse_older_tool(store.read(directory))
        return store.write_alias(directory, alias)

    ledger = session.write(merge)
    return {
        "aliased": alias.retired,
        "notices": session.notices(ledger),
        "to": alias.replacement,
    }


def _one_line(text: str, option: str) -> str:
    """Return `text` where it is one non-empty line, as a pattern file needs."""
    if not text.strip() or "\n" in text or "\r" in text:
        raise Refused(f"{option} must be one non-empty line")
    return text


def _fail(code: int, message: str, reason: str | None = None, extra: dict | None = None) -> int:
    """Print an error as JSON and as a line on standard error, and return `code`."""
    line = " ".join(message.split())
    print(
        json.dumps({"error": line, "reason": reason, **(extra or {})}, indent=2, sort_keys=True)
    )
    print(line, file=sys.stderr)
    return code


def main(
    argv: Sequence[str],
    env: Mapping[str, str],
    cwd: Path,
    skill_dir: Path,
    clock: Callable[[], float],
) -> int:
    """Run the tool and return its exit code."""
    try:
        arguments = _parser().parse_args(list(argv))
        result = _dispatch(arguments, env, cwd, skill_dir, clock, socket.gethostname())
    except NoLedger as error:
        return _fail(EXIT_NO_LEDGER, str(error), error.reason)
    except BadConfiguration as error:
        return _fail(EXIT_FAILED if error.from_file else EXIT_USAGE, str(error))
    except store.KeyTaken as error:
        try:
            existing = json.loads(error.existing)
        except ValueError:
            existing = None
        return _fail(
            EXIT_USAGE,
            f"{error}. Reuse it if it fits; otherwise choose another key.",
            extra={"existing": existing},
        )
    except Refused as error:
        return _fail(EXIT_USAGE, str(error), extra=error.extra)
    except Invalid as error:
        return _fail(EXIT_USAGE, str(error))
    except store.Ignored as error:
        return _fail(
            EXIT_FAILED,
            f"{error}. Allow the ledger's directory in that repository's .gitignore; this "
            "tool never forces a file past one.",
        )
    except (store.NotPushed, OSError, subprocess.TimeoutExpired) as error:
        return _fail(EXIT_FAILED, str(error))
    print(json.dumps(result, indent=2, sort_keys=True))
    return EXIT_OK


SKILL_DIR = Path(__file__).resolve().parent

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ, Path.cwd(), SKILL_DIR, time.monotonic))
