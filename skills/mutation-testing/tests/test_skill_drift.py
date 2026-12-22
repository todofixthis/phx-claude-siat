"""Drift tests: what SKILL.md and mutate.py both encode must be one thing.

The verdict words the tool prints, the limits it applies, and the exit codes a scripted
run keys on. Each is a fact the agent acts on, so a skill that names a stale one sends it
the wrong way with nothing to say so.
"""

import re
import shlex
import unittest
from pathlib import Path

import mutate

SKILL_FILE = Path(mutate.__file__).resolve().parent / "SKILL.md"
MUTATE_FILE = Path(mutate.__file__).resolve()


# `restore` as a Git subcommand, after any `-C <directory>`, `--literal-pathspecs` or
# `--no-pager`.
RE_GIT_RESTORE = re.compile(
    r"\bgit(?:\s+-C\s+\S+|\s+--literal-pathspecs|\s+--no-pager)*\s+restore\b"
)

# The one sentence in SKILL.md that names the plain restore, to forbid it.
PLAIN_RESTORE_BAN = "Never use a plain `git restore <file>`"


def skill_text() -> str:
    """Return SKILL.md's text."""
    return SKILL_FILE.read_text(encoding="utf-8")


def prerequisites() -> str:
    """Return the section of SKILL.md that says what the tool needs."""
    return skill_text().partition("## When to use it")[2].partition("\n## ")[0]


def exit_code_line(code: int) -> re.Pattern:
    """Return a pattern for the bullet that documents exit code `code`."""
    return re.compile(rf"^- `{code}`", re.MULTILINE)


class SkillFileTests(unittest.TestCase):
    """Unit tests for the anchor the assertions below read SKILL.md from."""

    def test_finds_the_skill_beside_the_tool(self):
        """SKILL.md sits beside mutate.py, or every assertion below fails for the wrong reason."""
        self.assertTrue(SKILL_FILE.is_file(), SKILL_FILE)


class VerdictTests(unittest.TestCase):
    """The skill names every verdict word the tool prints."""

    def test_names_caught(self):
        """SKILL.md names the CAUGHT verdict."""
        self.assertIn(mutate.VERDICT_CAUGHT, skill_text())

    def test_names_invalid(self):
        """SKILL.md names the INVALID verdict."""
        self.assertIn(mutate.VERDICT_INVALID, skill_text())

    def test_names_missed(self):
        """SKILL.md names the MISSED verdict."""
        self.assertIn(mutate.VERDICT_MISSED, skill_text())

    def test_names_unknown(self):
        """SKILL.md names the UNKNOWN verdict."""
        self.assertIn(mutate.VERDICT_UNKNOWN, skill_text())


class PrerequisiteTests(unittest.TestCase):
    """The skill asks for what the tool checks, and for nothing it no longer needs."""

    def test_names_write_access_to_the_directory(self):
        """SKILL.md asks for write access to the file's directory, which the tool refuses
        a run without."""
        self.assertIn("directory that holds it", prerequisites())

    def test_names_no_ownership(self):
        """SKILL.md asks for no ownership of the file, which the tool no longer checks."""
        self.assertNotRegex(prerequisites(), r"\bown(?:s|ed|er)?\b")


class LimitTests(unittest.TestCase):
    """The skill states the limits the tool applies."""

    def test_states_the_timeout(self):
        """SKILL.md states the per-run timeout in seconds."""
        self.assertIn(f"{mutate.DEFAULT_TIMEOUT_SECONDS:g} seconds", skill_text())

    def test_states_the_time_to_allow_for_one_invocation(self):
        """SKILL.md states the one figure to allow for a run of the tool, wherever it gives one."""
        text = skill_text()
        allowances = re.findall(r"allow (\d+) seconds", text)
        self.assertEqual(
            (len(allowances) >= 2, set(allowances)),
            (True, {str(mutate.INVOCATION_ALLOWANCE_SECONDS)}),
        )

    def test_states_the_exit_code_of_a_wrapped_kill(self):
        """SKILL.md states the exit code a wrapper reports for a suite stopped by `SIGKILL`."""
        self.assertIn(f"exited {mutate.WRAPPED_SIGKILL_EXIT}", skill_text())

    def test_states_the_wait_for_a_run_in_minutes(self):
        """SKILL.md bounds the wait for a listed run by the time one run of the tool can take."""
        self.assertIn(
            f"after {mutate.INVOCATION_ALLOWANCE_SECONDS // 60} minutes", skill_text()
        )

    def test_states_the_exit_code_of_a_wrapped_cpu_signal(self):
        """SKILL.md states the exit code a wrapper reports for a suite stopped by `SIGXCPU`."""
        self.assertIn(f"or {mutate.WRAPPED_SIGXCPU_EXIT}", skill_text())

    def test_states_the_memory_cap(self):
        """SKILL.md states the address-space cap in GiB."""
        self.assertIn(f"{mutate.MEMORY_LIMIT_BYTES // 2**30} GiB", skill_text())

    def test_states_the_python_floor(self):
        """SKILL.md states the oldest Python the tool runs on, as the floor it is."""
        floor = ".".join(map(str, mutate.MINIMUM_PYTHON))
        self.assertIn(f"{floor} or newer", skill_text())

    def test_states_the_cpu_cap(self):
        """SKILL.md states the CPU time at which an orphaned suite stops by itself."""
        self.assertIn(f"{mutate.CPU_LIMIT_SECONDS} seconds of CPU time", skill_text())

    def test_states_how_much_output_it_shows(self):
        """SKILL.md states how many lines of the test command's output the tool shows."""
        self.assertIn(f"last {mutate.OUTPUT_TAIL_LINES} lines", skill_text())

    def test_states_the_byte_bound_on_the_output(self):
        """SKILL.md states the most of the test command's output the tool shows, in bytes."""
        self.assertIn(f"{mutate.OUTPUT_TAIL_BYTES} bytes", skill_text())

    def test_says_where_the_memory_cap_does_not_apply(self):
        """The paragraph of SKILL.md that first states the address-space cap says macOS runs
        without it, since the tool drops the cap where the system rejects it."""
        cap = f"{mutate.MEMORY_LIMIT_BYTES // 2**30} GiB"
        stating = [part for part in re.split(r"\n\s*\n", skill_text()) if cap in part]
        self.assertIn("macOS", stating[0] if stating else "")

    def test_names_each_handled_cache(self):
        """SKILL.md names every cache the tool keeps from running stale."""
        for cache in mutate.HANDLED_CACHES:
            with self.subTest(cache=cache):
                self.assertIn(cache, skill_text())


class RecoveryTests(unittest.TestCase):
    """The skill recovers a run that did not finish the way the tool does: from the ref."""

    def test_names_the_ref_prefix(self):
        """SKILL.md names the namespace the tool keeps its snapshot refs in."""
        self.assertIn(mutate.REF_PREFIX, skill_text())

    def test_shows_the_three_recovery_commands_in_order(self):
        """The commands the tool prints to put a file back appear in SKILL.md in the tool's
        own words, with shell quoting removed, and in the tool's order."""
        commands = [
            " ".join(shlex.split(line))
            for line in mutate.recovery_commands(
                Path("<top>"), mutate.REF_PREFIX + "<id>", "<path>"
            ).splitlines()
        ]
        text = skill_text()
        positions = [text.find(command) for command in commands]
        self.assertEqual(
            (len(commands), -1 in positions, positions == sorted(positions)),
            (3, False, True),
            commands,
        )

    def test_never_prescribes_a_plain_git_restore(self):
        """No line of SKILL.md uses `restore` as a Git subcommand without `--source=`, which
        restores from the index and discards an unstaged check. The one sentence that
        forbids the plain form is exempt, and must be there."""
        text = skill_text()
        self.assertEqual(text.count(PLAIN_RESTORE_BAN), 1)
        bare = [
            line
            for line in text.replace(PLAIN_RESTORE_BAN, "").splitlines()
            if RE_GIT_RESTORE.search(line) and "--source=" not in line
        ]
        self.assertEqual(bare, [])

    def test_names_no_state_directory(self):
        """SKILL.md names none of the state directory or recovery flags the tool no longer
        has."""
        for stale in ("XDG_STATE_HOME", ".local/state", "--restore", "--discard"):
            with self.subTest(stale=stale):
                self.assertNotIn(stale, skill_text())

    def test_says_a_recovery_changes_the_owner(self):
        """SKILL.md says that the restore, which replaces the file, changes who owns it."""
        self.assertIn(
            "A file that another user owned is then owned by the user who ran the command.",
            " ".join(skill_text().split()),
        )

    def test_says_a_sticky_directory_stops_a_recovery(self):
        """SKILL.md sends the reader to the user where the restore cannot replace the file."""
        self.assertIn(
            "Where the file belongs to another user and its directory has the sticky bit set, "
            "that command cannot replace the file: ask the user.",
            " ".join(skill_text().split()),
        )

    def test_gives_no_bytecode_clean_up_command(self):
        """SKILL.md has no command on a path under `__pycache__`: the mutated file's stamp is
        the time it was written, so a later recovery leaves nothing to delete."""
        self.assertNotIn("__pycache__/", skill_text())


class ExitCodeTests(unittest.TestCase):
    """The skill documents every exit code on a bullet of its own."""

    def test_documents_caught(self):
        """A bullet documents the exit code for CAUGHT."""
        self.assertRegex(skill_text(), exit_code_line(mutate.EXIT_CAUGHT))

    def test_documents_not_caught(self):
        """A bullet documents the exit code for MISSED, INVALID and UNKNOWN."""
        self.assertRegex(skill_text(), exit_code_line(mutate.EXIT_NOT_CAUGHT))

    def test_documents_refused(self):
        """A bullet documents the exit code for a refusal."""
        self.assertRegex(skill_text(), exit_code_line(mutate.EXIT_REFUSED))

    def test_documents_not_restored(self):
        """A bullet documents the exit code for a run that could not put things back."""
        self.assertRegex(skill_text(), exit_code_line(mutate.EXIT_NOT_RESTORED))


class ToolSourceTests(unittest.TestCase):
    """The tool's own text sends the reader to a restore from the snapshot, never a bare one."""

    def lines(self) -> list[str]:
        """Return the lines of mutate.py."""
        return MUTATE_FILE.read_text(encoding="utf-8").splitlines()

    def test_every_restore_names_the_snapshot(self):
        """A line holding `restore --` also holds `--source=`: a restore without a source
        takes the index, and discards an unstaged check."""
        bare = [
            line for line in self.lines() if "restore --" in line and "--source=" not in line
        ]
        self.assertEqual(bare, [])

    def test_never_prescribes_a_bare_git_restore(self):
        """No line holds `git restore` followed by anything but a backtick or a full stop."""
        bare = [line for line in self.lines() if re.search(r"git restore[^`.]", line)]
        self.assertEqual(bare, [])
