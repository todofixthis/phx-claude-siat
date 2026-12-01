"""Tests for mutate.py.

`unittest` rather than pytest, so the tests need nothing beyond the standard library.
Run from the repo root:

    uv run --directory skills/mutation-testing python -m unittest discover -s tests -t .

`mutate()` takes the file to mutate as an argument and the suite to run as another, so
these tests never chdir. The tool has no default command: one would recurse into the
suite currently executing.

The stand-in commands below write to **stderr** in the shape unittest really produces —
qualified case names, a docstring line, a traceback. unittest puts its whole result block
on stderr and leaves stdout empty, so a fixture that prints to stdout exercises none of
the parsing this module exists to do.
"""

import contextlib
import io
import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from mutate import (
    EXIT_REFUSED,
    MEMORY_LIMIT_BYTES,
    MINIMUM_PYTHON,
    RECURSION_FLAG,
    Refusal,
    check_baseline,
    find_occurrences,
    guard_against_recursion,
    main,
    mutate,
    plan_mutation,
    report,
    require_python,
    resolve_command,
    run_tests,
)

# A source file small enough to assert whole, carrying the anchor twice so a test can
# tell "replaced the first" from "replaced them all".
SOURCE = "if guard:\n    raise ValueError\nif guard:\n    pass\n"
ANCHOR = "if guard:"
REPLACEMENT = "if False:"

# What unittest actually emits: the case name qualified by module and class, the
# docstring beneath it, and a traceback. All on stderr.
REAL_FAILURE = (
    "FAIL: test_thing_fails (test_demo.DemoTests.test_thing_fails)\n"
    "A scenario.\n"
    "----------------------------------------------------------------------\n"
    "Traceback (most recent call last):\n"
    '  File "test_demo.py", line 5, in test_thing_fails\n'
    "    self.assertEqual(1, 2)\n"
    "AssertionError: 1 != 2\n"
    "\n"
    "Ran 1 test in 0.001s\n"
    "\n"
    "FAILED (failures=1)\n"
)
QUALIFIED_NAME = "test_thing_fails (test_demo.DemoTests.test_thing_fails)"


def emitting(text: str, code: int) -> tuple[str, ...]:
    """A command writing `text` to stderr and exiting with `code`, as unittest does."""
    return ("python3", "-c", f"import sys; sys.stderr.write({text!r}); sys.exit({code})")


PASSES_OUTPUT = "Ran 1 test in 0.001s\n\nOK\n"
PASSES = emitting(PASSES_OUTPUT, 0)
FAILS = emitting(REAL_FAILURE, 1)
FAILS_TWICE_OUTPUT = (
    "FAIL: test_a (m.C.test_a)\nERROR: test_b (m.C.test_b)\n"
    "Ran 2 tests in 0.001s\n\nFAILED (failures=2)\n"
)


def reacting(path: Path, mutated_output: str, mutated_code: int) -> tuple[str, ...]:
    """A command that passes while `path` holds the bytes it holds now, and otherwise fails.

    A suite that reports a failure whatever the source holds is what a baseline run
    refuses, so a stand-in for one that really reacts to the mutation needs this.
    """
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        f"unchanged = Path({str(path)!r}).read_bytes() == {path.read_bytes()!r}\n"
        f"sys.stderr.write({PASSES_OUTPUT!r} if unchanged else {mutated_output!r})\n"
        f"sys.exit(0 if unchanged else {mutated_code})\n"
    )
    return ("python3", "-c", script)


def counting(log: Path, command: tuple[str, ...]) -> tuple[str, ...]:
    """`command`, preceded by a line appended to `log` each time it is started."""
    return ("sh", "-c", 'echo ran >> "$1"; shift; exec "$@"', "sh", str(log), *command)


UNIMPORTABLE_OUTPUT = (
    "ERROR: test_demo (unittest.loader._FailedTest.test_demo)\n"
    "ImportError: Failed to import test module: test_demo\n"
    "Ran 1 test in 0.001s\n"
)
UNIMPORTABLE = emitting(UNIMPORTABLE_OUTPUT, 1)

# A suite that fails *because a test raised ImportError* — caught, not uncollectable.
IMPORT_ERROR_OUTPUT = (
    "ERROR: test_optional (m.C.test_optional)\n"
    "ImportError: no such optional dependency\n"
    "Ran 1 test in 0.001s\n"
)
RAISES_IMPORT_ERROR = emitting(IMPORT_ERROR_OUTPUT, 1)


class SourceFileTestCase(unittest.TestCase):
    """A throwaway source file for a mutation to be applied to and restored."""

    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "subject.py"
        self.path.write_bytes(SOURCE.encode("utf-8"))

    def source(self) -> str:
        """Read the subject back as text."""
        return self.path.read_text(encoding="utf-8")


class FindOccurrencesTests(unittest.TestCase):
    """Unit tests for ``find_occurrences()``."""

    def test_returns_the_index_of_each_match(self):
        """The caller indexes into this list, so the positions must be the real ones."""
        self.assertEqual(find_occurrences("abcabc", "abc"), [0, 3])

    def test_does_not_count_overlaps(self):
        """`count()` skips overlaps, and a disagreement would misnumber the occurrences."""
        self.assertEqual(find_occurrences("aaaa", "aa"), [0, 2])

    def test_returns_nothing_when_absent(self):
        """The empty list is what the caller turns into its mistyped-anchor error."""
        self.assertEqual(find_occurrences("abc", "xyz"), [])

    def test_returns_nothing_for_an_empty_needle(self):
        """`find` matches it everywhere and advances by zero, so the search would not end."""
        self.assertEqual(find_occurrences("abc", ""), [])


class PlanMutationTests(SourceFileTestCase):
    """Unit tests for ``plan_mutation()``."""

    def plan(self, anchor: str, replacement: str) -> bytes:
        """Return the mutated bytes planned for the fixture, as text-decoded bytes."""
        _, mutated, _ = plan_mutation(self.path, anchor, replacement)
        return mutated

    def test_replaces_the_one_match(self):
        """The artefact is asserted entire: a stray second replacement would show here."""
        self.assertEqual(
            self.plan("raise ValueError", "pass"),
            f"{ANCHOR}\n    pass\n{ANCHOR}\n    pass\n".encode(),
        )

    def test_replaces_a_match_identified_by_surrounding_lines(self):
        """Disambiguating by context is the whole alternative to an occurrence index."""
        self.assertEqual(
            self.plan(f"{ANCHOR}\n    pass\n", "if False:\n    pass\n"),
            f"{ANCHOR}\n    raise ValueError\nif False:\n    pass\n".encode(),
        )

    def test_returns_the_original_bytes_for_restoring(self):
        """The restore is held in memory, so an interrupted run leaves no stray backup."""
        original, _, _ = plan_mutation(self.path, "raise ValueError", "pass")
        self.assertEqual(original, SOURCE.encode("utf-8"))

    def test_returns_the_modification_time_of_the_file_it_read(self):
        """A later check compares against this, so it must be the file's own nanoseconds."""
        _, _, mtime = plan_mutation(self.path, "raise ValueError", "pass")
        self.assertEqual(mtime, self.path.stat().st_mtime_ns)

    def test_writes_nothing(self):
        """The baseline runs before any write, so planning must leave the file as found."""
        plan_mutation(self.path, "raise ValueError", "pass")
        self.assertEqual(self.source(), SOURCE)

    def test_rejects_an_ambiguous_anchor(self):
        """Mutating the first would test a check the caller never named, and still report."""
        with self.assertRaises(Refusal) as raised:
            plan_mutation(self.path, ANCHOR, REPLACEMENT)
        self.assertIn("appears 2 times", str(raised.exception))
        self.assertIn("surrounding lines", str(raised.exception))
        self.assertEqual(self.source(), SOURCE)

    def test_rejects_an_anchor_that_is_absent(self):
        """A mistyped anchor would otherwise run the suite unmutated and report CAUGHT."""
        with self.assertRaises(Refusal) as raised:
            plan_mutation(self.path, "if missing:", REPLACEMENT)
        self.assertIn("does not contain the anchor", str(raised.exception))
        self.assertEqual(self.source(), SOURCE)

    def test_rejects_an_empty_anchor(self):
        """An empty needle matches at every position and would insert at the file's head."""
        with self.assertRaises(Refusal) as raised:
            plan_mutation(self.path, "", REPLACEMENT)
        self.assertIn("--anchor is empty", str(raised.exception))

    def test_rejects_a_replacement_identical_to_the_anchor(self):
        """A no-op mutation always reports MISSED, sending someone after a test that exists."""
        with self.assertRaises(Refusal) as raised:
            plan_mutation(self.path, ANCHOR, ANCHOR)
        self.assertIn("identical", str(raised.exception))

    def test_rejects_a_path_that_is_not_a_file(self):
        """A mistyped path should read like the other refusals, not a bare traceback."""
        with self.assertRaises(Refusal) as raised:
            plan_mutation(self.path.parent / "absent.py", ANCHOR, REPLACEMENT)
        self.assertIn("is not a file", str(raised.exception))

    def test_refuses_a_file_that_is_not_utf8(self):
        """Decoding would raise a bare traceback, and the bytes must stay as found."""
        self.path.write_bytes(b"\xff\xfe")
        with self.assertRaises(Refusal):
            plan_mutation(self.path, ANCHOR, REPLACEMENT)
        self.assertEqual(self.path.read_bytes(), b"\xff\xfe")

    def test_says_nothing_when_the_anchor_is_unique(self):
        """A unique anchor is the ordinary case and must not print advice nobody needs."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            plan_mutation(self.path, "raise ValueError", "pass")
        self.assertEqual(err.getvalue(), "")

    def test_preserves_line_endings_it_did_not_touch(self):
        """Text mode would rewrite every CRLF, so restoring would not return the file."""
        self.path.write_bytes(b"if guard:\r\n    raise ValueError\r\n")
        original, mutated, _ = plan_mutation(self.path, "raise ValueError", "pass")
        self.assertEqual(mutated, b"if guard:\r\n    pass\r\n")
        self.assertEqual(original, b"if guard:\r\n    raise ValueError\r\n")

    def test_treats_the_anchor_as_literal_text(self):
        """`str.replace`, not a regex — a later refactor to `re.sub` would break this."""
        self.path.write_bytes(b"value = a.*b\n")
        self.assertEqual(self.plan("a.*b", "c"), b"value = c\n")


class CheckBaselineTests(unittest.TestCase):
    """Unit tests for ``check_baseline()``: the unmutated run every mutation rests on."""

    def refusal(self, command: tuple[str, ...], **kwargs: float) -> str:
        """Return the message `check_baseline` refuses `command` with."""
        with self.assertRaises(Refusal) as raised:
            check_baseline(command, **kwargs)
        return str(raised.exception)

    def test_accepts_a_passing_unittest_run(self):
        """The ordinary case: a suite that passes is the one a mutation can be judged against."""
        self.assertIsNone(check_baseline(PASSES))

    def test_refuses_a_suite_that_already_fails(self):
        """A suite failing before the mutation reports CAUGHT for a check no test covers."""
        self.assertIn("must pass", self.refusal(FAILS))

    def test_refuses_output_that_is_not_unittest(self):
        """A pytest summary has no `Ran N tests` line, so no verdict could rest on it."""
        message = self.refusal(("python3", "-c", "print('1 passed')"))
        self.assertIn("must pass", message)
        self.assertIn("unittest", message)

    def test_refuses_a_run_of_no_tests(self):
        """A run of nothing passes whatever the source holds, so every mutation is MISSED."""
        self.assertIn("must pass", self.refusal(emitting("Ran 0 tests in 0.000s\n\nOK\n", 0)))

    def test_refuses_a_command_that_will_not_finish(self):
        """A baseline that hangs would hold the tool for the whole bound before any mutation."""
        message = self.refusal(("python3", "-c", "import time; time.sleep(30)"), timeout=1)
        self.assertIn("did not finish within the time limit", message)

    def test_refuses_a_command_that_cannot_start(self):
        """A missing program is a refusal with a message, not a traceback."""
        message = self.refusal(("definitely-not-a-command",))
        self.assertIn("must pass", message)


class RunTestsTests(unittest.TestCase):
    """Unit tests for ``run_tests()``."""

    def test_returns_the_exit_code(self):
        """The verdict turns on this code, so a swallowed failure reads as a pass."""
        code, _ = run_tests(PASSES)
        self.assertEqual(code, 0)

    def test_captures_stderr_where_unittest_writes_its_results(self):
        """unittest leaves stdout empty; reading it alone reports every run as catching none."""
        _, output = run_tests(FAILS)
        self.assertIn(QUALIFIED_NAME, output)

    def test_captures_stdout_as_well(self):
        """A runner that reports on stdout must not be invisible to the parsing."""
        _, output = run_tests(("python3", "-c", "print('on stdout')"))
        self.assertIn("on stdout", output)

    def test_stops_a_suite_that_will_not_finish(self):
        """Disabling a loop guard is a normal mutation, and the suite then never returns."""
        code, output = run_tests(("python3", "-c", "import time; time.sleep(30)"), timeout=1)
        self.assertEqual(code, -1)
        self.assertIn("timed out", output)

    def test_stops_the_whole_process_group_on_a_timeout(self):
        """`uv run` spawns the interpreter rather than exec'ing it, so killing only the
        direct child would leave the hung suite running with no time bound at all."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "grandchild.pid"
            script = f"sleep 30 >/dev/null 2>&1 & echo $! > '{pid_file}'; wait"
            code, _ = run_tests(("sh", "-c", script), timeout=1)
            self.assertEqual(code, -1)
            grandchild = int(pid_file.read_text(encoding="utf-8"))
        # A killed orphan can linger as a zombie where PID 1 never reaps, so a zombie
        # counts as stopped; and death is asynchronous, so allow it a moment.
        for _ in range(40):
            state = subprocess.run(
                ("ps", "-o", "stat=", "-p", str(grandchild)),
                capture_output=True,
                check=False,
                text=True,
            ).stdout.strip()
            if not state or state.startswith("Z"):
                return
            time.sleep(0.05)
        os.kill(grandchild, signal.SIGKILL)
        self.fail(f"the suite's own child {grandchild} outlived the timeout")

    def test_turns_colour_off_in_the_child(self):
        """Colour codes on the `FAIL:` line would make the parser miss a real catch."""
        with unittest.mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            _, output = run_tests(
                (
                    "python3",
                    "-c",
                    "import os; print(os.environ.get('PYTHON_COLORS'), os.environ.get('NO_COLOR'))",
                )
            )
        self.assertIn("0 1", output)

    def test_marks_the_child_with_the_command_it_is_running(self):
        """The guard compares against this value, so it must be the command itself."""
        command = (
            "python3",
            "-c",
            f"import os; print(os.environ.get({RECURSION_FLAG!r}))",
        )
        _, output = run_tests(command)
        self.assertIn(json.dumps(list(command)), output)

    def test_caps_the_memory_the_suite_may_take(self):
        """Unbounded, a runaway mutation ends in an OOM kill — the one signal restore misses.

        The child reports its own limit rather than allocating: a test that proved the cap
        by exhausting memory would, with the cap mutated away, do exactly the damage the
        cap prevents.
        """
        _, output = run_tests(
            (
                "python3",
                "-c",
                "import resource; print(resource.getrlimit(resource.RLIMIT_AS)[0])",
            )
        )
        self.assertIn(str(MEMORY_LIMIT_BYTES), output)


class GuardAgainstRecursionTests(unittest.TestCase):
    """Unit tests for ``guard_against_recursion()``.

    Tested here rather than through ``run_tests``, because a test that reaches the
    subprocess to prove the guard would, with the guard mutated away, run the suite
    from inside the suite: the fork bomb the guard exists to prevent.
    """

    def test_refuses_the_command_already_running(self):
        """The same command nested inside its own run spawns copies without end."""
        with (
            unittest.mock.patch.dict(os.environ, {RECURSION_FLAG: json.dumps(list(PASSES))}),
            self.assertRaises(Refusal) as raised,
        ):
            guard_against_recursion(PASSES)
        self.assertIn("already running", str(raised.exception))

    def test_allows_the_command_outside_a_run(self):
        """The ordinary invocation sets no flag, and must not be refused."""
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(guard_against_recursion(PASSES))

    def test_allows_a_different_command_inside_a_run(self):
        """These tests pass harmless commands from inside exactly this situation."""
        with unittest.mock.patch.dict(os.environ, {RECURSION_FLAG: json.dumps(list(PASSES))}):
            self.assertIsNone(guard_against_recursion(FAILS))


class RequirePythonTests(unittest.TestCase):
    """Unit tests for ``require_python()``."""

    def test_refuses_a_python_below_the_floor(self):
        """A version below the floor exits 2 and the message names the floor."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            require_python((3, 11))
        self.assertEqual(raised.exception.code, EXIT_REFUSED)
        self.assertIn("3.12", err.getvalue())

    def test_accepts_the_floor(self):
        """The floor itself is supported, so refusing it would lock out the tested version."""
        self.assertIsNone(require_python(MINIMUM_PYTHON))


class ResolveCommandTests(unittest.TestCase):
    """Unit tests for ``resolve_command()``."""

    def test_refuses_a_missing_command(self):
        """With no default to fall back on, a bare `--` or nothing must say what to pass."""
        for words in ([], ["--"]):
            with self.subTest(words=words), self.assertRaises(Refusal) as raised:
                resolve_command(words)
            self.assertIn("-- <test command>", str(raised.exception))

    def test_drops_the_separator_argparse_leaves_in_front(self):
        """REMAINDER keeps the `--`, which would reach the shell as a command name."""
        self.assertEqual(resolve_command(["--", "pytest"]), ("pytest",))

    def test_keeps_a_later_separator_for_the_command_it_belongs_to(self):
        """`pytest -- path` passes its own separator through; only the first is ours."""
        self.assertEqual(
            resolve_command(["--", "pytest", "--", "tests"]), ("pytest", "--", "tests")
        )


class ReportTests(unittest.TestCase):
    """Unit tests for ``report()``: the verdict a maintainer copies into a pull request."""

    def verdict(self, code: int, output: str) -> tuple[int, str]:
        """Return report()'s exit code with what it printed."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = report(code, output)
        return result, out.getvalue()

    def test_calls_a_passing_suite_missed(self):
        """Nothing failed without the check, so nothing was testing it."""
        result, printed = self.verdict(0, "Ran 1 test in 0.001s\n\nOK\n")
        self.assertEqual(result, 1)
        self.assertIn("MISSED", printed)

    def test_calls_a_failing_suite_caught(self):
        """The exit code is what a scripted sequence of mutations keys on."""
        result, printed = self.verdict(1, REAL_FAILURE)
        self.assertEqual(result, 0)
        self.assertIn("CAUGHT", printed)

    def test_names_the_failing_case_in_full(self):
        """A bare method name cannot tell two classes apart in a pull request."""
        _, printed = self.verdict(1, REAL_FAILURE)
        self.assertIn(QUALIFIED_NAME, printed)

    def test_names_every_failing_test(self):
        """One name would hide the rest, and a count disagreeing with the list is worse."""
        _, printed = self.verdict(
            1,
            "FAIL: test_a (m.C.test_a)\nERROR: test_b (m.C.test_b)\nRan 2 tests in 0.001s\n",
        )
        self.assertIn("2 failing test(s)", printed)
        self.assertIn("test_a (m.C.test_a)", printed)
        self.assertIn("test_b (m.C.test_b)", printed)

    def test_will_not_call_an_unattributable_failure_caught(self):
        """A killed or crashed suite would otherwise report the check as covered by nothing."""
        result, printed = self.verdict(1, "Ran 1 test in 0.001s\n\nKilled\n")
        self.assertEqual(result, 1)
        self.assertIn("UNKNOWN", printed)

    def test_will_not_call_a_pytest_usage_error_caught(self):
        """Pytest's exit 4 names no `unittest` run, so it proves nothing about the check."""
        result, printed = self.verdict(4, "ERROR: file or directory not found: x\n")
        self.assertEqual(result, 1)
        self.assertIn("UNKNOWN", printed)

    def test_will_not_call_a_pass_missed_without_proof_unittest_ran(self):
        """An exit 0 with no `Ran N tests` line may be a command that ran nothing."""
        result, printed = self.verdict(0, "OK\n")
        self.assertEqual(result, 1)
        self.assertIn("UNKNOWN", printed)

    def test_calls_an_uncollectable_suite_invalid(self):
        """A mutation that breaks the import proves nothing about the check it replaced."""
        result, printed = self.verdict(1, UNIMPORTABLE_OUTPUT)
        self.assertEqual(result, 1)
        self.assertIn("INVALID", printed)

    def test_does_not_call_a_test_raising_importerror_invalid(self):
        """Matching the bare exception would invert the exit code on a genuine catch."""
        result, printed = self.verdict(1, IMPORT_ERROR_OUTPUT)
        self.assertEqual(result, 0)
        self.assertIn("CAUGHT", printed)


class MutateTests(SourceFileTestCase):
    """Integration tests: mutate, run, restore, report through the real entry point."""

    def run_mutate(self, command: tuple[str, ...]) -> tuple[int, str]:
        """Run mutate() against the fixture, returning its exit code and output."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = mutate(self.path, "raise ValueError", "pass", command)
        return code, out.getvalue()

    def test_restores_the_source_after_a_caught_mutation(self):
        """The next command is usually a commit, so a mutated file must not survive the run."""
        code, printed = self.run_mutate(reacting(self.path, REAL_FAILURE, 1))
        self.assertEqual(code, 0)
        self.assertIn("CAUGHT", printed)
        self.assertEqual(self.source(), SOURCE)

    def test_restores_the_source_after_a_missed_mutation(self):
        """Restoration cannot depend on the verdict, which is the interesting half."""
        code, printed = self.run_mutate(PASSES)
        self.assertEqual(code, 1)
        self.assertIn("MISSED", printed)
        self.assertEqual(self.source(), SOURCE)

    def test_restores_byte_for_byte(self):
        """Text-mode restoration would return a CRLF file with every line ending changed."""
        self.path.write_bytes(b"if guard:\r\n    raise ValueError\r\n")
        self.run_mutate(PASSES)
        self.assertEqual(self.path.read_bytes(), b"if guard:\r\n    raise ValueError\r\n")

    def test_restores_when_the_mutated_run_raises(self):
        """A crash between mutating and restoring is what leaves a broken check behind."""
        with (
            unittest.mock.patch(
                "mutate.run_tests",
                side_effect=[(0, "Ran 1 test in 0.001s\n\nOK\n"), RuntimeError()],
            ),
            self.assertRaises(RuntimeError),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            mutate(self.path, "raise ValueError", "pass", PASSES)
        self.assertEqual(self.source(), SOURCE)

    def test_leaves_the_source_alone_when_the_baseline_fails(self):
        """A baseline that fails stops the run before any write, after exactly one run."""
        log = self.path.parent / "runs.log"
        with self.assertRaises(Refusal):
            mutate(self.path, "raise ValueError", "pass", counting(log, FAILS))
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), ["ran"])
        self.assertEqual(self.source(), SOURCE)

    def test_runs_the_command_twice_for_a_verdict(self):
        """One baseline run and one mutated run: fewer would mean a verdict without either."""
        log = self.path.parent / "runs.log"
        command = counting(log, reacting(self.path, REAL_FAILURE, 1))
        code, printed = self.run_mutate(command)
        self.assertEqual(code, 0)
        self.assertIn("CAUGHT", printed)
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), ["ran", "ran"])

    def test_refuses_a_file_that_changed_during_the_baseline(self):
        """Mutating bytes planned from a stale read would write over what the command left."""
        script = (
            "import sys\n"
            f"open({str(self.path)!r}, 'a').write('# edited\\n')\n"
            f"sys.stderr.write({PASSES_OUTPUT!r})\n"
        )
        with self.assertRaises(Refusal):
            mutate(self.path, "raise ValueError", "pass", ("python3", "-c", script))
        self.assertEqual(self.source(), SOURCE + "# edited\n")

    def test_reports_an_unimportable_mutation_as_invalid(self):
        """Told apart from MISSED, which would send someone hunting for a missing test."""
        code, printed = self.run_mutate(reacting(self.path, UNIMPORTABLE_OUTPUT, 1))
        self.assertEqual(code, 1)
        self.assertIn("INVALID", printed)

    def test_reports_a_test_raising_importerror_as_caught(self):
        """The suite failed for a real reason; calling that invalid inverts the exit code."""
        code, printed = self.run_mutate(reacting(self.path, IMPORT_ERROR_OUTPUT, 1))
        self.assertEqual(code, 0)
        self.assertIn("CAUGHT", printed)

    def test_leaves_the_source_alone_when_the_anchor_is_absent(self):
        """The fixture that every other case mutates must be recoverable untouched."""
        with self.assertRaises(Refusal):
            mutate(self.path, "if missing:", REPLACEMENT, PASSES)
        self.assertEqual(self.source(), SOURCE)


class MainTests(SourceFileTestCase):
    """Integration tests for ``main()``: the invocation the testing rule tells you to run."""

    def run_main(self, *extra: str) -> tuple[int, str]:
        """Run main() against the fixture with the documented flags, plus `extra`."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = main(
                [
                    "--file",
                    str(self.path),
                    "--anchor",
                    "raise ValueError",
                    "--with",
                    "pass",
                    *extra,
                ]
            )
        return code, out.getvalue()

    def test_passes_the_arguments_through_to_a_verdict(self):
        """The documented command line must reach the same result as calling mutate()."""
        failing = reacting(self.path, FAILS_TWICE_OUTPUT, 1)
        code, printed = self.run_main("--", *failing)
        self.assertEqual(code, 0)
        self.assertIn("2 failing test(s)", printed)
        self.assertEqual(self.source(), SOURCE)

    def test_returns_the_refusal_exit_code(self):
        """A refusal must exit 2, which a scripted sequence cannot confuse with MISSED."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(
                ["--file", str(self.path), "--anchor", ANCHOR, "--with", REPLACEMENT, "--"]
                + list(PASSES)
            )
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn("Error:", err.getvalue())
        self.assertIn("appears 2 times", err.getvalue())

    def test_returns_the_refusal_exit_code_for_a_command_that_cannot_start(self):
        """A missing test program is a refusal the caller can script on, not a traceback."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(
                ["--file", str(self.path), "--anchor", "raise ValueError", "--with", "pass"]
                + ["--", "definitely-not-a-command"]
            )
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn("Error:", err.getvalue())
        self.assertEqual(self.source(), SOURCE)


if __name__ == "__main__":
    unittest.main()
