"""Tests for the OpenCode smoke test's own logic, with no OpenCode needed.

The script acts on the tree it ships in (ADR 027), so its entry points require a root, and
no test here chdirs except to show that the anchor ignores it.
"""

import contextlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.ci import smoke_opencode as so


def skill(name: str, **overrides) -> dict:
    """A skill as OpenCode lists it, with any field overridden."""
    return {"content": "Body", "description": "Use it.", "id": name, "name": name} | overrides


class CompareTests(unittest.TestCase):
    """Unit tests for ``compare()``."""

    EXPECTED = frozenset({"one", "two"})

    def setUp(self) -> None:
        self.native = {name: skill(name) for name in self.EXPECTED}
        self.plugin = {name: skill(name) for name in self.EXPECTED}

    def compare(self) -> list:
        """Compare the two sets of skills."""
        return so.compare(set(self.EXPECTED), self.native, self.plugin)

    def test_accepts_skills_that_match(self):
        """The fixture the other tests break is itself accepted."""
        self.assertEqual(self.compare(), [])

    def test_ignores_where_a_skill_was_installed(self):
        """The two are read from different directories, so their paths always differ."""
        self.plugin["one"]["path"] = "/elsewhere/SKILL.md"
        self.assertEqual(self.compare(), [])

    def test_reports_each_field_that_differs(self):
        """Every compared field counts, one that only one side has included."""
        for field in so.COMPARED_FIELDS:
            with self.subTest(field=field):
                self.setUp()
                self.plugin["one"][field] = "other"
                (problem,) = self.compare()
                self.assertIn(f"one has {field} 'other'", problem)

    def test_reports_every_missing_skill_and_which_side_lacks_it(self):
        """A skill neither comparison can see must never pass as a match."""
        del self.plugin["one"]
        del self.native["two"]
        self.assertEqual(
            self.compare(),
            ["the plugin did not load one", "OpenCode's own loader did not load two"],
        )


class MisplacedTests(unittest.TestCase):
    """Unit tests for ``misplaced()``."""

    def test_reports_only_the_skills_loaded_from_elsewhere(self):
        """A copy on the machine must not pass for the one the plugin installed."""
        skills = {
            "one": skill("one", path="/cache/npm/phx/skills/one/SKILL.md"),
            "three": skill("three", path="/home/me/skills/three/SKILL.md"),
            "two": skill("two", path="/cache-of-mine/skills/two/SKILL.md"),
        }
        problems = so.misplaced(skills, Path("/cache"))
        self.assertEqual([p.split()[0] for p in problems], ["three", "two"])


class IsolatedEnvTests(unittest.TestCase):
    """Unit tests for ``isolated_env()``."""

    def test_drops_the_callers_own_configuration(self):
        """A session running this from inside OpenCode must not lend it a profile."""
        inherited = {"OPENCODE_CONFIG_DIR": "/mine", "HOME": "/mine", "PATH": "/bin"}
        inherited["XDG_RUNTIME_DIR"] = "/mine"
        with patch.dict(os.environ, inherited, clear=True):
            env = so.isolated_env(Path("/scratch"))
        self.assertEqual(env["PATH"], "/bin")
        self.assertNotIn("/mine", env.values())
        self.assertEqual(env["XDG_CONFIG_HOME"], "/scratch/config")


class RepoRootTests(unittest.TestCase):
    """Unit tests for ``REPO_ROOT``."""

    def test_ignores_the_working_directory(self):
        """A moved working directory cannot redirect the anchor."""
        with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):
            self.assertTrue(so.REPO_ROOT.is_absolute())
            self.assertFalse(so.REPO_ROOT.is_relative_to(Path(directory).resolve()))

    def test_reaches_this_repository(self):
        """The anchor names the directory that holds the skills."""
        self.assertTrue((so.REPO_ROOT / so.PUBLISHED_SKILL_ROOT).is_dir())
