"""Unit tests for `records.py`: validation, context tags and the JSON of each ledger file.

The subject takes no paths and reads no environment of its own, so nothing here touches
the working directory or the process environment.
"""

import json
import unittest
from datetime import UTC, datetime

from location import ENV_CLOUD, FORMAT
from records import (
    HARNESS_CLAUDE_CODE,
    HARNESS_OPENCODE,
    HARNESS_PI,
    MAX_KEY_LENGTH,
    MAX_SUMMARY_LENGTH,
    OUTCOME_FIXED,
    SCOPE_PROJECT,
    UNKNOWN,
    Alias,
    Context,
    Fix,
    Invalid,
    Observation,
    Pattern,
    SessionRecord,
    context_from,
    format_of,
    from_json,
    parse_observations,
    to_json,
    validate_key,
)

KEY = "grep-instead-of-rg"
MOMENT = datetime(2026, 12, 30, 22, 32, 5, tzinfo=UTC)
VALID = {
    "key": KEY,
    "signal": "correction",
    "summary": "Used grep where the instructions name rg",
    "outcome": "recorded",
}
FIX = {"file": "AGENTS.md", "summary": "Name rg in the search rule", "scope": SCOPE_PROJECT}


def context(**changes: object) -> Context:
    """Return a complete context, with `changes` laid over it."""
    fields = {
        "harness": HARNESS_CLAUDE_CODE,
        "harness_version": "2.1.42",
        "provider": UNKNOWN,
        "model": UNKNOWN,
        "variant": UNKNOWN,
        "cloud": False,
        "project": "acme/app",
        "host": "laptop",
        "session_id": "session-1",
        "plugin_version": "10.1.0",
    }
    return Context(**{**fields, **changes})


class ValidateKeyTests(unittest.TestCase):
    """Unit tests for ``validate_key()``."""

    def test_accepts_hyphenated_words(self):
        """A key of lower-case words joined by hyphens is returned unchanged."""
        self.assertEqual(validate_key(KEY), KEY)

    def test_refuses_what_is_not_a_slug(self):
        """Anything that is not a slug is refused, since a key is also a file name."""
        for key in (
            "Grep",
            "-grep",
            "grep--rg",
            "",
            "a/b",
            "a.b",
            "a" * (MAX_KEY_LENGTH + 1),
            7,
        ):
            with self.subTest(key=key), self.assertRaises(Invalid):
                validate_key(key)

    def test_accepts_the_longest_key(self):
        """A key of exactly the limit is still a key."""
        key = "a" * MAX_KEY_LENGTH
        self.assertEqual(validate_key(key), key)


class ParseObservationsTests(unittest.TestCase):
    """Unit tests for ``parse_observations()``."""

    def test_valid_observation(self):
        """The untouched fixture parses, so each refusal below has one cause."""
        self.assertEqual(
            parse_observations([VALID]),
            (Observation(KEY, "correction", VALID["summary"], "recorded", None, None, None),),
        )

    def test_two_observations(self):
        """Every item of the list is parsed, not only the first."""
        other = {**VALID, "key": "other-pattern"}
        self.assertEqual(
            [item.key for item in parse_observations([VALID, other])], [KEY, "other-pattern"]
        )

    def test_empty_list(self):
        """An empty list is a reflection that saw nothing, and is valid."""
        self.assertEqual(parse_observations([]), ())

    def test_not_a_list(self):
        """A payload that is not a list is refused."""
        with self.assertRaisesRegex(Invalid, "list"):
            parse_observations({"observations": [VALID]})

    def test_unknown_signal(self):
        """A signal outside the skill's table is refused by name."""
        with self.assertRaisesRegex(Invalid, "signal"):
            parse_observations([{**VALID, "signal": "vibes"}])

    def test_unknown_outcome(self):
        """An outcome the ledger does not define is refused by name."""
        with self.assertRaisesRegex(Invalid, "outcome"):
            parse_observations([{**VALID, "outcome": "done"}])

    def test_fixed_without_a_fix(self):
        """A fixed observation must say what the fix changed."""
        with self.assertRaisesRegex(Invalid, "fix is required"):
            parse_observations([{**VALID, "outcome": OUTCOME_FIXED}])

    def test_fixed_with_a_fix(self):
        """A fixed observation carries its fix."""
        (observation,) = parse_observations([{**VALID, "outcome": OUTCOME_FIXED, "fix": FIX}])
        self.assertEqual(observation.fix, Fix("AGENTS.md", FIX["summary"], SCOPE_PROJECT))

    def test_fix_on_another_outcome(self):
        """A fix on an observation that was not fixed is a contradiction."""
        with self.assertRaisesRegex(Invalid, "fix is allowed only"):
            parse_observations([{**VALID, "fix": FIX}])

    def test_fix_scope(self):
        """A fix is user-level or project-level, and nothing else."""
        broken = {**VALID, "outcome": OUTCOME_FIXED, "fix": {**FIX, "scope": "team"}}
        with self.assertRaisesRegex(Invalid, "scope"):
            parse_observations([broken])

    def test_absolute_fix_file(self):
        """An absolute path is refused, since it would carry a user name into the ledger."""
        broken = {
            **VALID,
            "outcome": OUTCOME_FIXED,
            "fix": {**FIX, "file": "/home/sam/AGENTS.md"},
        }
        with self.assertRaisesRegex(Invalid, "relative to the repository"):
            parse_observations([broken])

    def test_home_relative_fix_file(self):
        """A path written from the home directory as ~ is allowed."""
        fixed = {
            **VALID,
            "outcome": OUTCOME_FIXED,
            "fix": {**FIX, "file": "~/.claude/CLAUDE.md"},
        }
        self.assertEqual(parse_observations([fixed])[0].fix.file, "~/.claude/CLAUDE.md")

    def test_summary_with_a_newline(self):
        """A summary is one line."""
        with self.assertRaisesRegex(Invalid, "summary"):
            parse_observations([{**VALID, "summary": "one\ntwo"}])

    def test_summary_too_long(self):
        """A summary past the limit is refused, which keeps a transcript out of it."""
        with self.assertRaisesRegex(Invalid, "summary"):
            parse_observations([{**VALID, "summary": "x" * (MAX_SUMMARY_LENGTH + 1)}])

    def test_covered_is_kept(self):
        """The instruction that already covers the pattern is carried."""
        (observation,) = parse_observations([{**VALID, "covered": "AGENTS.md#Search"}])
        self.assertEqual(observation.covered, "AGENTS.md#Search")


class ContextFromTests(unittest.TestCase):
    """Unit tests for ``context_from()``."""

    def build(self, env: dict, supplied: dict | None = None) -> Context:
        """Return the context for `env`, with fixed project, host and plugin version."""
        return context_from(env, supplied or {}, "acme/app", "laptop", "10.1.0")

    def test_claude_code(self):
        """Claude Code's session identifier and version come from its environment."""
        built = self.build({"CLAUDE_CODE_SESSION_ID": "c1", "CLAUDE_CODE_VERSION": "2.1.42"})
        self.assertEqual(
            (built.harness, built.session_id, built.harness_version),
            (HARNESS_CLAUDE_CODE, "c1", "2.1.42"),
        )

    def test_opencode(self):
        """OpenCode gives a session identifier and nothing about the model."""
        built = self.build({"OPENCODE_SESSION_ID": "o1"})
        self.assertEqual(
            (built.harness, built.session_id, built.model), (HARNESS_OPENCODE, "o1", UNKNOWN)
        )

    def test_pi(self):
        """Pi gives the provider, the model and the thinking level as well."""
        built = self.build(
            {
                "PI_SESSION_ID": "p1",
                "PI_PROVIDER": "anthropic",
                "PI_MODEL": "m",
                "PI_REASONING_LEVEL": "high",
            }
        )
        self.assertEqual(
            (built.harness, built.provider, built.model, built.variant),
            (HARNESS_PI, "anthropic", "m", "high"),
        )

    def test_environment_beats_the_agent(self):
        """Where both give a tag, the environment's value is kept."""
        built = self.build(
            {"PI_SESSION_ID": "p1", "PI_MODEL": "from-env"}, {"model": "from-agent"}
        )
        self.assertEqual(built.model, "from-env")

    def test_agent_fills_what_the_environment_lacks(self):
        """A tag only the agent gives is kept."""
        built = self.build({"CLAUDE_CODE_SESSION_ID": "c1"}, {"model": "m", "provider": "p"})
        self.assertEqual((built.model, built.provider), ("m", "p"))

    def test_nothing_known(self):
        """With no harness variable and nothing supplied, every tag is unknown."""
        built = self.build({})
        self.assertEqual(
            (built.harness, built.session_id, built.provider, built.model, built.variant),
            (UNKNOWN,) * 5,
        )

    def test_supplied_harness_without_a_session(self):
        """An agent may name its harness where the environment marks none."""
        self.assertEqual(self.build({}, {"harness": "omnigent"}).harness, "omnigent")

    def test_cloud_hides_the_host(self):
        """A cloud container's host name is never recorded."""
        built = self.build({"CLAUDE_CODE_SESSION_ID": "c1", ENV_CLOUD: "true"})
        self.assertEqual((built.cloud, built.host), (True, UNKNOWN))

    def test_local_keeps_the_host(self):
        """A local session records its host."""
        built = self.build({"CLAUDE_CODE_SESSION_ID": "c1"})
        self.assertEqual((built.cloud, built.host), (False, "laptop"))


class RoundTripTests(unittest.TestCase):
    """Unit tests for ``to_json()``, ``from_json()`` and ``format_of()``."""

    def setUp(self) -> None:
        self.pattern = Pattern(
            KEY, "Used grep, not rg", "A missing tool", "Nothing fits", MOMENT
        )
        self.alias = Alias("used-grep", KEY, MOMENT)
        self.record = SessionRecord(
            MOMENT,
            context(),
            parse_observations([VALID, {**VALID, "outcome": OUTCOME_FIXED, "fix": FIX}]),
        )

    def test_each_kind_round_trips(self):
        """What is written reads back equal, for every kind of file."""
        for item in (self.pattern, self.alias, self.record):
            with self.subTest(kind=type(item).__name__):
                self.assertEqual(from_json(to_json(item), type(item)), item)

    def test_pattern_file_entire(self):
        """A pattern file is exactly these keys, sorted, with a trailing newline."""
        self.assertEqual(
            to_json(self.pattern),
            "{\n"
            '  "definition": "Used grep, not rg",\n'
            f'  "format": {FORMAT},\n'
            '  "is_not": "A missing tool",\n'
            f'  "key": "{KEY}",\n'
            '  "registered_at": "2026-12-30T22:32:05Z",\n'
            '  "why_new": "Nothing fits"\n'
            "}\n",
        )

    def test_unknown_field_is_ignored(self):
        """A field a later version added does not stop this version reading the file."""
        data = {**json.loads(to_json(self.alias)), "note": "added later"}
        self.assertEqual(from_json(json.dumps(data), Alias), self.alias)

    def test_missing_field(self):
        """A file missing a required field is refused by the field's name."""
        data = json.loads(to_json(self.pattern))
        del data["is_not"]
        with self.assertRaisesRegex(Invalid, "is_not"):
            from_json(json.dumps(data), Pattern)

    def test_timestamps_are_utc(self):
        """A timestamp read back carries UTC, so two records can be compared."""
        self.assertEqual(from_json(to_json(self.record), SessionRecord).recorded_at.tzinfo, UTC)

    def test_format_of(self):
        """The version is the integer under format, whatever else the file holds."""
        self.assertEqual(format_of(to_json(self.record)), FORMAT)
        self.assertEqual(format_of('{"format": 2, "key": "newer"}'), 2)

    def test_format_of_what_has_none(self):
        """Text that is not a JSON object with an integer format has no version."""
        for text in ("not json", "[]", "{}", '{"format": "1"}', '{"format": true}'):
            with self.subTest(text=text):
                self.assertIsNone(format_of(text))


if __name__ == "__main__":
    unittest.main()
