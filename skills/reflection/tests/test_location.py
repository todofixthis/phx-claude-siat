"""Tests for `location.py`: the user-data home, cloud detection and the configured ledger.

The subject takes its environment as an argument and reads no working directory, so no
test here changes the working directory or the process environment (ADR 027). Each test
passes a mapping, and a temporary directory stands in for `HOME`.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from location import (
    CONFIG_FILE,
    DEFAULT_LEDGER_DIRECTORY,
    DEFAULT_REPOSITORY_PATH,
    ENV_BRANCH,
    ENV_CLOUD,
    ENV_DIRECTORY,
    ENV_PATH,
    ENV_REPOSITORY,
    FORMAT,
    KIND_DIRECTORY,
    KIND_GIT,
    PENDING_DIRECTORY,
    REASON_CLOUD_DEFAULT,
    REASON_NEWER_CONFIG,
    REASON_NO_HOME,
    SOURCE_CONFIGURATION,
    SOURCE_DEFAULT,
    SOURCE_ENVIRONMENT,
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

SYNC_SH = Path(__file__).resolve().parents[2] / "writing-adrs" / "sync.sh"
REPOSITORY = "https://example.invalid/acme/ledger.git"


class UserDataHomeTests(unittest.TestCase):
    """Unit tests for ``user_data_home()``."""

    def test_absolute_xdg(self):
        """An absolute XDG_DATA_HOME gives the home beneath it."""
        self.assertEqual(user_data_home({"XDG_DATA_HOME": "/x", "HOME": "/h"}), Path("/x/phx"))

    def test_relative_xdg_is_ignored(self):
        """A relative XDG_DATA_HOME is invalid, so HOME decides."""
        self.assertEqual(
            user_data_home({"XDG_DATA_HOME": "rel", "HOME": "/h"}), Path("/h/.local/share/phx")
        )

    def test_no_home(self):
        """With neither variable there is no home, and no fallback to a temporary directory."""
        self.assertIsNone(user_data_home({}))

    def test_empty_home(self):
        """An empty HOME gives no home, as sync.sh treats one."""
        self.assertIsNone(user_data_home({"HOME": ""}))

    def test_relative_home(self):
        """A relative HOME gives no home, since it would move with the working directory."""
        self.assertIsNone(user_data_home({"HOME": "rel"}))


class SyncShAgreementTests(unittest.TestCase):
    """Integration tests: the home is the directory sync.sh gives OpenCode and Pi.

    ADR 049 has the path spelled in sync.sh and in this tool, and this is the test that
    fails when the two differ.
    """

    def printed(self, case: dict[str, str]) -> str:
        """Return what sync.sh prints as the data directory under `case` on OpenCode."""
        env = {"PATH": os.environ["PATH"], "OPENCODE": "1", **case}
        result = subprocess.run(
            ["sh", str(SYNC_SH), "--data-dir"],
            capture_output=True,
            check=True,
            env=env,
            text=True,
            timeout=30,
        )
        return result.stdout.strip()

    def test_absolute_xdg(self):
        """Both honour an absolute XDG_DATA_HOME."""
        case = {"XDG_DATA_HOME": "/x", "HOME": "/h"}
        self.assertEqual(Path(self.printed(case)), user_data_home(case))

    def test_relative_xdg(self):
        """Both ignore a relative XDG_DATA_HOME and fall back to HOME."""
        case = {"XDG_DATA_HOME": "rel", "HOME": "/h"}
        self.assertEqual(Path(self.printed(case)), user_data_home(case))

    def test_home_alone(self):
        """Both derive the home from HOME where XDG_DATA_HOME is unset."""
        case = {"HOME": "/h"}
        self.assertEqual(Path(self.printed(case)), user_data_home(case))

    def test_empty_home(self):
        """Neither resolves a directory from an empty HOME."""
        case = {"HOME": ""}
        self.assertEqual(self.printed(case), "")
        self.assertIsNone(user_data_home(case))


class HomeTestCase(unittest.TestCase):
    """A temporary directory standing in for HOME, with the state directory beneath it."""

    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.env = {"HOME": str(self.home)}
        self.state = self.home / ".local" / "share" / "phx" / USER_DATA_DIRECTORY

    def git_location(self, branch: str | None = None) -> Location:
        """Return a Git location under this home, as config.json would give it."""
        return Location(
            KIND_GIT,
            None,
            REPOSITORY,
            branch,
            DEFAULT_REPOSITORY_PATH,
            SOURCE_CONFIGURATION,
            self.state,
        )


class ResolveTests(HomeTestCase):
    """Unit tests for ``resolve()``: which source wins."""

    def test_default(self):
        """With nothing set, the ledger is the default directory under the home."""
        location = resolve(self.env)
        self.assertEqual(location.kind, KIND_DIRECTORY)
        self.assertEqual(location.directory, self.state / DEFAULT_LEDGER_DIRECTORY)
        self.assertEqual(location.source, SOURCE_DEFAULT)
        self.assertEqual(location.state, self.state)

    def test_environment_directory(self):
        """An absolute directory in the environment is the ledger."""
        location = resolve({**self.env, ENV_DIRECTORY: "/abs/ledger"})
        self.assertEqual(location.directory, Path("/abs/ledger"))
        self.assertEqual(location.source, SOURCE_ENVIRONMENT)

    def test_relative_environment_directory(self):
        """A relative directory is refused as a fault of the variable, not of the file."""
        with self.assertRaises(BadConfiguration) as caught:
            resolve({**self.env, ENV_DIRECTORY: "rel"})
        self.assertFalse(caught.exception.from_file)

    def test_environment_repository_alone(self):
        """A repository alone means its default branch and the default path."""
        location = resolve({**self.env, ENV_REPOSITORY: REPOSITORY})
        self.assertEqual(location.kind, KIND_GIT)
        self.assertEqual(location.repository, REPOSITORY)
        self.assertIsNone(location.branch)
        self.assertEqual(location.path, DEFAULT_REPOSITORY_PATH)

    def test_environment_repository_with_branch_and_path(self):
        """A named branch and path are both carried."""
        location = resolve(
            {**self.env, ENV_REPOSITORY: REPOSITORY, ENV_BRANCH: "ledger", ENV_PATH: "a/b"}
        )
        self.assertEqual((location.branch, location.path), ("ledger", "a/b"))

    def test_directory_and_repository_together(self):
        """Naming both kinds of ledger is refused, since neither can win."""
        with self.assertRaises(BadConfiguration):
            resolve({**self.env, ENV_DIRECTORY: "/abs", ENV_REPOSITORY: REPOSITORY})

    def test_path_that_leaves_the_clone(self):
        """A path with a parent component, an absolute one or an empty one is refused."""
        for path in ("../x", "a/../../x", "/abs", ""):
            with self.subTest(path=path), self.assertRaises(BadConfiguration):
                resolve({**self.env, ENV_REPOSITORY: REPOSITORY, ENV_PATH: path})

    def test_configuration(self):
        """With no variable, config.json decides."""
        write_config(self.state, self.git_location("ledger"))
        self.assertEqual(resolve(self.env), self.git_location("ledger"))

    def test_environment_beats_configuration(self):
        """A variable wins over config.json, since a fresh container has only variables."""
        write_config(self.state, self.git_location())
        location = resolve({**self.env, ENV_DIRECTORY: "/abs/ledger"})
        self.assertEqual(location.source, SOURCE_ENVIRONMENT)

    def test_newer_configuration(self):
        """A config.json from a newer plugin stops the tool: this side is the older one."""
        self.state.mkdir(parents=True)
        (self.state / CONFIG_FILE).write_text(json.dumps({"format": FORMAT + 1}))
        with self.assertRaises(NoLedger) as caught:
            resolve(self.env)
        self.assertEqual(caught.exception.reason, REASON_NEWER_CONFIG)

    def test_configuration_that_is_not_json(self):
        """A damaged config.json is a fault of the file."""
        self.state.mkdir(parents=True)
        (self.state / CONFIG_FILE).write_text("{")
        with self.assertRaises(BadConfiguration) as caught:
            resolve(self.env)
        self.assertTrue(caught.exception.from_file)

    def test_configuration_without_a_format(self):
        """A config.json with no format version cannot be trusted to mean anything."""
        self.state.mkdir(parents=True)
        (self.state / CONFIG_FILE).write_text(json.dumps({"kind": KIND_DIRECTORY}))
        with self.assertRaises(BadConfiguration) as caught:
            resolve(self.env)
        self.assertTrue(caught.exception.from_file)

    def test_no_home_and_nothing_set(self):
        """With no home and no variable there is no ledger at all."""
        with self.assertRaises(NoLedger) as caught:
            resolve({})
        self.assertEqual(caught.exception.reason, REASON_NO_HOME)

    def test_no_home_with_a_directory(self):
        """A named directory works without a home, and there is then no state directory."""
        location = resolve({ENV_DIRECTORY: "/abs/ledger"})
        self.assertEqual(location.directory, Path("/abs/ledger"))
        self.assertIsNone(location.state)


class ResolveCloudTests(HomeTestCase):
    """Unit tests for ``resolve()`` in a cloud session."""

    def setUp(self) -> None:
        super().setUp()
        self.env[ENV_CLOUD] = "true"

    def test_default_is_refused(self):
        """The default directory would be deleted with the container, so nothing is used."""
        with self.assertRaises(NoLedger) as caught:
            resolve(self.env)
        self.assertEqual(caught.exception.reason, REASON_CLOUD_DEFAULT)

    def test_named_directory_is_refused(self):
        """A named directory is deleted with the container too."""
        with self.assertRaises(NoLedger) as caught:
            resolve({**self.env, ENV_DIRECTORY: "/abs/ledger"})
        self.assertEqual(caught.exception.reason, REASON_CLOUD_DEFAULT)

    def test_repository_is_used(self):
        """A Git location outlives the container."""
        self.assertEqual(resolve({**self.env, ENV_REPOSITORY: REPOSITORY}).kind, KIND_GIT)

    def test_is_cloud_reads_one_value(self):
        """Only the value the harness sets counts as a cloud session."""
        self.assertTrue(is_cloud({ENV_CLOUD: "true"}))
        self.assertFalse(is_cloud({ENV_CLOUD: "false"}))
        self.assertFalse(is_cloud({}))


class WriteConfigTests(HomeTestCase):
    """Unit tests for ``write_config()``."""

    def test_writes_the_format_and_fields(self):
        """The file is JSON carrying the format version and the location's fields."""
        file = write_config(self.state, self.git_location("ledger"))
        self.assertEqual(
            json.loads(file.read_text()),
            {
                "branch": "ledger",
                "format": FORMAT,
                "kind": KIND_GIT,
                "path": DEFAULT_REPOSITORY_PATH,
                "repository": REPOSITORY,
            },
        )

    def test_replaces_an_earlier_file(self):
        """A second write replaces the first and leaves no temporary file behind."""
        write_config(self.state, self.git_location())
        directory = Location(
            KIND_DIRECTORY,
            Path("/abs/ledger"),
            None,
            None,
            None,
            SOURCE_CONFIGURATION,
            self.state,
        )
        write_config(self.state, directory)
        self.assertEqual(resolve(self.env), directory)
        self.assertEqual([path.name for path in self.state.iterdir()], [CONFIG_FILE])

    def test_none_removes_the_file(self):
        """Passing no location removes the file, which restores the default."""
        write_config(self.state, self.git_location())
        write_config(self.state, None)
        self.assertEqual(resolve(self.env).source, SOURCE_DEFAULT)


class PendingDirectoryTests(HomeTestCase):
    """Unit tests for ``pending_directory()``."""

    def test_git_location(self):
        """A Git location's held records sit under a directory keyed to it."""
        directory = pending_directory(self.git_location())
        self.assertEqual(directory.parent, self.state / PENDING_DIRECTORY)
        self.assertRegex(directory.name, r"^[0-9a-f]{12}$")

    def test_branch_changes_the_key(self):
        """Two locations differing only in branch never share held records."""
        self.assertNotEqual(
            pending_directory(self.git_location()),
            pending_directory(self.git_location("ledger")),
        )

    def test_directory_location_has_none(self):
        """A plain directory is written in place, so nothing is ever held for it."""
        location = Location(
            KIND_DIRECTORY, Path("/abs"), None, None, None, SOURCE_ENVIRONMENT, self.state
        )
        self.assertIsNone(pending_directory(location))

    def test_no_state_has_none(self):
        """Without a home there is nowhere to hold a record."""
        location = Location(
            KIND_GIT, None, REPOSITORY, None, DEFAULT_REPOSITORY_PATH, SOURCE_ENVIRONMENT, None
        )
        self.assertIsNone(pending_directory(location))


if __name__ == "__main__":
    unittest.main()
