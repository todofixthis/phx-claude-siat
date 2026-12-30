"""Tests for `store.py`: reading and writing a ledger directory, and syncing through Git.

Every ledger here is a temporary directory and every repository a temporary bare one, so
no test reads the working directory, the process's Git configuration or a real ledger
(ADR 027). The Git tests are integration tests: they run the real `git`.
"""

import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

import store
from location import (
    DEFAULT_REPOSITORY_PATH,
    FORMAT,
    KIND_GIT,
    REASON_UNREACHABLE,
    SOURCE_ENVIRONMENT,
    Location,
    NoLedger,
    pending_directory,
)
from records import Alias, Invalid, Pattern, SessionRecord, from_json, parse_observations
from store import (
    ALIASES_DIR,
    COMMIT_MESSAGE,
    PATTERNS_DIR,
    PUSH_ATTEMPTS,
    SESSIONS_DIR,
    Ignored,
    KeyTaken,
    NotPushed,
    Unreadable,
    git_env,
    read,
    session_file_name,
    sync_read,
    sync_write,
    write_alias,
    write_pattern,
    write_session,
)
from tests.test_records import KEY, MOMENT, VALID, context

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ledger-v1"
TOKEN = "0a1b2c3d"


def pattern(key: str = KEY, definition: str = "Used grep, not rg") -> Pattern:
    """Return a registrable pattern."""
    return Pattern(key, definition, "A missing tool", "Nothing fits", MOMENT)


def record(moment: datetime = MOMENT, **changes: object) -> SessionRecord:
    """Return a session record with one observation of KEY."""
    return SessionRecord(moment, context(**changes), parse_observations([VALID]))


class LedgerDirectoryTestCase(unittest.TestCase):
    """A temporary directory to hold one ledger."""

    def setUp(self) -> None:
        self.directory = (
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "ledger"
        )


class WriteTests(LedgerDirectoryTestCase):
    """Unit tests for ``write_session()``, ``write_pattern()`` and ``write_alias()``."""

    def test_session_path(self):
        """A session record lands under sessions/, named by its time and token."""
        file = write_session(self.directory, record(), TOKEN)
        self.assertEqual(file, self.directory / SESSIONS_DIR / f"20261230T223205Z-{TOKEN}.json")

    def test_session_file_round_trips(self):
        """What is written is the record, ending in a newline."""
        text = write_session(self.directory, record(), TOKEN).read_text()
        self.assertEqual(from_json(text, SessionRecord), record())
        self.assertTrue(text.endswith("}\n"))

    def test_identical_session_is_already_written(self):
        """A retry that meets its own file is done, not an error."""
        first = write_session(self.directory, record(), TOKEN)
        self.assertEqual(write_session(self.directory, record(), TOKEN), first)

    def test_different_session_under_one_name(self):
        """Two records under one name are a fault, and the first is left as written."""
        first = write_session(self.directory, record(), TOKEN)
        before = first.read_text()
        with self.assertRaises(FileExistsError):
            write_session(self.directory, record(project="other/app"), TOKEN)
        self.assertEqual(first.read_text(), before)

    def test_pattern_path(self):
        """A pattern lands under patterns/, named by its key."""
        self.assertEqual(
            write_pattern(self.directory, pattern()),
            self.directory / PATTERNS_DIR / f"{KEY}.json",
        )

    def test_taken_key(self):
        """A second registration of one key is refused and shown the first, unchanged."""
        first = write_pattern(self.directory, pattern())
        before = first.read_text()
        with self.assertRaises(KeyTaken) as caught:
            write_pattern(self.directory, pattern(definition="Something else"))
        self.assertEqual(caught.exception.existing, before)
        self.assertEqual(first.read_text(), before)

    def test_taken_key_with_identical_content(self):
        """Registering the same pattern twice is still a taken key: the agent must reuse it."""
        write_pattern(self.directory, pattern())
        with self.assertRaises(KeyTaken):
            write_pattern(self.directory, pattern())

    def test_alias_path(self):
        """An alias lands under aliases/, named by the retired key."""
        write_pattern(self.directory, pattern())
        file = write_alias(self.directory, Alias("used-grep", KEY, MOMENT))
        self.assertEqual(file, self.directory / ALIASES_DIR / "used-grep.json")

    def test_alias_to_an_unregistered_key(self):
        """An alias must point at a key the ledger holds."""
        with self.assertRaisesRegex(Invalid, "not registered"):
            write_alias(self.directory, Alias("used-grep", KEY, MOMENT))

    def test_alias_to_an_alias(self):
        """An alias may point at a key that was itself retired, so merges can chain."""
        write_pattern(self.directory, pattern())
        write_alias(self.directory, Alias("used-grep", KEY, MOMENT))
        write_alias(self.directory, Alias("grep-habit", "used-grep", MOMENT))
        self.assertEqual(len(read(self.directory).aliases), 2)

    def test_alias_of_itself(self):
        """A key cannot be retired in favour of itself."""
        write_pattern(self.directory, pattern())
        with self.assertRaisesRegex(Invalid, "itself"):
            write_alias(self.directory, Alias(KEY, KEY, MOMENT))

    def test_taken_alias(self):
        """A key already retired cannot be retired again."""
        write_pattern(self.directory, pattern())
        write_alias(self.directory, Alias("used-grep", KEY, MOMENT))
        with self.assertRaises(KeyTaken):
            write_alias(self.directory, Alias("used-grep", KEY, MOMENT))

    def test_no_temporary_file_is_left(self):
        """A write leaves only the ledger file, so a reader never meets a partial one."""
        write_pattern(self.directory, pattern())
        self.assertEqual(
            [file.name for file in (self.directory / PATTERNS_DIR).iterdir()], [f"{KEY}.json"]
        )


class ReadTests(LedgerDirectoryTestCase):
    """Unit tests for ``read()``."""

    def test_missing_directory(self):
        """A ledger that does not exist yet is an empty one."""
        ledger = read(self.directory)
        self.assertEqual(
            (ledger.patterns, ledger.aliases, ledger.sessions, ledger.unreadable), ((),) * 4
        )

    def test_written_files_are_read(self):
        """Each kind of file written is read back."""
        write_pattern(self.directory, pattern())
        write_alias(self.directory, Alias("used-grep", KEY, MOMENT))
        write_session(self.directory, record(), TOKEN)
        ledger = read(self.directory)
        self.assertEqual(ledger.patterns, (pattern(),))
        self.assertEqual(ledger.aliases, (Alias("used-grep", KEY, MOMENT),))
        self.assertEqual(ledger.sessions, (record(),))

    def test_newer_format(self):
        """A file from a newer plugin is listed by its key and version, and never read."""
        (self.directory / PATTERNS_DIR).mkdir(parents=True)
        newer = {
            "format": FORMAT + 1,
            "key": "future-pattern",
            "shape": "unknown to this version",
        }
        (self.directory / PATTERNS_DIR / "future-pattern.json").write_text(json.dumps(newer))
        ledger = read(self.directory)
        self.assertEqual(ledger.patterns, ())
        self.assertEqual(
            ledger.unreadable, (Unreadable(PATTERNS_DIR, "future-pattern", FORMAT + 1),)
        )

    def test_file_that_is_not_json(self):
        """A damaged file is listed with no version, and the rest is still read."""
        write_pattern(self.directory, pattern())
        (self.directory / PATTERNS_DIR / "broken.json").write_text("{")
        ledger = read(self.directory)
        self.assertEqual(ledger.patterns, (pattern(),))
        self.assertEqual(ledger.unreadable, (Unreadable(PATTERNS_DIR, "broken", None),))

    def test_current_format_with_a_bad_field(self):
        """A file of this format that fails validation is listed, with its version."""
        (self.directory / ALIASES_DIR).mkdir(parents=True)
        (self.directory / ALIASES_DIR / "x.json").write_text(json.dumps({"format": FORMAT}))
        self.assertEqual(
            read(self.directory).unreadable, (Unreadable(ALIASES_DIR, "x", FORMAT),)
        )

    def test_other_files_are_ignored(self):
        """A file that is not *.json is neither read nor reported."""
        write_pattern(self.directory, pattern())
        (self.directory / PATTERNS_DIR / ".gitkeep").write_text("")
        (self.directory / PATTERNS_DIR / "notes.txt").write_text("not a ledger file")
        ledger = read(self.directory)
        self.assertEqual((len(ledger.patterns), ledger.unreadable), (1, ()))

    def test_one_name_in_two_directories(self):
        """A record held locally and also pushed counts once."""
        other = self.directory.parent / "pending"
        write_session(self.directory, record(), TOKEN)
        write_session(other, record(), TOKEN)
        self.assertEqual(len(read(self.directory, other).sessions), 1)

    def test_two_directories_are_merged(self):
        """Records under different names in two directories are all read."""
        other = self.directory.parent / "pending"
        write_session(self.directory, record(), TOKEN)
        write_session(other, record(), "ffffffff")
        self.assertEqual(len(read(self.directory, other).sessions), 2)


class FixtureLedgerTests(unittest.TestCase):
    """Regression tests: a ledger valid at format 1 stays readable in every later release.

    ADR 048 has the tool read every format it has released and never migrate a file, so
    this corpus is only ever added to. A change that stops it reading is a breaking change.
    """

    def setUp(self) -> None:
        self.ledger = read(FIXTURE)

    def test_everything_is_readable(self):
        """No file of the fixture is unreadable."""
        self.assertEqual(self.ledger.unreadable, ())

    def test_pattern(self):
        """The fixture's pattern reads with its key and definition."""
        (found,) = self.ledger.patterns
        self.assertEqual(
            (found.key, found.definition),
            (KEY, "The agent searched with grep where the instructions name rg"),
        )

    def test_alias(self):
        """The fixture's alias reads with both of its keys."""
        (found,) = self.ledger.aliases
        self.assertEqual((found.retired, found.replacement), ("used-grep", KEY))

    def test_sessions(self):
        """Both session records read, in the order of their file names."""
        self.assertEqual(
            [item.context.session_id for item in self.ledger.sessions],
            ["session-1", "session-2"],
        )
        self.assertEqual(
            self.ledger.sessions[0].recorded_at, datetime(2026, 12, 30, 9, tzinfo=UTC)
        )

    def test_file_names_match_their_records(self):
        """Each fixture file carries the name the tool would give it today."""
        names = sorted(file.name for file in (FIXTURE / SESSIONS_DIR).iterdir())
        expected = [
            session_file_name(item, f"0000000{number}")
            for number, item in enumerate(self.ledger.sessions, start=1)
        ]
        self.assertEqual(names, expected)


class GitTestCase(unittest.TestCase):
    """A bare repository with one commit on `main`, and Git kept from the user's own.

    `self.env` is the only environment any Git command here sees: the process's PATH, and
    the global and system configuration pointed at the null device, so a passing test
    proves the tool needs no identity. Only the fixture's own commits name one. The
    repository is addressed by a `file://` URL because Git ignores `--depth` for a path.
    """

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.env = {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "PATH": os.environ["PATH"],
        }
        self.bare = self.root / "ledger.git"
        self.git("init", "--bare", "--quiet", "-b", "main", str(self.bare), directory=self.root)
        self.work = self.root / "work"
        self.git("clone", "--quiet", str(self.bare), str(self.work), directory=self.root)
        self.commit_file("README.md", "ledger\n")
        self.state = self.root / "state"
        self.location = Location(
            KIND_GIT,
            None,
            self.bare.as_uri(),
            None,
            DEFAULT_REPOSITORY_PATH,
            SOURCE_ENVIRONMENT,
            self.state,
        )
        self.pending = pending_directory(self.location)
        self.ticks = 0.0

    def clock(self) -> float:
        """Return a time that advances one second on every reading."""
        self.ticks += 1.0
        return self.ticks

    def git(self, *arguments: str, directory: Path | None = None) -> str:
        """Run Git in `directory`, or the fixture's working clone, and return its output."""
        result = subprocess.run(
            ["git", *arguments],
            capture_output=True,
            check=True,
            cwd=directory or self.work,
            env=self.env,
            text=True,
            timeout=60,
        )
        return result.stdout.strip()

    def commit_file(self, name: str, text: str) -> None:
        """Commit one file from the fixture's working clone and push it."""
        file = self.work / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        # The fixture may force a file in: an ignore-everything .gitignore ignores itself.
        self.git("add", "--force", "--", name)
        self.git(
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=fixture@localhost",
            "commit",
            "--quiet",
            "-m",
            f"Add {name}",
        )
        self.git("push", "--quiet", "origin", "HEAD")

    def remote_files(self, branch: str = "main") -> list[str]:
        """Return every path the bare repository holds on `branch`."""
        listing = self.git("ls-tree", "-r", "--name-only", branch, directory=self.bare)
        return listing.splitlines()

    def reject_pushes(self) -> None:
        """Make the bare repository refuse every push from now on."""
        hook = self.bare / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)

    def register(self, item: Pattern | None = None) -> store.Synced:
        """Register a pattern through a sync."""
        item = item or pattern()
        return sync_write(self.location, lambda d: write_pattern(d, item), self.env, self.clock)


class SyncWriteTests(GitTestCase):
    """Integration tests for ``sync_write()``."""

    def test_file_reaches_the_repository(self):
        """A registered pattern is committed under the ledger's path and pushed."""
        self.register()
        self.assertIn(
            f"{DEFAULT_REPOSITORY_PATH}/{PATTERNS_DIR}/{KEY}.json", self.remote_files()
        )

    def test_commit_holds_only_the_ledger_file(self):
        """The commit carries the one ledger file and the fixed message."""
        self.register()
        self.assertEqual(
            self.git("log", "-1", "--format=%s", "main", directory=self.bare), COMMIT_MESSAGE
        )
        changed = self.git("show", "--name-only", "--format=", "main", directory=self.bare)
        self.assertEqual(changed, f"{DEFAULT_REPOSITORY_PATH}/{PATTERNS_DIR}/{KEY}.json")

    def test_returned_ledger_holds_the_write(self):
        """What comes back is the ledger as it stands after the write."""
        self.assertEqual(self.register().ledger.patterns, (pattern(),))

    def test_seconds_come_from_the_clock(self):
        """The time a sync took is the difference between two readings of the clock."""
        self.assertEqual(self.register().seconds, 1.0)

    def test_taken_key(self):
        """A key already in the repository is refused, whoever registered it."""
        self.register()
        with self.assertRaises(KeyTaken):
            self.register(pattern(definition="Something else"))

    def test_clone_is_shallow(self):
        """The clone made for a sync holds one commit of history, however long the ledger's."""
        seen: list[str] = []

        def write(directory: Path) -> Path:
            seen.append(
                self.git("rev-parse", "--is-shallow-repository", directory=directory.parent)
            )
            return write_pattern(directory, pattern())

        self.commit_file("second.md", "a second commit\n")
        sync_write(self.location, write, self.env, self.clock)
        self.assertEqual(seen, ["true"])

    def test_clone_is_deleted(self):
        """No clone outlives the sync that made it."""
        seen: list[Path] = []

        def write(directory: Path) -> Path:
            seen.append(directory.parent)
            return write_pattern(directory, pattern())

        sync_write(self.location, write, self.env, self.clock)
        self.assertFalse(seen[0].exists())

    def test_named_branch(self):
        """A named branch is the one cloned and pushed to."""
        self.git("push", "--quiet", "origin", "HEAD:refs/heads/ledger")
        location = Location(
            KIND_GIT,
            None,
            self.bare.as_uri(),
            "ledger",
            DEFAULT_REPOSITORY_PATH,
            SOURCE_ENVIRONMENT,
            self.state,
        )
        sync_write(location, lambda d: write_pattern(d, pattern()), self.env, self.clock)
        self.assertIn(
            f"{DEFAULT_REPOSITORY_PATH}/{PATTERNS_DIR}/{KEY}.json", self.remote_files("ledger")
        )
        self.assertNotIn(
            f"{DEFAULT_REPOSITORY_PATH}/{PATTERNS_DIR}/{KEY}.json", self.remote_files("main")
        )

    def test_ignored_file_is_refused(self):
        """Where the repository ignores the ledger, nothing is forced past the rule."""
        self.commit_file(".gitignore", "*\n")
        with self.assertRaises(Ignored) as caught:
            self.register()
        self.assertIn(".gitignore", caught.exception.rule)
        self.assertEqual(self.remote_files(), [".gitignore", "README.md"])

    def test_allowlisted_ledger_is_written(self):
        """An ignore-everything repository that allowlists the ledger takes the write."""
        self.commit_file(
            ".gitignore", f"*\n!{DEFAULT_REPOSITORY_PATH}/\n!{DEFAULT_REPOSITORY_PATH}/**\n"
        )
        self.register()
        self.assertIn(
            f"{DEFAULT_REPOSITORY_PATH}/{PATTERNS_DIR}/{KEY}.json", self.remote_files()
        )

    def test_rejected_push(self):
        """A push refused every time is retried from a new clone, then reported."""
        self.reject_pushes()
        attempts: list[Path] = []

        def write(directory: Path) -> Path:
            attempts.append(directory)
            return write_pattern(directory, pattern())

        with self.assertRaises(NotPushed):
            sync_write(self.location, write, self.env, self.clock)
        self.assertEqual(len(attempts), PUSH_ATTEMPTS)
        self.assertEqual(len(set(attempts)), PUSH_ATTEMPTS)

    def test_inherited_git_dir_is_not_used(self):
        """A GIT_DIR in the environment never turns the sync on another repository."""
        other = self.root / "other"
        self.git("clone", "--quiet", str(self.bare), str(other), directory=self.root)
        before = self.git("rev-parse", "HEAD", directory=other)
        env = {**self.env, "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
        sync_write(self.location, lambda d: write_pattern(d, pattern()), env, self.clock)
        self.assertIn(
            f"{DEFAULT_REPOSITORY_PATH}/{PATTERNS_DIR}/{KEY}.json", self.remote_files()
        )
        self.assertEqual(self.git("rev-parse", "HEAD", directory=other), before)
        self.assertEqual(self.git("status", "--porcelain", directory=other), "")

    def test_git_env(self):
        """The variables that name a repository are removed, and Git never prompts."""
        cleaned = git_env(
            {
                "GIT_DIR": "x",
                "GIT_INDEX_FILE": "y",
                "GIT_WORK_TREE": "z",
                "GIT_COMMON_DIR": "w",
                "PATH": "/bin",
            }
        )
        self.assertEqual(cleaned, {"GIT_TERMINAL_PROMPT": "0", "PATH": "/bin"})


class SyncReadTests(GitTestCase):
    """Integration tests for ``sync_read()``."""

    def test_reads_what_was_pushed(self):
        """A read returns what an earlier write pushed."""
        self.register()
        synced = sync_read(self.location, self.pending, self.env, self.clock)
        self.assertEqual((synced.ledger.patterns, synced.delivered), ((pattern(),), ()))

    def test_empty_ledger(self):
        """A repository with no ledger directory yet is an empty ledger."""
        self.assertEqual(
            sync_read(self.location, self.pending, self.env, self.clock).ledger.sessions, ()
        )

    def test_pending_file_is_delivered(self):
        """A held record is pushed by the next read and removed from the pending directory."""
        held = write_session(self.pending, record(), TOKEN)
        synced = sync_read(self.location, self.pending, self.env, self.clock)
        self.assertEqual(synced.delivered, (held.name,))
        self.assertFalse(held.exists())
        self.assertIn(
            f"{DEFAULT_REPOSITORY_PATH}/{SESSIONS_DIR}/{held.name}", self.remote_files()
        )
        self.assertEqual(synced.ledger.sessions, (record(),))

    def test_pending_file_already_pushed(self):
        """A held record the repository already has is dropped, and counted once."""
        sync_write(
            self.location, lambda d: write_session(d, record(), TOKEN), self.env, self.clock
        )
        held = write_session(self.pending, record(), TOKEN)
        synced = sync_read(self.location, self.pending, self.env, self.clock)
        self.assertFalse(held.exists())
        self.assertEqual((synced.delivered, len(synced.ledger.sessions)), ((), 1))

    def test_pending_file_that_cannot_be_pushed(self):
        """A held record stays held when the push fails, and is still counted."""
        self.reject_pushes()
        held = write_session(self.pending, record(), TOKEN)
        synced = sync_read(self.location, self.pending, self.env, self.clock)
        self.assertTrue(held.exists())
        self.assertEqual((synced.delivered, synced.ledger.sessions), ((), (record(),)))

    def test_ignored_pending_file(self):
        """A held record the repository ignores is refused, and stays held."""
        self.commit_file(".gitignore", "*\n")
        held = write_session(self.pending, record(), TOKEN)
        with self.assertRaises(Ignored):
            sync_read(self.location, self.pending, self.env, self.clock)
        self.assertTrue(held.exists())

    def test_no_pending_directory(self):
        """Without a pending directory the clone alone is read."""
        self.register()
        self.assertEqual(
            sync_read(self.location, None, self.env, self.clock).ledger.patterns, (pattern(),)
        )


class UnreachableTests(GitTestCase):
    """Integration tests: a ledger repository that cannot be used."""

    def location_at(self, repository: str, branch: str | None = None) -> Location:
        """Return a Git location for `repository`."""
        return Location(
            KIND_GIT,
            None,
            repository,
            branch,
            DEFAULT_REPOSITORY_PATH,
            SOURCE_ENVIRONMENT,
            self.state,
        )

    def assert_unreachable(self, location: Location) -> None:
        """Assert both kinds of sync report the repository as unreachable."""
        with self.assertRaises(NoLedger) as caught:
            sync_read(location, None, self.env, self.clock)
        self.assertEqual(caught.exception.reason, REASON_UNREACHABLE)
        with self.assertRaises(NoLedger):
            sync_write(location, lambda d: write_pattern(d, pattern()), self.env, self.clock)

    def test_missing_repository(self):
        """A repository that does not exist is unreachable."""
        self.assert_unreachable(self.location_at((self.root / "absent.git").as_uri()))

    def test_missing_branch(self):
        """A named branch the repository lacks is unreachable, not created."""
        self.assert_unreachable(self.location_at(self.bare.as_uri(), "absent"))

    def test_repository_with_no_commits(self):
        """An empty repository clones cleanly and is still refused: nothing to push onto."""
        empty = self.root / "empty.git"
        self.git("init", "--bare", "--quiet", "-b", "main", str(empty), directory=self.root)
        self.assert_unreachable(self.location_at(empty.as_uri()))


if __name__ == "__main__":
    unittest.main()
