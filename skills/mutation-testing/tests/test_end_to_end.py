"""End-to-end tests for mutate.py.

These run the tool as a subprocess against a real `python -m unittest` suite, with no
stand-in command: a small project of `calc.py` and its tests, written into a temporary
directory by each test. The tool is the script a consumer runs, and it reads the suite's
real output, so these are the tests that catch a mismatch between what the tool parses
and what unittest prints, and a cached `.pyc` that runs code other than the file's.

CPython trusts a cached `.pyc` while the source's size and whole-second modification time
match it, so a same-length mutation must never run as the original, nor the original as
the mutation. The bytecode tests need the tool's next write to come in the whole second of
the stamp the file had during a run of the suite. What they can check is that the run ended
in that second: a necessary condition and not proof, since the write follows the run and may
still cross into the next second. They start each attempt just past a whole second and retry
until one fits. Where none does, on a slow machine, they fail rather than pass or skip.

Every path is absolute and the test command names the project with `-s` and `-t`, so
nothing here chdirs; the tool finds the repository from the file it is given (ADR 024).
Each project is a Git repository of its own in a temporary directory, built with the
user's Git configuration kept out, so no test leaves a ref or a change anywhere else. The
recovery tests run the commands the tool printed from `/`, as a caller in another
directory would.
"""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import mutate
from tests.test_mutate import (
    SECOND_MARGIN_SECONDS,
    TOOL_SIGNALS,
    WAIT_FOR_LIVE_RUN,
    WAIT_SECONDS,
    GitTestCase,
    kill_quietly,
    start_of_a_second,
    stopped,
)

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

# A test module that passes against the original `clamp`; against a mutation of it, it
# records its process ID and sleeps, so the tool can be killed while the file is mutated.
HANG_TEST_NAME = "test_hang.py"
HANG_SECONDS = 30

# How long the hook holds up the delete of the ref: longer than a signal takes to arrive.
SLOW_RELEASE_SECONDS = 1

# The bound on a whole run of the tool: two short suites and a restore.
TOOL_TIMEOUT_SECONDS = 120.0

# A test module that imports `calc` in a child with an empty environment, as a suite that
# starts Python processes of its own can: the tool's PYTHONDONTWRITEBYTECODE does not reach
# the child, so it writes bytecode of the mutation too.
CHILD_TEST_NAME = "test_child.py"

# How many times a test that needs a run to end in the second of the file's stamp tries.
FIT_ATTEMPTS = 20


def reset_signals() -> None:
    """Give a started process default dispositions for the signals a test may send."""
    for number in TOOL_SIGNALS:
        signal.signal(number, signal.SIG_DFL)


class ProjectTestCase(GitTestCase):
    """A Git repository holding a project of `calc.py` and its unittest suite, committed."""

    def setUp(self) -> None:
        super().setUp()
        self.project = self.repo = self.make_repo()
        self.scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calc = self.project / "calc.py"
        self.calc.write_text(CALC_SOURCE, encoding="utf-8")
        (self.project / "test_calc.py").write_text(TEST_CALC_SOURCE, encoding="utf-8")
        self.git("add", "-A")
        self.commit("add the project")
        self.suite = self.discover(self.project)

    def discover(self, project: Path) -> tuple[str, ...]:
        """The command that runs every test module in `project`."""
        return (
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            str(project),
            "-t",
            str(project),
        )

    def environment(self) -> dict[str, str]:
        """The environment every process gets: the fixture's Git settings, bytecode allowed."""
        return {
            name: value
            for name, value in os.environ.items()
            if name != "PYTHONDONTWRITEBYTECODE"
        }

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

    def add_hanging_test(self, target: str = "calc.py") -> None:
        """Commit `HANG_TEST_NAME` to the project, for a run that is to be killed.

        The test hangs while `target`, a copy of `calc.py` beside it, is mutated. A target
        other than `calc.py` is loaded from its file, since its name need not be one an
        import statement can spell.
        """
        pid_file = self.scratch / "suite.pid"
        partial = self.scratch / "suite.pid.partial"
        if target == "calc.py":
            load = "from calc import clamp\n"
        else:
            load = (
                "import importlib.util\n"
                "spec = importlib.util.spec_from_file_location(\n"
                f"    'target', os.path.join(os.path.dirname(__file__), {target!r})\n"
                ")\n"
                "module = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(module)\n"
                "clamp = module.clamp\n"
            )
        (self.project / HANG_TEST_NAME).write_text(
            "import os\n"
            "import time\n"
            "import unittest\n"
            "\n"
            f"{load}"
            "\n"
            "\n"
            "class HangTests(unittest.TestCase):\n"
            "    def test_hangs_while_mutated(self):\n"
            "        if clamp(-1) != 0:\n"
            f"            with open({str(partial)!r}, 'w') as handle:\n"
            "                handle.write(str(os.getpid()))\n"
            f"            os.replace({str(partial)!r}, {str(pid_file)!r})\n"
            f"            time.sleep({HANG_SECONDS})\n",
            encoding="utf-8",
        )
        self.git("add", HANG_TEST_NAME)
        self.commit("add the hanging test")

    def kill_mid_run(self, project: Path, target: str = "calc.py") -> str:
        """Kill the tool with `SIGKILL` while `target` in `project` holds a mutation.

        The run's test command is the hanging test alone, so `add_hanging_test` comes
        first, given the same `target`. The suite the kill orphaned is stopped too.
        Returns what the tool printed to stderr before it died.
        """
        pid_file = self.scratch / "suite.pid"
        log = self.scratch / "tool.stderr"
        with log.open("wb") as stderr:
            tool = subprocess.Popen(
                self.tool_command(
                    "--file",
                    str(project / target),
                    "--anchor",
                    SAME_LENGTH_ANCHOR,
                    "--with",
                    SAME_LENGTH_REPLACEMENT,
                    "--",
                    *self.discover(project),
                    "-p",
                    HANG_TEST_NAME,
                ),
                env=self.environment(),
                # The test starts no threads, so a preexec_fn is safe here.
                preexec_fn=reset_signals,  # noqa: PLW1509
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr,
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
        return log.read_text(encoding="utf-8")

    def printed_commands(self, stderr: str) -> list[str]:
        """Return the recovery commands in what the tool printed, failing unless there are three."""
        commands = [line.strip() for line in stderr.splitlines() if line.startswith("    git ")]
        self.assertEqual(len(commands), 3, stderr)
        return commands

    def run_from_elsewhere(self, commands: list[str]) -> None:
        """Run each command with `sh -c` from `/`, as pasted into a shell in another directory."""
        for command in commands:
            result = subprocess.run(
                ["sh", "-c", command],
                capture_output=True,
                check=False,
                cwd="/",
                env=self.environment(),
                stdin=subprocess.DEVNULL,
                text=True,
                timeout=WAIT_SECONDS,
            )
            self.assertEqual(result.returncode, 0, f"{command}: {result.stderr}")

    def mutate_under_calc_tests(self, project: Path) -> subprocess.CompletedProcess:
        """Disable `clamp`'s check in `project`, with `test_calc.py` alone as the suite."""
        return self.run_tool(
            "--file",
            str(project / "calc.py"),
            "--anchor",
            COVERED_ANCHOR,
            "--with",
            DISABLED,
            "--",
            *self.discover(project),
            "-p",
            "test_calc.py",
        )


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
        """The tool keeps its snapshot in the repository, not the work tree; only the
        interpreter's cache may appear there."""

        def listing() -> list[str]:
            """Name every path in the work tree, bar the interpreter's bytecode cache."""
            return sorted(
                str(entry.relative_to(self.project))
                for entry in self.project.rglob("*")
                if not {"__pycache__", ".git"} & set(entry.relative_to(self.project).parts)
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

    def setUp(self) -> None:
        super().setUp()
        self.log = self.scratch / "runs.log"
        # Where it exists, the suite stamps a mutated `calc.py` again before it imports it.
        self.restamp = self.scratch / "restamp"
        (self.project / CHILD_TEST_NAME).write_text(
            "import os\n"
            "import subprocess\n"
            "import time\n"
            "import unittest\n"
            "\n"
            "\n"
            "def setUpModule():\n"
            f"    with open({str(self.calc)!r}) as handle:\n"
            f"        mutated = handle.read() != {CALC_SOURCE!r}\n"
            f"    if mutated and os.path.exists({str(self.restamp)!r}):\n"
            f"        time.sleep(1 - time.time() % 1 + {SECOND_MARGIN_SECONDS})\n"
            f"        os.utime({str(self.calc)!r})\n"
            "\n"
            "\n"
            "def tearDownModule():\n"
            f"    stamp = int(os.stat({str(self.calc)!r}).st_mtime)\n"
            f"    with open({str(self.log)!r}, 'a') as handle:\n"
            "        handle.write(f'{stamp} {int(time.time())}\\n')\n"
            "\n"
            "\n"
            "class ChildTests(unittest.TestCase):\n"
            "    def test_clamps_in_a_child(self):\n"
            f"        printed = subprocess.check_output({self.child_command()!r}, env={{}})\n"
            "        self.assertEqual(printed.split(), [b'0'])\n",
            encoding="utf-8",
        )

    def child_command(self) -> list[str]:
        """The command that imports `calc` and prints `clamp(-1)`: 0, or -1 if mutated."""
        script = (
            f"import sys; sys.path.insert(0, {str(self.project)!r}); "
            "from calc import clamp; print(clamp(-1))"
        )
        return [sys.executable, "-c", script]

    def clamp_in_a_child(self) -> str:
        """Return what `clamp(-1)` gives in a child with an empty environment."""
        result = subprocess.run(
            self.child_command(),
            capture_output=True,
            check=True,
            env={},
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=WAIT_SECONDS,
        )
        return result.stdout.strip()

    def mutate_until_a_run_fits(self, index: int) -> subprocess.CompletedProcess:
        """Write `calc.py` afresh and mutate it, until one run of the suite ends in the whole
        second of the stamp `calc.py` had during it; return the tool's result for that attempt.

        `index` names the run: 0 for the baseline, 1 for the mutated run. That the run ended
        in that second is necessary for the tool's next write to come in it, and not proof
        that it did. Fails where no attempt fits, which is the machine's speed and not a
        fault in the tool.
        """
        for _ in range(FIT_ATTEMPTS):
            self.log.unlink(missing_ok=True)
            start_of_a_second()
            self.calc.write_text(CALC_SOURCE, encoding="utf-8")
            result = self.run_tool(
                "--file",
                str(self.calc),
                "--anchor",
                SAME_LENGTH_ANCHOR,
                "--with",
                SAME_LENGTH_REPLACEMENT,
                "--",
                *self.discover(self.project),
                "-p",
                CHILD_TEST_NAME,
            )
            runs = [
                tuple(map(int, line.split()))
                for line in self.log.read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(runs), 2, result.stderr)
            stamped, ended = runs[index]
            if stamped == ended:
                return result
        self.fail(
            f"in none of {FIT_ATTEMPTS} attempts did the run end in the second of the file's "
            "stamp: the machine was too slow, so the cache was never tested; this is not a "
            "fault found in the tool"
        )

    def test_same_length_mutation_in_the_originals_second_is_caught(self):
        """Bytecode of the original must not run in the mutation's place and give a false MISSED.

        The baseline ended in the second of the original's stamp. The mutating write most
        likely came in it too, but may have crossed into the next.
        """
        result = self.mutate_until_a_run_fits(0)
        self.assertEqual(result.returncode, mutate.EXIT_CAUGHT, result.stdout + result.stderr)

    def test_later_run_executes_the_original_after_a_fast_mutated_run(self):
        """Bytecode of the mutation must not run once the tool has exited.

        The mutated run ended in the second of the mutated file's stamp. The write that puts
        the file back most likely came in it too, but may have crossed into the next.
        """
        self.mutate_until_a_run_fits(1)
        self.assertEqual(self.clamp_in_a_child(), "0")

    def test_later_run_executes_the_original_where_the_suite_stamped_the_mutation(self):
        """The suite stamps the mutated file in a later second and caches it with that stamp, so
        the restored file must leave that second and not the one the tool wrote it in."""
        self.restamp.touch()
        self.mutate_until_a_run_fits(1)
        self.assertEqual(self.clamp_in_a_child(), "0")

    def test_a_mutation_just_after_caching_runs_until_killed(self):
        """A mutation written soon after the original was cached must still be what runs, so
        the suite hangs until killed; the printed commands then leave a project whose suite
        passes."""
        self.add_hanging_test()
        self.cache_calc()
        printed = self.kill_mid_run(self.project)
        self.run_from_elsewhere(self.printed_commands(printed))
        self.assertEqual(self.run_suite().returncode, 0)


class SlowReleaseTests(ProjectTestCase):
    """A signal to the tool's whole process group while Git deletes the ref."""

    def setUp(self) -> None:
        super().setUp()
        self.releasing = self.scratch / "releasing"
        hook = self.project / ".git" / "hooks" / "reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        # A delete is the transaction whose new value is all zeros.
        hook.write_text(
            "#!/bin/sh\n"
            '[ "$1" = prepared ] || exit 0\n'
            "while read -r _ new ref; do\n"
            '    case "$ref" in\n'
            f"    {mutate.REF_PREFIX}*)\n"
            '        [ -n "$(printf %s "$new" | tr -d 0)" ] && continue\n'
            f"        touch '{self.releasing}'\n"
            f"        sleep {SLOW_RELEASE_SECONDS}\n"
            "        ;;\n"
            "    esac\n"
            "done\n",
            encoding="utf-8",
        )
        hook.chmod(0o755)

    def test_the_slowed_release_still_gives_a_verdict(self):
        """The case below rests on the hook acting, and on the run passing without a signal."""
        result = self.mutate_calc(COVERED_ANCHOR, DISABLED)
        self.assertEqual(
            (result.returncode, self.releasing.exists(), self.refs()),
            (mutate.EXIT_CAUGHT, True, []),
        )

    def test_signal_to_the_process_group_during_a_slow_release_still_deletes_the_ref(self):
        """A Ctrl-C reaches every process in the terminal's foreground group: Git must live
        to delete the ref, and the tool must then exit by the signal, with no verdict."""
        log = self.scratch / "tool.stdout"
        with log.open("wb") as stdout:
            tool = subprocess.Popen(
                self.tool_command(
                    "--file",
                    str(self.calc),
                    "--anchor",
                    COVERED_ANCHOR,
                    "--with",
                    DISABLED,
                    "--",
                    *self.suite,
                ),
                env=self.environment(),
                # The test starts no threads, so a preexec_fn is safe here.
                preexec_fn=reset_signals,  # noqa: PLW1509
                # A group of its own, so the signal cannot reach the test runner.
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=subprocess.DEVNULL,
            )
        self.addCleanup(tool.wait, WAIT_SECONDS)
        self.addCleanup(tool.kill)
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.releasing.exists():
            if tool.poll() is not None:
                self.fail(f"the tool exited {tool.returncode} before it released the ref")
            if time.monotonic() >= deadline:
                self.fail("the tool never came to release the ref")
            time.sleep(0.02)
        os.killpg(tool.pid, signal.SIGINT)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertEqual(
            (tool.returncode, log.read_bytes(), self.refs(), self.calc_bytes()),
            (128 + signal.SIGINT, b"", [], CALC_SOURCE.encode()),
        )


class RecoveryTests(ProjectTestCase):
    """After a kill the tool cannot catch, the commands it printed are the way back."""

    def setUp(self) -> None:
        super().setUp()
        self.add_hanging_test()

    def test_recovers_with_the_printed_commands_after_sigkill(self):
        """The file has a staged change, an unstaged one and an unstaged execute bit: after
        the kill it holds the mutation and the ref exists, and the three printed commands
        put back its bytes and its mode, leave the index and `git status` as they were,
        and free the work tree for a run that gives a verdict."""
        self.calc.write_text(CALC_SOURCE + "# staged\n", encoding="utf-8")
        self.git("add", "calc.py")
        self.calc.write_text(CALC_SOURCE + "# staged\n# unstaged\n", encoding="utf-8")
        self.calc.chmod(0o755)
        # Run once first, so the interpreter's cache is already in `git status`.
        self.assertEqual(self.run_suite().returncode, 0)

        def state() -> tuple[bytes, int, str, str]:
            """The file's bytes and execute bit, `git status` and what is staged."""
            return (
                self.calc_bytes(),
                self.calc.stat().st_mode & 0o100,
                self.git("status", "--porcelain"),
                self.git("diff", "--cached"),
            )

        before = state()
        printed = self.kill_mid_run(self.project)
        killed = (
            SAME_LENGTH_REPLACEMENT.encode() in self.calc_bytes(),
            self.refs(),
        )
        self.run_from_elsewhere(self.printed_commands(printed))
        recovered = (state(), self.refs())
        again = self.mutate_under_calc_tests(self.project)
        self.assertEqual(
            (killed, recovered, again.returncode, self.calc_bytes()),
            (
                (True, [mutate.ref_name(self.project)]),
                (before, []),
                mutate.EXIT_CAUGHT,
                before[0],
            ),
            again.stderr,
        )

    def test_a_file_deleted_after_a_kill_is_refused_by_the_ref_and_recreated(self):
        """Where the file is deleted after the kill, the next run still refuses with the
        three commands rather than "is not a file", and they bring the file back as it
        was before the run."""
        before = self.calc_bytes()
        commands = self.printed_commands(self.kill_mid_run(self.project))
        self.calc.unlink()
        again = self.mutate_under_calc_tests(self.project)
        refused = (again.returncode, self.printed_commands(again.stderr))
        self.run_from_elsewhere(commands)
        self.assertEqual(
            (refused, self.calc_bytes(), self.refs()),
            ((mutate.EXIT_REFUSED, commands), before, []),
            again.stderr,
        )

    def test_the_next_run_after_a_kill_refuses_with_the_same_commands(self):
        """A caller that lost the commands gets them again by starting the tool again, with
        exit 2 and the file left as the kill left it."""
        commands = self.printed_commands(self.kill_mid_run(self.project))
        mutated = self.calc_bytes()
        again = self.mutate_under_calc_tests(self.project)
        self.assertEqual(
            (
                again.returncode,
                self.printed_commands(again.stderr),
                WAIT_FOR_LIVE_RUN in again.stderr,
                self.calc_bytes(),
            ),
            (mutate.EXIT_REFUSED, commands, False, mutated),
        )


class GlobNameRecoveryTests(ProjectTestCase):
    """The printed commands take the file's path literally, never as a pattern."""

    def test_the_printed_commands_leave_a_sibling_the_name_matches_as_a_glob(self):
        """`calc[1].py` is mutated and killed beside `calc1.py`, which its name matches as
        a glob and which holds an uncommitted edit: the printed commands put the first
        back and leave the second, edit and all.

        The sibling's name sorts before the target's. Git 2.43 matched the glob against
        such a sibling, and deleted it, but not against one sorting after the target.
        """
        target = self.project / "calc[1].py"
        sibling = self.project / "calc1.py"
        target.write_text(CALC_SOURCE, encoding="utf-8")
        sibling.write_text(CALC_SOURCE, encoding="utf-8")
        self.git("add", target.name, sibling.name)
        self.commit("add the glob-named copy and its sibling")
        self.add_hanging_test(target.name)
        edited = CALC_SOURCE + "# uncommitted\n"
        sibling.write_text(edited, encoding="utf-8")
        commands = self.printed_commands(self.kill_mid_run(self.project, target.name))
        self.run_from_elsewhere(commands)
        self.assertEqual(
            (
                target.read_text(encoding="utf-8"),
                sibling.read_text(encoding="utf-8") if sibling.exists() else None,
                self.refs(),
            ),
            (CALC_SOURCE, edited, []),
        )


class WorkTreeTests(ProjectTestCase):
    """Each work tree of a repository has a ref of its own, which every work tree's `git gc` keeps."""

    def test_a_linked_work_tree_has_its_own_ref_and_survives_gc(self):
        """A run killed in a linked work tree leaves that tree's ref: a `git gc` in the main
        work tree keeps the snapshot, a run in the main work tree is not refused, and the
        commands printed in the linked tree still put its file back."""
        self.add_hanging_test()
        linked = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "linked"
        self.git("worktree", "add", "--quiet", "-b", "linked", str(linked))
        printed = self.kill_mid_run(linked)
        left = self.refs()
        self.git("gc", "--quiet", "--prune=now")
        main = self.mutate_under_calc_tests(self.project)
        mutated = SAME_LENGTH_REPLACEMENT.encode() in (linked / "calc.py").read_bytes()
        self.run_from_elsewhere(self.printed_commands(printed))
        self.assertEqual(
            (
                left,
                main.returncode,
                mutated,
                (linked / "calc.py").read_bytes(),
                self.refs(),
            ),
            (
                [mutate.ref_name(linked)],
                mutate.EXIT_CAUGHT,
                True,
                CALC_SOURCE.encode(),
                [],
            ),
            main.stderr,
        )


if __name__ == "__main__":
    unittest.main()
