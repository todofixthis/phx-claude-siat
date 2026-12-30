"""Counting a ledger: which records are one session, and what each pattern's count means.

ADR 048: a pattern is counted by the sessions that saw it, never by observations, and a
change the user declined is never applied automatically.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from location import FORMAT
from records import (
    OUTCOME_DECLINED,
    OUTCOME_FIXED,
    SCOPE_PROJECT,
    UNKNOWN,
    Alias,
    Context,
    Fix,
    Observation,
    SessionRecord,
)
from store import PATTERNS_DIR, Ledger

ALIAS_REVISIT_SHARE = 0.2
APPLY_SESSIONS = 3
ASK_SESSIONS = 2
QUIET_SESSIONS = 3
REGISTRY_REVISIT_SIZE = 300
SESSION_GAP = timedelta(hours=6)

VERDICT_APPLY = "apply"
VERDICT_ASK = "ask"
VERDICT_FAILED_RULE = "failed-rule"
VERDICT_FIXED_ELSEWHERE = "fixed-elsewhere"
VERDICT_QUIET = "quiet"
VERDICT_RECORD = "record"


@dataclass(frozen=True)
class Seen:
    """One observation, with the session and context it was made in."""

    session: str
    recorded_at: datetime
    context: Context
    observation: Observation


@dataclass(frozen=True)
class PatternCount:
    """What the ledger holds on one surviving pattern key, and what that calls for."""

    key: str
    merged: tuple[str, ...]
    definition: str | None
    is_not: str | None
    sessions: int
    last_seen: datetime | None
    verdict: str
    declined_at: datetime | None
    fix: Fix | None
    observed_now: bool
    seen: tuple[Seen, ...]


def session_identity(records: Sequence[SessionRecord]) -> dict[int, str]:
    """Return a session name for each record's index.

    Records carrying a harness's session identifier share a session where the harness and
    the identifier match. The rest are grouped by host and project in time order, each
    joining the record before it where the gap is at most SESSION_GAP, so a long session
    reflected on several times stays one.
    """
    names: dict[int, str] = {}
    loose: dict[tuple[str, str], list[int]] = {}
    for index, record in enumerate(records):
        context = record.context
        if context.session_id != UNKNOWN:
            names[index] = f"{context.harness}:{context.session_id}"
        else:
            loose.setdefault((context.host, context.project), []).append(index)
    for (host, project), indices in loose.items():
        indices.sort(key=lambda index: records[index].recorded_at)
        previous: datetime | None = None
        name = ""
        for index in indices:
            moment = records[index].recorded_at
            if previous is None or moment - previous > SESSION_GAP:
                name = f"{host}:{project}:{moment.isoformat()}"
            names[index] = name
            previous = moment
    return names


def canonical(aliases: Sequence[Alias]) -> tuple[dict[str, str], tuple[tuple[str, ...], ...]]:
    """Return a map from each aliased key to its surviving key, and the cycles found.

    A chain resolves to its end. Every key in a cycle resolves to the cycle's
    alphabetically first key, so a cycle two machines made between them still counts.
    """
    step = {alias.retired: alias.replacement for alias in aliases}
    resolved: dict[str, str] = {}
    cycles: set[tuple[str, ...]] = set()
    for start in step:
        path = [start]
        while path[-1] in step and step[path[-1]] not in path:
            path.append(step[path[-1]])
        if path[-1] in step:
            loop = path[path.index(step[path[-1]]) :]
            cycles.add(tuple(sorted(loop)))
            resolved[start] = min(loop)
        else:
            resolved[start] = path[-1]
    for cycle in cycles:
        for key in cycle:
            resolved[key] = cycle[0]
    return resolved, tuple(sorted(cycles))


def _applies(fix: Fix, made_in: Context, later: Context) -> bool:
    """Say whether a fix made in one context changed what a later session read."""
    if fix.scope == SCOPE_PROJECT:
        return made_in.project != UNKNOWN and made_in.project == later.project
    return made_in.harness == later.harness and made_in.cloud == later.cloud


def _verdict(seen: Sequence[Seen], older_tool: bool) -> tuple[str, datetime | None, Fix | None]:
    """Return a pattern's verdict, when it was last declined, and the fix the verdict rests on."""
    if not seen:
        return VERDICT_RECORD, None, None
    sessions = {item.session for item in seen}
    declined = [item for item in seen if item.observation.outcome == OUTCOME_DECLINED]
    declined_at: datetime | None = None
    if declined:
        refusal = declined[-1]
        declined_at = refusal.recorded_at
        since = {
            item.session
            for item in seen
            if item.session != refusal.session and item.recorded_at > refusal.recorded_at
        }
        if len(since) < QUIET_SESSIONS:
            return VERDICT_QUIET, declined_at, None

    newest = seen[-1].session
    if any(item.session == newest and item.observation.covered for item in seen):
        return VERDICT_FAILED_RULE, declined_at, None
    fixed = [item for item in seen if item.observation.outcome == OUTCOME_FIXED]
    if fixed and fixed[-1].observation.fix is not None:
        made = fixed[-1]
        fix = made.observation.fix
        later = [
            item
            for item in seen
            if item.session != made.session and item.recorded_at > made.recorded_at
        ]
        if any(_applies(fix, made.context, item.context) for item in later):
            return VERDICT_FAILED_RULE, declined_at, fix
        if later:
            return VERDICT_FIXED_ELSEWHERE, declined_at, fix

    # ADR 048: a change the user declined is never applied automatically.
    if declined:
        return VERDICT_ASK, declined_at, None
    if len(sessions) >= APPLY_SESSIONS:
        # ADR 048: a tool that cannot read the whole ledger never applies automatically.
        return (VERDICT_ASK if older_tool else VERDICT_APPLY), None, None
    if len(sessions) >= ASK_SESSIONS:
        return VERDICT_ASK, None, None
    return VERDICT_RECORD, None, None


def count(ledger: Ledger, current: SessionRecord | None) -> tuple[PatternCount, ...]:
    """Return one PatternCount per surviving key, sorted by key.

    `current` is the session asking, as a draft that is not in the ledger yet. It counts
    as one more session, so a pattern's count includes the session in hand before its
    record is written.
    """
    records = list(ledger.sessions) + ([current] if current is not None else [])
    names = session_identity(records)
    surviving, _ = canonical(ledger.aliases)
    current_name = names[len(records) - 1] if current is not None else None

    sightings: dict[str, list[Seen]] = {}
    merged: dict[str, set[str]] = {}
    for pattern in ledger.patterns:
        key = surviving.get(pattern.key, pattern.key)
        sightings.setdefault(key, [])
        merged.setdefault(key, set()).add(pattern.key)
    for retired, key in surviving.items():
        merged.setdefault(key, set()).add(retired)
        sightings.setdefault(key, [])
    observed_now: set[str] = set()
    for index, record in enumerate(records):
        for observation in record.observations:
            key = surviving.get(observation.key, observation.key)
            merged.setdefault(key, set()).update({key, observation.key})
            sightings.setdefault(key, []).append(
                Seen(names[index], record.recorded_at, record.context, observation)
            )
            if current is not None and index == len(records) - 1:
                observed_now.add(key)

    definitions = {pattern.key: pattern for pattern in ledger.patterns}
    older_tool = bool(ledger.unreadable)
    counted: list[PatternCount] = []
    for key in sorted(sightings):
        seen = sorted(sightings[key], key=lambda item: item.recorded_at)
        # The session in hand is the newest, whatever its clock says beside the ledger's.
        seen.sort(key=lambda item: item.session == current_name)
        verdict, declined_at, fix = _verdict(seen, older_tool)
        pattern = definitions.get(key)
        counted.append(
            PatternCount(
                key=key,
                merged=tuple(sorted(merged.get(key, {key}) | {key})),
                definition=pattern.definition if pattern else None,
                is_not=pattern.is_not if pattern else None,
                sessions=len({item.session for item in seen}),
                last_seen=max((item.recorded_at for item in seen), default=None),
                verdict=verdict,
                declined_at=declined_at,
                fix=fix,
                observed_now=key in observed_now,
                seen=tuple(seen),
            )
        )
    return tuple(counted)


def notices(ledger: Ledger) -> tuple[str, ...]:
    """Return what the user should be told about the ledger itself, one line each.

    ADR 048 names the registry's size and the share of merged patterns as conditions for
    revisiting the design, so the tool reports them: nobody would count by hand.
    """
    lines: list[str] = []
    if len(ledger.patterns) > REGISTRY_REVISIT_SIZE:
        lines.append(
            f"The registry holds {len(ledger.patterns)} patterns, past the "
            f"{REGISTRY_REVISIT_SIZE} at which the ledger's design should be revisited: "
            "listing every pattern at each reflection no longer scales."
        )
    if len(ledger.aliases) > ALIAS_REVISIT_SHARE * len(ledger.patterns):
        lines.append(
            f"{len(ledger.aliases)} of {len(ledger.patterns)} patterns have been merged into "
            "another, more than one in five, at which the ledger's design should be "
            "revisited: keys chosen at write time are being chosen badly."
        )
    for cycle in canonical(ledger.aliases)[1]:
        lines.append(
            f"The aliases {', '.join(cycle)} point at each other. They are counted together "
            f"under {cycle[0]}."
        )
    newer = [
        item for item in ledger.unreadable if item.format is not None and item.format > FORMAT
    ]
    if newer:
        names = ", ".join(f"{item.kind}/{item.name}" for item in newer)
        lines.append(
            "This plugin is older than the one that wrote part of the ledger, so it cannot "
            f"read: {names}. Until this plugin is updated, nothing is applied automatically "
            "and no pattern can be registered."
        )
    for item in ledger.unreadable:
        if item not in newer:
            lines.append(
                f"The ledger file {item.kind}/{item.name}.json is damaged and was skipped."
            )
    return tuple(lines)


def unreadable_patterns(ledger: Ledger) -> bool:
    """Say whether any pattern file is unreadable, so a new key could collide unseen."""
    return any(item.kind == PATTERNS_DIR for item in ledger.unreadable)
