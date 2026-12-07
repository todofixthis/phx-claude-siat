"""End-to-end tests for mutate.py.

These run the tool as a subprocess against a real `python -m unittest` suite, with no
stand-in command: a small project of `calc.py` and its tests, written into a temporary
directory by each test. The tool is the script a consumer runs, and it reads the suite's
real output, so these are the tests that catch a mismatch between what the tool parses
and what unittest prints, and a cached `.pyc` that runs code other than the file's.

CPython trusts a cached `.pyc` while the source's size and whole-second modification time
match it, so a same-length mutation must never run as the original, nor the original as
the mutation. The bytecode tests start each attempt just past a whole second, so the
writes it makes share that second unless the machine is slow. They retry until one
attempt fits in its second, and fail only where none has by a deadline, rather than pass
without the cache ever being tested.

Every path is absolute and the test command names the project with `-s` and `-t`, so
nothing here chdirs. The tool's state directory is a second temporary directory, set
through `XDG_STATE_HOME`, so no test reads or writes the user's real saved copies.
"""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path

import mutate
from tests.test_mutate import TOOL_SIGNALS, WAIT_SECONDS, kill_quietly, stopped

# The tool as a consumer runs it, rather than the imported module.
MUTATE_PATH = Path(mutate.__file__)

CALC_SOURCE = """\
def clamp(value):
    if value < 0:
        return 0
    return value


def label(value):
    if value is None:
        return "none"
    return str(value)
"""

# Covers both branches of `clamp` and only the ordinary branch of `label`, so the `None`
# check has no test.
TEST_CALC_SOURCE = """\
import unittest

from calc import clamp, label


class CalcTests(unittest.TestCase):
    def test_clamps_a_negative_value_to_zero(self):
        self.assertEqual(clamp(-1), 0)

    def test_keeps_a_positive_value(self):
        self.assertEqual(clamp(5), 5)

    def test_labels_a_number(self):
        self.assertEqual(label(3), "3")
"""

COVERED_ANCHOR = "if value < 0:"
UNCOVERED_ANCHOR = "if value is None:"
DISABLED = "if False:"
# Missing its colon, so the mutated module will not import.
UNIMPORTABLE = "if value < 0"
# The same length as the anchor, so only the modification time tells the cached bytecode
# of one from the other.
SAME_LENGTH_ANCHOR = "value < 0"
SAME_LENGTH_REPLACEMENT = "value > 0"

# What unittest names the case `if False:` in place of `COVERED_ANCHOR` fails.
COVERED_CASE = (
    "test_clamps_a_negative_value_to_zero "
    "(test_calc.CalcTests.test_clamps_a_negative_value_to_zero)"
)

# The bound on a whole run of the tool: two short suites and a restore.
TOOL_TIMEOUT_SECONDS = 120.0

# How far past a whole second to start, so the file system's clock, which can trail the
# one `time.time` reads by a tick, has reached it too.
SECOND_MARGIN_SECONDS = 0.05

# How long a test that needs its writes to share one second keeps trying for it. Shared
# CI runners slow down for many seconds at once, so a short run of tries is not enough.
FIT_DEADLINE_SECONDS = 30.0


def reset_signals() -> None:
    """Give a started process default dispositions for the signals a test may send."""
    for number in TOOL_SIGNALS:
        signal.signal(number, signal.SIG_DFL)


def start_of_a_second() -> float:
    """Sleep until just past the next whole second, and return that second."""
    now = time.time()
    second = float(int(now) + 1)
    time.sleep(second - now + SECOND_MARGIN_SECONDS)
    return second


class ProjectTestCase(unittest.TestCase):
    """A project of `calc.py` and its unittest suite, plus a state directory for the tool."""

    def setUp(self) -> None:
        self.project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state_home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calc = self.project / "calc.py"
        self.calc.write_text(CALC_SOURCE, encoding="utf-8")
        (self.project / "test_calc.py").write_text(TEST_CALC_SOURCE, encoding="utf-8")
        self.suite = (
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            str(self.project),
            "-t",
            str(self.project),
        )

    def environment(self) -> dict[str, str]:
        """The environment every process gets: bytecode allowed, the test's state directory."""
        environment = {
            name: value
            for name, value in os.environ.items()
            if name != "PYTHONDONTWRITEBYTECODE"
        }
        environment["XDG_STATE_HOME"] = str(self.state_home)
        return environment

    def tool_command(self, *args: str) -> tuple[str, ...]:
        """The command line that runs the tool with `args`."""
        return (sys.executable, str(MUTATE_PATH), *args)

    def run_tool(self, *args: str) -> subprocess.CompletedProcess:
        """Run the tool with `args` to the end, capturing what it prints."""
        return subprocess.run(
            self.tool_command(*args),
            capture_output=True,
            check=False,
            env=self.environment(),
            # The test starts no threads, so a preexec_fn is safe here.
            preexec_fn=reset_signals,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=TOOL_TIMEOUT_SECONDS,
        )

    def mutate_calc(self, anchor: str, replacement: str) -> subprocess.CompletedProcess:
        """Run the tool on `calc.py` with the project's own suite as the test command."""
        return self.run_tool(
            "--file",
            str(self.calc),
            "--anchor",
            anchor,
            "--with",
            replacement,
            "--",
            *self.suite,
        )

    def run_suite(self) -> subprocess.CompletedProcess:
        """Run the project's suite directly, as the next command after the tool would."""
        return subprocess.run(
            self.suite,
            capture_output=True,
            check=False,
            env=self.environment(),
            # The test starts no threads, so a preexec_fn is safe here.
            preexec_fn=reset_signals,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=TOOL_TIMEOUT_SECONDS,
        )

    def cache_calc(self) -> None:
        """Run the suite so `calc.py` is compiled to a `.pyc`, failing where none appears."""
        self.assertEqual(self.run_suite().returncode, 0)
        cached = list((self.project / "__pycache__").glob("calc.*.pyc"))
        self.assertTrue(cached, "no .pyc was written, so the test would prove nothing")

    def calc_bytes(self) -> bytes:
        """Read `calc.py` back as bytes."""
        return self.calc.read_bytes()


class VerdictTests(ProjectTestCase):
    """Each verdict the tool gives, reached through a real unittest run."""

    def test_the_untouched_project_passes(self):
        """Every negative case below rests on the fixture's suite passing as written."""
        self.assertEqual(self.run_suite().returncode, 0)

    def test_calls_a_covered_check_caught(self):
        """A check a test covers is reported CAUGHT, naming the case that failed."""
        result = self.mutate_calc(COVERED_ANCHOR, DISABLED)
        self.assertEqual(
            (
                result.returncode,
                "CAUGHT" in result.stdout,
                COVERED_CASE in result.stdout,
                self.calc_bytes(),
            ),
            (mutate.EXIT_CAUGHT, True, True, CALC_SOURCE.encode()),
        )

    def test_calls_an_uncovered_check_missed(self):
        """A check no test covers is reported MISSED, and the file is put back."""
        result = self.mutate_calc(UNCOVERED_ANCHOR, DISABLED)
        self.assertEqual(
            (result.returncode, "MISSED" in result.stdout, self.calc_bytes()),
            (mutate.EXIT_NOT_CAUGHT, True, CALC_SOURCE.encode()),
        )

    def test_calls_a_mutation_that_will_not_import_invalid(self):
        """A syntax error is INVALID, not CAUGHT, though the suite fails."""
        result = self.mutate_calc(COVERED_ANCHOR, UNIMPORTABLE)
        self.assertEqual(
            (result.returncode, "INVALID" in result.stdout, self.calc_bytes()),
            (mutate.EXIT_NOT_CAUGHT, True, CALC_SOURCE.encode()),
        )

    def test_writes_nothing_else_in_the_project(self):
        """The tool keeps its copy outside the tree; only the interpreter's cache may appear."""

        def listing() -> list[str]:
            """Name every path in the project, bar the interpreter's bytecode cache."""
            return sorted(
                str(entry.relative_to(self.project))
                for entry in self.project.rglob("*")
                if "__pycache__" not in entry.relative_to(self.project).parts
            )

        before = listing()
        self.mutate_calc(COVERED_ANCHOR, DISABLED)
        self.assertEqual(listing(), before)

    def test_refuses_a_pytest_style_command(self):
        """Output with no `Ran N tests` line is refused with exit 2, and nothing is mutated."""
        result = self.run_tool(
            "--file",
            str(self.calc),
            "--anchor",
            COVERED_ANCHOR,
            "--with",
            DISABLED,
            "--",
            sys.executable,
            "-c",
            "print('1 passed')",
        )
        self.assertEqual(
            (result.returncode, self.calc_bytes()), (mutate.EXIT_REFUSED, CALC_SOURCE.encode())
        )


class SummaryShapeTests(ProjectTestCase):
    """Shapes of unittest's summary a stand-in could get wrong, read from a real run.

    Each test writes one more test module into the project and names it alone in the test
    command, so the fixture's own tests play no part in the verdict.
    """

    def mutate_under(self, name: str, source: str) -> subprocess.CompletedProcess:
        """Write test module `name`, then disable `clamp`'s check with it as the only suite."""
        (self.project / name).write_text(source, encoding="utf-8")
        return self.run_tool(
            "--file",
            str(self.calc),
            "--anchor",
            COVERED_ANCHOR,
            "--with",
            DISABLED,
            "--",
            *self.suite,
            "-p",
            name,
        )

    def test_refuses_a_suite_whose_every_test_is_skipped(self):
        """A skipped test passes whatever the file holds, so the run could only report MISSED."""
        result = self.mutate_under(
            "test_skipped.py",
            "import unittest\n"
            "\n"
            "\n"
            "class SkippedTests(unittest.TestCase):\n"
            "    @unittest.skip('not today')\n"
            "    def test_clamps(self):\n"
            "        pass\n",
        )
        self.assertEqual(
            (result.returncode, "was skipped" in result.stderr, self.calc_bytes()),
            (mutate.EXIT_REFUSED, True, CALC_SOURCE.encode()),
        )

    def test_calls_a_mutation_that_makes_its_test_skip_unknown(self):
        """The covering test skipped itself under the mutation, so nothing tested it."""
        result = self.mutate_under(
            "test_skips_itself.py",
            "import unittest\n"
            "\n"
            "from calc import clamp\n"
            "\n"
            "\n"
            "class SkipsItselfTests(unittest.TestCase):\n"
            "    def test_clamps(self):\n"
            "        if clamp(-1) != 0:\n"
            "            self.skipTest('clamp is broken')\n",
        )
        self.assertEqual(
            (result.returncode, result.stdout.split()[:1], "counts differ" in result.stdout),
            (mutate.EXIT_NOT_CAUGHT, [mutate.VERDICT_UNKNOWN], True),
        )

    def test_calls_an_unexpected_success_caught(self):
        """A test marked as an expected failure that passes under the mutation detected it."""
        result = self.mutate_under(
            "test_expected_failure.py",
            "import unittest\n"
            "\n"
            "from calc import clamp\n"
            "\n"
            "\n"
            "class ExpectedFailureTests(unittest.TestCase):\n"
            "    @unittest.expectedFailure\n"
            "    def test_keeps_a_negative_value(self):\n"
            "        self.assertEqual(clamp(-1), -1)\n",
        )
        self.assertEqual(
            (result.returncode, "test_keeps_a_negative_value" in result.stdout),
            (mutate.EXIT_CAUGHT, True),
        )

    def test_does_not_count_a_logged_error_as_a_failing_test(self):
        """A log line starting `ERROR: ` sits under no rule of `=`, so it names no test."""
        result = self.mutate_under(
            "test_logs.py",
            "import logging\n"
            "import unittest\n"
            "\n"
            "from calc import clamp\n"
            "\n"
            "\n"
            "class LoggingTests(unittest.TestCase):\n"
            "    def test_clamps(self):\n"
            "        logging.basicConfig(format='%(levelname)s: %(message)s')\n"
            "        logging.error('first line of the log')\n"
            "        logging.error('second line of the log')\n"
            "        self.assertEqual(clamp(-1), 0)\n",
        )
        self.assertEqual(
            (
                result.returncode,
                "1 failing test(s)" in result.stdout,
                result.stdout.count("\n"),
            ),
            (mutate.EXIT_CAUGHT, True, 2),
        )

    def test_reads_the_summary_unittest_wrote_not_one_a_test_printed(self):
        """A test that prints a `Ran 0 tests` line to stdout has run, and so has the suite."""
        result = self.mutate_under(
            "test_prints.py",
            "import unittest\n"
            "\n"
            "from calc import clamp\n"
            "\n"
            "\n"
            "class PrintingTests(unittest.TestCase):\n"
            "    def test_clamps(self):\n"
            "        print('Ran 0 tests in 0.000s')\n"
            "        self.assertEqual(clamp(-1), 0)\n",
        )
        self.assertEqual(result.returncode, mutate.EXIT_CAUGHT, result.stderr)


class BytecodeTests(ProjectTestCase):
    """A same-length mutation against a project with cached bytecode."""

    def until_one_fits(self, attempt: Callable[[], None]) -> None:
        """Run `attempt` from the start of a second until one run finishes inside it.

        Every attempt's own assertions run. Only where no attempt has fitted by the
        deadline does the test fail, and then for the machine's speed, not the tool's.
        """
        deadline = time.monotonic() + FIT_DEADLINE_SECONDS
        while True:
            second = start_of_a_second()
            attempt()
            if time.time() < second + 1:
                return
            if time.monotonic() >= deadline:
                self.fail(
                    f"no attempt in {FIT_DEADLINE_SECONDS:g}s finished within one second: "
                    "the machine was too slow to line the writes up in one second, so the "
                    "cache was never tested; this is not a fault found in the tool"
                )

    def test_a_later_run_executes_the_original(self):
        """Bytecode compiled from the mutation must not run once the file is put back."""
        self.cache_calc()

        def attempt() -> None:
            """Mutate, then run the suite as the next command would."""
            result = self.mutate_calc(SAME_LENGTH_ANCHOR, SAME_LENGTH_REPLACEMENT)
            self.assertEqual(
                (result.returncode, self.run_suite().returncode), (mutate.EXIT_CAUGHT, 0)
            )

        self.until_one_fits(attempt)

    def test_the_mutated_run_executes_the_mutation(self):
        """Bytecode compiled from the original must not run in the original's place."""

        def attempt() -> None:
            """Write and cache the original, then mutate it within the same second."""
            self.calc.write_text(CALC_SOURCE, encoding="utf-8")
            self.cache_calc()
            result = self.mutate_calc(SAME_LENGTH_ANCHOR, SAME_LENGTH_REPLACEMENT)
            self.assertEqual(result.returncode, mutate.EXIT_CAUGHT, result.stdout)

        self.until_one_fits(attempt)

    def test_a_mutation_just_after_caching_runs_until_killed(self):
        """A mutation written soon after the original was cached must still be what runs, so
        the suite hangs until killed; `--restore` then leaves a project whose suite passes."""
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        pid_file = scratch / "suite.pid"
        partial = scratch / "suite.pid.partial"
        # Passes against the original; against the mutation, records the suite's PID and
        # sleeps, so the tool can be killed while the file is mutated.
        (self.project / "test_hang.py").write_text(
            "import os\n"
            "import time\n"
            "import unittest\n"
            "\n"
            "from calc import clamp\n"
            "\n"
            "\n"
            "class HangTests(unittest.TestCase):\n"
            "    def test_hangs_while_mutated(self):\n"
            "        if clamp(-1) != 0:\n"
            f"            with open({str(partial)!r}, 'w') as handle:\n"
            "                handle.write(str(os.getpid()))\n"
            f"            os.replace({str(partial)!r}, {str(pid_file)!r})\n"
            "            time.sleep(30)\n",
            encoding="utf-8",
        )
        self.cache_calc()
        tool = subprocess.Popen(
            self.tool_command(
                "--file",
                str(self.calc),
                "--anchor",
                SAME_LENGTH_ANCHOR,
                "--with",
                SAME_LENGTH_REPLACEMENT,
                "--",
                *self.suite,
            ),
            env=self.environment(),
            # The test starts no threads, so a preexec_fn is safe here.
            preexec_fn=reset_signals,  # noqa: PLW1509
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(tool.wait, WAIT_SECONDS)
        # `Popen.kill` does nothing once the tool is reaped, so it cannot reach a reused PID.
        self.addCleanup(tool.kill)
        deadline = time.monotonic() + WAIT_SECONDS
        while not pid_file.exists():
            if tool.poll() is not None:
                self.fail(f"the tool exited {tool.returncode} before the suite slept")
            if time.monotonic() >= deadline:
                self.fail("the mutated suite never started sleeping")
            time.sleep(0.02)
        suite = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(kill_quietly, suite)
        tool.kill()
        tool.wait(timeout=WAIT_SECONDS)
        os.killpg(os.getpgid(suite), signal.SIGKILL)
        self.assertTrue(stopped(suite))
        self.assertEqual(self.run_tool("--file", str(self.calc), "--restore").returncode, 0)
        self.assertEqual(self.run_suite().returncode, 0)


if __name__ == "__main__":
    unittest.main()
