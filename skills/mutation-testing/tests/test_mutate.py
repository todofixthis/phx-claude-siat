"""Tests for mutate.py.

`unittest` rather than pytest, so the tests need nothing beyond the standard library.
Run from the repo root:

    uv run --directory skills/mutation-testing python -m unittest discover -s tests -t .

`mutate()` takes the file to mutate as an argument and the suite to run as another, and
finds the repository from the file (ADR 024), so these tests never chdir: the one that
starts the tool in a subdirectory gives that directory to the subprocess. The tool has no
default command: one would recurse into the suite currently executing. Every file a run
mutates sits in a Git repository the test made in a temporary directory, with the user's
Git configuration kept out, so no test leaves a ref or a change in a repository that is
not its own.

The tests that send signals start the tool as a subprocess and signal only that process:
a signal sent to the test runner would stop the suite. Every wait they make is bounded, so
a tool that never exits fails its test rather than hanging the run.

The stand-in commands below write to **stderr** in the shape unittest really produces —
the progress line, a rule of `=` before each failing case's header, qualified case names, a
docstring line, a traceback, and a rule of `-` before the summary. unittest puts its whole
result block on stderr and leaves stdout empty, so a fixture that prints to stdout
exercises none of the parsing this module exists to do. The shape was read from
`python -m unittest` on Python 3.12, 3.13 and 3.14, which print it alike.
"""

import contextlib
import errno
import fcntl
import io
import json
import os
import resource
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import IO

import mutate as mutate_module
from mutate import (
    CAUGHT_SIGNALS,
    CPU_CAP_CAUSE,
    CPU_CAP_POSSIBLE_CAUSE,
    CPU_LIMIT_SECONDS,
    DRAIN_GRACE_SECONDS,
    DROPPED_HEAD_NOTE,
    EXIT_CAUGHT,
    EXIT_NOT_CAUGHT,
    EXIT_NOT_RESTORED,
    EXIT_REFUSED,
    GIT_IDENTITY,
    KILLED_RUN_NOTE,
    MEMORY_CAP_REJECTED_NOTE,
    MEMORY_LIMIT_BYTES,
    MINIMUM_PYTHON,
    NOTHING_DONE,
    OUTPUT_CAPTURE_BYTES,
    OUTPUT_TAIL_BYTES,
    OUTPUT_TAIL_LINES,
    RECURSION_FLAG,
    REF_ID_LENGTH,
    REF_PREFIX,
    VERDICT_CAUGHT,
    VERDICT_MISSED,
    VERDICT_UNKNOWN,
    WRAPPED_SIGXCPU_EXIT,
    CommandNotStarted,
    Interrupted,
    NotRestored,
    OutputTail,
    Refusal,
    Stop,
    Tracked,
    capped_limit,
    check_baseline,
    child_has_exited,
    claim_ref,
    ended_like_the_cpu_cap,
    existing_ref_message,
    file_is_locked,
    file_lock,
    file_mode,
    find_occurrences,
    git,
    guard_against_recursion,
    locate,
    main,
    memory_cap_applies,
    mutate,
    not_put_back_message,
    plan_mutation,
    print_stderr,
    print_stdout,
    probe_starts,
    put_back,
    raise_if_stopped,
    read_until_exit,
    record_signal,
    recovery_commands,
    recovery_text,
    ref_exists,
    ref_name,
    ref_target,
    refuse_existing_ref,
    refuse_unrestorable,
    refuse_unwritable_directory,
    reinstate_handlers,
    release_ref,
    report,
    require_python,
    resolve_command,
    run_tests,
    snapshot_path,
    stamp_apart,
    stop_group,
    summary_counts,
    take_snapshot,
    unexpected_failure_message,
    whole_second,
)

# A source file small enough to assert whole, carrying the anchor twice so a test can
# tell "replaced the first" from "replaced them all".
SOURCE = "if guard:\n    raise ValueError\nif guard:\n    pass\n"
ANCHOR = "if guard:"
REPLACEMENT = "if False:"

# The rules unittest prints: one of `=` above each failing case's header, one of `-`
# beneath the header and above the summary.
HEADER_RULE = "=" * 70 + "\n"
SUMMARY_RULE = "-" * 70 + "\n"

# What unittest actually emits: the progress line, the case name qualified by module and
# class under a rule, the docstring beneath it, and a traceback. All on stderr.
REAL_FAILURE = (
    "F\n"
    f"{HEADER_RULE}"
    "FAIL: test_thing_fails (test_demo.DemoTests.test_thing_fails)\n"
    "A scenario.\n"
    f"{SUMMARY_RULE}"
    "Traceback (most recent call last):\n"
    '  File "test_demo.py", line 5, in test_thing_fails\n'
    "    self.assertEqual(1, 2)\n"
    "AssertionError: 1 != 2\n"
    "\n"
    f"{SUMMARY_RULE}"
    "Ran 1 test in 0.001s\n"
    "\n"
    "FAILED (failures=1)\n"
)
QUALIFIED_NAME = "test_thing_fails (test_demo.DemoTests.test_thing_fails)"


def emitting(text: str, code: int) -> tuple[str, ...]:
    """A command writing `text` to stderr and exiting with `code`, as unittest does."""
    return ("python3", "-c", f"import sys; sys.stderr.write({text!r}); sys.exit({code})")


PASSES_OUTPUT = f".\n{SUMMARY_RULE}Ran 1 test in 0.001s\n\nOK\n"
PASSES = emitting(PASSES_OUTPUT, 0)
FAILS = emitting(REAL_FAILURE, 1)
FAILS_TWICE_OUTPUT = (
    f"FE\n{HEADER_RULE}ERROR: test_b (m.C.test_b)\n{SUMMARY_RULE}Traceback\n\n"
    f"{HEADER_RULE}FAIL: test_a (m.C.test_a)\n{SUMMARY_RULE}Traceback\n\n"
    f"{SUMMARY_RULE}Ran 2 tests in 0.001s\n\nFAILED (failures=1, errors=1)\n"
)

# What the unmutated run of `PASSES` reports: one test run, none skipped.
ONE_TEST_RAN = (1, 0)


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


def recording(
    path: Path, record: Path, expression: str, *, every_run: bool = False
) -> tuple[str, ...]:
    """A `reacting` command that also appends the value of `expression` to `record`.

    It records only while `path` is changed, or on every run where `every_run` is set.
    `expression` is evaluated in the child, with `os` and `Path` imported.
    """
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        f"unchanged = Path({str(path)!r}).read_bytes() == {path.read_bytes()!r}\n"
        f"if {every_run!r} or not unchanged:\n"
        f"    with open({str(record)!r}, 'a') as handle:\n"
        f"        handle.write(str({expression}) + '\\n')\n"
        f"sys.stderr.write({PASSES_OUTPUT!r} if unchanged else {REAL_FAILURE!r})\n"
        "sys.exit(0 if unchanged else 1)\n"
    )
    return ("python3", "-c", script)


def counting(log: Path, command: tuple[str, ...]) -> tuple[str, ...]:
    """`command`, preceded by a line appended to `log` each time it is started."""
    return ("sh", "-c", 'echo ran >> "$1"; shift; exec "$@"', "sh", str(log), *command)


# As unittest prints it: the progress line and a rule come first, so the ERROR line is not
# at the start of the output.
UNIMPORTABLE_OUTPUT = (
    "E\n"
    f"{HEADER_RULE}"
    "ERROR: test_demo (unittest.loader._FailedTest.test_demo)\n"
    f"{SUMMARY_RULE}"
    "ImportError: Failed to import test module: test_demo\n"
    "\n"
    f"{SUMMARY_RULE}"
    "Ran 1 test in 0.001s\n"
    "\n"
    "FAILED (errors=1)\n"
)
UNIMPORTABLE = emitting(UNIMPORTABLE_OUTPUT, 1)

# A suite that fails *because a test raised ImportError* — caught, not uncollectable.
IMPORT_ERROR_OUTPUT = (
    "E\n"
    f"{HEADER_RULE}"
    "ERROR: test_optional (m.C.test_optional)\n"
    f"{SUMMARY_RULE}"
    "ImportError: no such optional dependency\n"
    "\n"
    f"{SUMMARY_RULE}"
    "Ran 1 test in 0.001s\n"
    "\n"
    "FAILED (errors=1)\n"
)
RAISES_IMPORT_ERROR = emitting(IMPORT_ERROR_OUTPUT, 1)

# A real catch whose assertion message quotes unittest's import-failure wording, as an
# `assertIn` on that wording does when it fails. Caught, not uncollectable.
QUOTES_IMPORT_FAILURE_OUTPUT = (
    "F\n"
    f"{HEADER_RULE}"
    "FAIL: test_reports_it (m.C.test_reports_it)\n"
    f"{SUMMARY_RULE}"
    "AssertionError: 'Failed to import test module' not found in ''\n"
    "\n"
    f"{SUMMARY_RULE}"
    "Ran 1 test in 0.001s\n"
    "\n"
    "FAILED (failures=1)\n"
)

# A real catch whose assertion message quotes unittest's ERROR line for a module it could
# not load, mid-line as a failure message puts it. Caught, not uncollectable.
QUOTES_COLLECTION_LINE_OUTPUT = (
    "F\n"
    f"{HEADER_RULE}"
    "FAIL: test_reports_it (m.C.test_reports_it)\n"
    f"{SUMMARY_RULE}"
    "AssertionError: 'ERROR: test_demo (unittest.loader._FailedTest.test_demo)' not found\n"
    "\n"
    f"{SUMMARY_RULE}"
    "Ran 1 test in 0.001s\n"
    "\n"
    "FAILED (failures=1)\n"
)

# The mutation most tests make, and the file it leaves while the mutated run is going.
TARGET = "raise ValueError"
TARGET_REPLACEMENT = "pass"
# As long as `TARGET`, so only the modification time tells the bytecode of one from the other.
SAME_LENGTH_REPLACEMENT = "pass  # no error"
MUTATED_SOURCE = SOURCE.replace(TARGET, TARGET_REPLACEMENT)

# A whole second no test can run in.
OLD_SECOND = 1_000_000_000

# A modification time 50 ns short of `ROUNDED_UP_SECOND`, which importlib rounds up to it.
ROUNDED_UP_SECOND = 1_700_000_001
ROUNDED_UP_MTIME_NS = ROUNDED_UP_SECOND * 1_000_000_000 - 50

# How far past a whole second to start, so the file system's clock, which can trail the
# one `time.time` reads by a tick, has reached it too.
SECOND_MARGIN_SECONDS = 0.05

# What only the live-run refusal says; the dead-run text also says "wait", for the index lock.
WAIT_FOR_LIVE_RUN = "wait for it to exit"

# What the warning says where the restored file's modification time did not move.
STALE_TIME_WARNING = "its modification time could not be moved into a new second"

# The tool as a consumer runs it: a script beside this directory, not the imported module.
SKILL_DIR = Path(__file__).resolve().parents[1]
MUTATE_SCRIPT = SKILL_DIR / "mutate.py"

# Long enough that a suite the tool failed to stop is still running when it is checked.
SLEEP_SECONDS = 30

# The bound on every wait a test makes, so a tool that never exits fails its test.
WAIT_SECONDS = 15.0

# Reset in every process a test starts: a job a non-interactive shell backgrounds inherits
# SIGINT as ignored, and the test would then wait out its sleep.
TOOL_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


# A probe script that fails whether or not the cap is set.
FAILING_PROBE_SCRIPT = "raise SystemExit(1)"


def rejecting_the_memory_cap() -> contextlib.AbstractContextManager:
    """Make `resource.setrlimit` reject the address-space cap alone, as macOS does.

    A child forked while this is in force inherits the patch, so the rejection happens in
    the child, where the real one would.
    """
    real_setrlimit = resource.setrlimit

    def setrlimit(kind: int, limits: tuple[int, int]) -> None:
        """Refuse `RLIMIT_AS` with the error macOS gives; set any other limit as usual."""
        if kind == resource.RLIMIT_AS:
            raise ValueError("current limit exceeds maximum limit")
        real_setrlimit(kind, limits)

    return unittest.mock.patch("mutate.resource.setrlimit", side_effect=setrlimit)


def default_signals() -> None:
    """Give a process a test starts the default disposition for each signal it may be sent."""
    for number in TOOL_SIGNALS:
        signal.signal(number, signal.SIG_DFL)


def sleeping(pid_file: Path, passes_while: Path | None = None) -> tuple[str, ...]:
    """A command that starts a grandchild sleeping, records its PID in `pid_file`, and waits.

    Where `passes_while` is given, the command instead passes while that file holds the
    bytes it holds now, so the grandchild starts only in the mutated run. The PID file is
    renamed into place, so a reader never sees it half written.
    """
    partial = pid_file.with_name(pid_file.name + ".partial")
    lines = ["import os, subprocess, sys", "from pathlib import Path"]
    if passes_while is not None:
        lines += [
            f"if Path({str(passes_while)!r}).read_bytes() == {passes_while.read_bytes()!r}:",
            f"    sys.stderr.write({PASSES_OUTPUT!r})",
            "    sys.exit(0)",
        ]
    lines += [
        f"child = subprocess.Popen(['sleep', '{SLEEP_SECONDS}'])",
        f"Path({str(partial)!r}).write_text(str(child.pid))",
        f"os.replace({str(partial)!r}, {str(pid_file)!r})",
        "child.wait()",
    ]
    return ("python3", "-c", "\n".join(lines))


def stopped(pid: int) -> bool:
    """Wait, bounded, for `pid` to stop; return whether it did.

    A killed orphan can linger as a zombie where PID 1 never reaps, so a zombie counts as
    stopped; and death is asynchronous, so it is allowed a moment.
    """
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        state = subprocess.run(
            ("ps", "-o", "stat=", "-p", str(pid)),
            capture_output=True,
            check=False,
            text=True,
        ).stdout.strip()
        if not state or state.startswith("Z"):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def kill_quietly(pid: int) -> None:
    """SIGKILL `pid`, where it is still there to kill."""
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


class BrokenStream(io.StringIO):
    """A stream whose reader has gone, as stderr is once a pipe's far end closes."""

    def write(self, text: str) -> int:
        """Fail as a write to a closed pipe does."""
        raise BrokenPipeError(32, "Broken pipe")


class BreaksAfterTheVerdictStream(io.StringIO):
    """A stream whose reader goes once the verdict line is through, as `head -1` does."""

    def write(self, text: str) -> int:
        """Take the verdict line, and fail on the indented lines that follow it."""
        if text.startswith("    "):
            raise BrokenPipeError(32, "Broken pipe")
        return super().write(text)


def hold_file_lock(test: unittest.TestCase, path: Path) -> None:
    """Hold the lock on the file itself for the rest of `test`, as a run mutating it does."""
    descriptor = os.open(path, os.O_RDWR)
    test.addCleanup(os.close, descriptor)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def file_lock_is_free(path: Path) -> bool:
    """Return whether the lock on the file itself can be taken now."""
    descriptor = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(descriptor)
    return True


def move_top_below(test: "GitRepoTestCase") -> Path:
    """Aim the fixture's `core.worktree` at its `sub` directory; return its `other` one.

    Git then reports `sub` as the top for any directory of the repository, `other`
    included, so a file in `other` is outside the top Git reports.
    """
    (test.repo / "sub").mkdir()
    other = test.repo / "other"
    other.mkdir()
    test.git("config", "core.worktree", str(test.repo / "sub"))
    return other


def outside_top_message(test: "GitRepoTestCase", path: Path) -> str:
    """The refusal for `path`, a file `move_top_below` placed outside the top."""
    return (
        f"{path} is not under the work tree Git reports, {test.repo / 'sub'}; give the "
        f"path as it is spelled on disk; {NOTHING_DONE}"
    )


def start_of_a_second() -> None:
    """Sleep until just past the next whole second."""
    time.sleep(1 - time.time() % 1 + SECOND_MARGIN_SECONDS)


def blocked_signals() -> set[int]:
    """Return the signals this thread has blocked, changing nothing."""
    return set(signal.pthread_sigmask(signal.SIG_BLOCK, ()))


class SourceFileTestCase(unittest.TestCase):
    """A throwaway source file for a mutation to be applied to and restored."""

    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "subject.py"
        self.path.write_bytes(SOURCE.encode("utf-8"))

    def source(self) -> str:
        """Read the subject back as text."""
        return self.path.read_text(encoding="utf-8")


class GitTestCase(unittest.TestCase):
    """Git kept away from the user's configuration and repository, plus helpers that run it.

    No identity is configured, and `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` point at the
    null device for the whole test, so a test passing proves the tool needs none. Only the
    fixture's own commits name one. A subclass sets `self.repo` to the repository the
    helpers act on by default.
    """

    repo: Path

    def setUp(self) -> None:
        self.enterContext(
            unittest.mock.patch.dict(
                os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
            )
        )
        # A hook runs the suite under `git commit`, which sets GIT_INDEX_FILE and more,
        # and the fixture's commands would act on that repository instead.
        for name in mutate_module.local_environment_names():
            os.environ.pop(name, None)

    def make_repo(self) -> Path:
        """Initialise an empty repository in a new temporary directory and return it."""
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.git("init", "--quiet", directory=directory)
        return directory

    def commit(self, message: str, directory: Path | None = None) -> None:
        """Commit what is staged, naming the fixture as its author."""
        self.git(
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=fixture@localhost",
            "commit",
            "--quiet",
            "-m",
            message,
            directory=directory,
        )

    def git(self, *arguments: str, directory: Path | None = None) -> str:
        """Run Git in `directory` (the repository by default) and return its standard output."""
        result = subprocess.run(
            ["git", "-C", str(directory or self.repo), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout

    def refs(self, directory: Path | None = None) -> list[str]:
        """Name the tool's refs in the repository: none, unless a run holds or left one."""
        return self.git(
            "for-each-ref", "--format=%(refname)", REF_PREFIX, directory=directory
        ).split()


class GitRepoTestCase(GitTestCase):
    """A real Git repository in a temporary directory, holding one committed `module.py`."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = self.make_repo()
        self.path = self.repo / "module.py"
        self.path.write_text(SOURCE, encoding="utf-8")
        self.git("add", "module.py")
        self.commit("add module")

    def source(self) -> str:
        """Read `module.py` back as text."""
        return self.path.read_text(encoding="utf-8")

    def leave_killed(self) -> Tracked:
        """Leave the fixture as a killed run does: the ref claimed, the file mutated."""
        tracked = locate(self.path)
        claim_ref(tracked, take_snapshot(tracked))
        self.path.write_bytes(MUTATED_SOURCE.encode("utf-8"))
        return tracked

    def recovery_lines(self) -> list[str]:
        """Return the three commands that recover `module.py`, as the tool prints them."""
        return recovery_commands(self.repo, ref_name(self.repo), "module.py").splitlines()


class ToolProcessTestCase(GitRepoTestCase):
    """The repository above, plus the tool started as a subprocess the test may signal."""

    def setUp(self) -> None:
        super().setUp()
        self.pid_file = self.path.parent / "grandchild.pid"

    def environment(self) -> dict[str, str]:
        """The environment a subprocess gets: the fixture's Git settings, bytecode allowed."""
        return {
            name: value
            for name, value in os.environ.items()
            if name != "PYTHONDONTWRITEBYTECODE"
        }

    def start_tool(
        self,
        command: tuple[str, ...],
        ignored: tuple[signal.Signals, ...] = (),
        stderr: int | IO[bytes] = subprocess.DEVNULL,
    ) -> subprocess.Popen:
        """Start a mutation run of the fixture as a subprocess, killed in cleanup.

        What the tool prints to stderr is dropped, unless `stderr` gives it somewhere to go.
        """

        def reset_signals() -> None:
            """Give the tool default dispositions, bar the ones the test ignores."""
            for number in TOOL_SIGNALS:
                signal.signal(number, signal.SIG_IGN if number in ignored else signal.SIG_DFL)

        process = subprocess.Popen(
            (sys.executable, str(MUTATE_SCRIPT), "--file", str(self.path))
            + ("--anchor", TARGET, "--with", TARGET_REPLACEMENT, "--", *command),
            env=self.environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr,
            # The test starts no threads, so a preexec_fn is safe here.
            preexec_fn=reset_signals,  # noqa: PLW1509
        )
        self.addCleanup(self.stop_tool, process)
        return process

    def run_tool_with_dead_stderr(
        self, anchor: str, command: tuple[str, ...], *, unbuffered: bool
    ) -> subprocess.CompletedProcess:
        """Run a mutation of the fixture to its exit, with stderr a pipe nobody reads.

        The read end is closed before the tool starts, so every write the tool makes to
        stderr fails as a write does once the reader of a pipeline has gone. Buffered, the
        text of a failed write stays in the buffer for the interpreter to flush at exit;
        with `unbuffered`, nothing is kept. Set either way here, so the test does not
        depend on whether the environment running it sets `PYTHONUNBUFFERED`.
        """
        environment = self.environment()
        environment.pop("PYTHONUNBUFFERED", None)
        if unbuffered:
            environment["PYTHONUNBUFFERED"] = "1"
        read_end, write_end = os.pipe()
        os.close(read_end)
        try:
            return subprocess.run(
                (sys.executable, str(MUTATE_SCRIPT), "--file", str(self.path))
                + ("--anchor", anchor, "--with", TARGET_REPLACEMENT, "--", *command),
                check=False,
                env=environment,
                # The test starts no threads, so a preexec_fn is safe here.
                preexec_fn=default_signals,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=write_end,
                text=True,
                timeout=WAIT_SECONDS,
            )
        finally:
            os.close(write_end)

    def run_tool_with_dead_stdout(
        self, *arguments: str, unbuffered: bool
    ) -> subprocess.CompletedProcess:
        """Run the tool on the fixture to its exit, with stdout a pipe nobody reads.

        The read end is closed before the tool starts, as it is once `grep -q` has seen
        its match. Block-buffered, the write fails when the tool flushes; with
        `unbuffered`, it fails at the `print`.
        """
        environment = self.environment()
        environment.pop("PYTHONUNBUFFERED", None)
        if unbuffered:
            environment["PYTHONUNBUFFERED"] = "1"
        read_end, write_end = os.pipe()
        os.close(read_end)
        try:
            return subprocess.run(
                (sys.executable, str(MUTATE_SCRIPT), "--file", str(self.path), *arguments),
                check=False,
                env=environment,
                # The test starts no threads, so a preexec_fn is safe here.
                preexec_fn=default_signals,
                stdin=subprocess.DEVNULL,
                stdout=write_end,
                stderr=subprocess.PIPE,
                text=True,
                timeout=WAIT_SECONDS,
            )
        finally:
            os.close(write_end)

    def stop_tool(self, process: subprocess.Popen) -> None:
        """Kill the tool where a failed test left it running, and reap it."""
        if process.poll() is None:
            process.kill()
        process.wait(timeout=WAIT_SECONDS)

    def wait_for_grandchild(self, process: subprocess.Popen) -> int:
        """Wait, bounded, for the suite to start its grandchild; return the grandchild's PID."""
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.pid_file.exists():
            if process.poll() is not None:
                self.fail(f"the tool exited {process.returncode} before the suite slept")
            if time.monotonic() >= deadline:
                self.fail("the suite never started its grandchild")
            time.sleep(0.02)
        pid = int(self.pid_file.read_text(encoding="utf-8"))
        self.addCleanup(kill_quietly, pid)
        return pid


class PrintStderrTests(unittest.TestCase):
    """Unit tests for ``print_stderr()``: a message that cannot be printed changes nothing."""

    def test_prints_the_text_and_a_newline(self):
        """The fixture passes: on a working stderr the message arrives whole."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            print_stderr("a message")
        self.assertEqual(err.getvalue(), "a message\n")

    def test_returns_where_the_reader_has_gone(self):
        """A broken pipe raised here would escape `main` and exit 1, which means a verdict."""
        with contextlib.redirect_stderr(BrokenStream()):
            self.assertIsNone(print_stderr("a message"))

    def test_returns_where_the_stream_is_closed(self):
        """A closed stream raises ValueError, which must not end the run either."""
        stream = io.StringIO()
        stream.close()
        with unittest.mock.patch("sys.stderr", stream):
            self.assertIsNone(print_stderr("a message"))


class PrintStdoutTests(unittest.TestCase):
    """Unit tests for ``print_stdout()``: a verdict that cannot be printed changes no exit code."""

    def test_prints_the_text_and_a_newline(self):
        """The fixture passes: on a working stdout the line arrives whole."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            print_stdout("a verdict")
        self.assertEqual(out.getvalue(), "a verdict\n")

    def test_flushes_what_it_prints(self):
        """Left in the buffer, a line fails at interpreter exit, which changes the exit code."""
        out = unittest.mock.Mock(spec=io.StringIO)
        with contextlib.redirect_stdout(out):
            print_stdout("a verdict")
        out.flush.assert_called()

    def test_returns_where_the_reader_has_gone(self):
        """A broken pipe raised here would escape `main` as an unexpected failure."""
        with contextlib.redirect_stdout(BrokenStream()):
            self.assertIsNone(print_stdout("a verdict"))

    def test_returns_where_the_stream_is_closed(self):
        """A closed stream raises ValueError, which must not end the run either."""
        stream = io.StringIO()
        stream.close()
        with unittest.mock.patch("sys.stdout", stream):
            self.assertIsNone(print_stdout("a verdict"))

    def test_returns_where_there_is_no_stdout(self):
        """Closed at startup, stdout is None, and there is nothing to flush."""
        with unittest.mock.patch("sys.stdout", None):
            self.assertIsNone(print_stdout("a verdict"))

    def test_stops_writing_to_a_stream_that_failed(self):
        """A later line must not raise again, nor wait in a buffer to fail at exit."""
        with unittest.mock.patch("sys.stdout", BrokenStream()):
            print_stdout("a verdict")
            self.assertIsNone(sys.stdout)


class FindOccurrencesTests(unittest.TestCase):
    """Unit tests for ``find_occurrences()``."""

    def test_returns_the_index_of_each_match(self):
        """The caller indexes into this list, so the positions must be the real ones."""
        self.assertEqual(find_occurrences("abcabc", "abc"), [0, 3])

    def test_counts_overlapping_matches(self):
        """An anchor that overlaps itself names more than one place, and each must be counted."""
        self.assertEqual(find_occurrences("aaaa", "aa"), [0, 1, 2])

    def test_returns_nothing_when_absent(self):
        """The empty list is what the caller turns into its mistyped-anchor error."""
        self.assertEqual(find_occurrences("abc", "xyz"), [])

    def test_returns_nothing_for_an_empty_needle(self):
        """`find` matches it everywhere and advances by zero, so the search would not end."""
        self.assertEqual(find_occurrences("abc", ""), [])


class PlanMutationTests(SourceFileTestCase):
    """Unit tests for ``plan_mutation()``."""

    def plan(self, anchor: str, replacement: str) -> bytes:
        """Return the mutated bytes `plan_mutation` plans for the fixture."""
        _, mutated = plan_mutation(self.path, anchor, replacement)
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
        original, _ = plan_mutation(self.path, "raise ValueError", "pass")
        self.assertEqual(original, SOURCE.encode("utf-8"))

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

    def test_rejects_an_anchor_that_overlaps_itself(self):
        """Two overlapping matches are two places, so mutating the first is a guess."""
        self.path.write_bytes(b"grid = [[0], [0], [0]]\n")
        with self.assertRaises(Refusal) as raised:
            plan_mutation(self.path, "[0], [0]", "[1], [1]")
        self.assertIn("appears 2 times", str(raised.exception))

    def test_refuses_a_replacement_that_is_not_utf8(self):
        """A byte that is not UTF-8 arrives as a lone surrogate, which no UTF-8 file can hold."""
        with self.assertRaises(Refusal) as raised:
            plan_mutation(self.path, TARGET, "pass  # \udcff")
        self.assertIn("--with is not valid UTF-8", str(raised.exception))

    def test_refuses_an_anchor_that_is_not_utf8(self):
        """The anchor is refused for what it is, not as text the file happens not to hold."""
        with self.assertRaises(Refusal) as raised:
            plan_mutation(self.path, "raise \udcff", TARGET_REPLACEMENT)
        self.assertIn("--anchor is not valid UTF-8", str(raised.exception))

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
        original, mutated = plan_mutation(self.path, "raise ValueError", "pass")
        self.assertEqual(mutated, b"if guard:\r\n    pass\r\n")
        self.assertEqual(original, b"if guard:\r\n    raise ValueError\r\n")

    def test_treats_the_anchor_as_literal_text(self):
        """`str.replace`, not a regex — a later refactor to `re.sub` would break this."""
        self.path.write_bytes(b"value = a.*b\n")
        self.assertEqual(self.plan("a.*b", "c"), b"value = c\n")


class CheckBaselineTests(unittest.TestCase):
    """Unit tests for ``check_baseline()``: the unmutated run every mutation rests on."""

    def refusal_and_stderr(
        self, command: tuple[str, ...], *, memory_cap: bool = True, **kwargs: float
    ) -> tuple[str, str]:
        """Return the message `check_baseline` refuses `command` with, and what it printed."""
        err = io.StringIO()
        with self.assertRaises(Refusal) as raised, contextlib.redirect_stderr(err):
            check_baseline(command, memory_cap=memory_cap, **kwargs)
        return str(raised.exception), err.getvalue()

    def refusal(
        self, command: tuple[str, ...], *, memory_cap: bool = True, **kwargs: float
    ) -> str:
        """Return the message `check_baseline` refuses `command` with."""
        return self.refusal_and_stderr(command, memory_cap=memory_cap, **kwargs)[0]

    def test_accepts_a_passing_unittest_run(self):
        """The ordinary case: a passing suite is accepted, and its counts returned to compare."""
        self.assertEqual(check_baseline(PASSES, memory_cap=True), ONE_TEST_RAN)

    def test_returns_how_many_tests_ran_and_were_skipped(self):
        """The mutated run is compared with these, so they must be the summary's own."""
        output = f"..s\n{SUMMARY_RULE}Ran 3 tests in 0.001s\n\nOK (skipped=1)\n"
        self.assertEqual(check_baseline(emitting(output, 0), memory_cap=True), (3, 1))

    def test_refuses_a_run_whose_every_test_was_skipped(self):
        """Skipped tests pass whatever the source holds, so every mutation would be MISSED."""
        output = f"ss\n{SUMMARY_RULE}Ran 2 tests in 0.000s\n\nOK (skipped=2)\n"
        self.assertIn("was skipped", self.refusal(emitting(output, 0)))

    def test_reads_the_summary_from_stderr_alone(self):
        """A test that prints a `Ran 0 tests` line to stdout has not replaced unittest's own."""
        script = (
            "import sys\n"
            "print('Ran 0 tests in 0.000s')\n"
            f"sys.stderr.write({PASSES_OUTPUT!r})\n"
        )
        self.assertEqual(
            check_baseline(("python3", "-c", script), memory_cap=True), ONE_TEST_RAN
        )

    def test_refuses_a_summary_line_on_stdout_alone(self):
        """unittest writes its summary to stderr, so one on stdout alone is not unittest's."""
        script = f"import sys; sys.stdout.write({PASSES_OUTPUT!r})"
        self.assertIn(
            "printed no `Ran N tests` line on stderr", self.refusal(("python3", "-c", script))
        )

    def test_reads_the_last_summary_line(self):
        """A test that writes a `Ran 0 tests` line to stderr does so before unittest's own."""
        output = "Ran 0 tests in 0.000s\n" + PASSES_OUTPUT
        self.assertEqual(check_baseline(emitting(output, 0), memory_cap=True), ONE_TEST_RAN)

    def test_names_the_cpu_cap_for_a_suite_a_wrapper_reports_as_killed(self):
        """`uv run` and `sh -c` turn a child's SIGKILL into exit 137, which is the same kill."""
        message = self.refusal(("sh", "-c", "sh -c 'kill -9 $$'; exit $?"))
        self.assertEqual(
            ("exited 137" in message, "CPU time is the likely cause" in message), (True, True)
        )

    def test_refuses_a_suite_that_already_fails(self):
        """A suite failing before the mutation reports CAUGHT for a check no test covers."""
        self.assertIn("Narrow it to tests that pass", self.refusal(FAILS))

    def test_shows_why_a_failing_suite_failed(self):
        """The refusal alone does not say which test failed, or that the suite crashed."""
        _, err = self.refusal_and_stderr(FAILS)
        self.assertIn("AssertionError: 1 != 2", err)

    def test_does_not_blame_the_cap_it_did_not_set(self):
        """Where the system rejected the memory cap the suite ran without one, so naming it
        as the likely cause would send the reader after a limit that was never there."""
        message = self.refusal(FAILS, memory_cap=False)
        self.assertNotIn("GiB", message)

    def test_names_the_memory_cap_where_it_was_set(self):
        """A suite can pass by hand and fail under the cap, and nothing else says so."""
        message = self.refusal(FAILS, memory_cap=True)
        self.assertIn(
            "Where the tests pass when run by hand, the tool's "
            f"{MEMORY_LIMIT_BYTES // 2**30} GiB cap on address space is the likely cause",
            message,
        )

    def killed_by(self, number: signal.Signals) -> tuple[str, ...]:
        """A command that prints a passing unittest summary, then dies by signal `number`.

        The signal goes to the command's own process, never to the test runner. Its
        disposition is reset first, bar SIGKILL's, which cannot be set.
        """
        reset = "" if number == signal.SIGKILL else f"signal.signal({int(number)}, 0)\n"
        script = (
            "import os, signal, sys\n"
            f"sys.stderr.write({PASSES_OUTPUT!r})\n"
            "sys.stderr.flush()\n"
            f"{reset}"
            f"os.kill(os.getpid(), {int(number)})\n"
        )
        return ("python3", "-c", script)

    def test_does_not_name_the_memory_cap_for_a_suite_killed_by_a_signal(self):
        """Reaching the address-space cap fails tests; it never ends the suite by a signal."""
        message = self.refusal(self.killed_by(signal.SIGTERM))
        self.assertEqual(
            ("was killed by SIGTERM" in message, "address space" in message), (True, False)
        )

    def test_names_the_cpu_cap_for_a_suite_killed_by_sigkill(self):
        """SIGKILL is what the CPU-time cap sends, and nothing else in the message says so."""
        message = self.refusal(self.killed_by(signal.SIGKILL))
        self.assertEqual(
            (
                f"cap of {CPU_LIMIT_SECONDS} seconds of CPU time is the likely cause"
                in message,
                "address space" in message,
            ),
            (True, False),
        )

    def test_names_the_cpu_cap_for_a_suite_killed_by_sigkill_before_it_reported(self):
        """A suite killed mid-run prints no summary, and the kill is still the cause to name."""
        script = "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
        message = self.refusal(("python3", "-c", script))
        self.assertIn("CPU time is the likely cause", message)

    def test_names_the_cpu_cap_for_a_suite_killed_by_sigxcpu(self):
        """SIGXCPU is the CPU-time cap's own signal, which macOS is expected to send, so
        it names the cap as SIGKILL does."""
        with unittest.mock.patch(
            "mutate.run_tests", return_value=(-signal.SIGXCPU, "", PASSES_OUTPUT)
        ):
            message = self.refusal(PASSES)
        self.assertEqual(
            ("was killed by SIGXCPU" in message, CPU_CAP_CAUSE in message), (True, True)
        )

    def test_shows_why_a_suite_killed_by_sigkill_stopped(self):
        """What the suite printed before the kill says how far it had got."""
        _, err = self.refusal_and_stderr(self.killed_by(signal.SIGKILL))
        self.assertIn("Ran 1 test", err)

    def test_shows_what_a_command_that_is_not_unittest_printed(self):
        """A narrow command that crashed at import says so only in its output."""
        _, err = self.refusal_and_stderr(("python3", "-c", "print('1 passed')"))
        self.assertIn("1 passed", err)

    def test_shows_no_output_for_a_run_of_no_tests(self):
        """Only the two refusals whose cause is in the output print it."""
        _, err = self.refusal_and_stderr(emitting("Ran 0 tests in 0.000s\n\nOK\n", 0))
        self.assertEqual(err, "")

    def test_refuses_output_that_is_not_unittest(self):
        """A pytest summary has no `Ran N tests` line, so no verdict could rest on it."""
        message = self.refusal(("python3", "-c", "print('1 passed')"))
        self.assertIn("printed no `Ran N tests` line", message)

    def test_names_the_runner_it_reads(self):
        """A runner the tool cannot read is fixed by running unittest, not by narrowing."""
        message = self.refusal(("python3", "-c", "print('1 passed')"))
        self.assertIn("reads `python -m unittest` output only", message)

    def test_does_not_mistake_a_hangup_for_a_timeout(self):
        """A child killed by SIGHUP exits -1, which must not read as the timeout's marker."""
        script = (
            "import os, signal\n"
            "signal.signal(signal.SIGHUP, signal.SIG_DFL)\n"
            "os.kill(os.getpid(), signal.SIGHUP)\n"
        )
        message = self.refusal(("python3", "-c", script))
        self.assertIn("printed no `Ran N tests` line", message)

    def test_refuses_a_run_of_no_tests(self):
        """A run of nothing passes whatever the source holds, so every mutation is MISSED."""
        self.assertIn("ran 0 tests", self.refusal(emitting("Ran 0 tests in 0.000s\n\nOK\n", 0)))

    def test_says_no_tests_ran_before_reading_the_exit_code(self):
        """Python 3.12 and newer exit 5 when no tests ran, which is not a failing suite."""
        message = self.refusal(emitting("Ran 0 tests in 0.000s\n\nNO TESTS RAN\n", 5))
        self.assertIn("so that it selects tests", message)

    def test_refuses_a_command_that_will_not_finish(self):
        """A baseline that hangs would hold the tool for the whole bound before any mutation."""
        message = self.refusal(("python3", "-c", "import time; time.sleep(30)"), timeout=1)
        self.assertIn("did not finish within 1 seconds", message)

    def test_refuses_a_command_that_cannot_start(self):
        """A missing program is a refusal with a message, not a traceback."""
        message = self.refusal(("definitely-not-a-command",))
        self.assertIn("Check the command", message)

    def test_refuses_a_command_that_cannot_be_set_up(self):
        """A limit that cannot be set in the child is a refusal, not a traceback and exit 1."""
        with unittest.mock.patch(
            "mutate.bound_child", side_effect=ValueError("current limit exceeds maximum limit")
        ):
            message = self.refusal(PASSES)
        self.assertIn("could not be started", message)

    def test_lets_a_failure_after_the_start_propagate(self):
        """A fault while the suite runs is the tool's, so it is not blamed on the command."""
        with (
            unittest.mock.patch(
                "mutate.read_until_exit", side_effect=PermissionError("Operation not permitted")
            ),
            self.assertRaises(PermissionError),
        ):
            check_baseline(PASSES, memory_cap=True)


class RunTestsTests(unittest.TestCase):
    """Unit tests for ``run_tests()``."""

    def holding_the_pipes(self, pid_file: Path, then: str) -> tuple[str, ...]:
        """A command that leaves a process in a session of its own holding both pipes.

        The process sleeps for `SLEEP_SECONDS` and its PID goes to `pid_file`; killing the
        command's process group does not reach it. `then` is what the command itself does
        next, as Python source.
        """
        script = (
            "import subprocess, sys, time\n"
            f"holder = subprocess.Popen(['sleep', '{SLEEP_SECONDS}'], start_new_session=True)\n"
            f"open({str(pid_file)!r}, 'w').write(str(holder.pid))\n"
            f"{then}\n"
        )
        return ("python3", "-c", script)

    def kill_recorded(self, pid_file: Path) -> None:
        """Kill the process whose PID `pid_file` holds, where the command got that far."""
        if pid_file.exists():
            kill_quietly(int(pid_file.read_text(encoding="utf-8")))

    def test_returns_the_exit_code(self):
        """The verdict turns on this code, so a swallowed failure reads as a pass."""
        code, _, _ = run_tests(PASSES, memory_cap=True)
        self.assertEqual(code, 0)

    def test_captures_stderr_where_unittest_writes_its_results(self):
        """unittest leaves stdout empty; reading it alone reports every run as catching none."""
        _, _, stderr = run_tests(FAILS, memory_cap=True)
        self.assertIn(QUALIFIED_NAME, stderr)

    def test_captures_stdout_as_well(self):
        """A runner that reports on stdout must still have its output shown."""
        _, stdout, _ = run_tests(("python3", "-c", "print('on stdout')"), memory_cap=True)
        self.assertIn("on stdout", stdout)

    def test_keeps_the_two_streams_apart(self):
        """The verdict reads stderr alone, so what a test prints to stdout must not join it."""
        script = "import sys; print('on stdout'); sys.stderr.write('on stderr\\n')"
        _, stdout, stderr = run_tests(("python3", "-c", script), memory_cap=True)
        self.assertEqual((stdout, stderr), ("on stdout\n", "on stderr\n"))

    def test_holds_no_more_of_the_output_than_the_cap(self):
        """A mutated loop can print without end, and holding it all ends in an OOM kill."""
        script = (
            "import sys\n"
            "line = b'x' * 65535 + b'\\n'\n"
            "for _ in range(1024):\n"
            "    sys.stdout.buffer.write(line)\n"
            "sys.stdout.flush()\n"
            f"sys.stderr.write({REAL_FAILURE!r})\n"
            "sys.exit(1)\n"
        )
        code, stdout, stderr = run_tests(("python3", "-c", script), memory_cap=True)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            result = report(code, stdout, stderr, ONE_TEST_RAN)
        self.assertEqual(
            (
                result,
                out.getvalue().split()[:1],
                len(stdout.encode("utf-8")) <= OUTPUT_CAPTURE_BYTES,
            ),
            (EXIT_CAUGHT, [VERDICT_CAUGHT], True),
        )

    def test_keeps_the_end_of_output_past_the_cap(self):
        """The end is where the summary and the crash are, so the head is what goes."""
        script = (
            "import sys\n"
            "sys.stdout.write('the-first-line\\n')\n"
            "line = 'x' * 65535 + '\\n'\n"
            f"for _ in range({OUTPUT_CAPTURE_BYTES // 65536 + 2}):\n"
            "    sys.stdout.write(line)\n"
            "sys.stdout.write('the-last-line\\n')\n"
        )
        _, stdout, _ = run_tests(("python3", "-c", script), memory_cap=True)
        self.assertEqual(
            ("the-first-line" in stdout, stdout.endswith("the-last-line\n")), (False, True)
        )

    def test_says_when_the_start_of_the_output_was_dropped(self):
        """A reader shown a tail must be told it is one, or the missing head reads as absent."""
        script = (
            "import sys\n"
            "line = 'x' * 65535 + '\\n'\n"
            f"for _ in range({OUTPUT_CAPTURE_BYTES // 65536 + 2}):\n"
            "    sys.stdout.write(line)\n"
        )
        _, stdout, _ = run_tests(("python3", "-c", script), memory_cap=True)
        self.assertTrue(stdout.startswith(DROPPED_HEAD_NOTE), stdout[:200])

    def test_does_not_say_so_where_nothing_was_dropped(self):
        """The fixture passes: output under the cap comes back whole, with no note."""
        _, stdout, _ = run_tests(("python3", "-c", "print('on stdout')"), memory_cap=True)
        self.assertNotIn(DROPPED_HEAD_NOTE, stdout)

    def test_starts_the_kept_output_at_a_whole_line(self):
        """A line cut in two could start with text the verdict would read as unittest's own."""
        script = (
            "import sys\n"
            "line = 'y' * 1000 + 'end-of-a-line\\n'\n"
            f"for _ in range({OUTPUT_CAPTURE_BYTES // 1000 + 100}):\n"
            "    sys.stdout.write(line)\n"
        )
        _, stdout, _ = run_tests(("python3", "-c", script), memory_cap=True)
        self.assertTrue(stdout.removeprefix(DROPPED_HEAD_NOTE).startswith("y" * 1000))

    def test_gives_the_suite_no_stdin(self):
        """A mutated path that reaches `input()` must read end-of-file, not wait out the timeout.

        Run in a driver whose own stdin holds text, so a child that inherited it would
        read that text.
        """
        child = ("python3", "-c", "import sys; print(repr(sys.stdin.read(6)))")
        driver = (
            "import sys\n"
            f"sys.path.insert(0, {str(SKILL_DIR)!r})\n"
            "import mutate\n"
            f"print(mutate.run_tests({child!r}, timeout=10, memory_cap=True)[1])\n"
        )
        driven = subprocess.run(
            (sys.executable, "-c", driver),
            capture_output=True,
            check=False,
            input="marker",
            preexec_fn=default_signals,
            text=True,
            timeout=WAIT_SECONDS,
        )
        self.assertEqual(driven.stdout.strip(), "''", driven.stderr)

    def test_stops_a_suite_that_will_not_finish(self):
        """Disabling a loop guard is a normal mutation, and the suite then never returns."""
        code, _, stderr = run_tests(
            ("python3", "-c", "import time; time.sleep(30)"), timeout=1, memory_cap=True
        )
        self.assertIsNone(code)
        self.assertIn("timed out", stderr)

    def test_stops_a_suite_that_prints_without_end(self):
        """A loop that prints for ever keeps the pipe busy, and the deadline must still fall."""
        script = "import sys\nwhile True:\n    sys.stdout.write('x' * 4096 + '\\n')\n"
        started = time.monotonic()
        code, stdout, _ = run_tests(("python3", "-c", script), timeout=1, memory_cap=True)
        self.assertEqual(
            (
                code,
                len(stdout.encode("utf-8")) <= OUTPUT_CAPTURE_BYTES,
                time.monotonic() - started < WAIT_SECONDS,
            ),
            (None, True, True),
        )

    def test_keeps_what_the_suite_printed_before_the_timeout(self):
        """The output of a hung suite names the test that hung; it must not be thrown away."""
        script = "import time; print('marker-before-the-hang', flush=True); time.sleep(30)"
        code, stdout, _ = run_tests(("python3", "-c", script), timeout=1, memory_cap=True)
        self.assertEqual((code, "marker-before-the-hang" in stdout), (None, True))

    def test_shows_what_a_timed_out_suite_printed(self):
        """The tail after a timeout holds the suite's own output, not only the tool's line."""
        script = "import time; print('marker-before-the-hang', flush=True); time.sleep(30)"
        code, stdout, stderr = run_tests(("python3", "-c", script), timeout=1, memory_cap=True)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            report(code, stdout, stderr, ONE_TEST_RAN)
        self.assertIn("marker-before-the-hang", err.getvalue())

    def test_replaces_output_that_is_not_utf8(self):
        """A byte that is not UTF-8 must give a verdict, not a decoding crash."""
        script = (
            "import sys; sys.stderr.buffer.write(b'\\xff\\n' + " f"{PASSES_OUTPUT.encode()!r})"
        )
        code, _, stderr = run_tests(("python3", "-c", script), memory_cap=True)
        self.assertEqual((code, "\ufffd" in stderr), (0, True))

    def test_stops_the_whole_process_group_on_a_timeout(self):
        """`uv run` spawns the interpreter rather than exec'ing it, so killing only the
        direct child would leave the hung suite running with no time bound at all."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "grandchild.pid"
            script = f"sleep 30 >/dev/null 2>&1 & echo $! > '{pid_file}'; wait"
            run_tests(("sh", "-c", script), timeout=1, memory_cap=True)
            grandchild = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(kill_quietly, grandchild)
        self.assertTrue(
            stopped(grandchild), f"the suite's child {grandchild} outlived the timeout"
        )

    def test_returns_when_the_suite_exits_though_a_process_it_left_holds_the_pipes(self):
        """End-of-file never comes while a leftover process holds a pipe, and the suite is done."""
        script = f'sleep {SLEEP_SECONDS} & exec "$@"'
        started = time.monotonic()
        code, _, stderr = run_tests(("sh", "-c", script, "sh", *PASSES), memory_cap=True)
        self.assertEqual(
            (code, "Ran 1 test" in stderr, time.monotonic() - started < WAIT_SECONDS),
            (0, True, True),
        )

    def test_stops_what_a_finished_suite_left_in_its_group(self):
        """A process the suite left behind would go on running the mutated code."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "leftover.pid"
            script = f"sleep {SLEEP_SECONDS} & echo $! > '{pid_file}'; exec \"$@\""
            run_tests(("sh", "-c", script, "sh", *PASSES), memory_cap=True)
            leftover = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(kill_quietly, leftover)
        self.assertTrue(stopped(leftover), f"the suite's leftover {leftover} outlived it")

    def test_reports_a_finished_suite_though_another_session_holds_its_pipes(self):
        """A pipe held from outside the group must not make a finished suite look timed out."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "holder.pid"
            self.addCleanup(self.kill_recorded, pid_file)
            command = self.holding_the_pipes(pid_file, f"sys.stderr.write({PASSES_OUTPUT!r})")
            started = time.monotonic()
            code, _, stderr = run_tests(command, timeout=WAIT_SECONDS, memory_cap=True)
            elapsed = time.monotonic() - started
            self.kill_recorded(pid_file)
        self.assertEqual(
            (code, "Ran 1 test" in stderr, elapsed < DRAIN_GRACE_SECONDS + 5), (0, True, True)
        )

    def test_a_pipe_held_from_another_session_cannot_hold_a_timed_out_run(self):
        """Waiting for end-of-file after the kill would keep the file mutated as long as the
        holder lives; the run ends at the timeout plus the drain grace."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "holder.pid"
            self.addCleanup(self.kill_recorded, pid_file)
            command = self.holding_the_pipes(pid_file, f"time.sleep({SLEEP_SECONDS})")
            started = time.monotonic()
            code, _, _ = run_tests(command, timeout=1, memory_cap=True)
            elapsed = time.monotonic() - started
            self.kill_recorded(pid_file)
        self.assertEqual((code, elapsed < 1 + DRAIN_GRACE_SECONDS + 5), (None, True))

    def test_runs_where_the_exit_cannot_be_seen_without_reaping(self):
        """Python 3.12 on macOS has no `os.waitid`, and the run must still give its result."""
        # `new=None` with `create=True` leaves the name bound to None, which the subject's
        # `getattr` reads as missing, and works where the platform has no `waitid` at all.
        with unittest.mock.patch.object(os, "waitid", create=True, new=None):
            code, _, stderr = run_tests(PASSES, memory_cap=True)
        self.assertEqual((code, "Ran 1 test" in stderr), (0, True))

    def test_stops_the_suite_when_interrupted(self):
        """An interrupt while the suite runs must not leave it running in its own session."""
        started = []
        with (
            unittest.mock.patch("mutate.child_has_exited", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            run_tests(("sleep", str(SLEEP_SECONDS)), started=started.append, memory_cap=True)
        self.addCleanup(started[0].kill)
        self.assertEqual(started[0].wait(timeout=WAIT_SECONDS), -signal.SIGKILL)

    def test_stops_the_suite_on_a_stored_signal(self):
        """The handler only stores the signal, so the run must read it and stop the suite."""
        started = []
        with self.assertRaises(Interrupted):
            run_tests(
                ("sleep", str(SLEEP_SECONDS)),
                WAIT_SECONDS,
                memory_cap=True,
                started=started.append,
                stop=Stop(signal.SIGTERM),
            )
        self.addCleanup(started[0].kill)
        self.assertEqual(started[0].wait(timeout=WAIT_SECONDS), -signal.SIGKILL)

    def test_closes_its_ends_of_the_pipes(self):
        """Two descriptors leaked per run would run a scripted sequence out of them."""
        started = []
        run_tests(PASSES, started=started.append, memory_cap=True)
        self.assertEqual((started[0].stdout.closed, started[0].stderr.closed), (True, True))

    def test_turns_colour_off_in_the_child(self):
        """Colour codes on the `FAIL:` line would make the parser miss a real catch."""
        with unittest.mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            _, stdout, _ = run_tests(
                (
                    "python3",
                    "-c",
                    "import os; print(os.environ.get('PYTHON_COLORS'), os.environ.get('NO_COLOR'))",
                ),
                memory_cap=True,
            )
        self.assertIn("0 1", stdout)

    def test_marks_the_child_with_the_command_it_is_running(self):
        """The guard compares against this value, so it must be the command itself."""
        command = (
            "python3",
            "-c",
            f"import os; print(os.environ.get({RECURSION_FLAG!r}))",
        )
        _, stdout, _ = run_tests(command, memory_cap=True)
        self.assertIn(json.dumps(list(command)), stdout)

    def test_caps_the_memory_the_suite_may_take(self):
        """Unbounded, a runaway mutation thrashes the host, and the out-of-memory killer may
        pick the tool itself, whose SIGKILL leaves the file mutated.

        The child reports its own limit rather than allocating: a test that proved the cap
        by exhausting memory would, with the cap mutated away, do exactly the damage the
        cap prevents.
        """
        _, stdout, _ = run_tests(
            (
                "python3",
                "-c",
                "import resource; print(resource.getrlimit(resource.RLIMIT_AS)[0])",
            ),
            memory_cap=True,
        )
        self.assertIn(str(MEMORY_LIMIT_BYTES), stdout)

    def test_leaves_the_address_space_alone_without_the_memory_cap(self):
        """Where the system rejects the cap, setting it anyway would stop the command
        starting at all, so the child keeps the limit the tool itself runs under."""
        _, stdout, _ = run_tests(
            (
                "python3",
                "-c",
                "import resource; print(resource.getrlimit(resource.RLIMIT_AS))",
            ),
            memory_cap=False,
        )
        self.assertEqual(stdout, f"{resource.getrlimit(resource.RLIMIT_AS)}\n")

    def test_caps_the_cpu_time_without_the_memory_cap(self):
        """The CPU cap works where the memory cap is rejected, so it stays."""
        _, stdout, _ = run_tests(
            (
                "python3",
                "-c",
                "import resource; print(resource.getrlimit(resource.RLIMIT_CPU))",
            ),
            memory_cap=False,
        )
        self.assertIn(f"({CPU_LIMIT_SECONDS}, {CPU_LIMIT_SECONDS})", stdout)

    def test_caps_the_cpu_time_the_suite_may_take(self):
        """A suite orphaned by a kill the tool cannot catch has no timeout over it.

        The child reports its own limit rather than spinning until the cap stops it.
        """
        _, stdout, _ = run_tests(
            (
                "python3",
                "-c",
                "import resource; print(resource.getrlimit(resource.RLIMIT_CPU))",
            ),
            memory_cap=True,
        )
        self.assertIn(f"({CPU_LIMIT_SECONDS}, {CPU_LIMIT_SECONDS})", stdout)


class ReadUntilExitTests(unittest.TestCase):
    """Unit tests for ``read_until_exit()``: the cases `run_tests` cannot time exactly."""

    def suite(self, command: tuple[str, ...]) -> subprocess.Popen:
        """Start `command` as `run_tests` does, leading a group of its own; stop it in cleanup."""
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, WAIT_SECONDS)
        self.addCleanup(process.kill)
        return process

    def finished_suite(self) -> subprocess.Popen:
        """Start a suite that passes, and return it once it has exited, unreaped."""
        process = self.suite(PASSES)
        deadline = time.monotonic() + WAIT_SECONDS
        while not child_has_exited(process):
            if time.monotonic() >= deadline:
                self.fail("the stand-in suite never exited")
            time.sleep(0.01)
        return process

    def test_reports_the_exit_of_a_suite_that_finished_as_the_deadline_fell(self):
        """A suite that has exited has a result, even where the deadline has also passed."""
        timed_out, _, stderr = read_until_exit(self.finished_suite(), 0)
        self.assertEqual((timed_out, "Ran 1 test" in stderr), (False, True))

    def test_stops_the_suite_before_raising_for_a_stored_signal(self):
        """The suite must not outlive the signal, nor hold the tool until its timeout."""
        process = self.suite(("sleep", str(SLEEP_SECONDS)))
        started = time.monotonic()
        with self.assertRaises(Interrupted) as raised:
            read_until_exit(process, WAIT_SECONDS, Stop(signal.SIGHUP))
        elapsed = time.monotonic() - started
        self.assertEqual(
            (raised.exception.number, elapsed < WAIT_SECONDS, process.wait(WAIT_SECONDS)),
            (signal.SIGHUP, True, -signal.SIGKILL),
        )

    def test_raises_for_a_signal_stored_once_the_suite_has_finished(self):
        """A signal that arrives while the last output is read still ends the run."""
        process = self.finished_suite()
        stop = Stop()
        real_stop_group = stop_group

        def stop_then_store(process: subprocess.Popen) -> None:
            """Stop the group as usual, then store a signal as the handler does."""
            real_stop_group(process)
            record_signal(stop, signal.SIGTERM, None)

        with (
            unittest.mock.patch("mutate.stop_group", side_effect=stop_then_store),
            self.assertRaises(Interrupted),
        ):
            read_until_exit(process, WAIT_SECONDS, stop)


class ChildHasExitedTests(unittest.TestCase):
    """Unit tests for ``child_has_exited()``."""

    def test_reads_the_exit_without_waitid(self):
        """Python 3.12 on macOS has no `os.waitid`, and an exited child must still read as
        exited, or every run waits out its timeout."""
        process = subprocess.Popen(("true",), stdin=subprocess.DEVNULL)
        self.addCleanup(process.wait, WAIT_SECONDS)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + WAIT_SECONDS
        # `new=None` with `create=True` leaves the name bound to None, which the subject's
        # `getattr` reads as missing, and works where the platform has no `waitid` at all.
        with unittest.mock.patch.object(os, "waitid", create=True, new=None):
            while not child_has_exited(process):
                if time.monotonic() >= deadline:
                    self.fail("the child never read as exited")
                time.sleep(0.01)
        self.assertEqual(process.returncode, 0)


class StopGroupTests(unittest.TestCase):
    """Unit tests for ``stop_group()``."""

    def test_tolerates_a_group_holding_only_exited_processes(self):
        """macOS refuses to signal a group of zombies with EPERM; nothing is left to stop."""
        # Never a real process's group: the mock stands between the call and the kernel.
        pid = 2**22 + 1
        process = unittest.mock.Mock(spec=subprocess.Popen, pid=pid, returncode=None)
        with unittest.mock.patch(
            "mutate.os.killpg", side_effect=PermissionError("Operation not permitted")
        ) as killpg:
            stop_group(process)
        killpg.assert_called_once_with(pid, signal.SIGKILL)


class OutputTailTests(unittest.TestCase):
    """Unit tests for ``OutputTail``: the end of a stream, within a limit."""

    def test_returns_everything_under_the_limit(self):
        """The fixture passes: output within the limit comes back whole and unmarked."""
        tail = OutputTail(100)
        tail.add(b"one\n")
        tail.add(b"two\n")
        self.assertEqual(tail.text(), "one\ntwo\n")

    def test_holds_no_more_than_the_limit_and_one_chunk(self):
        """What is held while reading is the bound that matters; trimming at the end is not."""
        tail = OutputTail(100)
        for _ in range(50):
            tail.add(b"x" * 30)
        self.assertEqual(
            (tail.size <= 130, sum(map(len, tail.chunks)) == tail.size), (True, True)
        )

    def test_returns_no_more_than_the_limit_once_the_start_is_dropped(self):
        """The note counts toward the limit, so a caller can rely on the limit alone."""
        tail = OutputTail(200)
        for _ in range(50):
            tail.add(b"x" * 29 + b"\n")
        self.assertLessEqual(len(tail.text().encode("utf-8")), 200)

    def test_trims_one_chunk_larger_than_the_limit(self):
        """A single read can exceed a small limit, and nothing was dropped before it."""
        tail = OutputTail(200)
        tail.add(b"first line\n" + b"x" * 300 + b"\nlast line\n")
        self.assertEqual(
            (tail.text().startswith(DROPPED_HEAD_NOTE), tail.text().endswith("\nlast line\n")),
            (True, True),
        )

    def test_keeps_a_cut_line_where_the_kept_bytes_hold_no_other(self):
        """One enormous line has no whole line to start at, and its end is still worth more
        than nothing."""
        tail = OutputTail(200)
        tail.add(b"x" * 500 + b"the-end")
        self.assertTrue(tail.text().endswith("the-end"))


class EndedLikeTheCpuCapTests(unittest.TestCase):
    """Unit tests for ``ended_like_the_cpu_cap()``: the exit codes the CPU cap can cause."""

    def test_is_true_for_sigkill_seen_directly(self):
        """Linux stops a process at the cap with SIGKILL."""
        self.assertTrue(ended_like_the_cpu_cap(-signal.SIGKILL))

    def test_is_true_for_sigkill_seen_through_a_wrapper(self):
        """`uv run` and `sh -c` report a child's SIGKILL as 128 plus its number."""
        self.assertTrue(ended_like_the_cpu_cap(128 + signal.SIGKILL))

    def test_is_true_for_sigxcpu(self):
        """SIGXCPU is sent for the cap alone, on any platform."""
        self.assertTrue(ended_like_the_cpu_cap(-signal.SIGXCPU))

    def test_is_true_for_sigxcpu_seen_through_a_wrapper(self):
        """`uv run` and `sh -c` report a child's SIGXCPU as 128 plus its number."""
        self.assertEqual(
            (WRAPPED_SIGXCPU_EXIT, ended_like_the_cpu_cap(WRAPPED_SIGXCPU_EXIT)),
            (128 + signal.SIGXCPU, True),
        )

    def test_is_false_for_another_signal_or_an_exit_code(self):
        """A SIGTERM, a failing exit and a pass are not the cap."""
        self.assertEqual(
            [ended_like_the_cpu_cap(code) for code in (-signal.SIGTERM, 1, 0)],
            [False, False, False],
        )


class SummaryCountsTests(unittest.TestCase):
    """Unit tests for ``summary_counts()``."""

    def test_returns_none_where_there_is_no_summary(self):
        """No `Ran N tests` line means no unittest run finished, which the callers act on."""
        self.assertIsNone(summary_counts("1 passed\n"))

    def test_counts_no_skips_where_the_result_line_names_none(self):
        """A bare `OK` skipped nothing."""
        self.assertEqual(summary_counts(PASSES_OUTPUT), (1, 0))

    def test_reads_the_skips_among_other_counts(self):
        """The result line lists every count that is not zero, in an order unittest fixes."""
        output = (
            "Ran 5 tests in 0.001s\n\nFAILED (failures=1, skipped=2, expected failures=1)\n"
        )
        self.assertEqual(summary_counts(output), (5, 2))

    def test_reads_the_skips_of_a_run_of_no_tests(self):
        """A skip raised for a whole class runs no test, and unittest says so differently."""
        output = "Ran 0 tests in 0.000s\n\nNO TESTS RAN (skipped=1)\n"
        self.assertEqual(summary_counts(output), (0, 1))

    def test_reads_the_last_summary(self):
        """A test can write a summary of its own to stderr; unittest's comes after it."""
        output = "Ran 7 tests in 0.001s\n\nOK\n" + PASSES_OUTPUT
        self.assertEqual(summary_counts(output), (1, 0))

    def test_reads_the_skips_from_after_the_last_summary(self):
        """A result line a test wrote earlier says nothing of what unittest skipped."""
        output = "OK (skipped=5)\n" + PASSES_OUTPUT
        self.assertEqual(summary_counts(output), (1, 0))


class CappedLimitTests(unittest.TestCase):
    """Unit tests for ``capped_limit()``: a limit the child may set under its hard limit."""

    def test_keeps_the_wanted_limit_under_no_hard_limit(self):
        """With no hard limit, the cap is the tool's own."""
        self.assertEqual(capped_limit(600, resource.RLIM_INFINITY), 600)

    def test_keeps_the_wanted_limit_under_a_higher_hard_limit(self):
        """A hard limit above the cap leaves the cap as it is."""
        self.assertEqual(capped_limit(600, 1000), 600)

    def test_lowers_the_limit_to_a_lower_hard_limit(self):
        """Raising a limit past the hard limit fails, which would stop the suite starting."""
        self.assertEqual(capped_limit(600, 100), 100)


class MemoryCapAppliesTests(unittest.TestCase):
    """Unit tests for ``memory_cap_applies()``: the probe run before the baseline."""

    def test_is_true_where_the_limit_can_be_set(self):
        """Linux accepts the cap, and must keep it."""
        self.assertIs(memory_cap_applies(), True)

    def test_is_false_where_the_system_rejects_it(self):
        """macOS rejects the cap in the child, and the probe must see that before the
        baseline, or the baseline refuses as though the command could not start."""
        with rejecting_the_memory_cap():
            self.assertIs(memory_cap_applies(), False)

    def test_is_true_where_the_child_fails_either_way(self):
        """A child that fails without the cap too has shown nothing about the cap, so the cap
        stays on and the baseline's own refusal reports the real fault."""
        with unittest.mock.patch("mutate.PROBE_SCRIPT", FAILING_PROBE_SCRIPT):
            self.assertIs(memory_cap_applies(), True)

    def test_leaves_the_tools_own_limit_alone(self):
        """The cap is set in the probe's child; set in the tool, it would bind the tool."""
        before = resource.getrlimit(resource.RLIMIT_AS)
        memory_cap_applies()
        self.assertEqual(resource.getrlimit(resource.RLIMIT_AS), before)


class ProbeStartsTests(unittest.TestCase):
    """Unit tests for ``probe_starts()``: one throwaway child, capped or not."""

    def test_counts_a_probe_that_does_not_finish_as_failed(self):
        """An interpreter that hangs at start-up must not hold the tool before any run."""
        started = time.monotonic()
        with (
            unittest.mock.patch(
                "mutate.PROBE_SCRIPT", f"import time; time.sleep({SLEEP_SECONDS})"
            ),
            unittest.mock.patch("mutate.PROBE_TIMEOUT_SECONDS", 0.5),
        ):
            result = probe_starts(memory=False)
        self.assertEqual((result, time.monotonic() - started < WAIT_SECONDS), (False, True))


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

    def test_refuses_with_exit_2_where_stderr_has_no_reader(self):
        """A message that cannot be printed must not turn the refusal into a traceback."""
        with (
            contextlib.redirect_stderr(BrokenStream()),
            self.assertRaises(SystemExit) as raised,
        ):
            require_python((3, 11))
        self.assertEqual(raised.exception.code, EXIT_REFUSED)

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

    def verdict(
        self,
        code: int | None,
        output: str,
        *,
        baseline: tuple[int, int] = ONE_TEST_RAN,
        stdout: str = "",
    ) -> tuple[int, str]:
        """Return report()'s exit code with what it printed.

        `output` is the suite's stderr, where unittest writes; `stdout` is its stdout.
        """
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            result = report(code, stdout, output, baseline)
        return result, out.getvalue()

    def streams(self, code: int | None, output: str, *, stdout: str = "") -> tuple[str, str]:
        """Return what report() printed to stdout and to stderr, given the suite's stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            report(code, stdout, output, ONE_TEST_RAN)
        return out.getvalue(), err.getvalue()

    def test_shows_the_end_of_the_output_for_unknown(self):
        """UNKNOWN tells the reader to read the output, so the output must be there to read."""
        _, err = self.streams(None, "timed out after 300s without finishing")
        self.assertIn("timed out after 300s without finishing", err)

    def test_shows_the_end_of_the_output_for_invalid(self):
        """The import error is what says which replacement to pick instead."""
        _, err = self.streams(1, UNIMPORTABLE_OUTPUT)
        self.assertIn("Failed to import test module", err)

    def test_calls_a_timed_out_run_unknown_whatever_it_printed(self):
        """A suite stopped mid-run proves nothing, even where it had already named failures."""
        result, printed = self.verdict(None, REAL_FAILURE)
        self.assertEqual((result, "UNKNOWN" in printed), (1, True))

    def test_bounds_the_tail_in_bytes(self):
        """One enormous line must not print whole; its end is kept."""
        line = "start-of-the-line" + "x" * (OUTPUT_TAIL_BYTES * 4) + "end-of-the-line"
        _, err = self.streams(None, line)
        self.assertEqual(
            (
                "end-of-the-line" in err,
                "start-of-the-line" in err,
                len(err.encode()) <= OUTPUT_TAIL_BYTES + 200,
            ),
            (True, False, True),
        )

    def test_says_the_tail_is_the_end_of_the_output(self):
        """The header must be true when fewer lines than the bound are shown."""
        _, err = self.streams(None, "one line")
        self.assertIn("the end of the test command's output", err)

    def test_prints_nothing_where_stderr_is_closed(self):
        """With stderr closed at startup the tail is dropped, never sent to stdout."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch("sys.stderr", None):
            report(None, "", "the tail", ONE_TEST_RAN)
        self.assertEqual(len(out.getvalue().splitlines()), 1)

    def test_says_so_where_the_output_is_empty(self):
        """A suite that died silently must not point the reader at an empty block."""
        _, err = self.streams(3, "")
        self.assertIn("printed no output", err)

    def test_states_the_exit_code_where_no_run_finished(self):
        """With no `Ran N tests` line, the exit code is all there is to go on."""
        out, _ = self.streams(3, "")
        self.assertIn("exited 3", out)

    def test_states_the_signal_that_killed_the_suite(self):
        """A negative code is a signal, which says more by name than by number."""
        out, _ = self.streams(-signal.SIGSEGV, "")
        self.assertIn("SIGSEGV", out)

    def test_states_a_timeout_on_the_verdict_line(self):
        """A timed-out run has no exit code, so the verdict line says it timed out."""
        out, _ = self.streams(None, "timed out after 300s without finishing")
        self.assertIn("timed out", out)

    def test_states_the_exit_code_of_an_unnamed_failure(self):
        """A suite that failed without naming a test still has a code worth reading."""
        out, _ = self.streams(1, "Ran 1 test in 0.001s\n\nKilled\n")
        self.assertIn("exited 1", out)

    def test_shows_the_end_of_the_output_for_an_unnamed_failure(self):
        """A suite that failed without naming a test crashed, and the crash is in the tail."""
        _, err = self.streams(1, "Ran 1 test in 0.001s\n\nKilled by the mutation\n")
        self.assertIn("Killed by the mutation", err)

    def test_shows_only_the_last_lines(self):
        """A crashed suite can print thousands of lines; the end is where the cause is."""
        lines = [f"line {number}" for number in range(OUTPUT_TAIL_LINES + 10)]
        _, err = self.streams(1, "\n".join(lines) + "\n")
        self.assertEqual(
            ("line 9" in err.splitlines(), lines[10] in err.splitlines(), lines[-1] in err),
            (False, True, True),
        )

    def test_keeps_the_output_off_stdout(self):
        """The verdict line is the only thing a script reads from stdout."""
        out, _ = self.streams(None, "timed out after 300s without finishing")
        self.assertEqual(len(out.splitlines()), 1)

    def test_shows_no_output_for_caught(self):
        """CAUGHT names its tests; the rest of the output is noise there."""
        _, err = self.streams(1, REAL_FAILURE)
        self.assertEqual(err, "")

    def test_shows_no_output_for_missed(self):
        """MISSED says what it means; the passing output adds nothing."""
        _, err = self.streams(0, PASSES_OUTPUT)
        self.assertEqual(err, "")

    def test_calls_a_passing_suite_missed(self):
        """Nothing failed without the check, so nothing was testing it."""
        result, printed = self.verdict(0, PASSES_OUTPUT)
        self.assertEqual(result, 1)
        self.assertIn("MISSED", printed)

    def test_shows_the_suites_stdout_as_well_as_its_stderr(self):
        """A runner that reports on stdout says why it stopped there, so both are shown."""
        _, err = self.streams(3, "on stderr\n", stdout="on stdout\n")
        self.assertEqual(("on stdout" in err, "on stderr" in err), (True, True))

    def test_does_not_read_a_summary_line_from_stdout(self):
        """A test that prints a `Ran N tests` line proves nothing about what unittest ran."""
        result, printed = self.verdict(0, "", stdout=PASSES_OUTPUT)
        self.assertEqual((result, VERDICT_UNKNOWN in printed), (1, True))

    def test_does_not_read_a_failing_test_from_stdout(self):
        """A failure block a test printed is not unittest's, so it names no failing test."""
        result, printed = self.verdict(
            1, f"{SUMMARY_RULE}Ran 1 test in 0.001s\n\nKilled\n", stdout=REAL_FAILURE
        )
        self.assertEqual((result, VERDICT_UNKNOWN in printed), (1, True))

    def test_does_not_count_a_log_line_as_a_failing_test(self):
        """A logger formatted `LEVEL: message` starts lines `ERROR: `, under no rule of `=`."""
        output = f"ERROR: could not reach the cache\n{REAL_FAILURE}"
        _, printed = self.verdict(1, output)
        self.assertEqual(
            ("1 failing test(s)" in printed, "could not reach the cache" in printed),
            (True, False),
        )

    def test_will_not_call_a_run_caught_on_a_log_line_alone(self):
        """With no failing test named under a rule, a failed run was a crash, not a catch."""
        output = (
            "ERROR: could not reach the cache\n"
            f"{SUMMARY_RULE}Ran 1 test in 0.001s\n\nKilled\n"
        )
        result, printed = self.verdict(1, output)
        self.assertEqual((result, VERDICT_UNKNOWN in printed), (1, True))

    def test_counts_an_unexpected_success_as_a_failing_test(self):
        """A test marked `expectedFailure` that passes under the mutation has detected it."""
        output = (
            "u\n"
            f"{HEADER_RULE}"
            "UNEXPECTED SUCCESS: test_known_bug (m.C.test_known_bug)\n"
            f"{SUMMARY_RULE}"
            "Ran 1 test in 0.001s\n"
            "\n"
            "FAILED (unexpected successes=1)\n"
        )
        result, printed = self.verdict(1, output)
        self.assertEqual(
            (result, "test_known_bug (m.C.test_known_bug)" in printed), (EXIT_CAUGHT, True)
        )

    def test_calls_a_pass_that_ran_fewer_tests_unknown(self):
        """Tests the mutation stopped from running cannot have failed, so a pass proves nothing."""
        result, printed = self.verdict(0, PASSES_OUTPUT, baseline=(2, 0))
        self.assertEqual(
            (result, VERDICT_UNKNOWN in printed, "the counts differ" in printed),
            (1, True, True),
        )

    def test_calls_a_pass_that_skipped_more_tests_unknown(self):
        """A mutation that makes the covering test skip itself has not been tested by it."""
        output = f"s.\n{SUMMARY_RULE}Ran 2 tests in 0.001s\n\nOK (skipped=1)\n"
        result, printed = self.verdict(0, output, baseline=(2, 0))
        self.assertEqual(
            (result, VERDICT_UNKNOWN in printed, "the counts differ" in printed),
            (1, True, True),
        )

    def test_calls_a_pass_with_the_baselines_skips_missed(self):
        """The fixture passes: the same tests skipped in both runs leave the verdict alone."""
        output = f"s.\n{SUMMARY_RULE}Ran 2 tests in 0.001s\n\nOK (skipped=1)\n"
        result, printed = self.verdict(0, output, baseline=(2, 1))
        self.assertEqual((result, VERDICT_MISSED in printed), (1, True))

    def test_states_the_counts_of_both_runs_where_they_differ(self):
        """The reader acts on which tests went missing, so both runs' counts are stated."""
        _, printed = self.verdict(0, PASSES_OUTPUT, baseline=(3, 0))
        self.assertEqual(
            ("ran 1 and skipped 0" in printed, "ran 3 and skipped 0" in printed), (True, True)
        )

    def test_shows_the_end_of_the_output_where_the_counts_differ(self):
        """Which tests were skipped, and why, is in the output and nowhere else."""
        _, err = self.streams(0, f"s\n{SUMMARY_RULE}Ran 1 test in 0.001s\n\nOK (skipped=1)\n")
        self.assertIn("OK (skipped=1)", err)

    def test_returns_each_verdicts_exit_code_where_stdout_has_no_reader(self):
        """`mutate.py ... | grep -q CAUGHT` closes the pipe; the exit code is still the verdict's."""
        skipped = f"s\n{SUMMARY_RULE}Ran 1 test in 0.001s\n\nOK (skipped=1)\n"
        cases = {
            "caught": (1, REAL_FAILURE, EXIT_CAUGHT),
            "invalid": (1, UNIMPORTABLE_OUTPUT, EXIT_NOT_CAUGHT),
            "missed": (0, PASSES_OUTPUT, EXIT_NOT_CAUGHT),
            "no failing test named": (1, PASSES_OUTPUT, EXIT_NOT_CAUGHT),
            "no summary": (3, "", EXIT_NOT_CAUGHT),
            "counts differ": (0, skipped, EXIT_NOT_CAUGHT),
            "timed out": (None, "", EXIT_NOT_CAUGHT),
        }
        for name, (code, output, expected) in cases.items():
            with (
                self.subTest(name=name),
                contextlib.redirect_stdout(BrokenStream()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(report(code, "", output, ONE_TEST_RAN), expected)

    def test_returns_caught_where_the_reader_goes_after_the_verdict_line(self):
        """`| head -1` reads the verdict and leaves; the names after it must not raise."""
        with (
            contextlib.redirect_stdout(BreaksAfterTheVerdictStream()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(report(1, "", REAL_FAILURE, ONE_TEST_RAN), EXIT_CAUGHT)

    def test_names_the_cpu_cap_on_the_verdict_line_for_each_of_its_signals(self):
        """A run killed by SIGKILL or SIGXCPU, seen directly or as a wrapper's 137 or 152,
        with or without a summary line, may have reached the CPU cap, and the verdict line
        says so as a possible cause, where the run took minutes, never as the likely one."""
        for code in (-signal.SIGKILL, 137, -signal.SIGXCPU, 152):
            for output in ("", "Ran 1 test in 0.001s\n\n"):
                with self.subTest(code=code, output=output):
                    out, _ = self.streams(code, output)
                    self.assertEqual(
                        (
                            out.startswith(VERDICT_UNKNOWN),
                            CPU_CAP_POSSIBLE_CAUSE in out,
                            "likely cause" in out,
                        ),
                        (True, True, False),
                    )

    def test_does_not_name_the_cpu_cap_for_another_signal(self):
        """A SIGSEGV is a crash, not the cap, so the verdict line does not blame the cap."""
        out, _ = self.streams(-signal.SIGSEGV, "")
        self.assertNotIn("CPU time", out)

    def test_says_that_exit_137_is_a_kill(self):
        """`uv run` and `sh -c` report a child's SIGKILL as exit 137, which reads as a crash."""
        out, _ = self.streams(137, "")
        self.assertEqual(("exited 137" in out, "SIGKILL" in out), (True, True))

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
        _, printed = self.verdict(1, FAILS_TWICE_OUTPUT)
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

    def test_calls_a_timed_out_run_unknown(self):
        """A suite stopped at the time limit named no case, so nothing was caught."""
        result, printed = self.verdict(None, "timed out after 300s without finishing")
        self.assertEqual(result, 1)
        self.assertIn("UNKNOWN", printed)

    def test_calls_an_uncollectable_suite_invalid(self):
        """A mutation that breaks the import proves nothing about the check it replaced."""
        result, printed = self.verdict(1, UNIMPORTABLE_OUTPUT)
        self.assertEqual(result, 1)
        self.assertIn("INVALID", printed)

    def test_calls_a_catch_quoting_the_import_failure_wording_caught(self):
        """Only unittest's own ERROR line for a module it could not load marks INVALID."""
        result, printed = self.verdict(1, QUOTES_IMPORT_FAILURE_OUTPUT)
        self.assertEqual(result, 0)
        self.assertIn("CAUGHT", printed)

    def test_calls_a_catch_quoting_the_collection_line_mid_line_caught(self):
        """The ERROR line marks INVALID only at the start of a line, where unittest puts it."""
        result, printed = self.verdict(1, QUOTES_COLLECTION_LINE_OUTPUT)
        self.assertEqual(result, 0)
        self.assertIn("CAUGHT", printed)

    def test_calls_a_catch_quoting_the_collection_line_at_a_line_start_caught(self):
        """A multi-line assertion message can start a line with that text, under no rule."""
        output = QUOTES_COLLECTION_LINE_OUTPUT.replace(
            "AssertionError: 'ERROR: test_demo",
            "AssertionError: lines differ:\nERROR: test_demo",
        )
        result, printed = self.verdict(1, output)
        self.assertEqual((result, VERDICT_CAUGHT in printed), (EXIT_CAUGHT, True))

    def test_does_not_call_a_test_raising_importerror_invalid(self):
        """Matching the bare exception would invert the exit code on a genuine catch."""
        result, printed = self.verdict(1, IMPORT_ERROR_OUTPUT)
        self.assertEqual(result, 0)
        self.assertIn("CAUGHT", printed)


class StampApartTests(SourceFileTestCase):
    """Unit tests for ``stamp_apart()``."""

    def test_stamp_apart_returns_at_once_where_the_seconds_differ(self):
        """The ordinary case costs nothing: the file is not stamped again."""
        with unittest.mock.patch("mutate.os.utime") as utime:
            self.assertTrue(stamp_apart(self.path, OLD_SECOND))
        utime.assert_not_called()

    def test_stamp_apart_waits_into_a_new_second(self):
        """A `.pyc` of the earlier content matches the stamp until its whole second changes."""
        earlier = whole_second(self.path)
        apart = stamp_apart(self.path, earlier)
        self.assertEqual((apart, whole_second(self.path) == earlier), (True, False))

    def test_stamp_apart_rounds_the_stamp_as_importlib_does(self):
        """A `.pyc` records the second the stamp rounds up to, so the file must leave that one."""
        os.utime(self.path, ns=(ROUNDED_UP_MTIME_NS, ROUNDED_UP_MTIME_NS))
        if self.path.stat().st_mtime_ns != ROUNDED_UP_MTIME_NS:
            self.skipTest("this file system does not keep times to the nanosecond")
        self.assertTrue(stamp_apart(self.path, ROUNDED_UP_SECOND))
        self.assertNotEqual(self.path.stat().st_mtime_ns, ROUNDED_UP_MTIME_NS)

    def test_stamp_apart_gives_up_within_the_bound(self):
        """A reported time that never advances must not hold the tool with the file mutated.

        The stand-in for `os.utime` runs out of results, so a loop with no bound fails here
        and does not hang.
        """
        with (
            unittest.mock.patch("mutate.STAMP_WAIT_SECONDS", 0.2),
            unittest.mock.patch("mutate.os.utime", side_effect=[None] * 20),
        ):
            self.assertFalse(stamp_apart(self.path, whole_second(self.path)))

    def test_stamp_apart_lets_an_error_through(self):
        """The caller words the failure, since what it means depends on which write it follows."""
        with (
            unittest.mock.patch("mutate.os.utime", side_effect=PermissionError("not allowed")),
            self.assertRaises(PermissionError),
        ):
            stamp_apart(self.path, whole_second(self.path))


class PutBackTests(SourceFileTestCase):
    """Unit tests for ``put_back()``."""

    def test_flushes_the_file_to_disk(self):
        """The ref is deleted next, so a power loss must not leave a truncated file alone."""
        with unittest.mock.patch(
            "mutate.write_durably", wraps=mutate_module.write_durably
        ) as durable:
            put_back(self.path, SOURCE.encode("utf-8"))
        durable.assert_called_once_with(self.path, SOURCE.encode("utf-8"))


class RefuseUnwritableDirectoryTests(SourceFileTestCase):
    """Unit tests for ``refuse_unwritable_directory()``."""

    def test_accepts_a_directory_the_user_can_write(self):
        """The untouched fixture: the recovery commands work there, so the run goes ahead."""
        self.assertIsNone(refuse_unwritable_directory(self.path))

    def test_refuses_naming_the_directory(self):
        """The file itself can be written, so the message must name what cannot be."""
        with (
            unittest.mock.patch("mutate.os.access", return_value=False),
            self.assertRaises(Refusal) as raised,
        ):
            refuse_unwritable_directory(self.path)
        message = str(raised.exception)
        self.assertEqual(
            (
                f"{self.path.parent} cannot be written" in message,
                message.endswith(NOTHING_DONE),
            ),
            (True, True),
        )


class QuotedPathTests(GitTestCase):
    """Every command a message tells the reader to paste quotes its paths for a shell.

    The subject here is reporting the same thing in every message, so one fixture, with a
    space in the work tree's path and another in the file's name, goes through each.
    """

    def setUp(self) -> None:
        super().setUp()
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.repo / "my project"
        self.repo.mkdir()
        self.git("init", "--quiet")
        path = self.repo / "the subject.py"
        path.write_bytes(SOURCE.encode("utf-8"))
        self.git("add", "the subject.py")
        self.commit("add the subject")
        self.tracked = locate(path)
        claim_ref(self.tracked, take_snapshot(self.tracked))
        self.restore = (
            f"git --literal-pathspecs -C '{self.repo}' restore "
            f"--source={self.tracked.ref} --worktree -- 'the subject.py'"
        )

    def test_quotes_the_paths_in_each_message_that_gives_the_restore(self):
        """A message with a bare path gives a command that names two files."""
        messages = {
            "earlier run": existing_ref_message(self.tracked, holds_lock=False),
            "not put back": not_put_back_message(self.tracked, OSError("disk full")),
            "unexpected failure": unexpected_failure_message(self.tracked.path),
        }
        for name, message in messages.items():
            with self.subTest(name=name):
                self.assertIn(self.restore, message)

    def test_quotes_the_work_tree_where_only_the_ref_is_left(self):
        """The one command a failed release gives names the work tree, quoted."""
        snapshot = self.git("rev-parse", self.tracked.ref).strip()
        lock = self.git("rev-parse", "--git-path", f"{self.tracked.ref}.lock").strip()
        (self.repo / lock).touch()
        with self.assertRaises(NotRestored) as raised:
            release_ref(self.tracked, snapshot)
        self.assertIn(
            f"git -C '{self.repo}' update-ref -d {self.tracked.ref}", str(raised.exception)
        )


class UnexpectedFailureMessageTests(GitRepoTestCase):
    """Unit tests for ``unexpected_failure_message()``: what an unexpected failure left behind."""

    def test_says_the_file_was_not_left_mutated_where_no_ref_exists(self):
        """The ref is claimed before the file is written, so no ref means no mutation."""
        message = unexpected_failure_message(self.path)
        self.assertEqual(
            ("was not left mutated" in message, "restore --source" in message), (True, False)
        )

    def test_gives_the_recovery_commands_where_the_ref_exists(self):
        """A ref means the file may still hold the mutation, and the commands are the way back."""
        self.leave_killed()
        message = unexpected_failure_message(self.path)
        self.assertEqual(
            (
                [line.strip() in message for line in self.recovery_lines()],
                "may still hold the mutation" in message,
                "was not left mutated" in message,
            ),
            ([True, True, True], True, False),
        )

    def test_names_the_file_the_ref_was_taken_of(self):
        """A ref an earlier run left for another file: the commands must restore that one."""
        other = self.repo / "other.py"
        other.write_text("x = 1\n", encoding="utf-8")
        self.git("add", "other.py")
        self.commit("add other")
        tracked = locate(other)
        claim_ref(tracked, take_snapshot(tracked))
        message = unexpected_failure_message(self.path)
        self.assertEqual(
            (f"{other} may still hold" in message, "-- other.py" in message), (True, True)
        )

    def test_does_not_call_the_file_clean_where_it_cannot_be_located(self):
        """Unable to look, the tool must not claim the file is clean; a second run settles it."""
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        outside = directory / "module.py"
        outside.write_text(SOURCE, encoding="utf-8")
        message = unexpected_failure_message(outside)
        self.assertEqual(
            (
                "could not check" in message,
                "Run this tool again" in message,
                "was not left mutated" in message,
            ),
            (True, True, False),
        )

    def test_does_not_call_the_file_clean_where_git_cannot_say_whether_the_ref_exists(self):
        """A Git that fails while looking for the ref has not said the ref is missing."""
        self.leave_killed()
        real_git = mutate_module.git

        def failing_to_resolve(
            directory: Path, *arguments: str, **keywords: Mapping[str, str] | None
        ) -> subprocess.CompletedProcess[bytes]:
            """Fail any `rev-parse` of the tool's ref as a broken repository does."""
            if arguments[-1].startswith(REF_PREFIX):
                return subprocess.CompletedProcess(arguments, 128, b"", b"fatal: broken")
            return real_git(directory, *arguments, **keywords)

        with unittest.mock.patch("mutate.git", side_effect=failing_to_resolve):
            message = unexpected_failure_message(self.path)
        self.assertEqual(
            ("could not check" in message, "was not left mutated" in message), (True, False)
        )

    def test_does_not_raise_where_reading_the_ref_s_file_fails(self):
        """Where the ref exists but the file it names cannot be read from it, the message
        says it could not check, rather than the failure leaving `main` as exit 1."""
        self.leave_killed()
        with unittest.mock.patch("mutate.snapshot_path", side_effect=RuntimeError("broken")):
            message = unexpected_failure_message(self.path)
        self.assertEqual(("could not check" in message, "(broken)" in message), (True, True))

    def test_does_not_raise_whatever_the_lookup_raises(self):
        """An exception of any kind while looking is reported as not knowing, never let out
        of `main`, where it would exit 1, which means a verdict."""
        with unittest.mock.patch("mutate.locate", side_effect=ValueError("odd path")):
            message = unexpected_failure_message(self.path)
        self.assertEqual(("could not check" in message, "(odd path)" in message), (True, True))


class ReinstateHandlersTests(unittest.TestCase):
    """Unit tests for ``reinstate_handlers()``.

    These change the test runner's own SIGTERM disposition and put it back in cleanup;
    they never send a signal.
    """

    def test_falls_back_to_default_for_a_handler_installed_outside_python(self):
        """`signal.getsignal` reports such a handler as None, which `signal.signal` rejects."""
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        reinstate_handlers({signal.SIGTERM: None})
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)


class RecordSignalTests(unittest.TestCase):
    """Unit tests for ``record_signal()``, the handler for every signal the tool catches."""

    def test_stores_the_number_and_returns(self):
        """Raising here would land on whatever line was running, a put-back included."""
        stop = Stop()
        record_signal(stop, signal.SIGHUP, None)
        self.assertEqual(stop.number, signal.SIGHUP)


class RaiseIfStoppedTests(unittest.TestCase):
    """Unit tests for ``raise_if_stopped()``."""

    def test_raises_interrupted_carrying_the_signal(self):
        """`main` turns the number into the exit code, so it must be the signal's own."""
        with self.assertRaises(Interrupted) as raised:
            raise_if_stopped(Stop(signal.SIGHUP))
        self.assertEqual(raised.exception.number, signal.SIGHUP)

    def test_returns_where_no_signal_is_stored(self):
        """A run nobody stopped goes on, whether or not its caller catches signals."""
        for stop in (None, Stop()):
            with self.subTest(stop=stop):
                raise_if_stopped(stop)


class MainInterruptedTests(unittest.TestCase):
    """Unit tests for ``main()``'s exit once a caught signal stopped the run.

    `mutate` is stubbed to raise `Interrupted`, as it does once the file is back and the
    handlers are reinstated. The test sets the runner's own SIGINT disposition and puts
    every caught signal's back in cleanup; the one signal it sends goes to its own
    process while `main` prints.
    """

    def setUp(self) -> None:
        for number in CAUGHT_SIGNALS:
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        signal.signal(signal.SIGINT, signal.default_int_handler)

    def test_a_second_signal_while_it_reports_the_first_does_not_change_the_exit(self):
        """A SIGINT landing as `main` reports a SIGTERM is ignored: the exit stays 128 plus
        SIGTERM's number, never a `KeyboardInterrupt` and exit 1, which means a verdict."""

        def second_signal(_text: str) -> None:
            """Send SIGINT to this process, as a second signal arriving meanwhile does."""
            os.kill(os.getpid(), signal.SIGINT)

        try:
            with (
                unittest.mock.patch("mutate.mutate", side_effect=Interrupted(signal.SIGTERM)),
                unittest.mock.patch("mutate.print_stderr", side_effect=second_signal),
            ):
                code = main(["--file", "x.py", "--anchor", "a", "--with", "b", "--", "c"])
        except KeyboardInterrupt:
            code = "KeyboardInterrupt"
        self.assertEqual(code, 128 + signal.SIGTERM)


class MutateTests(GitRepoTestCase):
    """Integration tests: mutate, run, restore, report through the real entry point."""

    def run_mutate(
        self, command: tuple[str, ...], replacement: str = TARGET_REPLACEMENT
    ) -> tuple[int, str]:
        """Run mutate() against the fixture, returning its exit code and output."""
        code, printed, _ = self.run_mutate_with_stderr(command, replacement)
        return code, printed

    def run_mutate_with_stderr(
        self, command: tuple[str, ...], replacement: str = TARGET_REPLACEMENT
    ) -> tuple[int, str, str]:
        """Run mutate() against the fixture, returning its exit code, stdout and stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mutate(self.path, TARGET, replacement, command)
        return code, out.getvalue(), err.getvalue()

    def refused(
        self,
        command: tuple[str, ...],
        anchor: str = TARGET,
        replacement: str = TARGET_REPLACEMENT,
    ) -> tuple[str, str]:
        """Run mutate() expecting a refusal; return its message and what stderr took."""
        err = io.StringIO()
        with (
            self.assertRaises(Refusal) as raised,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            mutate(self.path, anchor, replacement, command)
        return str(raised.exception), err.getvalue()

    def test_restores_the_source_after_a_caught_mutation(self):
        """The next command is usually a commit, so a mutated file must not survive the run."""
        code, printed = self.run_mutate(reacting(self.path, REAL_FAILURE, 1))
        self.assertEqual(code, 0)
        self.assertIn("CAUGHT", printed)
        self.assertEqual(self.source(), SOURCE)

    def test_runs_the_command_where_the_memory_cap_is_rejected(self):
        """macOS rejects the address-space cap; the run must still reach a verdict, and say
        once that the command ran without that cap."""
        with rejecting_the_memory_cap():
            code, printed, err = self.run_mutate_with_stderr(
                reacting(self.path, REAL_FAILURE, 1)
            )
        self.assertEqual(
            (code, VERDICT_CAUGHT in printed, err.count(MEMORY_CAP_REJECTED_NOTE)),
            (EXIT_CAUGHT, True, 1),
        )

    def test_says_nothing_of_the_memory_cap_where_it_applies(self):
        """The notice is for a system that rejects the cap; elsewhere it would be false."""
        _, _, err = self.run_mutate_with_stderr(reacting(self.path, REAL_FAILURE, 1))
        self.assertNotIn(MEMORY_CAP_REJECTED_NOTE, err)

    def test_prints_no_notice_where_the_probe_fails_either_way(self):
        """A probe that fails without the cap too says nothing about the cap, so the run
        must not claim the system rejected it."""
        with unittest.mock.patch("mutate.PROBE_SCRIPT", FAILING_PROBE_SCRIPT):
            _, _, err = self.run_mutate_with_stderr(reacting(self.path, REAL_FAILURE, 1))
        self.assertNotIn(MEMORY_CAP_REJECTED_NOTE, err)

    def test_a_run_without_waitid_still_reaches_a_verdict(self):
        """Python 3.12 on macOS has no `os.waitid`, and both runs must still finish."""
        # `new=None` with `create=True` leaves the name bound to None, which the subject's
        # `getattr` reads as missing, and works where the platform has no `waitid` at all.
        with unittest.mock.patch.object(os, "waitid", create=True, new=None):
            code, printed = self.run_mutate(reacting(self.path, REAL_FAILURE, 1))
        self.assertEqual((code, VERDICT_CAUGHT in printed), (EXIT_CAUGHT, True))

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
                side_effect=[(0, "", PASSES_OUTPUT), RuntimeError()],
            ),
            self.assertRaises(RuntimeError),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES)
        self.assertEqual((self.source(), self.refs()), (SOURCE, []))

    def test_restores_when_the_command_rewrites_the_file(self):
        """Whatever the command left in the file, the original bytes go back."""
        script = (
            "import sys\n"
            "from pathlib import Path\n"
            f"path = Path({str(self.path)!r})\n"
            f"if path.read_bytes() == {SOURCE.encode()!r}:\n"
            f"    sys.stderr.write({PASSES_OUTPUT!r})\n"
            "    sys.exit(0)\n"
            "path.write_text('rewritten by the suite\\n')\n"
            f"sys.stderr.write({REAL_FAILURE!r})\n"
            "sys.exit(1)\n"
        )
        self.run_mutate(("python3", "-c", script))
        self.assertEqual(self.source(), SOURCE)

    def test_the_mutated_and_restored_stamps_fall_in_new_seconds(self):
        """A `.pyc` compiled from any of the three contents must not match the next one.

        The file is written at the start of a second, so without the wait the mutating
        write, and then the write that puts the file back, falls in the second before it.
        """
        record = self.path.parent / "mutated-second"
        start_of_a_second()
        self.path.write_text(SOURCE, encoding="utf-8")
        original = whole_second(self.path)
        self.run_mutate(
            recording(self.path, record, f"int(Path({str(self.path)!r}).stat().st_mtime)"),
            SAME_LENGTH_REPLACEMENT,
        )
        mutated = int(record.read_text(encoding="utf-8"))
        self.assertEqual(
            (original == mutated, mutated == whole_second(self.path)), (False, False)
        )

    def test_waits_after_both_writes_of_a_same_length_mutation(self):
        """Only the modification time tells the two contents' bytecode apart."""
        with unittest.mock.patch("mutate.stamp_apart", return_value=True) as stamp:
            self.run_mutate(PASSES, SAME_LENGTH_REPLACEMENT)
        self.assertEqual(stamp.call_count, 2)

    def test_does_not_wait_where_the_mutation_changes_the_length(self):
        """A `.pyc` records the source's size, so no wait is needed to tell them apart."""
        with unittest.mock.patch("mutate.stamp_apart", return_value=True) as stamp:
            self.run_mutate(PASSES)
        stamp.assert_not_called()

    def test_a_mutated_file_stamped_in_the_past_keeps_its_first_second_in_view(self):
        """Bytecode cached before the command set an old time carries the stamp the tool's own
        write gave, so the restored file must leave that second all the same."""
        record = self.path.parent / "mutated-second"
        start_of_a_second()
        self.path.write_text(SOURCE, encoding="utf-8")
        path = f"Path({str(self.path)!r})"
        expression = (
            f"(int({path}.stat().st_mtime), os.utime({path}, ({OLD_SECOND}, {OLD_SECOND})))[0]"
        )
        self.run_mutate(recording(self.path, record, expression), SAME_LENGTH_REPLACEMENT)
        self.assertNotEqual(whole_second(self.path), int(record.read_text(encoding="utf-8")))

    def test_reaches_a_verdict_where_the_command_deletes_the_mutated_file(self):
        """With no stamp left to read, the one taken after the mutating write still serves."""
        script = (
            "import os, sys\n"
            f"path = {str(self.path)!r}\n"
            f"unchanged = open(path).read() == {SOURCE!r}\n"
            "if not unchanged:\n"
            "    os.remove(path)\n"
            f"sys.stderr.write({PASSES_OUTPUT!r} if unchanged else {REAL_FAILURE!r})\n"
            "sys.exit(0 if unchanged else 1)\n"
        )
        code, _ = self.run_mutate(("python3", "-c", script), SAME_LENGTH_REPLACEMENT)
        self.assertEqual((code, self.source(), self.refs()), (EXIT_CAUGHT, SOURCE, []))

    def test_stops_the_mutated_run_writing_bytecode(self):
        """Bytecode compiled from the mutation must not outlive it; the baseline's may."""
        record = self.path.parent / "bytecode-flag"
        expression = "os.environ.get('PYTHONDONTWRITEBYTECODE')"
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop("PYTHONDONTWRITEBYTECODE", None)
            self.run_mutate(recording(self.path, record, expression, every_run=True))
        self.assertEqual(record.read_text(encoding="utf-8").splitlines(), ["None", "1"])

    def test_leaves_no_ref_after_a_verdict(self):
        """A ref left behind would refuse the next run in this work tree for no reason."""
        for command in (reacting(self.path, REAL_FAILURE, 1), PASSES):
            with self.subTest(command=command):
                self.run_mutate(command)
                self.assertEqual(self.refs(), [])

    def test_leaves_no_ref_after_each_refusal_past_the_claim(self):
        """A refusal is an exit like any other: the ref it claimed must go with it.

        Each case is refused after the baseline has run, and so after the claim.
        """
        edits_the_file = (
            "import sys\n"
            f"open({str(self.path)!r}, 'a').write('# edited\\n')\n"
            f"sys.stderr.write({PASSES_OUTPUT!r})\n"
        )
        with self.subTest(refusal="the baseline fails"):
            self.refused(FAILS)
            self.assertEqual(self.refs(), [])
        with (
            self.subTest(refusal="the test command cannot start on the mutated file"),
            unittest.mock.patch(
                "mutate.run_tests",
                side_effect=[(0, "", PASSES_OUTPUT), CommandNotStarted(OSError("no memory"))],
            ),
        ):
            self.refused(PASSES)
            self.assertEqual(self.refs(), [])
        with self.subTest(refusal="the file changed during the baseline"):
            self.refused(("python3", "-c", edits_the_file))
            self.assertEqual(self.refs(), [])

    def test_prints_the_recovery_commands_once_it_holds_the_ref(self):
        """A kill during the run leaves only these lines to say how to put the file back, so
        they come before the baseline runs, and so before any of its output."""
        _, printed = self.refused(FAILS)
        positions = [printed.find(line) for line in self.recovery_lines()]
        baseline_output = printed.find("--- the end of the test command's output ---")
        self.assertEqual(
            (
                KILLED_RUN_NOTE in printed,
                all(position != -1 for position in positions),
                positions == sorted(positions),
                positions[-1] < baseline_output,
            ),
            (True, True, True, True),
        )

    def test_the_ref_exists_while_the_tests_run(self):
        """The ref is what a kill leaves to recover from, so it is there for both runs."""
        record = self.path.parent / "refs-seen"
        listing = (
            "__import__('subprocess').run("
            f"['git', '-C', {str(self.repo)!r}, 'for-each-ref', '--format=%(refname)', "
            f"{REF_PREFIX!r}], capture_output=True, text=True).stdout.strip()"
        )
        self.run_mutate(recording(self.path, record, listing, every_run=True))
        self.assertEqual(
            (record.read_text(encoding="utf-8").splitlines(), self.refs()),
            ([ref_name(self.repo)] * 2, []),
        )

    def test_changes_nothing_in_the_work_tree_or_the_index(self):
        """With one change staged and another not, a run leaves `git status` and the bytes
        of the index as they were: the snapshot goes through an index of its own."""
        self.path.write_text(SOURCE + "# staged\n", encoding="utf-8")
        self.git("add", "module.py")
        self.path.write_text(SOURCE + "# staged\n# unstaged\n", encoding="utf-8")
        index = self.repo / ".git" / "index"
        # `git status` may refresh the index, so each reading of the index is taken
        # where no `git status` of the test's own stands between it and the run.
        status = self.git("status", "--porcelain")
        before = index.read_bytes()
        code, _ = self.run_mutate(reacting(self.path, REAL_FAILURE, 1))
        after = index.read_bytes()
        self.assertEqual(
            (code, after == before, self.git("status", "--porcelain"), self.source()),
            (0, True, status, SOURCE + "# staged\n# unstaged\n"),
        )

    def test_refuses_a_file_git_cannot_restore_before_the_baseline(self):
        """Mixed line endings under `core.autocrlf` cannot be put back by Git, so nothing
        runs, no ref is claimed and the file is left alone."""
        self.git("config", "core.autocrlf", "true")
        mixed = b"if guard:\r\n    raise ValueError\n"
        self.path.write_bytes(mixed)
        log = self.path.parent / "runs.log"
        message, _ = self.refused(counting(log, PASSES))
        self.assertEqual(
            ("byte for byte" in message, log.exists(), self.refs(), self.path.read_bytes()),
            (True, False, [], mixed),
        )

    def test_refuses_where_the_file_system_cannot_take_a_lock(self):
        """Without the lock a live run cannot be told from a dead one, so nothing runs."""
        log = self.path.parent / "runs.log"
        with unittest.mock.patch(
            "mutate.fcntl.flock", side_effect=OSError(errno.ENOLCK, "No locks available")
        ):
            message, _ = self.refused(counting(log, PASSES))
        self.assertEqual(
            (
                f"this file system cannot lock {self.path}" in message,
                log.exists(),
                self.source(),
                self.refs(),
            ),
            (True, False, SOURCE, []),
        )

    def test_refuses_while_another_file_in_the_work_tree_has_a_ref(self):
        """A file a killed run left mutated would be loaded by this run's tests."""
        other = self.repo / "other.py"
        other.write_bytes(SOURCE.encode("utf-8"))
        self.git("add", "other.py")
        self.commit("add other")
        tracked = locate(other)
        claim_ref(tracked, take_snapshot(tracked))
        log = self.path.parent / "runs.log"
        message, _ = self.refused(counting(log, PASSES))
        self.assertEqual(
            (
                message.startswith("an earlier run on other.py did not finish"),
                "--worktree -- other.py" in message,
                log.exists(),
                self.source(),
            ),
            (True, True, False, SOURCE),
        )

    def test_leaves_the_ref_alone_where_the_claim_loses_a_race(self):
        """A ref that appears after the first look is another run's: the claim refuses, and
        the refusal must not go on to release a ref this run never held.

        The first look is skipped, which is what losing the race to another run amounts to.
        """
        other = self.repo / "other.py"
        other.write_bytes(SOURCE.encode("utf-8"))
        self.git("add", "other.py")
        self.commit("add other")
        tracked = locate(other)
        claim_ref(tracked, take_snapshot(tracked))
        held = self.git("rev-parse", tracked.ref)
        with unittest.mock.patch("mutate.refuse_existing_ref"):
            message, _ = self.refused(PASSES)
        self.assertEqual(
            (
                message.startswith("an earlier run on other.py did not finish"),
                self.git("rev-parse", tracked.ref),
                self.source(),
            ),
            (True, held, SOURCE),
        )

    def test_refuses_on_the_ref_not_the_anchor_after_a_kill(self):
        """Read before the anchor, or the refusal would blame the anchor, which the mutation
        removed, and never name the way back."""
        self.leave_killed()
        log = self.path.parent / "runs.log"
        message, _ = self.refused(counting(log, PASSES))
        self.assertEqual(
            (
                [line.strip() in message for line in self.recovery_lines()],
                "shows what the restore will undo" in message,
                "does not contain the anchor" in message,
                log.exists(),
                self.source(),
            ),
            ([True, True, True], True, False, False, MUTATED_SOURCE),
        )

    def test_keeps_the_ref_when_the_put_back_cannot_write(self):
        """The ref is the only way back to the original once the restoring write has failed."""
        with (
            unittest.mock.patch("mutate.put_back", side_effect=OSError("disk full")),
            self.assertRaises(NotRestored) as raised,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES)
        message = str(raised.exception)
        self.assertEqual(
            (
                self.refs(),
                [line.strip() in message for line in self.recovery_lines()],
                "may still hold the mutation" in message,
            ),
            ([ref_name(self.repo)], [True, True, True], True),
        )

    def test_releases_the_ref_when_stopped_before_the_write(self):
        """A failure between the claim and the write must not leave a stale ref."""
        with (
            unittest.mock.patch("mutate.print_stderr", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES)
        self.assertEqual((self.refs(), self.source()), ([], SOURCE))

    def test_leaves_the_source_alone_when_the_baseline_fails(self):
        """A baseline that fails stops the run before any write, after exactly one run."""
        log = self.path.parent / "runs.log"
        self.refused(counting(log, FAILS))
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), ["ran"])
        self.assertEqual(self.source(), SOURCE)

    def test_put_back_is_skipped_where_nothing_was_written(self):
        """Before the mutating write the file holds what its owner left, which is not the
        tool's to write again."""
        with unittest.mock.patch(
            "mutate.write_durably", wraps=mutate_module.write_durably
        ) as durable:
            self.refused(FAILS)
        durable.assert_not_called()

    def test_runs_the_command_twice_for_a_verdict(self):
        """One baseline run and one mutated run: fewer would mean a verdict without either."""
        log = self.path.parent / "runs.log"
        command = counting(log, reacting(self.path, REAL_FAILURE, 1))
        code, printed = self.run_mutate(command)
        self.assertEqual(code, 0)
        self.assertIn("CAUGHT", printed)
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), ["ran", "ran"])

    def test_refuses_a_file_that_changed_during_the_baseline(self):
        """Mutating bytes planned from a stale read would write over what the command left,
        and so would putting the original back."""
        script = (
            "import sys\n"
            f"open({str(self.path)!r}, 'a').write('# edited\\n')\n"
            f"sys.stderr.write({PASSES_OUTPUT!r})\n"
        )
        self.refused(("python3", "-c", script))
        self.assertEqual(self.source(), SOURCE + "# edited\n")

    def test_refuses_a_file_deleted_during_the_baseline(self):
        """A file gone before the write is a refusal with a message, not a traceback, and
        it is not written again."""
        script = (
            "import os, sys\n"
            f"os.remove({str(self.path)!r})\n"
            f"sys.stderr.write({PASSES_OUTPUT!r})\n"
        )
        self.refused(("python3", "-c", script))
        self.assertEqual((self.refs(), self.path.exists()), ([], False))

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

    def test_a_file_owned_by_another_user_is_mutated_where_writable(self):
        """Stamping a file with the current time needs write access and not ownership."""
        owner = self.path.stat().st_uid
        with unittest.mock.patch("mutate.os.geteuid", return_value=owner + 1):
            code, printed = self.run_mutate(reacting(self.path, REAL_FAILURE, 1))
        self.assertEqual(
            (code, VERDICT_CAUGHT in printed, self.source()), (EXIT_CAUGHT, True, SOURCE)
        )

    def test_a_file_in_an_unwritable_directory_is_refused_before_the_baseline(self):
        """`git restore` replaces the file, so the recovery commands would fail there.

        Stubbed, since the suite may run as root, whom no permission bit stops.
        """
        log = self.path.parent / "runs.log"
        real_access = os.access

        def deny_the_directory(path: Path, mode: int) -> bool:
            """Answer as the system does, bar for writing to the fixture's directory."""
            return (path, mode) != (self.path.parent, os.W_OK) and real_access(path, mode)

        with (
            unittest.mock.patch("mutate.os.access", side_effect=deny_the_directory),
            unittest.mock.patch(
                "mutate.take_snapshot", wraps=mutate_module.take_snapshot
            ) as snapshot,
        ):
            message, _ = self.refused(counting(log, PASSES))
        snapshot.assert_not_called()
        self.assertEqual(
            (NOTHING_DONE in message, log.exists(), self.source(), self.refs()),
            (True, False, SOURCE, []),
        )

    # How `stamp_apart` fails, and the words the tool then gives as the reason.
    STAMP_FAILURES = (
        (False, "the reported time did not advance"),
        (PermissionError("not allowed"), "not allowed"),
    )

    def test_a_stamp_that_never_advances_after_the_write_refuses_and_puts_back(self):
        """Stale bytecode of the original could run in the mutation's place, so nothing is
        tested. Nothing ran, so the put-back neither stamps the file nor warns."""
        for outcome, reason in self.STAMP_FAILURES:
            log = self.path.parent / f"{type(outcome).__name__}.log"
            with (
                self.subTest(outcome=outcome),
                unittest.mock.patch("mutate.stamp_apart", side_effect=[outcome]) as stamp,
            ):
                message, printed = self.refused(
                    counting(log, PASSES), replacement=SAME_LENGTH_REPLACEMENT
                )
                self.assertEqual(
                    (
                        reason in message,
                        "the file was put back and nothing was tested" in message,
                        "Run the same command once more" in message,
                        self.source(),
                        self.refs(),
                        log.read_text(encoding="utf-8").splitlines(),
                        stamp.call_count,
                        STALE_TIME_WARNING in printed,
                    ),
                    (True, True, True, SOURCE, [], ["ran"], 1, False),
                )

    def test_a_stamp_that_never_advances_after_the_put_back_warns_and_reports(self):
        """The bytes are back, so the verdict stands and the ref goes, with a warning that
        names the cache to delete."""
        for outcome, reason in self.STAMP_FAILURES:
            with (
                self.subTest(outcome=outcome),
                unittest.mock.patch("mutate.stamp_apart", side_effect=[True, outcome]),
            ):
                code, printed, err = self.run_mutate_with_stderr(
                    reacting(self.path, REAL_FAILURE, 1), SAME_LENGTH_REPLACEMENT
                )
                self.assertEqual(
                    (
                        code,
                        VERDICT_CAUGHT in printed,
                        f"{STALE_TIME_WARNING} ({reason})" in err,
                        "`__pycache__`" in err,
                        self.source(),
                        self.refs(),
                    ),
                    (EXIT_CAUGHT, True, True, True, SOURCE, []),
                )

    def test_does_not_warn_of_stale_bytecode_where_the_mutation_was_never_written(self):
        """A mutating write that failed left no mutation for any bytecode to come from."""
        err = io.StringIO()
        with (
            unittest.mock.patch.object(Path, "write_bytes", side_effect=OSError("disk full")),
            unittest.mock.patch("mutate.stamp_apart", return_value=False),
            self.assertRaises(OSError),
            contextlib.redirect_stderr(err),
        ):
            mutate(self.path, TARGET, SAME_LENGTH_REPLACEMENT, PASSES)
        self.assertEqual(
            (STALE_TIME_WARNING in err.getvalue(), self.refs(), self.source()),
            (False, [], SOURCE),
        )

    def test_puts_the_file_back_where_the_mutating_write_fails_partway(self):
        """Opening the file to write truncates it, so a write that then runs out of space
        has changed the file though it never finished."""

        def truncate_and_fail(path: Path, _data: bytes) -> None:
            """Empty the file, then fail as a write to a full disk does."""
            path.open("wb").close()
            raise OSError(errno.ENOSPC, "No space left on device")

        with (
            unittest.mock.patch.object(Path, "write_bytes", truncate_and_fail),
            self.assertRaises(OSError),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES)
        self.assertEqual((self.source(), self.refs()), (SOURCE, []))

    def test_refuses_where_the_mutated_run_cannot_be_started(self):
        """The file is put back and nothing was tested, which is a refusal and not a crash."""
        for error in (OSError("exec format error"), subprocess.SubprocessError("preexec")):
            with (
                self.subTest(error=error),
                unittest.mock.patch(
                    "mutate.run_tests",
                    side_effect=[(0, "", PASSES_OUTPUT), CommandNotStarted(error)],
                ),
            ):
                message, _ = self.refused(PASSES)
                self.assertEqual(
                    (
                        "could not be started on the mutated file" in message,
                        self.source(),
                        self.refs(),
                    ),
                    (True, SOURCE, []),
                )

    def test_puts_the_file_back_where_the_mutated_run_fails_after_starting(self):
        """A fault while the mutated suite runs is the tool's: it propagates, file put back."""
        with (
            unittest.mock.patch(
                "mutate.run_tests",
                side_effect=[
                    (0, "", PASSES_OUTPUT),
                    PermissionError("Operation not permitted"),
                ],
            ),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(PermissionError),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES)
        self.assertEqual((self.source(), self.refs()), (SOURCE, []))

    def test_refuses_a_file_another_run_is_mutating(self):
        """A run that has locked the file and not yet claimed the ref is live all the same,
        and its mutation must not be taken for the original."""
        hold_file_lock(self, self.path)
        log = self.path.parent / "runs.log"
        message, _ = self.refused(counting(log, PASSES))
        self.assertEqual(
            (f"is mutating {self.path}" in message, log.exists(), self.source(), self.refs()),
            (True, False, SOURCE, []),
        )

    def test_holds_the_lock_on_the_file_through_both_runs(self):
        """Taken before the baseline and kept until the file is back, or a second run could
        read the file between the two."""
        record = self.path.parent / "file-lock"
        script = (
            "import fcntl, os, sys\n"
            "from pathlib import Path\n"
            f"path = Path({str(self.path)!r})\n"
            f"unchanged = path.read_bytes() == {SOURCE.encode()!r}\n"
            "descriptor = os.open(path, os.O_RDWR)\n"
            "try:\n"
            "    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "    state = 'free'\n"
            "except BlockingIOError:\n"
            "    state = 'held'\n"
            f"with open({str(record)!r}, 'a') as handle:\n"
            "    handle.write(state + '\\n')\n"
            f"sys.stderr.write({PASSES_OUTPUT!r} if unchanged else {REAL_FAILURE!r})\n"
            "sys.exit(0 if unchanged else 1)\n"
        )
        self.run_mutate(("python3", "-c", script))
        self.assertEqual(record.read_text(encoding="utf-8").splitlines(), ["held", "held"])

    def test_does_not_pass_the_file_to_the_suite_open(self):
        """An inherited descriptor would keep the lock held by a suite that outlived the tool."""
        record = self.path.parent / "inherited"
        script = (
            "import os, sys\n"
            "from pathlib import Path\n"
            f"path = {str(self.path)!r}\n"
            f"unchanged = Path(path).read_bytes() == {SOURCE.encode()!r}\n"
            "source = os.stat(path)\n"
            "inherited = 0\n"
            "for descriptor in range(3, 256):\n"
            "    try:\n"
            "        found = os.fstat(descriptor)\n"
            "    except OSError:\n"
            "        continue\n"
            "    inherited += (found.st_dev, found.st_ino) == (source.st_dev, source.st_ino)\n"
            f"with open({str(record)!r}, 'a') as handle:\n"
            "    handle.write(str(inherited) + '\\n')\n"
            f"sys.stderr.write({PASSES_OUTPUT!r} if unchanged else {REAL_FAILURE!r})\n"
            "sys.exit(0 if unchanged else 1)\n"
        )
        self.run_mutate(("python3", "-c", script))
        self.assertEqual(record.read_text(encoding="utf-8").splitlines(), ["0", "0"])

    def test_frees_the_lock_on_the_file_after_a_run(self):
        """A lock kept on the file would refuse every later run on it."""
        self.run_mutate(PASSES)
        self.assertTrue(file_lock_is_free(self.path))

    def test_frees_the_lock_on_the_file_after_a_refusal(self):
        """A refusal is an exit like any other, and must not keep the lock."""
        self.refused(FAILS)
        self.assertTrue(file_lock_is_free(self.path))

    def test_refuses_a_file_it_cannot_open_for_writing(self):
        """Found before the baseline and before the ref is claimed, so nothing is left behind.

        The open is made to fail, since permission bits do not bind root.
        """
        real_open = os.open
        log = self.path.parent / "runs.log"
        for number in (errno.EACCES, errno.EPERM, errno.EROFS):

            def refuse_the_source(
                path: Path, flags: int, *args: int, number: int = number
            ) -> int:
                """Fail to open the fixture for writing, and open anything else as usual."""
                if Path(path) == self.path and flags & os.O_RDWR:
                    raise OSError(number, os.strerror(number))
                return real_open(path, flags, *args)

            with self.subTest(number=number):
                with unittest.mock.patch("mutate.os.open", side_effect=refuse_the_source):
                    message, _ = self.refused(counting(log, PASSES))
                self.assertEqual(
                    (
                        f"{self.path} cannot be written" in message,
                        log.exists(),
                        self.source(),
                        self.refs(),
                    ),
                    (True, False, SOURCE, []),
                )

    def test_refuses_where_locking_the_file_fails_some_other_way(self):
        """A lock that fails for any reason but being held touched nothing, so it is a refusal."""
        real_flock = fcntl.flock
        source = os.stat(self.path)
        log = self.path.parent / "runs.log"

        def broken_lock_on_the_source(descriptor: int, operation: int) -> None:
            """Fail to lock the fixture with an input-output error."""
            found = os.fstat(descriptor)
            if (found.st_dev, found.st_ino) == (source.st_dev, source.st_ino):
                raise OSError(errno.EIO, os.strerror(errno.EIO))
            real_flock(descriptor, operation)

        with unittest.mock.patch("mutate.fcntl.flock", side_effect=broken_lock_on_the_source):
            message, _ = self.refused(counting(log, PASSES))
        self.assertEqual((f"cannot lock {self.path}" in message, log.exists()), (True, False))

    def test_puts_back_the_handlers_it_replaced(self):
        """The tool's handlers must not outlive the run in a process that goes on."""
        before = [signal.getsignal(number) for number in CAUGHT_SIGNALS]
        self.run_mutate(PASSES)
        self.assertEqual([signal.getsignal(number) for number in CAUGHT_SIGNALS], before)

    def test_leaves_the_source_alone_when_the_anchor_is_absent(self):
        """The fixture that every other case mutates must be recoverable untouched."""
        self.refused(PASSES, anchor="if missing:")
        self.assertEqual(self.source(), SOURCE)


class SignalTests(ToolProcessTestCase):
    """Integration tests: the tool, run as a subprocess, cleans up on the signals it can catch."""

    def assert_cleans_up_on(self, number: signal.Signals) -> None:
        """Signal the tool mid-run: it exits 128 plus the number, with the file back, the
        ref gone, and the test command's group stopped."""
        tool = self.start_tool(sleeping(self.pid_file, passes_while=self.path))
        grandchild = self.wait_for_grandchild(tool)
        tool.send_signal(number)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertEqual(
            (tool.returncode, self.source(), self.refs(), stopped(grandchild)),
            (128 + number, SOURCE, [], True),
        )

    def test_cleans_up_on_sigterm(self):
        """What a harness or `timeout` sends to stop a long command."""
        self.assert_cleans_up_on(signal.SIGTERM)

    def test_cleans_up_on_sighup(self):
        """What a closing terminal sends to the jobs it started."""
        self.assert_cleans_up_on(signal.SIGHUP)

    def test_cleans_up_on_sigint(self):
        """What Ctrl-C sends; it must take the same way out as the other two, not die by
        `KeyboardInterrupt` with the ref left behind."""
        self.assert_cleans_up_on(signal.SIGINT)

    def test_says_which_signal_stopped_it(self):
        """The exit code alone does not say the file is back; the line on stderr does."""
        log = self.path.parent / "tool.stderr"
        with log.open("wb") as stderr:
            tool = self.start_tool(
                sleeping(self.pid_file, passes_while=self.path), stderr=stderr
            )
            self.wait_for_grandchild(tool)
            tool.send_signal(signal.SIGTERM)
            tool.wait(timeout=WAIT_SECONDS)
        self.assertEqual(
            log.read_text(encoding="utf-8").splitlines()[-1],
            "stopped by signal SIGTERM; the file is as it was",
        )

    def assert_stops_the_baseline_on(self, number: signal.Signals) -> None:
        """Signal the tool during the baseline: the suite's grandchild must not outlive it,
        the file is untouched, the ref is gone and the exit is 128 plus the number."""
        tool = self.start_tool(sleeping(self.pid_file))
        grandchild = self.wait_for_grandchild(tool)
        tool.send_signal(number)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertEqual(
            (stopped(grandchild), self.source(), self.refs(), tool.returncode),
            (True, SOURCE, [], 128 + number),
        )

    def test_stops_the_suite_when_interrupted_during_the_baseline(self):
        """Ctrl-C during the baseline finds the ref already claimed, and must release it."""
        self.assert_stops_the_baseline_on(signal.SIGINT)

    def test_stops_the_suite_when_terminated_during_the_baseline(self):
        """SIGTERM is not KeyboardInterrupt, so only a handler can stop the baseline's suite."""
        self.assert_stops_the_baseline_on(signal.SIGTERM)

    def test_stops_the_suite_on_a_hangup_during_the_baseline(self):
        """A closing terminal sends SIGHUP, which only a handler can turn into a clean stop."""
        self.assert_stops_the_baseline_on(signal.SIGHUP)

    def test_leaves_an_ignored_signal_ignored(self):
        """`nohup` asks for a run that outlives the terminal, and a handler would end it."""
        tool = self.start_tool(
            sleeping(self.pid_file, passes_while=self.path), ignored=(signal.SIGHUP,)
        )
        self.wait_for_grandchild(tool)
        tool.send_signal(signal.SIGHUP)
        with contextlib.suppress(subprocess.TimeoutExpired):
            tool.wait(timeout=0.5)
        self.assertEqual((tool.returncode, self.source()), (None, MUTATED_SOURCE))
        tool.send_signal(signal.SIGTERM)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertEqual(self.source(), SOURCE)

    # Driver lines that send the driver SIGTERM straight after the mutating write.
    SIGTERM_AFTER_THE_MUTATING_WRITE = (
        "write_bytes = Path.write_bytes",
        "def write_then_stop(self, data):",
        "    written = write_bytes(self, data)",
        "    signal.raise_signal(signal.SIGTERM)",
        "    return written",
        "Path.write_bytes = write_then_stop",
    )

    def drive(
        self,
        *setup: str,
        command: tuple[str, ...] = PASSES,
        replacement: str = TARGET_REPLACEMENT,
    ) -> subprocess.CompletedProcess:
        """Run `mutate.main` on the fixture in a subprocess, after the `setup` lines.

        The driver is a process of its own because the tests that use it raise a real
        signal in it, which must never reach the test runner. It exits with what `main`
        returns. `setup` may use `mutate`, `signal`, `Path` and `unittest.mock`.
        """
        arguments = ["--file", str(self.path), "--anchor", TARGET]
        arguments += ["--with", replacement, "--", *command]
        driver = "\n".join(
            [
                "import os, signal, sys, unittest.mock",
                "from pathlib import Path",
                f"sys.path.insert(0, {str(SKILL_DIR)!r})",
                "import mutate",
                *setup,
                f"sys.exit(mutate.main({arguments!r}))",
            ]
        )
        return subprocess.run(
            (sys.executable, "-c", driver),
            capture_output=True,
            check=False,
            env=self.environment(),
            # The test starts no threads, so a preexec_fn is safe here.
            preexec_fn=default_signals,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=WAIT_SECONDS,
        )

    def test_can_restore_from_the_moment_it_writes(self):
        """A signal straight after the mutating write is caught, so the handlers come first."""
        driven = self.drive(*self.SIGTERM_AFTER_THE_MUTATING_WRITE)
        self.assertEqual(
            (driven.returncode, self.source(), self.refs()),
            (128 + signal.SIGTERM, SOURCE, []),
            driven.stderr,
        )

    def test_exits_three_where_the_put_back_fails_after_a_signal(self):
        """The signal is on its way out when the write-back fails: the exit must say that
        the file may still hold the mutation, not that a signal stopped the run."""
        driven = self.drive(
            *self.SIGTERM_AFTER_THE_MUTATING_WRITE,
            "mutate.put_back = unittest.mock.Mock(side_effect=OSError('disk full'))",
        )
        self.assertEqual(
            (
                driven.returncode,
                self.refs(),
                [line in driven.stderr for line in self.recovery_lines()],
                self.source(),
            ),
            (EXIT_NOT_RESTORED, [ref_name(self.repo)], [True, True, True], MUTATED_SOURCE),
            driven.stderr,
        )

    def test_a_signal_during_the_put_back_cannot_truncate_the_file(self):
        """Opening the file to write truncates it, so a signal landing there must wait: the
        write goes on past it, and the signal is read once the file is back and the ref is
        gone."""
        continued = self.path.parent / "write-continued"
        attempts = self.path.parent / "write-attempts"
        driven = self.drive(
            "write_durably = mutate.write_durably",
            "def signal_mid_write(path, data):",
            f"    with open({str(attempts)!r}, 'a') as handle:",
            "        handle.write('tried\\n')",
            "    with path.open('wb'):",
            "        signal.raise_signal(signal.SIGTERM)",
            f"        Path({str(continued)!r}).touch()",
            "    write_durably(path, data)",
            "mutate.write_durably = signal_mid_write",
        )
        self.assertEqual(
            (
                driven.returncode,
                self.source(),
                self.refs(),
                continued.exists(),
                attempts.read_text(encoding="utf-8").splitlines(),
            ),
            (128 + signal.SIGTERM, SOURCE, [], True, ["tried"]),
            driven.stderr,
        )

    def test_not_restored_wins_over_a_stored_signal(self):
        """A signal stored during the failed write-back must not replace its report: the exit
        is 3, the ref stays, and the write-back is not tried a second time."""
        attempts = self.path.parent / "put-back-attempts"
        driven = self.drive(
            "def fail_with_a_signal_stored(*args, **kwargs):",
            f"    with open({str(attempts)!r}, 'a') as handle:",
            "        handle.write('tried\\n')",
            "    signal.raise_signal(signal.SIGTERM)",
            "    raise OSError('disk full')",
            "mutate.put_back = fail_with_a_signal_stored",
        )
        self.assertEqual(
            (
                driven.returncode,
                self.refs(),
                [line in driven.stderr for line in self.recovery_lines()],
                attempts.read_text(encoding="utf-8").splitlines(),
            ),
            (EXIT_NOT_RESTORED, [ref_name(self.repo)], [True, True, True], ["tried"]),
            driven.stderr,
        )

    def test_a_failed_release_wins_over_a_stored_signal(self):
        """A ref left behind refuses the next run, so the exit must say so, not name the
        signal that arrived meanwhile."""
        driven = self.drive(
            "def fail_with_a_signal_stored(tracked, snapshot):",
            "    signal.raise_signal(signal.SIGTERM)",
            "    raise mutate.NotRestored('the ref was not deleted')",
            "mutate.release_ref = fail_with_a_signal_stored",
        )
        self.assertEqual(
            (driven.returncode, self.source(), "the ref was not deleted" in driven.stderr),
            (EXIT_NOT_RESTORED, SOURCE, True),
            driven.stderr,
        )

    def test_a_signal_during_the_release_wins_over_a_refusal(self):
        """The refusal is on its way out when the signal comes: the caller stopped the run,
        so the exit names the signal, and not a fault in the test command."""
        driven = self.drive(
            "release_ref = mutate.release_ref",
            "def release_then_signal(tracked, snapshot):",
            "    release_ref(tracked, snapshot)",
            "    signal.raise_signal(signal.SIGTERM)",
            "mutate.release_ref = release_then_signal",
            command=FAILS,
        )
        self.assertEqual(
            (
                driven.returncode,
                "stopped by signal SIGTERM" in driven.stderr,
                self.source(),
                self.refs(),
            ),
            (128 + signal.SIGTERM, True, SOURCE, []),
            driven.stderr,
        )

    def test_a_signal_as_the_handlers_are_put_back_gives_no_verdict(self):
        """The last signal the handlers store has no later look to find it but this one."""
        driven = self.drive(
            "reinstate_handlers = mutate.reinstate_handlers",
            "def signal_then_reinstate(previous):",
            "    signal.raise_signal(signal.SIGTERM)",
            "    reinstate_handlers(previous)",
            "mutate.reinstate_handlers = signal_then_reinstate",
        )
        self.assertEqual(
            (driven.returncode, driven.stdout, self.source(), self.refs()),
            (128 + signal.SIGTERM, "", SOURCE, []),
            driven.stderr,
        )

    def test_a_signal_during_the_wait_does_not_start_the_mutated_run(self):
        """The wait can take seconds, and the run it leads to is no longer wanted."""
        runs = self.path.parent / "runs"
        driven = self.drive(
            "run_tests, stamp_apart = mutate.run_tests, mutate.stamp_apart",
            "def record_the_run(*args, **kwargs):",
            f"    with open({str(runs)!r}, 'a') as handle:",
            "        handle.write('ran\\n')",
            "    return run_tests(*args, **kwargs)",
            "def signal_in_the_wait(path, earlier):",
            "    signal.raise_signal(signal.SIGTERM)",
            "    return stamp_apart(path, earlier)",
            "mutate.run_tests = record_the_run",
            "mutate.stamp_apart = signal_in_the_wait",
            replacement=SAME_LENGTH_REPLACEMENT,
        )
        self.assertEqual(
            (
                driven.returncode,
                runs.read_text(encoding="utf-8").splitlines(),
                self.source(),
                self.refs(),
            ),
            (128 + signal.SIGTERM, ["ran"], SOURCE, []),
            driven.stderr,
        )

    def test_signal_during_the_put_back_exits_by_signal(self):
        """The run was stopped before anyone read its result, so it gives no verdict."""
        driven = self.drive(
            "write_durably = mutate.write_durably",
            "def write_then_signal(path, data):",
            "    write_durably(path, data)",
            "    signal.raise_signal(signal.SIGTERM)",
            "mutate.write_durably = write_then_signal",
        )
        self.assertEqual(
            (driven.returncode, driven.stdout, self.source(), self.refs()),
            (128 + signal.SIGTERM, "", SOURCE, []),
            driven.stderr,
        )

    def test_stored_signal_before_the_write_stops_with_nothing_written(self):
        """A signal that arrives as the file is read for the last time is seen before the
        write, so the file is never touched."""
        written = self.path.parent / "written"
        driven = self.drive(
            "check_baseline, read_bytes = mutate.check_baseline, Path.read_bytes",
            "def read_then_signal(self):",
            "    signal.raise_signal(signal.SIGTERM)",
            "    return read_bytes(self)",
            "def signal_on_the_next_read(*args, **kwargs):",
            "    counts = check_baseline(*args, **kwargs)",
            "    Path.read_bytes = read_then_signal",
            "    return counts",
            "mutate.check_baseline = signal_on_the_next_read",
            f"Path.write_bytes = lambda self, data: open({str(written)!r}, 'w').close()",
        )
        self.assertEqual(
            (driven.returncode, self.source(), written.exists(), self.refs()),
            (128 + signal.SIGTERM, SOURCE, False, []),
            driven.stderr,
        )

    def test_a_signal_as_the_baseline_ends_wins_over_a_later_refusal(self):
        """The signal came first, so the exit names it and not the change to the file."""
        driven = self.drive(
            "check_baseline = mutate.check_baseline",
            "def edit_and_signal(*args, **kwargs):",
            "    counts = check_baseline(*args, **kwargs)",
            f"    Path({str(self.path)!r}).write_text('edited')",
            "    signal.raise_signal(signal.SIGTERM)",
            "    return counts",
            "mutate.check_baseline = edit_and_signal",
        )
        self.assertEqual(
            (driven.returncode, self.source(), self.refs()),
            (128 + signal.SIGTERM, "edited", []),
            driven.stderr,
        )

    # Driver lines that make any run of the test command an unexpected failure, exit 3.
    NO_RUN_OF_THE_TESTS = (
        "mutate.run_tests = unittest.mock.Mock(side_effect=RuntimeError('ran the tests'))",
    )

    def test_a_signal_during_the_claim_releases_the_ref_and_runs_nothing(self):
        """The handlers come before the claim, so a signal can arrive before Git makes the
        ref or once it has: either way the ref goes and the baseline never starts."""
        cases = {
            "before Git runs": (
                "    signal.raise_signal(signal.SIGTERM)",
                "    claim_ref(tracked, snapshot)",
            ),
            "once the ref is made": (
                "    claim_ref(tracked, snapshot)",
                "    signal.raise_signal(signal.SIGTERM)",
            ),
        }
        for moment, body in cases.items():
            with self.subTest(moment=moment):
                driven = self.drive(
                    *self.NO_RUN_OF_THE_TESTS,
                    "claim_ref = mutate.claim_ref",
                    "def claim_with_a_signal(tracked, snapshot):",
                    *body,
                    "mutate.claim_ref = claim_with_a_signal",
                )
                self.assertEqual(
                    (driven.returncode, self.source(), self.refs()),
                    (128 + signal.SIGTERM, SOURCE, []),
                    driven.stderr,
                )

    def test_a_signal_during_a_lost_claim_leaves_the_other_runs_ref(self):
        """Another run made the ref first: it is that run's only way back, so it stays, and
        the exit is the refusal's, since this run had nothing to stop.

        The first look is skipped, which is what losing the race to another run amounts to.
        """
        other = self.repo / "other.py"
        other.write_bytes(SOURCE.encode("utf-8"))
        self.git("add", "other.py")
        self.commit("add other")
        tracked = locate(other)
        claim_ref(tracked, take_snapshot(tracked))
        held = self.git("rev-parse", tracked.ref)
        driven = self.drive(
            *self.NO_RUN_OF_THE_TESTS,
            "mutate.refuse_existing_ref = lambda tracked: None",
            "claim_ref = mutate.claim_ref",
            "def lose_with_a_signal(tracked, snapshot):",
            "    signal.raise_signal(signal.SIGTERM)",
            "    claim_ref(tracked, snapshot)",
            "mutate.claim_ref = lose_with_a_signal",
        )
        self.assertEqual(
            (driven.returncode, self.git("rev-parse", tracked.ref), self.source()),
            (EXIT_REFUSED, held, SOURCE),
            driven.stderr,
        )


class MainTests(ToolProcessTestCase):
    """Integration tests for ``main()``: the invocation the testing rule tells you to run."""

    def run_main(self, *extra: str) -> tuple[int, str]:
        """Run main() against the fixture with the documented flags, plus `extra`."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = main(
                ["--file", str(self.path), "--anchor", TARGET, "--with", TARGET_REPLACEMENT]
                + list(extra)
            )
        return code, out.getvalue()

    def run_main_for_stderr(self, argv: list[str]) -> tuple[int, str]:
        """Run main() with `argv`, returning its exit code and what it printed to stderr."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, err.getvalue()

    def test_passes_the_arguments_through_to_a_verdict(self):
        """The documented command line must reach the same result as calling mutate()."""
        failing = reacting(self.path, FAILS_TWICE_OUTPUT, 1)
        code, printed = self.run_main("--", *failing)
        self.assertEqual(code, 0)
        self.assertIn("2 failing test(s)", printed)
        self.assertEqual(self.source(), SOURCE)

    def test_returns_the_refusal_exit_code(self):
        """A refusal must exit 2, which a scripted sequence cannot confuse with MISSED."""
        code, printed = self.run_main_for_stderr(
            ["--file", str(self.path), "--anchor", ANCHOR, "--with", REPLACEMENT, "--"]
            + list(PASSES)
        )
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn("Error:", printed)
        self.assertIn("appears 2 times", printed)

    def test_exits_refused_where_stderr_has_no_reader(self):
        """The message cannot be printed, and the exit code must still say it was a refusal."""
        for unbuffered in (False, True):
            with self.subTest(unbuffered=unbuffered):
                done = self.run_tool_with_dead_stderr(
                    "if missing:", PASSES, unbuffered=unbuffered
                )
                self.assertEqual((done.returncode, self.source()), (EXIT_REFUSED, SOURCE))

    def test_gives_its_verdict_where_stderr_has_no_reader(self):
        """The recovery commands cannot be printed, and the run must go on."""
        for unbuffered in (False, True):
            with self.subTest(unbuffered=unbuffered):
                done = self.run_tool_with_dead_stderr(
                    TARGET, reacting(self.path, REAL_FAILURE, 1), unbuffered=unbuffered
                )
                self.assertEqual(
                    (
                        done.returncode,
                        done.stdout.split()[:1],
                        self.source(),
                        self.refs(),
                    ),
                    (0, [VERDICT_CAUGHT], SOURCE, []),
                )

    def test_returns_the_refusal_exit_code_while_a_ref_is_left(self):
        """A ref an earlier run left refuses the run with exit 2 and the way to recover."""
        self.leave_killed()
        code, printed = self.run_main_for_stderr(
            ["--file", str(self.path), "--anchor", TARGET, "--with", TARGET_REPLACEMENT, "--"]
            + list(PASSES)
        )
        self.assertEqual(
            (code, [line in printed for line in self.recovery_lines()], self.source()),
            (EXIT_REFUSED, [True, True, True], MUTATED_SOURCE),
        )

    def test_refuses_a_file_git_places_outside_the_top_without_a_verdict_code(self):
        """A path outside the top Git reports exits 2 with one message on stderr and
        nothing on stdout, never 1, which a script reads as a verdict."""
        outside = move_top_below(self) / "module.py"
        outside.write_text(SOURCE, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(
                ["--file", str(outside), "--anchor", TARGET, "--with", TARGET_REPLACEMENT]
                + ["--", *PASSES]
            )
        self.assertEqual(
            (code, out.getvalue(), err.getvalue()),
            (EXIT_REFUSED, "", f"Error: {outside_top_message(self, outside)}\n"),
        )

    def test_returns_the_refusal_exit_code_for_a_command_that_cannot_start(self):
        """A missing test program is a refusal the caller can script on, not a traceback."""
        code, printed = self.run_main_for_stderr(
            ["--file", str(self.path), "--anchor", TARGET, "--with", TARGET_REPLACEMENT]
            + ["--", "definitely-not-a-command"]
        )
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn("Error:", printed)
        self.assertEqual((self.source(), self.refs()), (SOURCE, []))

    def test_returns_not_restored_when_the_restore_cannot_write(self):
        """Exit 3 cannot be read as a verdict, and the message is the way back."""
        with unittest.mock.patch("mutate.put_back", side_effect=OSError("disk full")):
            code, printed = self.run_main_for_stderr(
                ["--file", str(self.path), "--anchor", TARGET]
                + ["--with", TARGET_REPLACEMENT, "--", *PASSES]
            )
        self.assertEqual(
            (code, [line in printed for line in self.recovery_lines()], self.refs()),
            (EXIT_NOT_RESTORED, [True, True, True], [ref_name(self.repo)]),
        )

    def test_says_the_file_is_back_when_only_the_ref_remains(self):
        """Exit 3 with the one command that deletes the ref: the file holds its original bytes.

        The test command moves the ref during the mutated run, so the tool will not delete it.
        """
        ref = ref_name(self.repo)
        moves_the_ref = (
            "import subprocess, sys\n"
            "from pathlib import Path\n"
            f"if Path({str(self.path)!r}).read_bytes() != {SOURCE.encode()!r}:\n"
            f"    subprocess.run(['git', '-C', {str(self.repo)!r}, 'update-ref', {ref!r}, "
            "'HEAD'], check=True)\n"
            f"sys.stderr.write({PASSES_OUTPUT!r})\n"
        )
        code, printed = self.run_main_for_stderr(
            ["--file", str(self.path), "--anchor", TARGET, "--with", TARGET_REPLACEMENT]
            + ["--", "python3", "-c", moves_the_ref]
        )
        self.assertEqual(
            (
                code,
                "holds its original bytes" in printed,
                self.recovery_lines()[2] in printed,
                "restore --source" in printed.partition("Error:")[2],
                self.source(),
            ),
            (EXIT_NOT_RESTORED, True, True, False, SOURCE),
        )

    def crash(self) -> tuple[int, str]:
        """Run main() on the fixture with `mutate` failing unexpectedly; return code and stderr."""
        with unittest.mock.patch("mutate.mutate", side_effect=RuntimeError("boom")):
            return self.run_main_for_stderr(
                ["--file", str(self.path), "--anchor", TARGET, "--with", "x", "--", "y"]
            )

    def test_exits_not_restored_on_an_unexpected_failure(self):
        """Exit 1 means a verdict, so a crash must exit 3 with the traceback."""
        code, message = self.crash()
        self.assertEqual(
            (code, "RuntimeError: boom" in message, "failed unexpectedly" in message),
            (EXIT_NOT_RESTORED, True, True),
        )

    def test_says_the_file_was_not_left_mutated_where_a_crash_left_no_ref(self):
        """Nothing was written, so telling the reader the file may be mutated is false."""
        _, message = self.crash()
        self.assertEqual(
            ("was not left mutated" in message, "restore --source" in message), (True, False)
        )

    def test_gives_the_recovery_commands_where_a_crash_left_a_ref(self):
        """Git is asked, and a ref there means the file may hold the mutation."""
        self.leave_killed()
        _, message = self.crash()
        self.assertEqual(
            [line in message for line in self.recovery_lines()], [True, True, True]
        )

    def test_leaves_no_ref_after_an_unexpected_exception(self):
        """A crash once the file is back is still exit 3, and it leaves nothing to recover."""
        with unittest.mock.patch("mutate.report", side_effect=RuntimeError("boom")):
            code, message = self.run_main_for_stderr(
                ["--file", str(self.path), "--anchor", TARGET]
                + ["--with", TARGET_REPLACEMENT, "--", *PASSES]
            )
        self.assertEqual(
            (code, self.refs(), self.source(), "was not left mutated" in message),
            (EXIT_NOT_RESTORED, [], SOURCE, True),
        )

    def test_returns_the_refusal_exit_code_where_the_mutated_run_cannot_start(self):
        """As at the baseline: a command that cannot be started tested nothing, cleanly."""
        with unittest.mock.patch(
            "mutate.run_tests",
            side_effect=[(0, "", PASSES_OUTPUT), CommandNotStarted(OSError("no memory"))],
        ):
            code, _ = self.run_main_for_stderr(
                ["--file", str(self.path), "--anchor", TARGET, "--with", TARGET_REPLACEMENT]
                + ["--", *PASSES]
            )
        self.assertEqual((code, self.source(), self.refs()), (EXIT_REFUSED, SOURCE, []))

    def test_gives_the_verdicts_exit_code_where_stdout_has_no_reader(self):
        """A reader that closed the pipe must not turn CAUGHT into exit 3, or into 120 when
        the interpreter flushes the buffer at exit."""
        command = reacting(self.path, REAL_FAILURE, 1)
        for unbuffered in (False, True):
            with self.subTest(unbuffered=unbuffered):
                done = self.run_tool_with_dead_stdout(
                    "--anchor",
                    TARGET,
                    "--with",
                    TARGET_REPLACEMENT,
                    "--",
                    *command,
                    unbuffered=unbuffered,
                )
                self.assertEqual(
                    (done.returncode, self.source(), self.refs()),
                    (EXIT_CAUGHT, SOURCE, []),
                    done.stderr,
                )

    def test_gives_the_exit_code_for_missed_where_stdout_has_no_reader(self):
        """Exit 1 is a verdict too, and must not become the failure codes 3 or 120."""
        for unbuffered in (False, True):
            with self.subTest(unbuffered=unbuffered):
                done = self.run_tool_with_dead_stdout(
                    "--anchor",
                    TARGET,
                    "--with",
                    TARGET_REPLACEMENT,
                    "--",
                    *PASSES,
                    unbuffered=unbuffered,
                )
                self.assertEqual(
                    (done.returncode, self.source(), self.refs()),
                    (EXIT_NOT_CAUGHT, SOURCE, []),
                    done.stderr,
                )

    def test_exits_not_restored_where_the_traceback_cannot_be_printed(self):
        """A crash whose traceback has no reader must still exit 3, never 1."""
        with (
            unittest.mock.patch("mutate.mutate", side_effect=RuntimeError("boom")),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(BrokenStream()),
        ):
            code = main(
                ["--file", str(self.path), "--anchor", TARGET, "--with", "x", "--", "y"]
            )
        self.assertEqual(code, EXIT_NOT_RESTORED)

    def test_refuses_a_second_run_while_the_first_is_live(self):
        """The path a timed-out foreground command takes: the first run is still alive, so
        the second is told to wait and given no commands, since a restore under a live run
        gives that run a wrong verdict. Stopped, the first run cleans up after itself, and
        the work tree is free again."""
        tool = self.start_tool(sleeping(self.pid_file, passes_while=self.path))
        self.wait_for_grandchild(tool)
        # An anchor the mutated file still holds, so only the live run can refuse this.
        during = self.run_main_for_stderr(
            ["--file", str(self.path), "--anchor", "pass\nif guard:", "--with", "pass\nif 0:"]
            + ["--", *PASSES]
        )
        mutated_during = self.source()
        tool.send_signal(signal.SIGTERM)
        tool.wait(timeout=WAIT_SECONDS)
        after, _ = self.run_main("--", *reacting(self.path, REAL_FAILURE, 1))
        self.assertEqual(
            (
                during[0],
                WAIT_FOR_LIVE_RUN in during[1],
                "restore --source" in during[1],
                mutated_during,
                after,
                self.source(),
            ),
            (EXIT_REFUSED, True, False, MUTATED_SOURCE, EXIT_CAUGHT, SOURCE),
        )

    def test_runs_from_a_subdirectory_through_a_symbolic_link(self):
        """`--file` is a link to the file, given relative to a subdirectory the tool is
        started in: the file itself is mutated and put back, and the commands name it by
        its own path from the top of the work tree."""
        subdirectory = self.repo / "pkg"
        subdirectory.mkdir()
        (subdirectory / "link.py").symlink_to(self.path)
        done = subprocess.run(
            (sys.executable, str(MUTATE_SCRIPT), "--file", "link.py", "--anchor", TARGET)
            + ("--with", TARGET_REPLACEMENT, "--", *reacting(self.path, REAL_FAILURE, 1)),
            capture_output=True,
            check=False,
            cwd=subdirectory,
            env=self.environment(),
            # The test starts no threads, so a preexec_fn is safe here.
            preexec_fn=default_signals,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=WAIT_SECONDS,
        )
        self.assertEqual(
            (
                done.returncode,
                done.stdout.split()[:1],
                [line in done.stderr for line in self.recovery_lines()],
                self.source(),
                (subdirectory / "link.py").is_symlink(),
                self.refs(),
            ),
            (EXIT_CAUGHT, [VERDICT_CAUGHT], [True, True, True], SOURCE, True, []),
            done.stderr,
        )

    def test_rejects_restore_and_discard_as_unknown_flags(self):
        """The flags that recovered from the tool's own copy are gone: argparse exits 2 for
        them as for any flag it does not know, and nothing runs."""
        for flag in ("--restore", "--discard"):
            err = io.StringIO()
            with (
                self.subTest(flag=flag),
                contextlib.redirect_stderr(err),
                self.assertRaises(SystemExit) as raised,
            ):
                main(["--file", str(self.path), flag])
            self.assertEqual(
                (raised.exception.code, f"unrecognized arguments: {flag}" in err.getvalue()),
                (EXIT_REFUSED, True),
            )

    def test_refuses_an_anchor_without_a_replacement(self):
        """Without `--with` there is nothing to put in the anchor's place."""
        code, printed = self.run_main_for_stderr(
            ["--file", str(self.path), "--anchor", TARGET, "--", *PASSES]
        )
        self.assertEqual(
            (code, "--with is missing" in printed, self.refs(), self.source()),
            (EXIT_REFUSED, True, [], SOURCE),
        )

    def test_refuses_a_replacement_without_an_anchor(self):
        """Without `--anchor` there is nothing to replace."""
        code, printed = self.run_main_for_stderr(
            ["--file", str(self.path), "--with", TARGET_REPLACEMENT, "--", *PASSES]
        )
        self.assertEqual(
            (code, "--anchor is missing" in printed, self.refs(), self.source()),
            (EXIT_REFUSED, True, [], SOURCE),
        )


class LocateTests(GitRepoTestCase):
    """Unit tests for ``locate()``: what it returns and each condition it refuses."""

    def refusal(self, path: Path) -> str:
        """Return the message `locate` refuses `path` with."""
        with self.assertRaises(Refusal) as caught:
            locate(path)
        return str(caught.exception)

    def test_accepts_a_tracked_file(self):
        """The untouched fixture is located, so each refusal below is the one thing broken."""
        located = locate(self.path)
        self.assertEqual(
            (located.path, located.top, located.relative),
            (self.path, self.repo, "module.py"),
        )

    def test_returns_the_top_and_the_path_from_it(self):
        """A file two directories down reports the work tree's top and its POSIX path."""
        nested = self.repo / "pkg" / "sub"
        nested.mkdir(parents=True)
        (nested / "module.py").write_text(SOURCE, encoding="utf-8")
        self.git("add", "pkg")
        self.commit("add nested")
        located = locate(nested / "module.py")
        self.assertEqual(
            (located.top, located.relative, located.ref),
            (self.repo.resolve(), "pkg/sub/module.py", ref_name(self.repo)),
        )

    def test_resolves_a_symbolic_link_to_the_file(self):
        """A link to the tracked file locates the file itself, not the link."""
        link = self.repo / "link.py"
        link.symlink_to(self.path)
        located = locate(link)
        self.assertEqual((located.path, located.relative), (self.path.resolve(), "module.py"))

    def test_refuses_a_missing_file_as_not_a_file(self):
        """A missing file is not reported as being outside a work tree."""
        missing = self.repo / "missing.py"
        self.assertEqual(self.refusal(missing), f"{missing} is not a file")

    def test_refuses_a_missing_file_with_the_ref_message_where_a_ref_is_left(self):
        """After a kill, a file deleted since is refused as a present one would be: the
        earlier run did not finish, with the commands that bring the file back."""
        tracked = self.leave_killed()
        self.path.unlink()
        self.assertEqual(
            self.refusal(self.path), existing_ref_message(tracked, holds_lock=False)
        )

    def test_refuses_a_file_whose_directory_went_with_it_by_the_ref(self):
        """A file whose directory was deleted after the kill is found from the nearest
        directory that still exists, and refused by the ref."""
        nested = self.repo / "pkg" / "sub"
        nested.mkdir(parents=True)
        inner = nested / "module.py"
        inner.write_text(SOURCE, encoding="utf-8")
        self.git("add", "pkg")
        self.commit("add nested")
        tracked = locate(inner)
        claim_ref(tracked, take_snapshot(tracked))
        shutil.rmtree(self.repo / "pkg")
        message = self.refusal(inner)
        self.assertEqual(message, existing_ref_message(tracked, holds_lock=False))
        self.assertIn("pkg/sub/module.py", message)

    def test_refuses_a_missing_file_outside_a_work_tree_as_not_a_file(self):
        """A missing file in a directory no repository holds is still not a file."""
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        missing = directory / "module.py"
        self.assertEqual(self.refusal(missing), f"{missing} is not a file")

    def test_refuses_a_directory_as_not_a_file_where_no_ref_is_left(self):
        """A directory in the work tree, with no ref, is not a file."""
        directory = self.repo / "pkg"
        directory.mkdir()
        self.assertEqual(self.refusal(directory), f"{directory} is not a file")

    def test_refuses_a_file_outside_a_work_tree(self):
        """A file in a directory no repository holds is refused with the tool untouched."""
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        outside = directory / "module.py"
        outside.write_text(SOURCE, encoding="utf-8")
        message = self.refusal(outside)
        self.assertIn("not inside a Git work tree", message)
        self.assertIn("not a git repository", message)
        self.assertIn(NOTHING_DONE, message)

    def test_refuses_a_repository_with_no_commit(self):
        """A repository whose file is staged but never committed has nothing to restore from."""
        empty = self.make_repo()
        (empty / "module.py").write_text(SOURCE, encoding="utf-8")
        self.git("add", "module.py", directory=empty)
        message = self.refusal(empty / "module.py")
        self.assertIn("no commit", message)
        self.assertIn(NOTHING_DONE, message)

    def test_refuses_an_untracked_file(self):
        """A file in the work tree that Git was never told about is refused, naming git add."""
        untracked = self.repo / "untracked.py"
        untracked.write_text(SOURCE, encoding="utf-8")
        message = self.refusal(untracked)
        self.assertIn("git add", message)
        self.assertIn(NOTHING_DONE, message)

    def test_accepts_a_file_added_with_intent_only(self):
        """A file added with `git add -N` is tracked, carries no bit, and Git restores it exactly."""
        intended = self.repo / "intended.py"
        intended.write_text(SOURCE, encoding="utf-8")
        self.git("add", "-N", "intended.py")
        self.assertEqual(locate(intended).relative, "intended.py")

    def test_matches_the_path_literally(self):
        """A file named `[a].py` beside a tracked `a.py` is untracked, not matched as a glob."""
        (self.repo / "a.py").write_text(SOURCE, encoding="utf-8")
        self.git("add", "a.py")
        self.commit("add a")
        bracketed = self.repo / "[a].py"
        bracketed.write_text(SOURCE, encoding="utf-8")
        self.assertIn("git add", self.refusal(bracketed))

    def test_refuses_the_skip_worktree_bit(self):
        """A file marked skip-worktree is refused, since Git would not restore it."""
        self.git("update-index", "--skip-worktree", "module.py")
        message = self.refusal(self.path)
        self.assertIn("skip-worktree", message)
        self.assertIn(NOTHING_DONE, message)

    def test_refuses_the_assume_unchanged_bit(self):
        """A file marked assume-unchanged is refused, since Git would not see it differ."""
        self.git("update-index", "--assume-unchanged", "module.py")
        message = self.refusal(self.path)
        self.assertIn("assume-unchanged", message)
        self.assertIn(NOTHING_DONE, message)

    def test_uses_the_submodule_for_a_file_in_one(self):
        """A file inside a submodule reports the submodule's directory as the top."""
        source = self.make_repo()
        (source / "inner.py").write_text(SOURCE, encoding="utf-8")
        self.git("add", "inner.py", directory=source)
        self.commit("add inner", directory=source)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", str(source), "sub")
        located = locate(self.repo / "sub" / "inner.py")
        self.assertEqual(
            (located.top, located.relative), ((self.repo / "sub").resolve(), "inner.py")
        )

    def test_refuses_a_file_git_places_outside_the_top_it_reports(self):
        """With `core.worktree` aimed at a subdirectory, a file beside it is under no top
        Git reports: the refusal names both paths and says how to give the path."""
        outside = move_top_below(self) / "module.py"
        outside.write_text(SOURCE, encoding="utf-8")
        self.assertEqual(self.refusal(outside), outside_top_message(self, outside))

    def test_refuses_a_missing_file_git_places_outside_the_top_it_reports(self):
        """A missing file there is looked up for a leftover ref first, and refused the same
        way rather than raising."""
        missing = move_top_below(self) / "missing.py"
        self.assertEqual(self.refusal(missing), outside_top_message(self, missing))


class HookEnvironmentTests(GitRepoTestCase):
    """Integration tests: the fixture builds its repository whatever Git variables are set."""

    def setUp(self) -> None:
        bogus = Path(self.enterContext(tempfile.TemporaryDirectory())) / "bogus"
        self.enterContext(
            unittest.mock.patch.dict(
                os.environ, {"GIT_DIR": str(bogus), "GIT_INDEX_FILE": str(bogus / "index")}
            )
        )
        super().setUp()

    def test_builds_its_repository_in_its_own_directory(self):
        """With `GIT_DIR` and `GIT_INDEX_FILE` set, the fixture's repository still works."""
        self.assertEqual(
            (
                Path(self.git("rev-parse", "--show-toplevel").strip()),
                self.git("ls-files").strip(),
            ),
            (self.repo, "module.py"),
        )


class RefNameTests(GitRepoTestCase):
    """Unit tests for ``ref_name()``."""

    def test_starts_with_the_prefix_and_has_sixteen_hex_digits(self):
        """The name is the prefix then exactly `REF_ID_LENGTH` lower-case hex digits."""
        name = ref_name(self.repo)
        self.assertRegex(name, f"^{REF_PREFIX}[0-9a-f]{{{REF_ID_LENGTH}}}$")

    def test_differs_between_two_tops(self):
        """Two work trees never share a ref."""
        self.assertNotEqual(ref_name(self.repo), ref_name(self.make_repo()))

    def test_is_the_same_through_a_symbolic_link_to_the_top(self):
        """A link to the work tree names the same ref as the work tree."""
        link = Path(self.enterContext(tempfile.TemporaryDirectory())) / "link"
        link.symlink_to(self.repo)
        self.assertEqual(ref_name(link), ref_name(self.repo))
        self.assertEqual(locate(link / "module.py").ref, ref_name(self.repo))


class GitTests(GitRepoTestCase):
    """Unit tests for ``git()``."""

    def test_refuses_where_git_is_not_installed(self):
        """With nothing on the path, the missing program is a refusal, not a traceback."""
        local_environment_names = mutate_module.local_environment_names
        local_environment_names.cache_clear()
        self.addCleanup(local_environment_names.cache_clear)
        with (
            unittest.mock.patch.dict(os.environ, {"PATH": ""}),
            self.assertRaises(Refusal) as caught,
        ):
            git(self.repo, "status")
        self.assertIn("git is not installed", str(caught.exception))

    def test_ignores_a_git_dir_from_the_environment(self):
        """A `GIT_DIR` naming another repository does not redirect `-C`."""
        other = self.make_repo()
        with unittest.mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git")}):
            located = locate(self.path)
        self.assertEqual(located.top, self.repo)

    def test_adds_env_to_the_environment(self):
        """A variable passed as `env` reaches Git."""
        result = git(self.repo, "var", "GIT_AUTHOR_IDENT", env=GIT_IDENTITY)
        self.assertIn(b"mutation-testing <mutation-testing@localhost>", result.stdout)

    def test_blocks_the_caught_signals_while_git_runs(self):
        """A signal to the tool's process group can land before Git is in its own session,
        and must not kill it there. The mask found is the one set back, not an empty one."""
        found = {signal.SIGHUP}
        earlier = signal.pthread_sigmask(signal.SIG_SETMASK, found)
        self.addCleanup(signal.pthread_sigmask, signal.SIG_SETMASK, earlier)
        seen = []
        real_run = subprocess.run

        def run_recording(*args, **kwargs) -> subprocess.CompletedProcess:
            """Record the signals blocked as the child is made, then run as usual."""
            seen.append(blocked_signals())
            return real_run(*args, **kwargs)

        with unittest.mock.patch("mutate.subprocess.run", side_effect=run_recording):
            git(self.repo, "status")
        self.assertEqual((seen, blocked_signals()), ([set(CAUGHT_SIGNALS)], found))

    def test_sets_the_mask_back_where_git_cannot_start(self):
        """A mask left blocked would make the rest of the process deaf to all three."""
        earlier = signal.pthread_sigmask(signal.SIG_BLOCK, ())
        self.addCleanup(signal.pthread_sigmask, signal.SIG_SETMASK, earlier)
        # Cached before the patch, since it runs Git too.
        mutate_module.local_environment_names()
        with (
            unittest.mock.patch("mutate.subprocess.run", side_effect=FileNotFoundError("git")),
            self.assertRaises(Refusal),
        ):
            git(self.repo, "status")
        self.assertEqual(blocked_signals(), earlier)

    def run_under_hook(self, *lines: str) -> None:
        """Run a Git command that makes a ref, with `lines` as its `#!/bin/sh` hook."""
        hook = self.repo / ".git" / "hooks" / "reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        # Once the update is done, so that the hook runs its lines once.
        lines = ("#!/bin/sh", '[ "$1" = committed ] || exit 0', *lines)
        hook.write_text("\n".join(lines) + "\n", encoding="utf-8")
        hook.chmod(0o755)
        self.assertEqual(git(self.repo, "update-ref", "refs/x", "HEAD").returncode, 0)

    def test_git_and_its_hooks_run_with_the_mask_the_tool_had(self):
        """A hook or filter that signals its own children must not find them deaf to it.

        The first case is a command the hook's shell runs. The second takes the shell's
        place, so it has the mask Git was started with: a shell such as dash resets the
        mask of the commands it runs, and its own once it has waited for one.
        """
        record = self.repo / "blocked"
        script = (
            "import signal; "
            "print([int(s) for s in signal.pthread_sigmask(signal.SIG_BLOCK, ())])"
        )
        command = shlex.join([sys.executable, "-c", script]) + f" > {shlex.quote(str(record))}"
        for line in (command, f"exec {command}"):
            with self.subTest(line=line):
                self.run_under_hook(line)
                self.assertEqual(record.read_text(encoding="utf-8"), "[]\n")

    @unittest.skipUnless(shutil.which("timeout"), "needs the `timeout` command")
    def test_a_timeout_in_a_hook_stops_its_command(self):
        """`timeout` sends SIGTERM, which a command that inherits a block never sees."""
        started = time.monotonic()
        self.run_under_hook("exec timeout 1 sleep 4")
        self.assertLess(time.monotonic() - started, 3)

    def test_git_commands_run_in_their_own_session(self):
        """A Ctrl-C goes to the terminal's whole foreground group, and must not kill the
        Git command that releases the ref, nor what its hooks run."""
        result = git(self.repo, "-c", "alias.session=!ps -o sid= -p $$", "session")
        session = int(result.stdout)
        self.assertNotEqual(session, os.getsid(0))

    def test_does_not_raise_on_a_failing_command(self):
        """A non-zero exit is returned for the caller to read."""
        result = git(self.repo, "rev-parse", "--verify", "--quiet", "refs/nothing")
        self.assertNotEqual(result.returncode, 0)


class TakeSnapshotTests(GitRepoTestCase):
    """Unit tests for ``take_snapshot()``: what the commit holds and what it leaves alone."""

    def snapshot(self) -> str:
        """Snapshot `module.py` and return the commit's hash."""
        return take_snapshot(locate(self.path))

    def test_the_commit_holds_only_the_file(self):
        """With a second tracked file present, the commit's tree lists just the one."""
        (self.repo / "other.py").write_text("x = 1\n", encoding="utf-8")
        self.git("add", "other.py")
        self.commit("add other")
        commit = self.snapshot()
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", commit), "module.py\n")

    def test_the_commit_holds_the_working_bytes_not_the_staged_ones(self):
        """One edit staged and another unstaged: the commit holds the file as it is on disk."""
        self.path.write_text(SOURCE + "# staged\n", encoding="utf-8")
        self.git("add", "module.py")
        self.path.write_text(SOURCE + "# staged\n# unstaged\n", encoding="utf-8")
        commit = self.snapshot()
        self.assertEqual(self.git("show", f"{commit}:module.py"), self.path.read_text())

    def test_does_not_change_the_index(self):
        """The repository's own index file is byte for byte as it was."""
        index = self.repo / ".git" / "index"
        before = index.read_bytes()
        self.snapshot()
        self.assertEqual(index.read_bytes(), before)

    def test_works_while_the_index_is_locked(self):
        """A held `index.lock` does not stop a snapshot, since the real index is not used."""
        (self.repo / ".git" / "index.lock").write_bytes(b"")
        commit = self.snapshot()
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", commit), "module.py\n")

    def test_works_with_an_intent_to_add_entry_elsewhere(self):
        """An intent-to-add entry for another file does not stop a snapshot."""
        (self.repo / "other.py").write_text("x = 1\n", encoding="utf-8")
        self.git("add", "-N", "other.py")
        commit = self.snapshot()
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", commit), "module.py\n")

    def test_names_the_file_in_the_commit_message(self):
        """A path with a space and an accent reads back from the ref as written."""
        name = "my módule.py"
        (self.repo / name).write_text(SOURCE, encoding="utf-8")
        self.git("add", name)
        self.commit("add accented")
        tracked = locate(self.repo / name)
        commit = take_snapshot(tracked)
        self.git("update-ref", tracked.ref, commit)
        self.assertEqual(snapshot_path(tracked.top, tracked.ref), name)

    def test_snapshot_parent_is_head(self):
        """The commit sits on HEAD, so the snapshot hangs off history that already exists."""
        commit = self.snapshot()
        self.assertEqual(self.git("rev-parse", f"{commit}^"), self.git("rev-parse", "HEAD"))

    def test_a_failing_git_command_is_a_refusal_carrying_stderr(self):
        """A file Git cannot hash raises `Refusal` naming the command and with Git's own words."""
        tracked = locate(self.path)
        self.path.unlink()
        with self.assertRaises(Refusal) as caught:
            take_snapshot(tracked)
        message = str(caught.exception)
        self.assertEqual(
            (
                message.startswith("git hash-object failed: fatal: "),
                "No such file or directory" in message,
                message.endswith(NOTHING_DONE),
            ),
            (True, True, True),
        )

    def test_a_failure_at_the_commit_leaves_no_temporary_index_and_no_ref(self):
        """`commit-tree` comes after the temporary index was built: where it fails, the
        refusal carries Git's words, the index's directory is gone and no ref was made.

        `HEAD` is moved to a branch with no commit once the file is located, so the
        parent the commit names does not resolve.
        """
        tracked = locate(self.path)
        self.git("symbolic-ref", "HEAD", "refs/heads/unborn")
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (
            unittest.mock.patch("mutate.tempfile.tempdir", str(scratch)),
            self.assertRaises(Refusal) as caught,
        ):
            take_snapshot(tracked)
        self.assertEqual(
            (str(caught.exception), list(scratch.iterdir()), self.refs()),
            (
                f"git commit-tree failed: fatal: not a valid object name HEAD; {NOTHING_DONE}",
                [],
                [],
            ),
        )

    def test_restore_from_the_snapshot_keeps_the_mode(self):
        """A restore from the snapshot brings back bytes and the execute bit alike."""
        self.path.chmod(0o755)
        original = self.path.read_bytes()
        executable = self.path.stat().st_mode & 0o111
        commit = self.snapshot()
        self.path.write_text("changed\n", encoding="utf-8")
        self.path.chmod(0o644)
        self.git("restore", f"--source={commit}", "--worktree", "--", "module.py")
        self.assertEqual(
            (self.path.read_bytes(), self.path.stat().st_mode & 0o111),
            (original, executable),
        )


class SnapshotPathTests(GitRepoTestCase):
    """Unit tests for ``snapshot_path()``."""

    def test_snapshot_path_is_none_for_a_missing_ref(self):
        """A ref that does not resolve gives `None`, not an error."""
        self.assertIsNone(snapshot_path(self.repo, REF_PREFIX + "missing"))


class FileModeTests(GitRepoTestCase):
    """Unit tests for ``file_mode()``: the mode the snapshot records."""

    def test_takes_an_executable_bit_from_the_file(self):
        """An unstaged chmod 755 is recorded as `100755`."""
        self.path.chmod(0o755)
        self.assertEqual(file_mode(locate(self.path)), "100755")

    def test_takes_a_removed_bit_from_the_file(self):
        """An index holding 755 and a file at 644, unstaged, gives `100644`."""
        self.git("update-index", "--chmod=+x", "module.py")
        self.path.chmod(0o644)
        self.assertEqual(file_mode(locate(self.path)), "100644")

    def test_takes_the_index_mode_where_file_mode_is_off(self):
        """With `core.fileMode` false the index's mode wins over the file's."""
        self.git("update-index", "--chmod=+x", "module.py")
        self.git("config", "core.fileMode", "false")
        self.path.chmod(0o644)
        self.assertEqual(file_mode(locate(self.path)), "100755")

    def test_refuses_where_file_mode_is_off_and_the_index_cannot_be_listed(self):
        """A mode that cannot be read must not be recorded as `100644`: a restore from the
        snapshot would then strip the execute bit from a script."""
        self.git("update-index", "--chmod=+x", "module.py")
        self.git("config", "core.fileMode", "false")
        tracked = locate(self.path)
        (self.repo / ".git" / "index").write_bytes(b"not an index")
        with self.assertRaises(Refusal) as caught:
            file_mode(tracked)
        message = str(caught.exception)
        self.assertEqual(
            (
                message.startswith("git ls-files failed"),
                "index file" in message,
                message.endswith(NOTHING_DONE),
            ),
            (True, True, True),
        )


class RefuseUnrestorableTests(GitRepoTestCase):
    """Unit tests for ``refuse_unrestorable()``: whether Git can put the bytes back."""

    def check(self, original: bytes) -> None:
        """Write `original`, snapshot it and run the check as the tool would."""
        self.path.write_bytes(original)
        tracked = locate(self.path)
        refuse_unrestorable(tracked, take_snapshot(tracked), original)

    def test_accepts_a_plain_file(self):
        """The untouched fixture passes, so each refusal below is the one thing broken."""
        self.check(SOURCE.encode())

    def test_accepts_crlf_under_autocrlf(self):
        """A file wholly CRLF round-trips under `core.autocrlf`."""
        self.git("config", "core.autocrlf", "true")
        self.check(b"a\r\nb\r\n")

    def test_refuses_mixed_line_endings_under_autocrlf(self):
        """Mixed endings do not round-trip, and the message names line endings."""
        self.git("config", "core.autocrlf", "true")
        with self.assertRaises(Refusal) as caught:
            self.check(b"a\r\nb\n")
        self.assertIn("byte for byte", str(caught.exception))
        self.assertIn("line endings", str(caught.exception))

    def test_refuses_a_clean_filter_that_does_not_round_trip(self):
        """A clean filter that upper-cases the file cannot be undone."""
        (self.repo / ".gitattributes").write_text("*.py filter=upper\n", encoding="utf-8")
        self.git("config", "filter.upper.clean", "tr a-z A-Z")
        self.git("config", "filter.upper.smudge", "cat")
        with self.assertRaises(Refusal) as caught:
            self.check(b"abc\n")
        self.assertIn("`filter`", str(caught.exception))

    def test_refuses_unexpanded_ident(self):
        """An `ident` attribute expands `$Id$` on checkout, so the bytes differ."""
        (self.repo / ".gitattributes").write_text("*.py ident\n", encoding="utf-8")
        with self.assertRaises(Refusal):
            self.check(b"# $Id$\n")

    def test_carries_gits_words_where_the_smudge_filter_fails(self):
        """A required filter whose smudge command fails stops Git printing the bytes at
        all: the refusal says what Git said, not that the bytes differ."""
        (self.repo / ".gitattributes").write_text("*.py filter=broken\n", encoding="utf-8")
        self.git("config", "filter.broken.clean", "cat")
        self.git("config", "filter.broken.smudge", "exit 3")
        self.git("config", "filter.broken.required", "true")
        with self.assertRaises(Refusal) as caught:
            self.check(b"abc\n")
        message = str(caught.exception)
        self.assertEqual(
            (
                "git cat-file failed" in message,
                "smudge filter broken failed" in message,
                "byte for byte" in message,
                message.endswith(NOTHING_DONE),
            ),
            (True, True, False, True),
        )


class RecoveryCommandsTests(unittest.TestCase):
    """Unit tests for ``recovery_commands()`` and ``recovery_text()``."""

    def test_lists_diff_restore_and_delete_in_order(self):
        """Three lines, four-space indented: the diff, the restore, then the ref's deletion;
        the two that take a path take it literally, never as a glob."""
        top = Path("/work/tree")
        self.assertEqual(
            recovery_commands(top, REF_PREFIX + "abc", "pkg/mod.py"),
            f"    git --literal-pathspecs --no-pager -C /work/tree diff {REF_PREFIX}abc -- "
            "pkg/mod.py\n"
            f"    git --literal-pathspecs -C /work/tree restore --source={REF_PREFIX}abc "
            "--worktree -- pkg/mod.py\n"
            f"    git -C /work/tree update-ref -d {REF_PREFIX}abc",
        )

    def test_the_text_says_what_the_first_command_shows_and_what_to_do_on_a_lock(self):
        """The commands are framed by the diff's purpose and the index-lock advice."""
        text = recovery_text(Path("/t"), REF_PREFIX + "abc", "m.py")
        self.assertEqual(
            (
                recovery_commands(Path("/t"), REF_PREFIX + "abc", "m.py") in text,
                "shows what the restore will undo" in text,
                text.endswith(
                    "If the second command reports that the index is locked, wait for the "
                    "other Git command and run it again."
                ),
            ),
            (True, True, True),
        )


class RecoveryCommandsRunTests(GitRepoTestCase):
    """Integration tests: the printed commands, pasted into a shell, do what they say."""

    def test_the_commands_run_from_another_directory_for_an_awkward_path(self):
        """A space, an apostrophe and an accent survive quoting: the bytes return, the ref goes."""
        name = "pkg dir/it's \u00e9.py"
        awkward = self.repo / name
        awkward.parent.mkdir()
        awkward.write_bytes(SOURCE.encode())
        self.git("add", name)
        self.commit("add awkward")
        tracked = locate(awkward)
        claim_ref(tracked, take_snapshot(tracked))
        awkward.write_bytes(b"mutated\n")
        for line in recovery_commands(tracked.top, tracked.ref, tracked.relative).splitlines():
            with self.subTest(line=line.strip()):
                result = subprocess.run(
                    ["sh", "-c", line.strip()],
                    cwd="/",
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (awkward.read_bytes(), snapshot_path(tracked.top, tracked.ref)),
            (SOURCE.encode(), None),
        )

    def test_no_command_starts_a_pager_on_a_terminal(self):
        """With stdout on a pseudo-terminal and a pager configured, none of the three
        commands starts it, so none waits for a keypress in a harness that gives one."""
        tracked = self.leave_killed()
        marker = Path(self.enterContext(tempfile.TemporaryDirectory())) / "paged"
        for line in recovery_commands(tracked.top, tracked.ref, tracked.relative).splitlines():
            with self.subTest(line=line.strip()):
                marker.unlink(missing_ok=True)
                primary, secondary = os.openpty()
                try:
                    result = subprocess.run(
                        ["sh", "-c", line.strip()],
                        stdin=subprocess.DEVNULL,
                        stdout=secondary,
                        stderr=subprocess.PIPE,
                        env=os.environ | {"GIT_PAGER": f"touch {marker}; cat", "PAGER": ""},
                        check=False,
                        timeout=30,
                    )
                finally:
                    os.close(secondary)
                    os.close(primary)
                self.assertEqual((result.returncode, marker.exists()), (0, False))


class FileIsLockedTests(SourceFileTestCase):
    """Unit tests for ``file_is_locked()``."""

    def test_is_true_while_held(self):
        """Another descriptor holding the lock makes the probe say so."""
        hold_file_lock(self, self.path)
        self.assertTrue(file_is_locked(self.path))

    def test_is_false_once_released(self):
        """An unheld file reads as free, and the probe leaves it free."""
        self.assertEqual(
            (file_is_locked(self.path), file_lock_is_free(self.path)), (False, True)
        )

    def test_is_false_for_a_missing_file(self):
        """A file that is not there holds no lock."""
        self.assertFalse(file_is_locked(self.path.parent / "gone.py"))


class FileLockTests(SourceFileTestCase):
    """Unit tests for ``file_lock()``."""

    def test_holds_the_lock_inside_the_block(self):
        """The untouched fixture: inside the block another descriptor sees the file locked."""
        with file_lock(self.path):
            self.assertTrue(file_is_locked(self.path))
        self.assertTrue(file_lock_is_free(self.path))

    def test_refuses_where_the_file_system_cannot_lock(self):
        """No lock means no way to tell a live run from a dead one, so the run is refused."""
        for number in (errno.ENOLCK, errno.EOPNOTSUPP):
            with (
                self.subTest(number=number),
                unittest.mock.patch(
                    "mutate.fcntl.flock", side_effect=OSError(number, os.strerror(number))
                ),
                self.assertRaises(Refusal) as raised,
                file_lock(self.path),
            ):
                pass
            self.assertIn("cannot lock", str(raised.exception))
            self.assertIn("tell a live run from one that did not finish", str(raised.exception))

    def test_refuses_a_held_file_without_naming_a_state_directory(self):
        """The refusal for a live run on the file no longer mentions a state directory."""
        hold_file_lock(self, self.path)
        with self.assertRaises(Refusal) as raised, file_lock(self.path):
            pass
        self.assertEqual(
            (
                "is mutating" in str(raised.exception),
                "state directory" in str(raised.exception),
            ),
            (True, False),
        )


class RefTestCase(GitRepoTestCase):
    """A Git repository with `module.py` located, for tests of the ref functions."""

    def setUp(self) -> None:
        super().setUp()
        self.tracked = locate(self.path)

    def leave_ref(self, tracked: Tracked | None = None) -> str:
        """Point the ref at a snapshot of `tracked`, as a run killed after the claim does."""
        tracked = tracked or self.tracked
        snapshot = take_snapshot(tracked)
        self.git("update-ref", tracked.ref, snapshot)
        return snapshot

    def jam_ref(self) -> None:
        """Leave the lock file Git takes to change the ref, so the ref reads but cannot be
        deleted, as after a Git that was killed while changing it."""
        lock = self.git("rev-parse", "--git-path", f"{self.tracked.ref}.lock").strip()
        (self.repo / lock).touch()

    def second_file(self) -> Tracked:
        """Track `other.py` beside `module.py` and return it located."""
        other = self.repo / "other.py"
        other.write_text("x = 1\n", encoding="utf-8")
        self.git("add", "other.py")
        self.commit("add other")
        return locate(other)

    def refusal(self, call: Callable[[], None]) -> str:
        """Return the message `call` refuses with."""
        with self.assertRaises(Refusal) as caught:
            call()
        return str(caught.exception)


class ClaimRefTests(RefTestCase):
    """Unit tests for ``claim_ref()`` and the refusal it gives where the ref is taken."""

    def test_points_the_ref_at_the_snapshot(self):
        """The ref resolves to the snapshot commit and names the file."""
        snapshot = take_snapshot(self.tracked)
        claim_ref(self.tracked, snapshot)
        self.assertEqual(
            (
                self.git("rev-parse", self.tracked.ref).strip(),
                snapshot_path(self.tracked.top, self.tracked.ref),
            ),
            (snapshot, "module.py"),
        )

    def test_refuses_and_prints_the_commands_where_a_dead_run_left_the_ref(self):
        """A ref with no lock held is a dead run's: every recovery line is in the message."""
        self.leave_ref()
        message = self.refusal(lambda: claim_ref(self.tracked, take_snapshot(self.tracked)))
        commands = recovery_commands(self.tracked.top, self.tracked.ref, "module.py")
        self.assertEqual(
            [line.strip() in message for line in commands.splitlines()], [True, True, True]
        )

    def test_refuses_and_says_wait_where_the_file_is_locked(self):
        """A held lock on another file the ref names is a live run: wait, and no commands.

        The lock is on a different file from the run's own, since a lock on the run's own
        file is indistinguishable from the run's own lock (the next test).
        """
        other = self.second_file()
        self.leave_ref(other)
        hold_file_lock(self, other.path)
        message = self.refusal(lambda: claim_ref(self.tracked, take_snapshot(self.tracked)))
        self.assertEqual(
            (WAIT_FOR_LIVE_RUN in message, "restore --source" in message), (True, False)
        )

    def test_names_the_file_the_earlier_run_mutated_not_this_one(self):
        """A ref left for `a`, claimed by a run on `b`: the commands name `a`."""
        other = self.second_file()
        self.leave_ref(other)
        message = self.refusal(lambda: claim_ref(self.tracked, take_snapshot(self.tracked)))
        self.assertEqual(("-- other.py" in message, "module.py" in message), (True, False))

    def test_treats_its_own_lock_as_no_sign_of_a_live_run(self):
        """Inside this run's own lock on the same file, the ref is a dead run's."""
        self.leave_ref()
        with file_lock(self.path):
            message = self.refusal(lambda: claim_ref(self.tracked, take_snapshot(self.tracked)))
        self.assertEqual(
            ("restore --source" in message, WAIT_FOR_LIVE_RUN in message), (True, False)
        )

    def test_says_the_ref_names_no_file_where_it_has_no_readable_path(self):
        """A ref that resolves to a commit with an empty message gets the commands for this
        file and a note."""
        tree = self.git("rev-parse", "HEAD^{tree}").strip()
        empty = self.repo / ".git" / "empty-message"
        empty.write_bytes(b"")
        blank = self.git(
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=f@localhost",
            "commit-tree",
            tree,
            "-F",
            str(empty),
        ).strip()
        self.git("update-ref", self.tracked.ref, blank)
        message = self.refusal(lambda: claim_ref(self.tracked, take_snapshot(self.tracked)))
        self.assertEqual(
            ("names no file" in message, "restore --source" in message), (True, True)
        )

    def test_refuses_with_gits_stderr_where_the_ref_cannot_be_written(self):
        """A failure with no ref in place is a refusal carrying Git's own words."""
        message = self.refusal(lambda: claim_ref(self.tracked, "nothex"))
        self.assertNotIn("restore --source", message)
        self.assertNotEqual(message, "")
        self.assertIsNone(snapshot_path(self.tracked.top, self.tracked.ref))


class RefuseExistingRefTests(RefTestCase):
    """Unit tests for ``refuse_existing_ref()``."""

    def test_passes_where_there_is_no_ref(self):
        """The untouched fixture returns without raising."""
        refuse_existing_ref(self.tracked)

    def test_prints_the_commands_for_a_dead_run(self):
        """A ref and no lock: the message carries each recovery line."""
        self.leave_ref()
        message = self.refusal(lambda: refuse_existing_ref(self.tracked))
        commands = recovery_commands(self.tracked.top, self.tracked.ref, "module.py")
        self.assertEqual(
            [line.strip() in message for line in commands.splitlines()], [True, True, True]
        )

    def test_says_wait_for_a_live_run(self):
        """A ref and a held lock on its file: wait, with no commands."""
        self.leave_ref()
        hold_file_lock(self, self.path)
        message = self.refusal(lambda: refuse_existing_ref(self.tracked))
        self.assertEqual(
            (WAIT_FOR_LIVE_RUN in message, "restore --source" in message), (True, False)
        )

    def test_a_held_lock_counts_here_even_inside_this_process(self):
        """Before the lock is taken, any lock seen is another run's, so this probe trusts it."""
        self.leave_ref()
        with file_lock(self.path):
            message = self.refusal(lambda: refuse_existing_ref(self.tracked))
        self.assertIn(WAIT_FOR_LIVE_RUN, message)


class ReleaseRefTests(RefTestCase):
    """Unit tests for ``release_ref()``."""

    def test_deletes_the_ref(self):
        """A claimed ref is gone afterwards."""
        snapshot = take_snapshot(self.tracked)
        claim_ref(self.tracked, snapshot)
        release_ref(self.tracked, snapshot)
        self.assertIsNone(snapshot_path(self.tracked.top, self.tracked.ref))

    def test_returns_where_the_ref_was_never_made(self):
        """A signal before the claim leaves no ref, and releasing it is a no-op."""
        release_ref(self.tracked, take_snapshot(self.tracked))
        self.assertIsNone(snapshot_path(self.tracked.top, self.tracked.ref))

    def test_leaves_a_ref_that_points_elsewhere_and_never_says_to_delete_it(self):
        """A ref moved to HEAD is not ours: it stays, the caller is told it moved, and no
        command to delete it is given, since it may be a live run's only way back."""
        snapshot = take_snapshot(self.tracked)
        claim_ref(self.tracked, snapshot)
        self.git("update-ref", self.tracked.ref, "HEAD")
        with self.assertRaises(NotRestored) as caught:
            release_ref(self.tracked, snapshot)
        self.assertEqual(
            (
                self.git("rev-parse", self.tracked.ref),
                "holds its original bytes" in str(caught.exception),
                "left alone" in str(caught.exception),
                "update-ref -d" in str(caught.exception),
            ),
            (self.git("rev-parse", "HEAD"), True, True, False),
        )

    def test_gives_the_delete_command_where_its_own_ref_cannot_be_deleted(self):
        """The ref still points at this run's snapshot, so it is this run's to delete: the
        message carries Git's words and the one command left to run."""
        snapshot = take_snapshot(self.tracked)
        claim_ref(self.tracked, snapshot)
        self.jam_ref()
        with self.assertRaises(NotRestored) as caught:
            release_ref(self.tracked, snapshot)
        self.assertEqual(
            (
                self.git("rev-parse", self.tracked.ref).strip(),
                ".lock" in str(caught.exception),
                "holds its original bytes" in str(caught.exception),
                str(caught.exception).splitlines()[-1].strip(),
            ),
            (snapshot, True, True, self.recovery_lines()[2].strip()),
        )

    def test_raises_not_restored_where_git_cannot_say_whether_the_ref_exists(self):
        """A Git that fails while looking for the ref has not said the ref is missing: the
        delete is tried, and its failure is reported, with Git's words.

        The repository's directory is moved away, so every Git command fails as it would
        for a repository that broke during the run.
        """
        snapshot = take_snapshot(self.tracked)
        claim_ref(self.tracked, snapshot)
        (self.repo / ".git").rename(self.repo / "moved-away")
        with self.assertRaises(NotRestored) as caught:
            release_ref(self.tracked, snapshot)
        self.assertEqual(
            (
                "was not deleted" in str(caught.exception),
                "not a git repository" in str(caught.exception),
            ),
            (True, True),
        )


class RefTargetTests(RefTestCase):
    """Unit tests for ``ref_target()``: the commit, no ref, or Git cannot say."""

    def test_is_the_commit_the_ref_points_at(self):
        """A claimed ref answers with the snapshot it was pointed at."""
        snapshot = self.leave_ref()
        self.assertEqual(ref_target(self.tracked), snapshot)

    def test_is_empty_for_a_missing_ref(self):
        """The untouched fixture has no ref, which is not the same as not knowing."""
        self.assertEqual(ref_target(self.tracked), "")

    def test_is_none_where_git_itself_fails(self):
        """With the repository gone Git answers neither way."""
        self.leave_ref()
        (self.repo / ".git").rename(self.repo / "moved-away")
        self.assertIsNone(ref_target(self.tracked))


class RefExistsTests(RefTestCase):
    """Unit tests for ``ref_exists()``: there, missing, or Git cannot say."""

    def test_is_true_for_a_ref_that_resolves(self):
        """A claimed ref exists."""
        self.leave_ref()
        self.assertIs(ref_exists(self.tracked), True)

    def test_is_false_for_a_missing_ref(self):
        """The untouched fixture has no ref, and Git says so."""
        self.assertIs(ref_exists(self.tracked), False)

    def test_is_none_where_git_itself_fails(self):
        """With the repository gone Git answers neither way, which is not "missing"."""
        self.leave_ref()
        (self.repo / ".git").rename(self.repo / "moved-away")
        self.assertIsNone(ref_exists(self.tracked))


if __name__ == "__main__":
    unittest.main()
