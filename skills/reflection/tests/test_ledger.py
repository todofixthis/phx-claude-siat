"""Tests for `ledger.py`, the command line: each command's exit code, output and writes.

`main` takes its environment, working directory, skill directory and clock as arguments,
so every test passes a temporary `HOME` and a temporary working directory and none
changes the process's own (ADR 027). The exception is the anchor test, which changes the
working directory to prove the tool does not depend on it, as `.agents/rules/testing.md`
requires of a module shipped under `skills/`.
"""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

import ledger
from counts import VERDICT_ASK, VERDICT_RECORD
from ledger import (
    EXIT_FAILED,
    EXIT_NO_LEDGER,
    EXIT_OK,
    EXIT_USAGE,
    SKILL_DIR,
    main,
    project_tag,
)
from location import (
    CONFIG_FILE,
    DEFAULT_LEDGER_DIRECTORY,
    ENV_CLOUD,
    ENV_DIRECTORY,
    ENV_REPOSITORY,
    FORMAT,
    REASON_CLOUD_DEFAULT,
    REASON_NEWER_CONFIG,
    REASON_NO_HOME,
    REASON_UNREACHABLE,
    SOURCE_CONFIGURATION,
    SOURCE_DEFAULT,
    USER_DATA_DIRECTORY,
)
from records import UNKNOWN
from store import PATTERNS_DIR, SESSIONS_DIR, read
from tests.test_records import KEY, VALID
from tests.test_store import GitTestCase

REGISTER = (
    "register",
    KEY,
    "--definition",
    "Used grep, not rg",
    "--is-not",
    "A missing tool",
    "--why-new",
    "Nothing fits",
)


class LedgerTestCase(unittest.TestCase):
    """A temporary HOME and working directory, and a way to run the tool against them."""

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.cwd = self.root / "cwd"
        self.cwd.mkdir()
        self.env = {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "HOME": str(self.home),
            "PATH": os.environ["PATH"],
        }
        self.state = self.home / ".local" / "share" / "phx" / USER_DATA_DIRECTORY
        self.ledger_directory = self.state / DEFAULT_LEDGER_DIRECTORY
        self.step = 0.0
        self.now = 0.0

    def clock(self) -> float:
        """Return a time that advances `self.step` seconds on every reading."""
        self.now += self.step
        return self.now

    def run_tool(self, *argv: str, env: dict[str, str] | None = None) -> tuple[int, dict, str]:
        """Run the tool and return its exit code, its parsed output and its error text."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv, self.env if env is None else env, self.cwd, SKILL_DIR, self.clock)
        return code, json.loads(out.getvalue()), err.getvalue()

    def observations(self, *items: dict) -> str:
        """Write `items` as an observations file in the working directory and return its name."""
        (self.cwd / "observations.json").write_text(json.dumps(list(items)))
        return "observations.json"

    def home_files(self) -> list[Path]:
        """Return every file under the temporary HOME."""
        return sorted(path for path in self.home.rglob("*") if path.is_file())

    def pattern_named(self, output: dict, key: str = KEY) -> dict:
        """Return one pattern from a listing."""
        return next(item for item in output["patterns"] if item["key"] == key)


class AnchorTests(unittest.TestCase):
    """Unit tests: the tool finds its own files wherever it is run from."""

    def test_skill_dir_survives_a_change_of_directory(self):
        """The anchor is absolute and outside an unrelated working directory."""
        with tempfile.TemporaryDirectory() as elsewhere, contextlib.chdir(elsewhere):
            self.assertTrue(SKILL_DIR.is_absolute())
            self.assertFalse(SKILL_DIR.is_relative_to(Path(elsewhere).resolve()))

    def test_skill_dir_holds_the_skill(self):
        """The anchor is the directory holding the skill and the tool's modules."""
        self.assertTrue((SKILL_DIR / "SKILL.md").is_file())
        self.assertTrue((SKILL_DIR / "location.py").is_file())

    def test_plugin_version_is_read_from_the_manifest(self):
        """In the repository the plugin's version is found two directories up."""
        self.assertRegex(ledger.plugin_version(SKILL_DIR), r"^\d+\.\d+\.\d+")

    def test_plugin_version_of_a_copied_skill(self):
        """A skill copied without its plugin records an unknown version."""
        with tempfile.TemporaryDirectory() as copied:
            self.assertEqual(
                ledger.plugin_version(Path(copied) / "skills" / "reflection"), UNKNOWN
            )


class RecordTests(LedgerTestCase):
    """Integration tests for `record` and `counts` against the default directory ledger."""

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.run_tool(*REGISTER)[0], EXIT_OK)

    def test_register_then_record(self):
        """The untouched fixture works: a registered key is recorded and counted once."""
        code, output, _ = self.run_tool("record", "--file", self.observations(VALID))
        self.assertEqual((code, output["observations"], output["pushed"]), (EXIT_OK, 1, False))
        found = self.pattern_named(self.run_tool("patterns")[1])
        self.assertEqual((found["sessions"], found["verdict"]), (1, VERDICT_RECORD))

    def test_unregistered_key(self):
        """A key the registry does not hold is refused by name, and nothing is written."""
        code, output, error = self.run_tool(
            "record", "--file", self.observations({**VALID, "key": "never-registered"})
        )
        self.assertEqual((code, output["unregistered"]), (EXIT_USAGE, ["never-registered"]))
        self.assertIn("never-registered", error)
        self.assertFalse((self.ledger_directory / SESSIONS_DIR).exists())

    def test_invalid_observation(self):
        """An observation that fails validation is refused with the field named."""
        code, output, _ = self.run_tool(
            "record", "--file", self.observations({**VALID, "signal": "vibes"})
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("signal", output["error"])

    def test_file_that_is_not_json(self):
        """An observations file that is not JSON is the caller's to correct."""
        (self.cwd / "observations.json").write_text("{")
        self.assertEqual(self.run_tool("record", "--file", "observations.json")[0], EXIT_USAGE)

    def test_missing_file(self):
        """A missing observations file is the caller's to correct."""
        self.assertEqual(self.run_tool("record", "--file", "absent.json")[0], EXIT_USAGE)

    def test_empty_list(self):
        """A reflection that saw nothing is still recorded."""
        code, output, _ = self.run_tool("record", "--file", self.observations())
        self.assertEqual((code, output["observations"]), (EXIT_OK, 0))
        self.assertEqual(len(list((self.ledger_directory / SESSIONS_DIR).iterdir())), 1)

    def test_model_from_the_agent(self):
        """A tag the agent supplies is stored where the environment gives none."""
        self.run_tool("record", "--file", self.observations(VALID), "--model", "m")
        self.assertEqual(read(self.ledger_directory).sessions[0].context.model, "m")

    def test_model_from_the_environment(self):
        """The environment's tag is stored in place of the agent's."""
        env = {**self.env, "PI_SESSION_ID": "p1", "PI_MODEL": "x"}
        self.run_tool("record", "--file", self.observations(VALID), "--model", "m", env=env)
        self.assertEqual(read(self.ledger_directory).sessions[0].context.model, "x")

    def test_two_records_in_one_session(self):
        """Two reflections in one session are two files and one counted session."""
        env = {**self.env, "CLAUDE_CODE_SESSION_ID": "c1"}
        for _ in range(2):
            self.assertEqual(
                self.run_tool("record", "--file", self.observations(VALID), env=env)[0], EXIT_OK
            )
        self.assertEqual(len(list((self.ledger_directory / SESSIONS_DIR).iterdir())), 2)
        self.assertEqual(self.pattern_named(self.run_tool("patterns")[1])["sessions"], 1)

    def test_alias_key_is_accepted(self):
        """A retired key is still a registered one, counted under its replacement."""
        self.run_tool(
            "register", "other-key", "--definition", "d", "--is-not", "n", "--why-new", "w"
        )
        self.assertEqual(self.run_tool("alias", "other-key", "--to", KEY)[0], EXIT_OK)
        code, _, _ = self.run_tool(
            "record", "--file", self.observations({**VALID, "key": "other-key"})
        )
        self.assertEqual(code, EXIT_OK)
        found = self.pattern_named(self.run_tool("patterns")[1])
        self.assertEqual((found["sessions"], found["merged"]), (1, [KEY, "other-key"]))

    def test_project_is_unknown_outside_a_repository(self):
        """A working directory that is no repository records an unknown project."""
        self.run_tool("record", "--file", self.observations(VALID))
        self.assertEqual(read(self.ledger_directory).sessions[0].context.project, UNKNOWN)


class CountsCommandTests(LedgerTestCase):
    """Integration tests for `counts --file`."""

    def setUp(self) -> None:
        super().setUp()
        self.run_tool(*REGISTER)
        env = {**self.env, "CLAUDE_CODE_SESSION_ID": "earlier"}
        self.run_tool("record", "--file", self.observations(VALID), env=env)

    def test_draft_counts_as_a_session(self):
        """With one earlier session, the draft makes two: enough to ask."""
        env = {**self.env, "CLAUDE_CODE_SESSION_ID": "now"}
        code, output, _ = self.run_tool("counts", "--file", self.observations(VALID), env=env)
        found = self.pattern_named(output)
        self.assertEqual(
            (code, found["sessions"], found["verdict"], found["observed_now"]),
            (EXIT_OK, 2, VERDICT_ASK, True),
        )
        self.assertEqual(len(found["seen"]), 2)

    def test_writes_nothing(self):
        """Counting a draft leaves the ledger as it was."""
        before = sorted(self.ledger_directory.rglob("*"))
        self.run_tool("counts", "--file", self.observations(VALID))
        self.assertEqual(sorted(self.ledger_directory.rglob("*")), before)

    def test_unregistered_key(self):
        """A draft citing an unregistered key is refused, as `record` would refuse it."""
        code, output, _ = self.run_tool(
            "counts", "--file", self.observations({**VALID, "key": "nope"})
        )
        self.assertEqual((code, output["unregistered"]), (EXIT_USAGE, ["nope"]))

    def test_recorded_pattern_carries_no_sightings(self):
        """A pattern that is only recorded is listed without its sightings."""
        env = {**self.env, "CLAUDE_CODE_SESSION_ID": "earlier"}
        output = self.run_tool("counts", "--file", self.observations(VALID), env=env)[1]
        self.assertNotIn("seen", self.pattern_named(output))


class RegisterTests(LedgerTestCase):
    """Integration tests for `register` and `alias`."""

    def test_taken_key(self):
        """A taken key is refused and shown the definition it already has."""
        self.run_tool(*REGISTER)
        code, output, _ = self.run_tool(
            "register", KEY, "--definition", "Else", "--is-not", "n", "--why-new", "w"
        )
        self.assertEqual(
            (code, output["existing"]["definition"]), (EXIT_USAGE, "Used grep, not rg")
        )

    def test_invalid_key(self):
        """A key that is not a slug is refused."""
        code, _, _ = self.run_tool(
            "register", "Bad Key", "--definition", "d", "--is-not", "n", "--why-new", "w"
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertFalse(self.ledger_directory.exists())

    def test_missing_why_new(self):
        """Registering without saying why no existing pattern fits is refused."""
        code, output, _ = self.run_tool("register", KEY, "--definition", "d", "--is-not", "n")
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("--why-new", output["error"])

    def test_blank_definition(self):
        """A blank definition is refused, since the registry is read by the next agent."""
        code, _, _ = self.run_tool(
            "register", KEY, "--definition", " ", "--is-not", "n", "--why-new", "w"
        )
        self.assertEqual(code, EXIT_USAGE)

    def test_retired_key_cannot_be_registered(self):
        """A key merged into another cannot come back as a pattern of its own."""
        self.run_tool(*REGISTER)
        self.run_tool(
            "register", "old-key", "--definition", "d", "--is-not", "n", "--why-new", "w"
        )
        (self.ledger_directory / PATTERNS_DIR / "old-key.json").unlink()
        self.run_tool(
            "register", "third-key", "--definition", "d", "--is-not", "n", "--why-new", "w"
        )
        self.assertEqual(self.run_tool("alias", "old-key", "--to", KEY)[0], EXIT_OK)
        code, _, _ = self.run_tool(
            "register", "old-key", "--definition", "d", "--is-not", "n", "--why-new", "w"
        )
        self.assertEqual(code, EXIT_USAGE)

    def test_alias_to_an_unregistered_key(self):
        """A merge into a key the registry does not hold is refused."""
        self.run_tool(*REGISTER)
        self.assertEqual(self.run_tool("alias", KEY, "--to", "absent-key")[0], EXIT_USAGE)

    def test_unknown_command(self):
        """An unknown command is a usage error, printed as JSON like any other."""
        code, output, _ = self.run_tool("frobnicate")
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("error", output)


class RegisterOlderToolTests(LedgerTestCase):
    """Integration tests: a registry part-written by a newer plugin."""

    def setUp(self) -> None:
        super().setUp()
        self.run_tool(*REGISTER)
        newer = {"format": FORMAT + 1, "key": "newer"}
        (self.ledger_directory / PATTERNS_DIR / "newer.json").write_text(json.dumps(newer))

    def test_register_is_refused(self):
        """This tool registers nothing while it cannot read the whole registry."""
        code, output, _ = self.run_tool(
            "register", "another", "--definition", "d", "--is-not", "n", "--why-new", "w"
        )
        self.assertEqual((code, output["unreadable"]), (EXIT_USAGE, [f"{PATTERNS_DIR}/newer"]))
        self.assertFalse((self.ledger_directory / PATTERNS_DIR / "another.json").exists())

    def test_alias_is_refused(self):
        """A merge is a registry write too, and is refused the same way."""
        self.assertEqual(self.run_tool("alias", "newer", "--to", KEY)[0], EXIT_USAGE)

    def test_record_still_works(self):
        """A record against a readable key is still written."""
        self.assertEqual(
            self.run_tool("record", "--file", self.observations(VALID))[0], EXIT_OK
        )

    def test_record_against_the_unreadable_key(self):
        """A key whose file this tool cannot read is still a registered key."""
        code, _, _ = self.run_tool(
            "record", "--file", self.observations({**VALID, "key": "newer"})
        )
        self.assertEqual(code, EXIT_OK)

    def test_listing_names_the_file(self):
        """The listing says which file was skipped and that this plugin is the older side."""
        output = self.run_tool("patterns")[1]
        self.assertEqual(
            output["unreadable"],
            [{"format": FORMAT + 1, "kind": PATTERNS_DIR, "name": "newer"}],
        )
        self.assertIn("older than the one that wrote", output["notices"][0])


class RecordCloudTests(LedgerTestCase):
    """Integration tests: a cloud session with no Git location writes nothing."""

    def setUp(self) -> None:
        super().setUp()
        self.env[ENV_CLOUD] = "true"

    def test_every_ledger_command_stops(self):
        """Each command that would use the ledger exits 4 and says what to set."""
        commands = (
            ("status",),
            ("patterns",),
            ("record", "--file", self.observations(VALID)),
            ("counts", "--file", self.observations(VALID)),
            REGISTER,
        )
        for argv in commands:
            with self.subTest(command=argv[0]):
                code, output, error = self.run_tool(*argv)
                self.assertEqual(
                    (code, output["reason"]), (EXIT_NO_LEDGER, REASON_CLOUD_DEFAULT)
                )
                self.assertIn(ENV_REPOSITORY, error)

    def test_nothing_is_written(self):
        """No file appears under HOME, since it would be deleted with the container."""
        self.run_tool("record", "--file", self.observations(VALID))
        self.run_tool(*REGISTER)
        self.assertEqual(self.home_files(), [])

    def test_named_directory_stops_too(self):
        """A directory named in the environment is no more durable than the default."""
        env = {**self.env, ENV_DIRECTORY: str(self.root / "named")}
        self.assertEqual(self.run_tool(*REGISTER, env=env)[0], EXIT_NO_LEDGER)
        self.assertFalse((self.root / "named").exists())


class NoHomeTests(LedgerTestCase):
    """Integration tests: an environment that names no home directory."""

    def test_every_command_stops(self):
        """With nothing set there is nowhere to keep anything, `configure` included."""
        commands = (
            ("status",),
            ("patterns",),
            REGISTER,
            ("configure", "--default"),
            ("configure", "--directory", "/abs"),
        )
        for argv in commands:
            with self.subTest(command=argv):
                code, output, _ = self.run_tool(*argv, env={})
                self.assertEqual((code, output["reason"]), (EXIT_NO_LEDGER, REASON_NO_HOME))

    def test_named_directory_needs_no_home(self):
        """A directory named in the environment works with no home at all."""
        env = {ENV_DIRECTORY: str(self.root / "named")}
        self.assertEqual(self.run_tool(*REGISTER, env=env)[0], EXIT_OK)
        self.assertEqual(self.run_tool("patterns", env=env)[0], EXIT_OK)
        self.assertEqual(self.run_tool("status", env=env)[1]["pending"], 0)


class ConfigureTests(LedgerTestCase):
    """Integration tests for `configure`."""

    def test_directory(self):
        """A configured directory is the ledger from then on."""
        target = str(self.root / "elsewhere")
        self.assertEqual(self.run_tool("configure", "--directory", target)[0], EXIT_OK)
        location = self.run_tool("status")[1]["location"]
        self.assertEqual(
            (location["source"], location["directory"]), (SOURCE_CONFIGURATION, target)
        )

    def test_repository(self):
        """A configured repository carries its branch and path."""
        self.run_tool(
            "configure",
            "--repository",
            "https://example.invalid/r.git",
            "--branch",
            "b",
            "--path",
            "p/q",
        )
        location = self.run_tool("status")[1]["location"]
        self.assertEqual(
            (location["repository"], location["branch"], location["path"]),
            ("https://example.invalid/r.git", "b", "p/q"),
        )

    def test_default_removes_the_file(self):
        """Restoring the default removes the configuration file."""
        self.run_tool("configure", "--directory", str(self.root / "elsewhere"))
        self.assertEqual(self.run_tool("configure", "--default")[0], EXIT_OK)
        self.assertEqual(self.run_tool("status")[1]["location"]["source"], SOURCE_DEFAULT)
        self.assertFalse((self.state / CONFIG_FILE).exists())

    def test_relative_directory(self):
        """A relative directory would move with the working directory, and is refused."""
        self.assertEqual(self.run_tool("configure", "--directory", "rel")[0], EXIT_USAGE)
        self.assertFalse((self.state / CONFIG_FILE).exists())

    def test_path_that_leaves_the_repository(self):
        """A path that would leave the clone is refused before it is stored."""
        code, _, _ = self.run_tool(
            "configure", "--repository", "https://example.invalid/r.git", "--path", "../x"
        )
        self.assertEqual(code, EXIT_USAGE)

    def test_branch_without_a_repository(self):
        """A branch means nothing for a directory ledger."""
        code, _, _ = self.run_tool("configure", "--directory", "/abs", "--branch", "b")
        self.assertEqual(code, EXIT_USAGE)

    def test_no_place_named(self):
        """`configure` with no place is a usage error."""
        self.assertEqual(self.run_tool("configure")[0], EXIT_USAGE)


class BadConfigurationTests(LedgerTestCase):
    """Integration tests: a malformed variable or configuration file."""

    def test_relative_environment_directory(self):
        """A malformed variable is the caller's to correct."""
        self.assertEqual(
            self.run_tool("status", env={**self.env, ENV_DIRECTORY: "rel"})[0], EXIT_USAGE
        )

    def test_configuration_that_is_not_json(self):
        """A damaged configuration file is a failed run, not a usage error."""
        self.state.mkdir(parents=True)
        (self.state / CONFIG_FILE).write_text("{")
        self.assertEqual(self.run_tool("status")[0], EXIT_FAILED)

    def test_newer_configuration(self):
        """A configuration from a newer plugin stops the tool and says which side is older."""
        self.state.mkdir(parents=True)
        (self.state / CONFIG_FILE).write_text(json.dumps({"format": FORMAT + 1}))
        code, output, error = self.run_tool("status")
        self.assertEqual((code, output["reason"]), (EXIT_NO_LEDGER, REASON_NEWER_CONFIG))
        self.assertIn("newer version of the phx plugin", error)


class GitCommandTestCase(GitTestCase, LedgerTestCase):
    """The command line pointed at a bare repository as its Git ledger."""

    def setUp(self) -> None:
        LedgerTestCase.setUp(self)
        home, cwd, env = self.home, self.cwd, self.env
        GitTestCase.setUp(self)
        self.home, self.cwd = home, cwd
        self.env = {**env, ENV_REPOSITORY: self.bare.as_uri()}

    def clock(self) -> float:
        """Return the command line's clock, which a test can make slow, not the store's."""
        return LedgerTestCase.clock(self)

    def pending_files(self) -> list[Path]:
        """Return every record held under HOME for want of a push."""
        state = self.home / ".local" / "share" / "phx" / USER_DATA_DIRECTORY
        return sorted(state.rglob(f"{SESSIONS_DIR}/*.json"))


class GitCommandTests(GitCommandTestCase):
    """Integration tests for the commands against a Git ledger."""

    def test_round_trip(self):
        """Register, record and count all go through the repository."""
        self.assertEqual(self.run_tool(*REGISTER)[0], EXIT_OK)
        code, output, _ = self.run_tool("record", "--file", self.observations(VALID))
        self.assertEqual((code, output["pushed"]), (EXIT_OK, True))
        found = self.pattern_named(self.run_tool("patterns")[1])
        self.assertEqual(found["sessions"], 1)
        self.assertEqual(self.home_files(), [])

    def test_unregistered_key(self):
        """A key the repository's registry lacks is refused, and nothing is pushed."""
        before = self.remote_files()
        code, _, _ = self.run_tool("record", "--file", self.observations(VALID))
        self.assertEqual((code, self.remote_files()), (EXIT_USAGE, before))

    def test_register_that_cannot_be_pushed(self):
        """A registration that cannot be pushed fails and is held nowhere."""
        self.reject_pushes()
        self.assertEqual(self.run_tool(*REGISTER)[0], EXIT_FAILED)
        self.assertEqual(self.home_files(), [])

    def test_record_that_cannot_be_pushed_is_held(self):
        """A record that cannot be pushed is held under HOME, and the tool says so."""
        self.run_tool(*REGISTER)
        self.reject_pushes()
        code, output, _ = self.run_tool("record", "--file", self.observations(VALID))
        self.assertEqual((code, output["pushed"]), (EXIT_OK, False))
        self.assertNotIn("lost_with_container", output)
        self.assertEqual([path.name for path in self.pending_files()], [output["file"]])
        self.assertEqual(self.run_tool("status")[1]["pending"], 1)

    def test_held_record_is_counted_and_then_delivered(self):
        """A held record counts at once, and the next sync that can push delivers it."""
        self.run_tool(*REGISTER)
        self.reject_pushes()
        held = self.run_tool("record", "--file", self.observations(VALID))[1]["file"]
        self.assertEqual(self.pattern_named(self.run_tool("patterns")[1])["sessions"], 1)
        (self.bare / "hooks" / "pre-receive").unlink()
        output = self.run_tool("patterns")[1]
        self.assertEqual(output["delivered"], [held])
        self.assertEqual(self.pending_files(), [])
        self.assertEqual(self.pattern_named(output)["sessions"], 1)

    def test_cloud_record_that_cannot_be_pushed(self):
        """In a cloud session the held record is flagged as lost with the container."""
        self.run_tool(*REGISTER)
        self.reject_pushes()
        env = {**self.env, ENV_CLOUD: "true"}
        output = self.run_tool("record", "--file", self.observations(VALID), env=env)[1]
        self.assertEqual((output["pushed"], output["lost_with_container"]), (False, True))

    def test_unreachable_repository(self):
        """A repository that cannot be cloned means no ledger, not a failed run."""
        env = {**self.env, ENV_REPOSITORY: (self.root / "absent.git").as_uri()}
        code, output, _ = self.run_tool("patterns", env=env)
        self.assertEqual((code, output["reason"]), (EXIT_NO_LEDGER, REASON_UNREACHABLE))

    def test_ignored_ledger(self):
        """A repository that ignores the ledger fails the run and says how to allow it."""
        self.commit_file(".gitignore", "*\n")
        code, output, _ = self.run_tool(*REGISTER)
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn(".gitignore", output["error"])


class SlowSyncTests(GitCommandTestCase):
    """Integration tests: a slow sync is reported, as ADR 048 asks."""

    def test_sync_past_the_threshold(self):
        """A sync of eleven seconds carries the notice."""
        self.step = 11.0
        (notice,) = self.run_tool("patterns")[1]["notices"]
        self.assertIn("more than 10 seconds", notice)

    def test_sync_under_the_threshold(self):
        """A sync of nine seconds carries none."""
        self.step = 9.0
        self.assertEqual(self.run_tool("patterns")[1]["notices"], [])


class ProjectTagTests(GitTestCase):
    """Integration tests for ``project_tag()`` and the session's own checkout."""

    def setUp(self) -> None:
        super().setUp()
        self.checkout = self.root / "app"
        self.git("init", "--quiet", "-b", "main", str(self.checkout), directory=self.root)

    def test_remote_with_credentials(self):
        """Only owner/name survives: no token and no host reaches the ledger."""
        self.git(
            "remote",
            "add",
            "origin",
            "https://user:token@github.com/acme/app.git",
            directory=self.checkout,
        )
        self.assertEqual(project_tag(self.checkout, self.env), "acme/app")

    def test_ssh_remote(self):
        """An SSH-style remote reduces the same way."""
        self.git(
            "remote", "add", "origin", "git@github.com:acme/app.git", directory=self.checkout
        )
        self.assertEqual(project_tag(self.checkout, self.env), "acme/app")

    def test_no_remote(self):
        """With no remote the tag is the repository's directory name."""
        self.assertEqual(project_tag(self.checkout, self.env), "app")

    def test_linked_work_tree(self):
        """A linked work tree is tagged with its main repository's name, not its own."""
        self.git(
            "-c",
            "user.name=f",
            "-c",
            "user.email=f@localhost",
            "commit",
            "--quiet",
            "--allow-empty",
            "-m",
            "first",
            directory=self.checkout,
        )
        linked = self.root / "linked"
        self.git(
            "worktree", "add", "--quiet", str(linked), "-b", "side", directory=self.checkout
        )
        self.assertEqual(project_tag(linked, self.env), "app")

    def test_not_a_repository(self):
        """Outside any repository the project is unknown."""
        self.assertEqual(project_tag(self.root, self.env), UNKNOWN)

    def test_git_not_found(self):
        """Where git cannot be run the project is unknown, and nothing is raised."""
        self.assertEqual(
            project_tag(self.checkout, {**self.env, "PATH": str(self.root / "empty")}), UNKNOWN
        )

    def test_record_leaves_the_checkout_untouched(self):
        """A full record run from inside a checkout changes nothing in it (ADR 048)."""
        self.git(
            "remote",
            "add",
            "origin",
            "https://user:token@github.com/acme/app.git",
            directory=self.checkout,
        )
        (self.checkout / "tracked.txt").write_text("content\n")
        self.git("add", "--", "tracked.txt", directory=self.checkout)
        self.git(
            "-c",
            "user.name=f",
            "-c",
            "user.email=f@localhost",
            "commit",
            "--quiet",
            "-m",
            "first",
            directory=self.checkout,
        )
        (self.checkout / "observations.json").write_text(json.dumps([VALID]))
        index = (self.checkout / ".git" / "index").read_bytes()
        before = (
            self.git("rev-parse", "HEAD", directory=self.checkout),
            self.git("status", "--porcelain", directory=self.checkout),
        )
        env = {**self.env, "HOME": str(self.root / "home"), ENV_REPOSITORY: self.bare.as_uri()}
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(REGISTER, env, self.checkout, SKILL_DIR, self.clock), EXIT_OK)
            self.assertEqual(
                main(
                    ("record", "--file", "observations.json"),
                    env,
                    self.checkout,
                    SKILL_DIR,
                    self.clock,
                ),
                EXIT_OK,
            )
        after = (
            self.git("rev-parse", "HEAD", directory=self.checkout),
            self.git("status", "--porcelain", directory=self.checkout),
        )
        self.assertEqual(after, before)
        self.assertEqual((self.checkout / ".git" / "index").read_bytes(), index)
        stored = self.git(
            "show",
            f"main:reflection-ledger/{SESSIONS_DIR}/"
            + self.remote_files()[-1].rsplit("/", 1)[-1],
            directory=self.bare,
        )
        self.assertEqual(json.loads(stored)["context"]["project"], "acme/app")
        self.assertNotIn("token", stored)
        self.assertNotIn("github.com", stored)


if __name__ == "__main__":
    unittest.main()
