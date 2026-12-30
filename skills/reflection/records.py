"""What a ledger file holds: session records, patterns and aliases, and their JSON.

ADR 048 fixes three things about every ledger file for good, because a reader depends on
them before it knows a file's version: the file is JSON, its version is the integer under
`format` at the top level, and each kind of file keeps its place in the ledger directory.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from location import FORMAT, is_cloud

OUTCOMES = ("recorded", "asked", "declined", "fixed")
SCOPES = ("user", "project")
SIGNALS = (
    "correction",
    "instruction-conflict",
    "repetitive-toil",
    "reorganisation",
    "stale-content",
)

OUTCOME_DECLINED = "declined"
OUTCOME_FIXED = "fixed"
SCOPE_PROJECT = "project"
SCOPE_USER = "user"
UNKNOWN = "unknown"

KEY_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_KEY_LENGTH = 60
MAX_SUMMARY_LENGTH = 200
TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

HARNESS_CLAUDE_CODE = "claude-code"
HARNESS_OPENCODE = "opencode"
HARNESS_PI = "pi"


class Invalid(ValueError):
    """A file's content does not meet the format. The message names the field."""


@dataclass(frozen=True)
class Fix:
    """The change that answered an observation, and whose instructions it changed."""

    file: str
    summary: str
    scope: str


@dataclass(frozen=True)
class Observation:
    """One sighting of a pattern in one session, in general terms."""

    key: str
    signal: str
    summary: str
    outcome: str
    covered: str | None
    fix: Fix | None
    implicates: str | None


@dataclass(frozen=True)
class Context:
    """Where and under what a session ran. A tag nobody could establish is UNKNOWN."""

    harness: str
    harness_version: str
    provider: str
    model: str
    variant: str
    cloud: bool
    project: str
    host: str
    session_id: str
    plugin_version: str


@dataclass(frozen=True)
class SessionRecord:
    """One run of the reflection skill: its context and what it observed."""

    recorded_at: datetime
    context: Context
    observations: tuple[Observation, ...]


@dataclass(frozen=True)
class Pattern:
    """One registered pattern: its key, what it is and what it is not."""

    key: str
    definition: str
    is_not: str
    why_new: str
    registered_at: datetime


@dataclass(frozen=True)
class Alias:
    """A merge: the key that is retired and the key counted in its place."""

    retired: str
    replacement: str
    created_at: datetime


def validate_key(key: object) -> str:
    """Return `key` where it is a usable pattern key, and raise Invalid otherwise.

    A key is also a file name, so nothing that could leave the directory is allowed.
    """
    if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key) or len(key) > MAX_KEY_LENGTH:
        raise Invalid(
            f"key {key!r} must be lower-case words joined by single hyphens, "
            f"at most {MAX_KEY_LENGTH} characters"
        )
    return key


def _line(data: Mapping[str, object], field: str, limit: int | None = None) -> str:
    """Return a required one-line string field, raising Invalid where it is not one."""
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise Invalid(f"{field} must be a non-empty string")
    if "\n" in value or "\r" in value:
        raise Invalid(f"{field} must be one line")
    if limit is not None and len(value) > limit:
        raise Invalid(f"{field} must be at most {limit} characters")
    return value


def _optional_line(data: Mapping[str, object], field: str) -> str | None:
    """Return an optional one-line string field, or None where it is absent or null."""
    if data.get(field) is None:
        return None
    return _line(data, field)


def _choice(data: Mapping[str, object], field: str, choices: tuple[str, ...]) -> str:
    """Return a field whose value must be one of `choices`."""
    value = data.get(field)
    if value not in choices:
        raise Invalid(f"{field} must be one of {', '.join(choices)}; got {value!r}")
    return str(value)


def _timestamp(data: Mapping[str, object], field: str) -> datetime:
    """Return a required UTC timestamp field."""
    value = data.get(field)
    if not isinstance(value, str):
        raise Invalid(f"{field} must be a timestamp")
    try:
        return datetime.strptime(value, TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as error:
        raise Invalid(f"{field} must look like 2026-12-30T22:32:05Z") from error


def _fix(value: object) -> Fix:
    """Return the fix an observation carries."""
    if not isinstance(value, dict):
        raise Invalid("fix must be an object with file, summary and scope")
    file = _line(value, "file")
    # A path under a home directory would put a user name in the ledger.
    if file.startswith("/"):
        raise Invalid("fix.file must be relative to the repository, or written as ~/…")
    return Fix(
        file, _line(value, "summary", MAX_SUMMARY_LENGTH), _choice(value, "scope", SCOPES)
    )


def _observation(value: object) -> Observation:
    """Return one observation, raising Invalid naming the first field at fault."""
    if not isinstance(value, dict):
        raise Invalid("each observation must be an object")
    outcome = _choice(value, "outcome", OUTCOMES)
    fix = value.get("fix")
    if outcome == OUTCOME_FIXED and fix is None:
        raise Invalid("fix is required where outcome is fixed")
    if outcome != OUTCOME_FIXED and fix is not None:
        raise Invalid("fix is allowed only where outcome is fixed")
    return Observation(
        validate_key(value.get("key")),
        _choice(value, "signal", SIGNALS),
        _line(value, "summary", MAX_SUMMARY_LENGTH),
        outcome,
        _optional_line(value, "covered"),
        _fix(fix) if fix is not None else None,
        _optional_line(value, "implicates"),
    )


def parse_observations(payload: object) -> tuple[Observation, ...]:
    """Return the observations in a decoded JSON list. An empty list is a valid reflection."""
    if not isinstance(payload, list):
        raise Invalid("observations must be a JSON list")
    return tuple(_observation(item) for item in payload)


def context_from(
    env: Mapping[str, str],
    supplied: Mapping[str, str],
    project: str,
    host: str,
    plugin_version: str,
) -> Context:
    """Return a session's context, taking each tag from the environment before the agent.

    The harness sets what it knows in the environment of a command the agent runs, and
    that is firmer than what an agent reports about itself. A tag neither gives is UNKNOWN:
    nothing here guesses.
    """
    found: dict[str, str] = {}
    if env.get("PI_SESSION_ID"):
        found = {
            "harness": HARNESS_PI,
            "model": env.get("PI_MODEL", ""),
            "provider": env.get("PI_PROVIDER", ""),
            "session_id": env["PI_SESSION_ID"],
            "variant": env.get("PI_REASONING_LEVEL", ""),
        }
    elif env.get("OPENCODE_SESSION_ID"):
        found = {"harness": HARNESS_OPENCODE, "session_id": env["OPENCODE_SESSION_ID"]}
    elif env.get("CLAUDE_CODE_SESSION_ID"):
        found = {
            "harness": HARNESS_CLAUDE_CODE,
            "harness_version": env.get("CLAUDE_CODE_VERSION", ""),
            "session_id": env["CLAUDE_CODE_SESSION_ID"],
        }

    def tag(name: str) -> str:
        return found.get(name) or supplied.get(name) or UNKNOWN

    cloud = is_cloud(env)
    return Context(
        harness=tag("harness"),
        harness_version=tag("harness_version"),
        provider=tag("provider"),
        model=tag("model"),
        variant=tag("variant"),
        cloud=cloud,
        project=project or UNKNOWN,
        # A cloud container's host name identifies nothing the user would recognise.
        host=UNKNOWN if cloud else host or UNKNOWN,
        session_id=found.get("session_id") or UNKNOWN,
        plugin_version=plugin_version or UNKNOWN,
    )


def _stamp(moment: datetime) -> str:
    """Return a UTC timestamp to the second, as every ledger file writes one."""
    return moment.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def _plain(item: SessionRecord | Pattern | Alias) -> dict[str, object]:
    """Return the JSON object for a ledger item, without its format version."""
    if isinstance(item, Pattern):
        return {
            "definition": item.definition,
            "is_not": item.is_not,
            "key": item.key,
            "registered_at": _stamp(item.registered_at),
            "why_new": item.why_new,
        }
    if isinstance(item, Alias):
        return {
            "created_at": _stamp(item.created_at),
            "replacement": item.replacement,
            "retired": item.retired,
        }
    context = item.context
    return {
        "context": {
            "cloud": context.cloud,
            "harness": context.harness,
            "harness_version": context.harness_version,
            "host": context.host,
            "model": context.model,
            "plugin_version": context.plugin_version,
            "project": context.project,
            "provider": context.provider,
            "session_id": context.session_id,
            "variant": context.variant,
        },
        "observations": [
            {
                "covered": observation.covered,
                "fix": (
                    None
                    if observation.fix is None
                    else {
                        "file": observation.fix.file,
                        "scope": observation.fix.scope,
                        "summary": observation.fix.summary,
                    }
                ),
                "implicates": observation.implicates,
                "key": observation.key,
                "outcome": observation.outcome,
                "signal": observation.signal,
                "summary": observation.summary,
            }
            for observation in item.observations
        ],
        "recorded_at": _stamp(item.recorded_at),
    }


def to_json(item: SessionRecord | Pattern | Alias) -> str:
    """Return a ledger item as the text of its file: sorted keys and a trailing newline."""
    return json.dumps({"format": FORMAT, **_plain(item)}, indent=2, sort_keys=True) + "\n"


def _context(value: object) -> Context:
    """Return the context a session record carries."""
    if not isinstance(value, dict):
        raise Invalid("context must be an object")
    if not isinstance(value.get("cloud"), bool):
        raise Invalid("context.cloud must be true or false")
    return Context(
        harness=_line(value, "harness"),
        harness_version=_line(value, "harness_version"),
        provider=_line(value, "provider"),
        model=_line(value, "model"),
        variant=_line(value, "variant"),
        cloud=value["cloud"],
        project=_line(value, "project"),
        host=_line(value, "host"),
        session_id=_line(value, "session_id"),
        plugin_version=_line(value, "plugin_version"),
    )


def from_json(text: str, kind: type) -> SessionRecord | Pattern | Alias:
    """Return the ledger item in a file's text, raising Invalid where a field is at fault.

    A field this version does not know is ignored, which is how an older tool reads a file
    a newer one wrote in the same format.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise Invalid(f"not JSON: {error}") from error
    if not isinstance(data, dict):
        raise Invalid("a ledger file must hold a JSON object")
    if kind is Pattern:
        return Pattern(
            validate_key(data.get("key")),
            _line(data, "definition"),
            _line(data, "is_not"),
            _line(data, "why_new"),
            _timestamp(data, "registered_at"),
        )
    if kind is Alias:
        return Alias(
            validate_key(data.get("retired")),
            validate_key(data.get("replacement")),
            _timestamp(data, "created_at"),
        )
    return SessionRecord(
        _timestamp(data, "recorded_at"),
        _context(data.get("context")),
        parse_observations(data.get("observations")),
    )


def format_of(text: str) -> int | None:
    """Return a file's format version, or None where it is not a JSON object with one."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    value = data.get("format")
    return value if isinstance(value, int) and not isinstance(value, bool) else None
