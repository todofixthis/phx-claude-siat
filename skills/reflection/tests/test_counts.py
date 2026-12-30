"""Unit tests for `counts.py`: session grouping, alias resolution, verdicts and notices.

The subject takes a ledger already read into memory, so nothing here touches a file, the
working directory or the environment.
"""

import unittest
from datetime import UTC, datetime, timedelta

from counts import (
    VERDICT_APPLY,
    VERDICT_ASK,
    VERDICT_FAILED_RULE,
    VERDICT_FIXED_ELSEWHERE,
    VERDICT_QUIET,
    VERDICT_RECORD,
    PatternCount,
    canonical,
    count,
    notices,
    session_identity,
    unreadable_patterns,
)
from location import FORMAT
from records import (
    HARNESS_CLAUDE_CODE,
    HARNESS_OPENCODE,
    SCOPE_PROJECT,
    SCOPE_USER,
    UNKNOWN,
    Alias,
    Pattern,
    SessionRecord,
    parse_observations,
)
from store import ALIASES_DIR, PATTERNS_DIR, Ledger, Unreadable
from tests.test_records import KEY, VALID, context

DAY = datetime(2026, 12, 1, 9, tzinfo=UTC)
OTHER = "other-pattern"


def at(hours: float) -> datetime:
    """Return a moment `hours` after the fixture's first morning."""
    return DAY + timedelta(hours=hours)


def seen(key: str = KEY, **changes: object) -> dict:
    """Return one observation's JSON, with `changes` laid over the valid one."""
    return {**VALID, "key": key, **changes}


def fixed(scope: str, key: str = KEY) -> dict:
    """Return a fixed observation whose fix has `scope`."""
    fix = {"file": "AGENTS.md", "summary": "Name rg in the search rule", "scope": scope}
    return seen(key, outcome="fixed", fix=fix)


def record(
    hours: float, session_id: str, observations: list[dict], **changes: object
) -> SessionRecord:
    """Return a session record made `hours` in, under `session_id`."""
    return SessionRecord(
        at(hours), context(session_id=session_id, **changes), parse_observations(observations)
    )


def pattern(key: str = KEY) -> Pattern:
    """Return a registered pattern."""
    return Pattern(key, f"Definition of {key}", "What it is not", "Nothing fits", DAY)


class CountsTestCase(unittest.TestCase):
    """Builds a ledger in memory and returns one pattern's count from it."""

    def ledger(
        self,
        sessions: list[SessionRecord],
        patterns: list[Pattern] | None = None,
        aliases: list[Alias] | None = None,
        unreadable: list[Unreadable] | None = None,
    ) -> Ledger:
        """Return a ledger holding `sessions`, with KEY registered unless told otherwise."""
        return Ledger(
            tuple([pattern()] if patterns is None else patterns),
            tuple(aliases or ()),
            tuple(sessions),
            tuple(unreadable or ()),
        )

    def counted(
        self,
        sessions: list[SessionRecord],
        current: SessionRecord | None = None,
        key: str = KEY,
        **ledger: object,
    ) -> PatternCount:
        """Return the count for `key` over `sessions`, with `current` as the session asking."""
        found = {item.key: item for item in count(self.ledger(sessions, **ledger), current)}
        return found[key]


class SessionGroupingTests(unittest.TestCase):
    """Unit tests for ``session_identity()``."""

    def groups(self, records: list[SessionRecord]) -> int:
        """Return how many sessions `records` fall into."""
        return len(set(session_identity(records).values()))

    def test_one_session_id(self):
        """Two records under one session identifier are one session."""
        self.assertEqual(self.groups([record(0, "a", []), record(30, "a", [])]), 1)

    def test_one_id_under_two_harnesses(self):
        """One identifier under two harnesses is two sessions, since each numbers its own."""
        records = [record(0, "a", []), record(1, "a", [], harness=HARNESS_OPENCODE)]
        self.assertEqual(self.groups(records), 2)

    def test_unknown_within_the_gap(self):
        """With no identifier, five hours apart on one host and project is one session."""
        self.assertEqual(self.groups([record(0, UNKNOWN, []), record(5, UNKNOWN, [])]), 1)

    def test_unknown_at_exactly_the_gap(self):
        """A gap of exactly six hours still joins."""
        self.assertEqual(self.groups([record(0, UNKNOWN, []), record(6, UNKNOWN, [])]), 1)

    def test_unknown_past_the_gap(self):
        """A gap past six hours starts a new session."""
        self.assertEqual(self.groups([record(0, UNKNOWN, []), record(6.02, UNKNOWN, [])]), 2)

    def test_unknown_window_chains(self):
        """Each record joins the one before it, so a long session stays one."""
        records = [record(0, UNKNOWN, []), record(5, UNKNOWN, []), record(10, UNKNOWN, [])]
        self.assertEqual(self.groups(records), 1)

    def test_unknown_on_two_hosts(self):
        """The same times on two hosts are two sessions."""
        records = [record(0, UNKNOWN, []), record(1, UNKNOWN, [], host="desktop")]
        self.assertEqual(self.groups(records), 2)

    def test_unknown_in_two_projects(self):
        """The same times in two projects are two sessions."""
        records = [record(0, UNKNOWN, []), record(1, UNKNOWN, [], project="other/app")]
        self.assertEqual(self.groups(records), 2)

    def test_unsorted_input(self):
        """Grouping goes by time, not by the order the files were read in."""
        records = [record(10, UNKNOWN, []), record(0, UNKNOWN, []), record(5, UNKNOWN, [])]
        self.assertEqual(self.groups(records), 1)


class CanonicalTests(unittest.TestCase):
    """Unit tests for ``canonical()``."""

    def test_no_aliases(self):
        """With no aliases every key stands for itself and there is no cycle."""
        self.assertEqual(canonical([]), ({}, ()))

    def test_chain(self):
        """A chain resolves to its end."""
        resolved, cycles = canonical([Alias("a", "b", DAY), Alias("b", "c", DAY)])
        self.assertEqual((resolved, cycles), ({"a": "c", "b": "c"}, ()))

    def test_cycle(self):
        """A cycle resolves to its alphabetically first key and is reported."""
        resolved, cycles = canonical([Alias("b", "a", DAY), Alias("a", "b", DAY)])
        self.assertEqual((resolved, cycles), ({"a": "a", "b": "a"}, (("a", "b"),)))

    def test_chain_into_a_cycle(self):
        """A key that leads into a cycle resolves with it."""
        aliases = [Alias("x", "b", DAY), Alias("b", "a", DAY), Alias("a", "b", DAY)]
        self.assertEqual(canonical(aliases)[0]["x"], "a")


class VerdictTests(CountsTestCase):
    """Unit tests for ``count()``: the verdict each history earns."""

    def test_one_session(self):
        """One session is only recorded."""
        found = self.counted([record(0, "a", [seen()])])
        self.assertEqual((found.sessions, found.verdict), (1, VERDICT_RECORD))

    def test_two_sessions(self):
        """Two sessions is enough to ask."""
        found = self.counted([record(0, "a", [seen()]), record(24, "b", [seen()])])
        self.assertEqual((found.sessions, found.verdict), (2, VERDICT_ASK))

    def test_three_sessions(self):
        """Three sessions is enough to apply."""
        sessions = [record(24 * n, str(n), [seen()]) for n in range(3)]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_APPLY)

    def test_many_observations_in_one_session(self):
        """The count is of sessions, so ten sightings in one session are one."""
        found = self.counted([record(0, "a", [seen()] * 10)])
        self.assertEqual((found.sessions, found.verdict), (1, VERDICT_RECORD))

    def test_two_records_of_one_session(self):
        """Two reflections in one session count once."""
        found = self.counted([record(0, "a", [seen()]), record(1, "a", [seen()])])
        self.assertEqual(found.sessions, 1)

    def test_alias_is_counted_with_its_replacement(self):
        """A pattern and a key merged into it are counted together under the survivor."""
        sessions = [record(0, "a", [seen()]), record(24, "b", [seen("used-grep")])]
        counts = count(self.ledger(sessions, aliases=[Alias("used-grep", KEY, DAY)]), None)
        self.assertEqual([item.key for item in counts], [KEY])
        self.assertEqual((counts[0].sessions, counts[0].merged), (2, (KEY, "used-grep")))

    def test_declined_then_two_later_sessions(self):
        """After a refusal the pattern stays quiet for two further sessions."""
        sessions = [
            record(0, "a", [seen(outcome="declined")]),
            record(24, "b", [seen()]),
            record(48, "c", [seen()]),
        ]
        found = self.counted(sessions)
        self.assertEqual((found.verdict, found.declined_at), (VERDICT_QUIET, at(0)))

    def test_declined_then_three_later_sessions(self):
        """Three further sessions earn a second ask, and never an automatic change."""
        sessions = [record(0, "a", [seen(outcome="declined")])]
        sessions += [record(24 * n, str(n), [seen()]) for n in range(1, 4)]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_ASK)

    def test_declined_twice_restarts_the_quiet(self):
        """The quiet runs from the newest refusal."""
        sessions = [record(0, "a", [seen(outcome="declined")])]
        sessions += [record(24 * n, str(n), [seen()]) for n in range(1, 4)]
        sessions += [record(120, "z", [seen(outcome="declined")])]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_QUIET)

    def test_covered_in_the_newest_session(self):
        """A correction for something the instructions already cover is a failed rule."""
        found = self.counted([record(0, "a", [seen(covered="AGENTS.md#Search")])])
        self.assertEqual(found.verdict, VERDICT_FAILED_RULE)

    def test_covered_only_in_an_older_session(self):
        """A covered sighting in an older session does not decide the newest one."""
        sessions = [
            record(0, "a", [seen(covered="AGENTS.md#Search")]),
            record(24, "b", [seen()]),
        ]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_ASK)

    def test_project_fix_recurs_in_that_project(self):
        """A project's fix that the same project trips over again has failed."""
        sessions = [record(0, "a", [fixed(SCOPE_PROJECT)]), record(24, "b", [seen()])]
        found = self.counted(sessions)
        self.assertEqual((found.verdict, found.fix.file), (VERDICT_FAILED_RULE, "AGENTS.md"))

    def test_project_fix_recurs_in_another_project(self):
        """A project's fix says nothing about another project."""
        sessions = [
            record(0, "a", [fixed(SCOPE_PROJECT)]),
            record(24, "b", [seen()], project="other/app"),
        ]
        found = self.counted(sessions)
        self.assertEqual(
            (found.verdict, found.fix.file), (VERDICT_FIXED_ELSEWHERE, "AGENTS.md")
        )

    def test_project_fix_with_unknown_projects(self):
        """Two sessions with no known project are not taken to be the same project."""
        sessions = [
            record(0, "a", [fixed(SCOPE_PROJECT)], project=UNKNOWN),
            record(24, "b", [seen()], project=UNKNOWN),
        ]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_FIXED_ELSEWHERE)

    def test_user_fix_recurs_in_the_cloud(self):
        """A local user-level fix does not reach a cloud session's instructions."""
        sessions = [record(0, "a", [fixed(SCOPE_USER)]), record(24, "b", [seen()], cloud=True)]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_FIXED_ELSEWHERE)

    def test_user_fix_recurs_on_another_harness(self):
        """A user-level fix on one harness does not reach another's instructions."""
        sessions = [
            record(0, "a", [fixed(SCOPE_USER)]),
            record(24, "b", [seen()], harness=HARNESS_OPENCODE),
        ]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_FIXED_ELSEWHERE)

    def test_user_fix_recurs_in_another_project(self):
        """A user-level fix covers every project on that harness, so its return is a failure."""
        sessions = [
            record(0, "a", [fixed(SCOPE_USER)]),
            record(24, "b", [seen()], project="other/app", harness=HARNESS_CLAUDE_CODE),
        ]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_FAILED_RULE)

    def test_fix_and_recurrence_in_one_session(self):
        """A second sighting in the session that made the fix is not a later one."""
        sessions = [record(0, "a", [fixed(SCOPE_PROJECT)]), record(1, "a", [seen()])]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_RECORD)

    def test_failed_rule_outranks_apply(self):
        """A failed rule is reported as one however many sessions have seen the pattern."""
        sessions = [record(0, "a", [seen()]), record(24, "b", [fixed(SCOPE_PROJECT)])]
        sessions += [record(48, "c", [seen()]), record(72, "d", [seen()])]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_FAILED_RULE)

    def test_second_fix_that_has_held(self):
        """Only the newest fix is judged, so a rewritten rule that held is not a failure."""
        sessions = [
            record(0, "a", [fixed(SCOPE_PROJECT)]),
            record(24, "b", [seen()]),
            record(48, "c", [fixed(SCOPE_PROJECT)]),
        ]
        self.assertEqual(self.counted(sessions).verdict, VERDICT_APPLY)

    def test_registered_and_never_observed(self):
        """A registered pattern nobody has seen is listed with no sessions."""
        found = self.counted([], patterns=[pattern(), pattern(OTHER)], key=OTHER)
        self.assertEqual(
            (found.sessions, found.verdict, found.last_seen, found.definition),
            (0, VERDICT_RECORD, None, f"Definition of {OTHER}"),
        )

    def test_counts_are_sorted_by_key(self):
        """The listing is in key order, whatever order the files were read in."""
        counts = count(self.ledger([], patterns=[pattern("zebra"), pattern("apple")]), None)
        self.assertEqual([item.key for item in counts], ["apple", "zebra"])

    def test_last_seen(self):
        """The newest sighting's time is reported."""
        found = self.counted([record(0, "a", [seen()]), record(24, "b", [seen()])])
        self.assertEqual(found.last_seen, at(24))


class CurrentSessionTests(CountsTestCase):
    """Unit tests for ``count()`` with the session asking, which is not in the ledger yet."""

    def test_current_makes_the_second_session(self):
        """One earlier session and the one in hand are two: enough to ask."""
        found = self.counted([record(0, "a", [seen()])], record(24, "b", [seen()]))
        self.assertEqual(
            (found.sessions, found.verdict, found.observed_now), (2, VERDICT_ASK, True)
        )

    def test_current_alone(self):
        """The session in hand alone is one session."""
        found = self.counted([], record(0, "a", [seen()]))
        self.assertEqual((found.sessions, found.verdict), (1, VERDICT_RECORD))

    def test_pattern_the_current_session_did_not_observe(self):
        """A pattern the session in hand did not see is marked so, and never acted on."""
        found = self.counted([record(0, "a", [seen()])], record(24, "b", [seen(OTHER)]))
        self.assertFalse(found.observed_now)

    def test_no_current_session(self):
        """A plain listing observes nothing now."""
        self.assertFalse(self.counted([record(0, "a", [seen()])]).observed_now)

    def test_current_recurs_after_a_project_fix(self):
        """The session in hand tripping over a fixed rule is a failed rule."""
        found = self.counted(
            [record(0, "a", [fixed(SCOPE_PROJECT)])], record(24, "b", [seen()])
        )
        self.assertEqual(found.verdict, VERDICT_FAILED_RULE)

    def test_current_covered(self):
        """A covered observation in the session in hand is a failed rule on first sight."""
        found = self.counted([], record(0, "a", [seen(covered="AGENTS.md#Search")]))
        self.assertEqual(found.verdict, VERDICT_FAILED_RULE)

    def test_current_joins_its_own_earlier_record(self):
        """A second reflection in one session does not count the session twice."""
        found = self.counted([record(0, "a", [seen()])], record(1, "a", [seen()]))
        self.assertEqual(found.sessions, 1)

    def test_current_is_newest_whatever_its_clock(self):
        """The session in hand is the newest even where another machine's clock runs ahead."""
        earlier = record(48, "a", [seen(covered="AGENTS.md#Search")])
        found = self.counted([earlier], record(24, "b", [seen()]))
        self.assertEqual(found.verdict, VERDICT_ASK)

    def test_current_under_an_alias(self):
        """A draft citing a retired key is counted under the surviving one."""
        found = self.counted(
            [record(0, "a", [seen()])],
            record(24, "b", [seen("used-grep")]),
            aliases=[Alias("used-grep", KEY, DAY)],
        )
        self.assertEqual((found.sessions, found.observed_now), (2, True))


class OlderToolTests(CountsTestCase):
    """Unit tests for a ledger part-written by a newer plugin."""

    NEWER = Unreadable(PATTERNS_DIR, "future-pattern", FORMAT + 1)

    def test_apply_is_held_at_ask(self):
        """Nothing is applied automatically from a ledger this tool cannot read whole."""
        sessions = [record(24 * n, str(n), [seen()]) for n in range(3)]
        self.assertEqual(self.counted(sessions, unreadable=[self.NEWER]).verdict, VERDICT_ASK)

    def test_record_stays_record(self):
        """The hold never raises a verdict: one session is still only recorded."""
        found = self.counted([record(0, "a", [seen()])], unreadable=[self.NEWER])
        self.assertEqual(found.verdict, VERDICT_RECORD)

    def test_cited_pattern_with_no_readable_file(self):
        """A key a record cites whose pattern file is unreadable is counted, undefined."""
        found = self.counted(
            [record(0, "a", [seen("future-pattern")])],
            key="future-pattern",
            unreadable=[self.NEWER],
        )
        self.assertEqual((found.sessions, found.definition, found.is_not), (1, None, None))

    def test_notice_names_the_file(self):
        """The user is told this plugin is the older side, and which files it skipped."""
        (line,) = notices(self.ledger([], unreadable=[self.NEWER]))
        self.assertIn("older than the one that wrote", line)
        self.assertIn(f"{PATTERNS_DIR}/future-pattern", line)

    def test_unreadable_patterns(self):
        """Only an unreadable pattern file blocks registration."""
        self.assertTrue(unreadable_patterns(self.ledger([], unreadable=[self.NEWER])))
        other = Unreadable(ALIASES_DIR, "x", FORMAT + 1)
        self.assertFalse(unreadable_patterns(self.ledger([], unreadable=[other])))


class NoticesTests(CountsTestCase):
    """Unit tests for ``notices()``."""

    def patterns(self, number: int) -> list[Pattern]:
        """Return `number` registered patterns."""
        return [pattern(f"pattern-{index}") for index in range(number)]

    def test_clean_ledger(self):
        """A ledger with nothing to report gives no notices."""
        self.assertEqual(notices(self.ledger([])), ())

    def test_registry_at_the_threshold(self):
        """Exactly 300 patterns is not yet past the threshold."""
        self.assertEqual(notices(self.ledger([], patterns=self.patterns(300))), ())

    def test_registry_past_the_threshold(self):
        """301 patterns is reported, with the reason the design should be revisited."""
        (line,) = notices(self.ledger([], patterns=self.patterns(301)))
        self.assertIn("301 patterns", line)
        self.assertIn("revisited", line)

    def test_alias_share_at_the_threshold(self):
        """Two aliases against ten patterns is exactly one in five, and not reported."""
        aliases = [Alias(f"old-{index}", "pattern-0", DAY) for index in range(2)]
        self.assertEqual(
            notices(self.ledger([], patterns=self.patterns(10), aliases=aliases)), ()
        )

    def test_alias_share_past_the_threshold(self):
        """Three aliases against ten patterns is more than one in five."""
        aliases = [Alias(f"old-{index}", "pattern-0", DAY) for index in range(3)]
        (line,) = notices(self.ledger([], patterns=self.patterns(10), aliases=aliases))
        self.assertIn("3 of 10", line)

    def test_cycle(self):
        """An alias cycle is reported with the key it is counted under."""
        aliases = [Alias("b", "a", DAY), Alias("a", "b", DAY)]
        lines = notices(self.ledger([], patterns=self.patterns(20), aliases=aliases))
        self.assertEqual(len(lines), 1)
        self.assertIn("counted together under a", lines[0])

    def test_damaged_file(self):
        """A damaged file is named as damaged, not as a sign of an older plugin."""
        (line,) = notices(
            self.ledger([], unreadable=[Unreadable(PATTERNS_DIR, "broken", None)])
        )
        self.assertIn(f"{PATTERNS_DIR}/broken.json is damaged", line)
        self.assertNotIn("older", line)


if __name__ == "__main__":
    unittest.main()
