"""Tests for mutate.py.

`unittest` rather than pytest, so the tests need nothing beyond the standard library.
Run from the repo root:

    uv run --directory skills/mutation-testing python -m unittest discover -s tests -t .

`mutate()` takes the file to mutate as an argument and the suite to run as another, so
these tests never chdir. The tool has no default command: one would recurse into the
suite currently executing. Every call takes a temporary state directory too, or sets
`XDG_STATE_HOME` to one, so no test reads or writes the user's real saved copies.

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
import hashlib
import io
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from collections.abc import Callable
from pathlib import Path

import mutate as mutate_module
from mutate import (
    COPY_META,
    COPY_MUTATED,
    COPY_ORIGINAL,
    CPU_LIMIT_SECONDS,
    DELETING_PREFIX,
    DISCARD_FLAG,
    DRAIN_GRACE_SECONDS,
    DROPPED_HEAD_NOTE,
    EXIT_CAUGHT,
    EXIT_NOT_CAUGHT,
    EXIT_NOT_RESTORED,
    EXIT_REFUSED,
    GIT_IDENTITY,
    LOCK_FILE_NAME,
    MEMORY_LIMIT_BYTES,
    MINIMUM_PYTHON,
    MUTATED_MTIME_OFFSET_NS,
    NOTHING_DONE,
    OUTPUT_CAPTURE_BYTES,
    OUTPUT_TAIL_BYTES,
    OUTPUT_TAIL_LINES,
    RECURSION_FLAG,
    REF_ID_LENGTH,
    REF_PREFIX,
    RESTORE_FLAG,
    STAGING_PREFIX,
    STATE_DIR_NAME,
    VERDICT_CAUGHT,
    VERDICT_MISSED,
    VERDICT_UNKNOWN,
    CommandNotStarted,
    NotRestored,
    OutputTail,
    Refusal,
    Tracked,
    capped_limit,
    check_baseline,
    child_has_exited,
    claim_ref,
    copy_dir,
    copy_exists_message,
    copy_not_removed_message,
    default_state_dir,
    discard_copy,
    file_is_locked,
    file_lock,
    file_mode,
    find_occurrences,
    git,
    guard_against_recursion,
    locate,
    main,
    mutate,
    not_restored_message,
    plan_mutation,
    print_stderr,
    print_stdout,
    put_back,
    read_until_exit,
    recovery_arguments,
    recovery_commands,
    recovery_text,
    ref_name,
    refuse_existing_ref,
    refuse_unowned,
    refuse_unrestorable,
    reinstate_handlers,
    release_ref,
    report,
    require_python,
    resolve_command,
    restore_and_delete_copy,
    restore_from_copy,
    run_tests,
    save_copy,
    snapshot_path,
    stop_group,
    summary_counts,
    take_snapshot,
    unexpected_failure_message,
    untrusted_copy_message,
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
MUTATED_SOURCE = SOURCE.replace(TARGET, TARGET_REPLACEMENT)

# A modification time far from now, so restoring it is told apart from leaving the time
# the restoring write set.
OLD_MTIME_NS = 1_000_000_000_000_000_000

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


def copies(state_dir: Path) -> list[str]:
    """Name the copies under `state_dir`, leaving out the lock file every run creates."""
    if not state_dir.exists():
        return []
    return sorted(entry.name for entry in state_dir.iterdir() if entry.name != LOCK_FILE_NAME)


# A process ID for a stand-in lock holder, which no test ever signals.
HOLDER_PID = 424242


def hold_lock(
    test: unittest.TestCase, state_dir: Path, holder: int | None = HOLDER_PID
) -> None:
    """Hold the run lock under `state_dir` for the rest of `test`, as a running tool does.

    The lock file records `holder` as the process holding it, or nothing where that is
    None, as it is in the moment between a run taking the lock and recording itself.
    """
    state_dir.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(state_dir / LOCK_FILE_NAME, os.O_RDWR | os.O_CREAT, 0o600)
    test.addCleanup(os.close, descriptor)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.ftruncate(descriptor, 0)
    if holder is not None:
        os.pwrite(descriptor, str(holder).encode(), 0)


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


def lock_is_free(state_dir: Path) -> bool:
    """Return whether the run lock under `state_dir` can be taken now."""
    descriptor = os.open(state_dir / LOCK_FILE_NAME, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(descriptor)
    return True


class SourceFileTestCase(unittest.TestCase):
    """A throwaway source file for a mutation to be applied to and restored."""

    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "subject.py"
        self.path.write_bytes(SOURCE.encode("utf-8"))

    def source(self) -> str:
        """Read the subject back as text."""
        return self.path.read_text(encoding="utf-8")


class StateDirTestCase(SourceFileTestCase):
    """The source file, plus a second temporary directory standing in for the state directory."""

    def setUp(self) -> None:
        super().setUp()
        self.state_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def unwritable_state_dir(self) -> Path:
        """Return a state directory under a regular file, which no user can create.

        Built from the path rather than permission bits, which do not bind root.
        """
        blocker = self.state_dir / "a-regular-file"
        blocker.write_bytes(b"")
        return blocker / "state"

    def leave_mutated(self, state_dir: Path | None = None) -> Path:
        """Leave the fixture as a killed run does: copy saved, file mutated and newer.

        The copy goes under `state_dir`, or the test's own state directory where none is
        given. Returns the copy directory.
        """
        os.utime(self.path, ns=(OLD_MTIME_NS, OLD_MTIME_NS))
        original, mutated, mtime_ns = plan_mutation(self.path, TARGET, TARGET_REPLACEMENT)
        copy = save_copy(state_dir or self.state_dir, self.path, original, mutated, mtime_ns)
        self.path.write_bytes(MUTATED_SOURCE.encode("utf-8"))
        return copy


class ToolProcessTestCase(StateDirTestCase):
    """The fixtures above, plus the tool started as a subprocess the test may signal.

    `XDG_STATE_HOME` points at the temporary state directory, both for the subprocess and
    for any in-process `main()` call, so neither reaches the user's own copies.
    """

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(
            unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state_dir)})
        )
        self.tool_state_dir = self.state_dir / STATE_DIR_NAME
        self.pid_file = self.path.parent / "grandchild.pid"

    def environment(self) -> dict[str, str]:
        """The environment a subprocess gets: the test's state directory, bytecode allowed."""
        return {
            name: value
            for name, value in os.environ.items()
            if name != "PYTHONDONTWRITEBYTECODE"
        }

    def start_tool(
        self, command: tuple[str, ...], ignored: tuple[signal.Signals, ...] = ()
    ) -> subprocess.Popen:
        """Start a mutation run of the fixture as a subprocess, killed in cleanup."""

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
            stderr=subprocess.DEVNULL,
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

    def state_entries(self) -> list[str]:
        """Name what the tool's state directory holds; nothing, where it was never made."""
        return copies(self.tool_state_dir)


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


class RecoveryArgumentsTests(unittest.TestCase):
    """Unit tests for ``recovery_arguments()``: the arguments a message tells the reader to paste."""

    def test_quotes_a_path_with_a_space(self):
        """Unquoted, the pasted command names two files and fails."""
        self.assertEqual(
            recovery_arguments(Path("my project/subject.py"), RESTORE_FLAG),
            "`--file 'my project/subject.py' --restore`",
        )

    def test_leaves_a_plain_path_as_it_is(self):
        """The fixture passes: a path with nothing to quote reads as it was given."""
        self.assertEqual(
            recovery_arguments(Path("src/subject.py"), DISCARD_FLAG),
            "`--file src/subject.py --discard`",
        )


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
        original, mutated, _ = plan_mutation(self.path, "raise ValueError", "pass")
        self.assertEqual(mutated, b"if guard:\r\n    pass\r\n")
        self.assertEqual(original, b"if guard:\r\n    raise ValueError\r\n")

    def test_treats_the_anchor_as_literal_text(self):
        """`str.replace`, not a regex — a later refactor to `re.sub` would break this."""
        self.path.write_bytes(b"value = a.*b\n")
        self.assertEqual(self.plan("a.*b", "c"), b"value = c\n")


class CheckBaselineTests(unittest.TestCase):
    """Unit tests for ``check_baseline()``: the unmutated run every mutation rests on."""

    def refusal_and_stderr(self, command: tuple[str, ...], **kwargs: float) -> tuple[str, str]:
        """Return the message `check_baseline` refuses `command` with, and what it printed."""
        err = io.StringIO()
        with self.assertRaises(Refusal) as raised, contextlib.redirect_stderr(err):
            check_baseline(command, **kwargs)
        return str(raised.exception), err.getvalue()

    def refusal(self, command: tuple[str, ...], **kwargs: float) -> str:
        """Return the message `check_baseline` refuses `command` with."""
        return self.refusal_and_stderr(command, **kwargs)[0]

    def test_accepts_a_passing_unittest_run(self):
        """The ordinary case: a passing suite is accepted, and its counts returned to compare."""
        self.assertEqual(check_baseline(PASSES), ONE_TEST_RAN)

    def test_returns_how_many_tests_ran_and_were_skipped(self):
        """The mutated run is compared with these, so they must be the summary's own."""
        output = f"..s\n{SUMMARY_RULE}Ran 3 tests in 0.001s\n\nOK (skipped=1)\n"
        self.assertEqual(check_baseline(emitting(output, 0)), (3, 1))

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
        self.assertEqual(check_baseline(("python3", "-c", script)), ONE_TEST_RAN)

    def test_refuses_a_summary_line_on_stdout_alone(self):
        """unittest writes its summary to stderr, so one on stdout alone is not unittest's."""
        script = f"import sys; sys.stdout.write({PASSES_OUTPUT!r})"
        self.assertIn(
            "printed no `Ran N tests` line on stderr", self.refusal(("python3", "-c", script))
        )

    def test_reads_the_last_summary_line(self):
        """A test that writes a `Ran 0 tests` line to stderr does so before unittest's own."""
        output = "Ran 0 tests in 0.000s\n" + PASSES_OUTPUT
        self.assertEqual(check_baseline(emitting(output, 0)), ONE_TEST_RAN)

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

    def test_names_the_memory_cap_for_a_suite_that_passes_by_hand(self):
        """A suite can pass by hand and fail under the cap, and nothing else says so."""
        message = self.refusal(FAILS)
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
            check_baseline(PASSES)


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
        code, _, _ = run_tests(PASSES)
        self.assertEqual(code, 0)

    def test_captures_stderr_where_unittest_writes_its_results(self):
        """unittest leaves stdout empty; reading it alone reports every run as catching none."""
        _, _, stderr = run_tests(FAILS)
        self.assertIn(QUALIFIED_NAME, stderr)

    def test_captures_stdout_as_well(self):
        """A runner that reports on stdout must still have its output shown."""
        _, stdout, _ = run_tests(("python3", "-c", "print('on stdout')"))
        self.assertIn("on stdout", stdout)

    def test_keeps_the_two_streams_apart(self):
        """The verdict reads stderr alone, so what a test prints to stdout must not join it."""
        script = "import sys; print('on stdout'); sys.stderr.write('on stderr\\n')"
        _, stdout, stderr = run_tests(("python3", "-c", script))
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
        code, stdout, stderr = run_tests(("python3", "-c", script))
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
        _, stdout, _ = run_tests(("python3", "-c", script))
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
        _, stdout, _ = run_tests(("python3", "-c", script))
        self.assertTrue(stdout.startswith(DROPPED_HEAD_NOTE), stdout[:200])

    def test_does_not_say_so_where_nothing_was_dropped(self):
        """The fixture passes: output under the cap comes back whole, with no note."""
        _, stdout, _ = run_tests(("python3", "-c", "print('on stdout')"))
        self.assertNotIn(DROPPED_HEAD_NOTE, stdout)

    def test_starts_the_kept_output_at_a_whole_line(self):
        """A line cut in two could start with text the verdict would read as unittest's own."""
        script = (
            "import sys\n"
            "line = 'y' * 1000 + 'end-of-a-line\\n'\n"
            f"for _ in range({OUTPUT_CAPTURE_BYTES // 1000 + 100}):\n"
            "    sys.stdout.write(line)\n"
        )
        _, stdout, _ = run_tests(("python3", "-c", script))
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
            f"print(mutate.run_tests({child!r}, timeout=10)[1])\n"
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
        code, _, stderr = run_tests(("python3", "-c", "import time; time.sleep(30)"), timeout=1)
        self.assertIsNone(code)
        self.assertIn("timed out", stderr)

    def test_stops_a_suite_that_prints_without_end(self):
        """A loop that prints for ever keeps the pipe busy, and the deadline must still fall."""
        script = "import sys\nwhile True:\n    sys.stdout.write('x' * 4096 + '\\n')\n"
        started = time.monotonic()
        code, stdout, _ = run_tests(("python3", "-c", script), timeout=1)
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
        code, stdout, _ = run_tests(("python3", "-c", script), timeout=1)
        self.assertEqual((code, "marker-before-the-hang" in stdout), (None, True))

    def test_shows_what_a_timed_out_suite_printed(self):
        """The tail after a timeout holds the suite's own output, not only the tool's line."""
        script = "import time; print('marker-before-the-hang', flush=True); time.sleep(30)"
        code, stdout, stderr = run_tests(("python3", "-c", script), timeout=1)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            report(code, stdout, stderr, ONE_TEST_RAN)
        self.assertIn("marker-before-the-hang", err.getvalue())

    def test_replaces_output_that_is_not_utf8(self):
        """A byte that is not UTF-8 must give a verdict, not a decoding crash."""
        script = (
            "import sys; sys.stderr.buffer.write(b'\\xff\\n' + " f"{PASSES_OUTPUT.encode()!r})"
        )
        code, _, stderr = run_tests(("python3", "-c", script))
        self.assertEqual((code, "\ufffd" in stderr), (0, True))

    def test_stops_the_whole_process_group_on_a_timeout(self):
        """`uv run` spawns the interpreter rather than exec'ing it, so killing only the
        direct child would leave the hung suite running with no time bound at all."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "grandchild.pid"
            script = f"sleep 30 >/dev/null 2>&1 & echo $! > '{pid_file}'; wait"
            run_tests(("sh", "-c", script), timeout=1)
            grandchild = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(kill_quietly, grandchild)
        self.assertTrue(
            stopped(grandchild), f"the suite's child {grandchild} outlived the timeout"
        )

    def test_returns_when_the_suite_exits_though_a_process_it_left_holds_the_pipes(self):
        """End-of-file never comes while a leftover process holds a pipe, and the suite is done."""
        script = f'sleep {SLEEP_SECONDS} & exec "$@"'
        started = time.monotonic()
        code, _, stderr = run_tests(("sh", "-c", script, "sh", *PASSES))
        self.assertEqual(
            (code, "Ran 1 test" in stderr, time.monotonic() - started < WAIT_SECONDS),
            (0, True, True),
        )

    def test_stops_what_a_finished_suite_left_in_its_group(self):
        """A process the suite left behind would go on running the mutated code."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "leftover.pid"
            script = f"sleep {SLEEP_SECONDS} & echo $! > '{pid_file}'; exec \"$@\""
            run_tests(("sh", "-c", script, "sh", *PASSES))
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
            code, _, stderr = run_tests(command, timeout=WAIT_SECONDS)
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
            code, _, _ = run_tests(command, timeout=1)
            elapsed = time.monotonic() - started
            self.kill_recorded(pid_file)
        self.assertEqual((code, elapsed < 1 + DRAIN_GRACE_SECONDS + 5), (None, True))

    def test_runs_where_the_exit_cannot_be_seen_without_reaping(self):
        """Python 3.12 on macOS has no `os.waitid`, and the run must still give its result."""
        with unittest.mock.patch.object(mutate_module.os, "waitid", None):
            code, _, stderr = run_tests(PASSES)
        self.assertEqual((code, "Ran 1 test" in stderr), (0, True))

    def test_stops_the_suite_when_interrupted(self):
        """An interrupt while the suite runs must not leave it running in its own session."""
        started = []
        with (
            unittest.mock.patch("mutate.child_has_exited", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            run_tests(("sleep", str(SLEEP_SECONDS)), started=started.append)
        self.addCleanup(started[0].kill)
        self.assertEqual(started[0].wait(timeout=WAIT_SECONDS), -signal.SIGKILL)

    def test_closes_its_ends_of_the_pipes(self):
        """Two descriptors leaked per run would run a scripted sequence out of them."""
        started = []
        run_tests(PASSES, started=started.append)
        self.assertEqual((started[0].stdout.closed, started[0].stderr.closed), (True, True))

    def test_turns_colour_off_in_the_child(self):
        """Colour codes on the `FAIL:` line would make the parser miss a real catch."""
        with unittest.mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            _, stdout, _ = run_tests(
                (
                    "python3",
                    "-c",
                    "import os; print(os.environ.get('PYTHON_COLORS'), os.environ.get('NO_COLOR'))",
                )
            )
        self.assertIn("0 1", stdout)

    def test_marks_the_child_with_the_command_it_is_running(self):
        """The guard compares against this value, so it must be the command itself."""
        command = (
            "python3",
            "-c",
            f"import os; print(os.environ.get({RECURSION_FLAG!r}))",
        )
        _, stdout, _ = run_tests(command)
        self.assertIn(json.dumps(list(command)), stdout)

    def test_caps_the_memory_the_suite_may_take(self):
        """Unbounded, a runaway mutation ends in an OOM kill — the one signal restore misses.

        The child reports its own limit rather than allocating: a test that proved the cap
        by exhausting memory would, with the cap mutated away, do exactly the damage the
        cap prevents.
        """
        _, stdout, _ = run_tests(
            (
                "python3",
                "-c",
                "import resource; print(resource.getrlimit(resource.RLIMIT_AS)[0])",
            )
        )
        self.assertIn(str(MEMORY_LIMIT_BYTES), stdout)

    def test_caps_the_cpu_time_the_suite_may_take(self):
        """A suite orphaned by a kill the tool cannot catch has no timeout over it.

        The child reports its own limit rather than spinning until the cap stops it.
        """
        _, stdout, _ = run_tests(
            (
                "python3",
                "-c",
                "import resource; print(resource.getrlimit(resource.RLIMIT_CPU))",
            )
        )
        self.assertIn(f"({CPU_LIMIT_SECONDS}, {CPU_LIMIT_SECONDS})", stdout)


class ReadUntilExitTests(unittest.TestCase):
    """Unit tests for ``read_until_exit()``: the cases `run_tests` cannot time exactly."""

    def test_reports_the_exit_of_a_suite_that_finished_as_the_deadline_fell(self):
        """A suite that has exited has a result, even where the deadline has also passed."""
        process = subprocess.Popen(
            PASSES, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, WAIT_SECONDS)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + WAIT_SECONDS
        while not child_has_exited(process):
            if time.monotonic() >= deadline:
                self.fail("the stand-in suite never exited")
            time.sleep(0.01)
        timed_out, _, stderr = read_until_exit(process, 0)
        self.assertEqual((timed_out, "Ran 1 test" in stderr), (False, True))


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


class DefaultStateDirTests(unittest.TestCase):
    """Unit tests for ``default_state_dir()``."""

    def test_follows_xdg_state_home(self):
        """A user who moved their state directory expects the copy to follow it."""
        with unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": "/elsewhere/state"}):
            self.assertEqual(default_state_dir(), Path("/elsewhere/state") / STATE_DIR_NAME)

    def test_ignores_a_value_that_is_not_absolute(self):
        """A relative value would put the copy in whatever tree the tool was started from,
        and a later `--restore` from another directory would not find it."""
        expected = Path.home() / ".local" / "state" / STATE_DIR_NAME
        for value in ("state", "~/state"):
            with (
                self.subTest(value=value),
                unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": value}),
            ):
                self.assertEqual(default_state_dir(), expected)

    def test_refuses_where_there_is_no_home_directory_to_fall_back_to(self):
        """With nowhere to keep a copy, the tool must say so, not raise from `Path.home`."""
        with (
            unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": ""}),
            unittest.mock.patch.object(
                mutate_module.Path, "home", side_effect=RuntimeError("no home directory")
            ),
            self.assertRaises(Refusal) as raised,
        ):
            default_state_dir()
        self.assertIn("`XDG_STATE_HOME`", str(raised.exception))

    def test_falls_back_when_it_is_unset_or_empty(self):
        """The XDG default applies to an empty value as to a missing one."""
        expected = Path.home() / ".local" / "state" / STATE_DIR_NAME
        for value in (None, ""):
            with self.subTest(value=value), unittest.mock.patch.dict(os.environ):
                os.environ.pop("XDG_STATE_HOME", None)
                if value is not None:
                    os.environ["XDG_STATE_HOME"] = value
                self.assertEqual(default_state_dir(), expected)


class CopyDirTests(StateDirTestCase):
    """Unit tests for ``copy_dir()``."""

    def test_names_one_copy_for_every_spelling_of_a_path(self):
        """A second spelling that named a second copy would let a mutated file be mutated again."""
        relative = Path(os.path.relpath(self.path, Path.cwd()))
        link = self.path.parent / "link.py"
        link.symlink_to(self.path)
        spellings = [copy_dir(self.state_dir, path) for path in (relative, self.path, link)]
        self.assertEqual(spellings, [copy_dir(self.state_dir, self.path)] * 3)


class SaveCopyTests(StateDirTestCase):
    """Unit tests for ``save_copy()``."""

    def test_saves_the_original_and_what_restore_needs(self):
        """`--restore` reads these, so a wrong value restores the wrong bytes or time."""
        copy = save_copy(self.state_dir, self.path, b"original", b"mutated", 123)
        self.assertEqual(
            (
                (copy / COPY_ORIGINAL).read_bytes(),
                (copy / COPY_MUTATED).read_bytes(),
                json.loads((copy / COPY_META).read_text(encoding="utf-8")),
            ),
            (
                b"original",
                b"mutated",
                {
                    "mtime_ns": 123,
                    "original_sha256": hashlib.sha256(b"original").hexdigest(),
                    "path": str(self.path.resolve()),
                },
            ),
        )

    def test_refuses_a_file_that_already_has_a_copy(self):
        """A second run racing the first must not replace the only record of the original."""
        copy = save_copy(self.state_dir, self.path, b"first", b"mutated", 1)
        with self.assertRaises(Refusal) as raised:
            save_copy(self.state_dir, self.path, b"second", b"mutated", 2)
        self.assertIn("--restore", str(raised.exception))
        self.assertEqual((copy / COPY_ORIGINAL).read_bytes(), b"first")

    def test_refuses_a_state_directory_it_cannot_write(self):
        """Without a copy there is nothing to recover from after a kill, so no mutation."""
        with self.assertRaises(Refusal):
            save_copy(self.unwritable_state_dir(), self.path, b"original", b"mutated", 1)


class RestoreFromCopyTests(StateDirTestCase):
    """Unit tests for ``restore_from_copy()``."""

    def test_puts_back_a_file_that_still_holds_the_mutation(self):
        """The case after a kill: the original bytes and time return, and the copy goes."""
        copy = self.leave_mutated()
        restore_from_copy(self.state_dir, self.path)
        self.assertEqual(
            (self.source(), self.path.stat().st_mtime_ns, copy.exists()),
            (SOURCE, OLD_MTIME_NS, False),
        )

    def test_discards_the_copy_when_the_file_is_already_original(self):
        """A kill can land between the restoring write and the time being set back."""
        copy = self.leave_mutated()
        self.path.write_bytes(SOURCE.encode("utf-8"))
        message = restore_from_copy(self.state_dir, self.path)
        self.assertEqual(
            (self.source(), self.path.stat().st_mtime_ns, copy.exists()),
            (SOURCE, OLD_MTIME_NS, False),
        )
        self.assertIn("already", message)

    def test_refuses_a_file_changed_after_the_mutation(self):
        """Restoring would overwrite somebody's edit, so the file and the copy are both kept."""
        copy = self.leave_mutated()
        self.path.write_bytes(b"edited since\n")
        with self.assertRaises(Refusal) as raised:
            restore_from_copy(self.state_dir, self.path)
        self.assertIn(str(copy), str(raised.exception))
        self.assertEqual(
            (self.path.read_bytes(), (copy / COPY_ORIGINAL).read_bytes()),
            (b"edited since\n", SOURCE.encode("utf-8")),
        )

    def test_refuses_a_file_that_is_missing(self):
        """The tool never deletes the file, so the user removed it, and recreating it would
        undo that; the copy is kept and `--discard` is the way out."""
        copy = self.leave_mutated()
        self.path.unlink()
        with self.assertRaises(Refusal) as raised:
            restore_from_copy(self.state_dir, self.path)
        self.assertEqual(
            (
                recovery_arguments(self.path, DISCARD_FLAG) in str(raised.exception),
                self.path.exists(),
                (copy / COPY_ORIGINAL).read_bytes(),
            ),
            (True, False, SOURCE.encode("utf-8")),
        )

    def test_says_that_it_found_the_mutation(self):
        """The refusal for a saved copy promises that `--restore` says which it found."""
        self.leave_mutated()
        self.assertIn("still held the mutation", restore_from_copy(self.state_dir, self.path))

    def test_says_that_it_found_an_unfinished_write(self):
        """Part of a write is neither the mutation nor the original, and is named as such."""
        self.leave_mutated()
        self.path.write_bytes(b"")
        self.assertIn("unfinished write", restore_from_copy(self.state_dir, self.path))

    def test_puts_back_a_file_emptied_by_an_interrupted_write(self):
        """Opening for a write truncates first, so a kill before the bytes land leaves nothing."""
        self.leave_mutated()
        self.path.write_bytes(b"")
        restore_from_copy(self.state_dir, self.path)
        self.assertEqual(self.source(), SOURCE)

    def test_puts_back_a_file_holding_part_of_the_mutation(self):
        """A kill part-way through the mutating write leaves a prefix of the mutated bytes."""
        self.leave_mutated()
        mutated = MUTATED_SOURCE.encode("utf-8")
        self.path.write_bytes(mutated[: len(mutated) // 2])
        restore_from_copy(self.state_dir, self.path)
        self.assertEqual(self.source(), SOURCE)

    def test_puts_back_a_file_holding_part_of_the_original(self):
        """A kill part-way through the restoring write leaves a prefix of the original bytes."""
        self.leave_mutated()
        original = SOURCE.encode("utf-8")
        self.path.write_bytes(original[: len(original) // 2])
        restore_from_copy(self.state_dir, self.path)
        self.assertEqual(self.source(), SOURCE)

    def test_refuses_when_there_is_no_copy(self):
        """Nothing to restore from is a refusal, not a silent success."""
        with self.assertRaises(Refusal):
            restore_from_copy(self.state_dir, self.path)

    def test_will_not_write_a_damaged_copy_over_the_file(self):
        """A copy truncated by a crash no longer matches its saved hash, so it is not used."""
        copy = self.leave_mutated()
        (copy / COPY_ORIGINAL).write_bytes(SOURCE.encode("utf-8")[:5])
        with self.assertRaises(NotRestored):
            restore_from_copy(self.state_dir, self.path)
        self.assertEqual((self.source(), copy.is_dir()), (MUTATED_SOURCE, True))

    def test_reports_an_unreadable_copy_as_not_restored(self):
        """A copy missing its metadata is a message and exit 3, not a traceback and exit 1."""
        copy = self.leave_mutated()
        (copy / COPY_META).unlink()
        with self.assertRaises(NotRestored):
            restore_from_copy(self.state_dir, self.path)

    def test_names_the_way_out_of_a_damaged_copy(self):
        """A copy that fails its hash fails every retry, so the message must not say retry."""
        copy = self.leave_mutated()
        (copy / COPY_ORIGINAL).write_bytes(SOURCE.encode("utf-8")[:5])
        with self.assertRaises(NotRestored) as raised:
            restore_from_copy(self.state_dir, self.path)
        message = str(raised.exception)
        for named in (
            "cannot be trusted",
            str(copy),
            "replace the `--with` text with the `--anchor` text",
            DISCARD_FLAG,
        ):
            with self.subTest(named=named):
                self.assertIn(named, message)

    def test_does_not_point_at_the_damaged_original(self):
        """The original is the file that failed its check, so it is no guide to the text."""
        copy = self.leave_mutated()
        (copy / COPY_ORIGINAL).write_bytes(SOURCE.encode("utf-8")[:5])
        with self.assertRaises(NotRestored) as raised:
            restore_from_copy(self.state_dir, self.path)
        self.assertNotIn(f"`{COPY_ORIGINAL}`", str(raised.exception))

    def test_names_the_way_out_of_an_unreadable_copy(self):
        """A copy missing a file fails every retry, so the message must not say retry."""
        copy = self.leave_mutated()
        (copy / COPY_META).unlink()
        with self.assertRaises(NotRestored) as raised:
            restore_from_copy(self.state_dir, self.path)
        message = str(raised.exception)
        for named in (
            "cannot be trusted",
            str(copy),
            "replace the `--with` text with the `--anchor` text",
            DISCARD_FLAG,
        ):
            with self.subTest(named=named):
                self.assertIn(named, message)

    def test_tells_the_user_to_clear_the_bytecode_where_the_time_cannot_be_set(self):
        """With the original time lost, mutated bytecode could match the restored file."""
        self.leave_mutated()
        with (
            unittest.mock.patch("mutate.set_mtime", side_effect=PermissionError("not owner")),
            unittest.mock.patch("mutate.write_stderr") as warned,
        ):
            restore_from_copy(self.state_dir, self.path)
        self.assertIn("__pycache__", str(warned.call_args))

    def test_warns_rather_than_fails_where_only_the_time_cannot_be_set_on_a_restore(self):
        """The bytes are back, so exit 3 would send the user round the same failure for ever."""
        copy = self.leave_mutated()
        with (
            unittest.mock.patch("mutate.set_mtime", side_effect=PermissionError("not owner")),
            unittest.mock.patch("mutate.write_stderr") as warned,
        ):
            restore_from_copy(self.state_dir, self.path)
        self.assertEqual(
            (self.source(), copy.exists(), "modification time" in str(warned.call_args)),
            (SOURCE, False, True),
        )

    def test_warns_rather_than_fails_where_only_the_time_cannot_be_set_on_an_original(self):
        """Already original and the time unsettable: retrying can never succeed, so finish."""
        copy = self.leave_mutated()
        self.path.write_bytes(SOURCE.encode("utf-8"))
        with (
            unittest.mock.patch("mutate.set_mtime", side_effect=PermissionError("not owner")),
            unittest.mock.patch("mutate.write_stderr") as warned,
        ):
            restore_from_copy(self.state_dir, self.path)
        self.assertEqual(
            (copy.exists(), "modification time" in str(warned.call_args)), (False, True)
        )

    def test_reports_a_failed_write_as_not_restored(self):
        """The file may still hold the mutation, so the copy stays and the caller is told."""
        copy = self.leave_mutated()
        with (
            unittest.mock.patch("mutate.put_back", side_effect=OSError("disk full")),
            self.assertRaises(NotRestored) as raised,
        ):
            restore_from_copy(self.state_dir, self.path)
        self.assertEqual((copy.is_dir(), "--restore" in str(raised.exception)), (True, True))

    def test_says_the_file_is_back_when_only_the_copy_could_not_go(self):
        """The file was restored, so the message must not send the user after a mutation."""
        self.leave_mutated()
        with (
            unittest.mock.patch("mutate.delete_copy", side_effect=OSError("read-only")),
            self.assertRaises(NotRestored) as raised,
        ):
            restore_from_copy(self.state_dir, self.path)
        self.assertEqual(
            (self.source(), "was put back" in str(raised.exception)), (SOURCE, True)
        )


class RestoreAndDeleteCopyTests(StateDirTestCase):
    """Unit tests for ``restore_and_delete_copy()``, the restore on the tool's own exit."""

    def test_puts_the_file_back_and_deletes_the_copy(self):
        """The fixture passes: the file returns with its time, and the copy goes."""
        copy = self.leave_mutated()
        restore_and_delete_copy(self.path, SOURCE.encode("utf-8"), OLD_MTIME_NS, copy)
        self.assertEqual(
            (self.source(), self.path.stat().st_mtime_ns, copy.exists()),
            (SOURCE, OLD_MTIME_NS, False),
        )

    def test_names_discard_where_the_files_directory_is_gone(self):
        """`--restore` refuses a missing file, so sending the reader to it would go nowhere."""
        directory = self.path.parent / "package"
        directory.mkdir()
        path = directory / "module.py"
        path.write_bytes(MUTATED_SOURCE.encode("utf-8"))
        copy = save_copy(self.state_dir, path, SOURCE.encode("utf-8"), b"mutated", OLD_MTIME_NS)
        shutil.rmtree(directory)
        with self.assertRaises(NotRestored) as raised:
            restore_and_delete_copy(path, SOURCE.encode("utf-8"), OLD_MTIME_NS, copy)
        message = str(raised.exception)
        self.assertEqual(
            (
                recovery_arguments(path, DISCARD_FLAG) in message,
                RESTORE_FLAG in message,
                copy.is_dir(),
            ),
            (True, False, True),
        )

    def test_names_restore_where_the_write_fails_and_the_directory_is_there(self):
        """The fixture passes: an ordinary failed write is retried with `--restore`."""
        copy = self.leave_mutated()
        with (
            unittest.mock.patch("mutate.put_back", side_effect=OSError("disk full")),
            self.assertRaises(NotRestored) as raised,
        ):
            restore_and_delete_copy(self.path, SOURCE.encode("utf-8"), OLD_MTIME_NS, copy)
        self.assertIn(recovery_arguments(self.path, RESTORE_FLAG), str(raised.exception))

    def test_warns_rather_than_fails_where_only_the_time_cannot_be_set(self):
        """The bytes are back, so exit 3 for the time alone would loop through --restore."""
        copy = self.leave_mutated()
        with (
            unittest.mock.patch("mutate.set_mtime", side_effect=PermissionError("not owner")),
            unittest.mock.patch("mutate.write_stderr") as warned,
        ):
            restore_and_delete_copy(self.path, SOURCE.encode("utf-8"), OLD_MTIME_NS, copy)
        self.assertEqual(
            (self.source(), copy.exists(), "modification time" in str(warned.call_args)),
            (SOURCE, False, True),
        )


class PutBackTests(SourceFileTestCase):
    """Unit tests for ``put_back()``."""

    def test_flushes_the_file_to_disk(self):
        """The copy is deleted next, so a power loss must not leave a truncated file alone."""
        with unittest.mock.patch(
            "mutate.write_durably", wraps=mutate_module.write_durably
        ) as durable:
            put_back(self.path, SOURCE.encode("utf-8"), OLD_MTIME_NS)
        durable.assert_called_once_with(self.path, SOURCE.encode("utf-8"))


class RefuseUnownedTests(SourceFileTestCase):
    """Unit tests for ``refuse_unowned()``."""

    def test_accepts_the_owner(self):
        """The owner can set the file's modification time, so the run goes ahead."""
        self.assertIsNone(refuse_unowned(self.path, 1000, 1000))

    def test_refuses_another_user(self):
        """Another user cannot set the time, so the restore would fail after every run."""
        with self.assertRaises(Refusal) as raised:
            refuse_unowned(self.path, 1000, 1001)
        self.assertIn("modification time", str(raised.exception))

    def test_accepts_root(self):
        """Root can set any file's time."""
        self.assertIsNone(refuse_unowned(self.path, 1000, 0))


class DiscardCopyTests(StateDirTestCase):
    """Unit tests for ``discard_copy()``."""

    def test_removes_the_copy_and_leaves_the_file(self):
        """The way out once the file is as the user wants it, whatever it holds."""
        copy = self.leave_mutated()
        discard_copy(self.state_dir, self.path)
        self.assertEqual((copy.exists(), self.source()), (False, MUTATED_SOURCE))

    def test_refuses_when_there_is_no_copy(self):
        """A mistyped path must not report a discard that never happened."""
        with self.assertRaises(Refusal):
            discard_copy(self.state_dir, self.path)

    def test_reports_a_failed_delete_as_not_restored(self):
        """A copy that cannot be deleted is a message and exit 3, not a traceback and exit 1."""
        self.leave_mutated()
        with (
            unittest.mock.patch("mutate.delete_copy", side_effect=OSError("read-only")),
            self.assertRaises(NotRestored) as raised,
        ):
            discard_copy(self.state_dir, self.path)
        self.assertIn("--restore", str(raised.exception))


class QuotedPathTests(unittest.TestCase):
    """Every command a message tells the reader to paste quotes the path for a shell.

    The subject here is reporting the same thing in every message, so one fixture path
    with a space in it goes through each of them.
    """

    def setUp(self) -> None:
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (directory / "my project").mkdir()
        self.path = directory / "my project" / "the subject.py"
        self.path.write_bytes(SOURCE.encode("utf-8"))
        self.quoted = f"--file '{self.path}' "

    def leave_mutated(self) -> Path:
        """Leave the fixture as a killed run does, returning the copy directory."""
        original, mutated, mtime_ns = plan_mutation(self.path, TARGET, TARGET_REPLACEMENT)
        copy = save_copy(self.state_dir, self.path, original, mutated, mtime_ns)
        self.path.write_bytes(mutated)
        return copy

    def test_quotes_the_path_in_each_message_built_from_one(self):
        """A message with the bare path gives a command that names two files."""
        copy = copy_dir(self.state_dir, self.path)
        error = OSError("disk full")
        messages = {
            "copy exists": copy_exists_message(self.path, copy),
            "copy not removed": copy_not_removed_message(self.path, copy, error),
            "not restored": not_restored_message(self.path, copy, error),
            "untrusted copy": untrusted_copy_message(self.path, copy, "damaged"),
        }
        for name, message in messages.items():
            with self.subTest(name=name):
                self.assertIn(self.quoted, message)

    def test_quotes_the_path_where_an_unexpected_failure_left_a_copy(self):
        """The message that names `--restore` is the one whose command gets pasted."""
        self.leave_mutated()
        self.assertIn(
            f"{self.quoted}{RESTORE_FLAG}",
            unexpected_failure_message(self.state_dir, self.path),
        )

    def test_quotes_the_path_where_restore_refuses_a_changed_file(self):
        """The refusal names `--discard` with the path, to run once the file is as wanted."""
        self.leave_mutated()
        self.path.write_bytes(b"edited since\n")
        with self.assertRaises(Refusal) as raised:
            restore_from_copy(self.state_dir, self.path)
        self.assertIn(f"{self.quoted}{DISCARD_FLAG}", str(raised.exception))

    def test_quotes_the_path_where_restore_refuses_a_missing_file(self):
        """The refusal names `--discard` with the path, the only way left to clear the copy."""
        self.leave_mutated()
        self.path.unlink()
        with self.assertRaises(Refusal) as raised:
            restore_from_copy(self.state_dir, self.path)
        self.assertIn(f"{self.quoted}{DISCARD_FLAG}", str(raised.exception))

    def test_quotes_the_path_where_the_copy_cannot_be_discarded(self):
        """Both commands the message offers carry the path."""
        self.leave_mutated()
        with (
            unittest.mock.patch("mutate.delete_copy", side_effect=OSError("read-only")),
            self.assertRaises(NotRestored) as raised,
        ):
            discard_copy(self.state_dir, self.path)
        message = str(raised.exception)
        self.assertEqual(
            (
                f"{self.quoted}{DISCARD_FLAG}" in message,
                f"{self.quoted}{RESTORE_FLAG}" in message,
            ),
            (True, True),
        )


class UnexpectedFailureMessageTests(StateDirTestCase):
    """Unit tests for ``unexpected_failure_message()``: what an unexpected failure left behind."""

    def test_says_the_file_was_not_left_mutated_where_no_copy_exists(self):
        """The copy is saved before the file is written, so no copy means no mutation."""
        message = unexpected_failure_message(self.state_dir, self.path)
        self.assertEqual(
            (
                "No saved copy exists" in message,
                "was not left mutated" in message,
                RESTORE_FLAG in message,
            ),
            (True, True, False),
        )

    def test_gives_the_restore_command_where_a_copy_exists(self):
        """A copy means the file may still hold the mutation, and `--restore` is the way back."""
        copy = self.leave_mutated()
        message = unexpected_failure_message(self.state_dir, self.path)
        self.assertEqual(
            (
                str(copy) in message,
                recovery_arguments(self.path, RESTORE_FLAG) in message,
                "was not left mutated" in message,
            ),
            (True, True, False),
        )

    def test_gives_the_restore_command_where_the_copies_cannot_be_read(self):
        """Unable to look, the tool must not claim the file is clean; `--restore` settles it."""
        with unittest.mock.patch("mutate.copy_dir", side_effect=OSError("stale file handle")):
            message = unexpected_failure_message(self.state_dir, self.path)
        self.assertEqual(
            (
                "could not check" in message,
                recovery_arguments(self.path, RESTORE_FLAG) in message,
                "No saved copy exists" in message,
            ),
            (True, True, False),
        )

    def test_gives_the_restore_command_where_no_state_directory_was_found(self):
        """A failure before the state directory was known leaves nowhere to look."""
        message = unexpected_failure_message(None, self.path)
        self.assertEqual(
            (
                "could not check" in message,
                recovery_arguments(self.path, RESTORE_FLAG) in message,
            ),
            (True, True),
        )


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


class MutateTests(StateDirTestCase):
    """Integration tests: mutate, run, restore, report through the real entry point."""

    def run_mutate(self, command: tuple[str, ...]) -> tuple[int, str]:
        """Run mutate() against the fixture, returning its exit code and output."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = mutate(self.path, TARGET, TARGET_REPLACEMENT, command, self.state_dir)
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
                side_effect=[(0, "", PASSES_OUTPUT), RuntimeError()],
            ),
            self.assertRaises(RuntimeError),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertEqual(self.source(), SOURCE)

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

    def test_restores_the_modification_time(self):
        """A newer time on an unchanged file would send every build tool after it."""
        os.utime(self.path, ns=(OLD_MTIME_NS, OLD_MTIME_NS))
        self.run_mutate(PASSES)
        self.assertEqual(self.path.stat().st_mtime_ns, OLD_MTIME_NS)

    def test_moves_the_mutated_file_to_another_second(self):
        """The original's cached bytecode is trusted while the time and size match, so the
        mutated file's time is set exactly; comparing whole seconds would pass by chance
        whenever the baseline straddled one."""
        record = self.path.parent / "mutated-mtime"
        original_mtime_ns = self.path.stat().st_mtime_ns
        self.run_mutate(
            recording(self.path, record, f"Path({str(self.path)!r}).stat().st_mtime_ns")
        )
        self.assertEqual(
            int(record.read_text(encoding="utf-8")), original_mtime_ns + MUTATED_MTIME_OFFSET_NS
        )

    def test_stops_the_mutated_run_writing_bytecode(self):
        """Bytecode compiled from the mutation must not outlive it; the baseline's may."""
        record = self.path.parent / "bytecode-flag"
        expression = "os.environ.get('PYTHONDONTWRITEBYTECODE')"
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop("PYTHONDONTWRITEBYTECODE", None)
            self.run_mutate(recording(self.path, record, expression, every_run=True))
        self.assertEqual(record.read_text(encoding="utf-8").splitlines(), ["None", "1"])

    def test_leaves_no_copy_after_a_run(self):
        """A copy left behind would refuse the next run of the same file for no reason."""
        for command in (reacting(self.path, REAL_FAILURE, 1), PASSES):
            with self.subTest(command=command):
                self.run_mutate(command)
                self.assertEqual(copies(self.state_dir), [])

    def test_says_where_the_copy_is_before_it_mutates(self):
        """A kill during the run leaves only this line to say where the original is."""
        record = self.path.parent / "copy-existed"
        copy = copy_dir(self.state_dir, self.path)
        script = (
            "import sys\n"
            "from pathlib import Path\n"
            f"if Path({str(self.path)!r}).read_bytes() == {SOURCE.encode()!r}:\n"
            f"    sys.stderr.write({PASSES_OUTPUT!r})\n"
            "    sys.exit(0)\n"
            f"Path({str(record)!r}).write_text(str(Path({str(copy)!r}).is_dir()))\n"
            f"sys.stderr.write({REAL_FAILURE!r})\n"
            "sys.exit(1)\n"
        )
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            mutate(
                self.path, TARGET, TARGET_REPLACEMENT, ("python3", "-c", script), self.state_dir
            )
        self.assertEqual(record.read_text(encoding="utf-8"), "True")
        self.assertIn(str(copy), err.getvalue())

    def test_leaves_the_source_alone_when_the_copy_cannot_be_saved(self):
        """No copy means no recovery after a kill, so the tool must not mutate at all.

        Only the save fails: the lock is taken and the baseline runs and passes first.
        """
        log = self.path.parent / "runs.log"
        with (
            unittest.mock.patch("mutate.write_durably", side_effect=OSError("disk full")),
            self.assertRaises(Refusal) as raised,
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, counting(log, PASSES), self.state_dir)
        self.assertEqual(
            (
                "cannot save the original" in str(raised.exception),
                log.read_text(encoding="utf-8").splitlines(),
                self.source(),
                sorted(entry.name for entry in self.state_dir.iterdir()),
            ),
            (True, ["ran"], SOURCE, [LOCK_FILE_NAME]),
        )

    def test_refuses_at_the_lock_where_the_state_directory_cannot_be_made(self):
        """With nowhere to keep a copy, the run stops before the baseline and any write."""
        log = self.path.parent / "runs.log"
        with self.assertRaises(Refusal) as raised:
            mutate(
                self.path,
                TARGET,
                TARGET_REPLACEMENT,
                counting(log, PASSES),
                self.unwritable_state_dir(),
            )
        self.assertEqual(
            ("cannot save the original" in str(raised.exception), log.exists(), self.source()),
            (True, False, SOURCE),
        )

    def test_refuses_where_the_file_system_cannot_take_a_lock(self):
        """A lock that fails for any reason but being held touched nothing, so it is exit 2."""
        log = self.path.parent / "runs.log"
        with (
            unittest.mock.patch(
                "mutate.fcntl.flock", side_effect=OSError(errno.ENOLCK, "No locks available")
            ),
            self.assertRaises(Refusal) as raised,
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, counting(log, PASSES), self.state_dir)
        self.assertEqual(
            ("cannot take a lock" in str(raised.exception), log.exists(), self.source()),
            (True, False, SOURCE),
        )

    def other_file(self) -> Path:
        """Return a second source file beside the fixture, holding the same text."""
        other = self.path.parent / "other.py"
        other.write_bytes(SOURCE.encode("utf-8"))
        return other

    def test_refuses_while_another_file_has_a_copy(self):
        """A file a killed run left mutated would be loaded by this run's tests."""
        self.leave_mutated()
        other = self.other_file()
        log = self.path.parent / "runs.log"
        with self.assertRaises(Refusal) as raised:
            mutate(other, TARGET, TARGET_REPLACEMENT, counting(log, PASSES), self.state_dir)
        owner = self.path.resolve()
        message = str(raised.exception)
        self.assertEqual(
            (
                message.startswith(f"{owner} has a saved original"),
                recovery_arguments(owner, RESTORE_FLAG) in message,
                log.exists(),
                other.read_bytes(),
            ),
            (True, True, False, SOURCE.encode("utf-8")),
        )

    def test_refuses_while_a_copy_that_names_no_file_exists(self):
        """A copy whose metadata is gone still marks some file as perhaps mutated."""
        copy = self.leave_mutated()
        (copy / COPY_META).unlink()
        log = self.path.parent / "runs.log"
        with self.assertRaises(Refusal) as raised:
            mutate(
                self.other_file(),
                TARGET,
                TARGET_REPLACEMENT,
                counting(log, PASSES),
                self.state_dir,
            )
        message = str(raised.exception)
        self.assertEqual(
            (
                f"the copy at {copy} does not record which file" in message,
                RESTORE_FLAG in message,
                log.exists(),
            ),
            (True, True, False),
        )

    def test_says_how_to_identify_or_remove_a_copy_that_names_no_file(self):
        """The way out by `--restore` needs a path, which the user may not know."""
        copy = self.leave_mutated()
        (copy / COPY_META).unlink()
        with self.assertRaises(Refusal) as raised:
            mutate(self.other_file(), TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        message = str(raised.exception)
        for named in (
            f"`{COPY_ORIGINAL}` in that directory, where there is one, holds the bytes",
            "Where no file still holds a mutation, delete that directory",
        ):
            with self.subTest(named=named):
                self.assertIn(named, message)

    def test_runs_beside_directories_an_interrupted_save_or_delete_left(self):
        """Nothing removes those directories, so refusing on them would refuse every run."""
        (self.state_dir / f"{STAGING_PREFIX}stray").mkdir()
        (self.state_dir / f"{DELETING_PREFIX}stray").mkdir()
        code, printed = self.run_mutate(PASSES)
        self.assertEqual((code, "MISSED" in printed), (1, True))

    def test_refuses_a_file_left_mutated_by_a_killed_run(self):
        """Read before the anchor, or the refusal would blame the anchor and never name the way back."""
        copy = self.leave_mutated()
        log = self.path.parent / "runs.log"
        with self.assertRaises(Refusal) as raised:
            mutate(self.path, TARGET, TARGET_REPLACEMENT, counting(log, PASSES), self.state_dir)
        message = str(raised.exception)
        for named in ("--restore", "--discard", str(copy)):
            self.assertIn(named, message)
        self.assertFalse(log.exists(), "the command ran")
        self.assertEqual(self.source(), MUTATED_SOURCE)

    def test_keeps_the_copy_when_the_restore_cannot_write(self):
        """The copy is the only record of the original once the restoring write has failed."""
        with (
            unittest.mock.patch("mutate.put_back", side_effect=OSError("disk full")),
            self.assertRaises(NotRestored),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertTrue(copy_dir(self.state_dir, self.path).is_dir())

    def test_deletes_the_copy_when_stopped_before_the_write(self):
        """A failure between saving the copy and the write must not leave a stale copy."""
        with (
            unittest.mock.patch("mutate.print_stderr", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertEqual(copies(self.state_dir), [])

    def test_leaves_the_source_alone_when_the_baseline_fails(self):
        """A baseline that fails stops the run before any write, after exactly one run."""
        log = self.path.parent / "runs.log"
        with self.assertRaises(Refusal), contextlib.redirect_stderr(io.StringIO()):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, counting(log, FAILS), self.state_dir)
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
            mutate(
                self.path, TARGET, TARGET_REPLACEMENT, ("python3", "-c", script), self.state_dir
            )
        self.assertEqual(self.source(), SOURCE + "# edited\n")

    def test_refuses_a_file_deleted_during_the_baseline(self):
        """A file gone before the write is a refusal with a message, not a traceback."""
        script = (
            "import os, sys\n"
            f"os.remove({str(self.path)!r})\n"
            f"sys.stderr.write({PASSES_OUTPUT!r})\n"
        )
        with self.assertRaises(Refusal):
            mutate(
                self.path, TARGET, TARGET_REPLACEMENT, ("python3", "-c", script), self.state_dir
            )
        self.assertEqual(copies(self.state_dir), [])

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

    def test_refuses_a_file_the_user_does_not_own_before_the_baseline(self):
        """Without ownership the restore cannot set the time, so nothing may run or change."""
        log = self.path.parent / "runs.log"
        owner = self.path.stat().st_uid
        with (
            unittest.mock.patch("mutate.os.geteuid", return_value=owner + 1),
            self.assertRaises(Refusal) as raised,
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, counting(log, PASSES), self.state_dir)
        self.assertEqual(
            (log.exists(), self.source(), "modification time" in str(raised.exception)),
            (False, SOURCE, True),
        )

    def test_finishes_the_run_where_only_the_restored_time_cannot_be_set(self):
        """The bytes are back, so the verdict stands and the copy goes, with a warning."""
        mutated_offset = MUTATED_MTIME_OFFSET_NS
        original_mtime_ns = self.path.stat().st_mtime_ns
        real_set_mtime = mutate_module.set_mtime

        def fail_on_restore(path: Path, mtime_ns: int) -> None:
            """Set the mutated time as usual, and fail only when setting the original back."""
            if mtime_ns != original_mtime_ns + mutated_offset:
                raise PermissionError("not owner")
            real_set_mtime(path, mtime_ns)

        with (
            unittest.mock.patch("mutate.set_mtime", side_effect=fail_on_restore),
            unittest.mock.patch("mutate.write_stderr") as warned,
        ):
            code, _ = self.run_mutate(PASSES)
        self.assertEqual(
            (code, self.source(), copies(self.state_dir), warned.called),
            (1, SOURCE, [], True),
        )

    def test_refuses_where_the_mutated_time_cannot_be_set(self):
        """Without the mutated time stale bytecode could run, so the run stops, cleanly."""
        original_mtime_ns = self.path.stat().st_mtime_ns
        real_utime = os.utime

        def fail_on_mutating(path: Path, *, ns: tuple[int, int]) -> None:
            """Fail only when setting the mutated file's time."""
            if ns[1] == original_mtime_ns + MUTATED_MTIME_OFFSET_NS:
                raise PermissionError("operation not permitted")
            real_utime(path, ns=ns)

        with (
            unittest.mock.patch("mutate.os.utime", side_effect=fail_on_mutating),
            unittest.mock.patch("mutate.write_stderr") as warned,
            self.assertRaises(Refusal) as raised,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertEqual(
            (
                "cannot set the modification time" in str(raised.exception),
                self.source(),
                copies(self.state_dir),
                warned.called,
            ),
            (True, SOURCE, [], False),
        )

    def test_does_not_warn_of_stale_bytecode_where_the_mutation_was_never_written(self):
        """A mutating write that failed left no mutation for any bytecode to come from."""
        with (
            unittest.mock.patch.object(Path, "write_bytes", side_effect=OSError("disk full")),
            unittest.mock.patch("mutate.set_mtime", side_effect=PermissionError("not owner")),
            unittest.mock.patch("mutate.write_stderr") as warned,
            self.assertRaises(OSError),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertEqual((warned.called, copies(self.state_dir)), (False, []))

    def test_refuses_where_the_mutated_run_cannot_be_started(self):
        """The file is put back and nothing was tested, which is a refusal and not a crash."""
        for error in (OSError("exec format error"), subprocess.SubprocessError("preexec")):
            with (
                self.subTest(error=error),
                unittest.mock.patch(
                    "mutate.run_tests",
                    side_effect=[(0, "", PASSES_OUTPUT), CommandNotStarted(error)],
                ),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(Refusal) as raised:
                    mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
                self.assertEqual(
                    (
                        "could not be started on the mutated file" in str(raised.exception),
                        self.source(),
                        copies(self.state_dir),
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
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertEqual((self.source(), copies(self.state_dir)), (SOURCE, []))

    def test_says_how_to_tell_whether_the_file_still_holds_the_mutation(self):
        """A reader told only to restore cannot tell a mutated file from one already put back."""
        self.leave_mutated()
        with self.assertRaises(Refusal) as raised:
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertIn(
            "puts the file back only where it still holds the mutation, and says which it found",
            str(raised.exception),
        )

    def test_does_not_warn_of_stale_bytecode_where_nothing_ran_against_the_mutation(self):
        """The run stopped before the mutated tests, so no bytecode of the mutation exists."""
        with (
            unittest.mock.patch("mutate.set_mtime", side_effect=PermissionError("not owner")),
            unittest.mock.patch("mutate.write_stderr") as warned,
            self.assertRaises(Refusal),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertEqual(
            (warned.called, self.source(), copies(self.state_dir)), (False, SOURCE, [])
        )

    def test_refuses_a_second_run_while_one_is_in_progress(self):
        """One file holding a mutation corrupts every other run's baseline and verdict."""
        hold_lock(self, self.state_dir)
        log = self.path.parent / "runs.log"
        with self.assertRaises(Refusal) as raised:
            mutate(self.path, TARGET, TARGET_REPLACEMENT, counting(log, PASSES), self.state_dir)
        self.assertEqual(
            (
                "another run of this tool is in progress" in str(raised.exception),
                log.exists(),
                self.source(),
                copies(self.state_dir),
            ),
            (True, False, SOURCE, []),
        )

    def test_names_the_run_in_progress_and_how_to_stop_it(self):
        """The reader must know that run cleans up after itself, and which process it is."""
        hold_lock(self, self.state_dir)
        with self.assertRaises(Refusal) as raised:
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        message = str(raised.exception)
        for named in (
            f"process {HOLDER_PID}",
            "That run puts the file back itself",
            f"`kill {HOLDER_PID}`",
            "never `kill -9`",
        ):
            with self.subTest(named=named):
                self.assertIn(named, message)

    def test_refuses_a_run_in_progress_that_has_not_recorded_itself(self):
        """A run holds the lock for a moment before its process ID is in the lock file."""
        hold_lock(self, self.state_dir, holder=None)
        with self.assertRaises(Refusal) as raised:
            mutate(self.path, TARGET, TARGET_REPLACEMENT, PASSES, self.state_dir)
        self.assertIn("run this again to read its process ID", str(raised.exception))

    def test_records_its_own_process_in_the_lock_file(self):
        """The refusal another run gives names this ID, so it must be this run's own."""
        record = self.path.parent / "lock-holder"
        lock = self.state_dir / LOCK_FILE_NAME
        self.run_mutate(
            recording(self.path, record, f"Path({str(lock)!r}).read_text()", every_run=True)
        )
        self.assertEqual(
            record.read_text(encoding="utf-8").splitlines(), [str(os.getpid())] * 2
        )

    def test_records_only_its_own_process_over_a_longer_stale_one(self):
        """A stale ID left longer than this one must not leave digits after it."""
        self.state_dir.joinpath(LOCK_FILE_NAME).write_text("9" * 20, encoding="utf-8")
        record = self.path.parent / "lock-holder"
        lock = self.state_dir / LOCK_FILE_NAME
        self.run_mutate(recording(self.path, record, f"Path({str(lock)!r}).read_text()"))
        self.assertEqual(record.read_text(encoding="utf-8").splitlines(), [str(os.getpid())])

    def test_refuses_a_file_another_run_is_mutating(self):
        """A run under another state directory sees no lock there and no copy, and would take
        this run's mutation for the original."""
        hold_file_lock(self, self.path)
        log = self.path.parent / "runs.log"
        with self.assertRaises(Refusal) as raised:
            mutate(self.path, TARGET, TARGET_REPLACEMENT, counting(log, PASSES), self.state_dir)
        self.assertEqual(
            (
                f"is mutating {self.path}" in str(raised.exception),
                log.exists(),
                self.source(),
                copies(self.state_dir),
            ),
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

    def test_refuses_a_file_it_cannot_open_for_writing(self):
        """Found before the baseline and before a copy is saved, so nothing is left behind.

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
                with (
                    unittest.mock.patch("mutate.os.open", side_effect=refuse_the_source),
                    self.assertRaises(Refusal) as raised,
                ):
                    mutate(
                        self.path,
                        TARGET,
                        TARGET_REPLACEMENT,
                        counting(log, PASSES),
                        self.state_dir,
                    )
                self.assertEqual(
                    (
                        f"{self.path} cannot be written" in str(raised.exception),
                        log.exists(),
                        self.source(),
                        copies(self.state_dir),
                    ),
                    (True, False, SOURCE, []),
                )

    def test_refuses_where_locking_the_file_fails_some_other_way(self):
        """Only a file system that cannot lock is passed over; any other failure stops the run."""
        real_flock = fcntl.flock
        source = os.stat(self.path)
        log = self.path.parent / "runs.log"

        def broken_lock_on_the_source(descriptor: int, operation: int) -> None:
            """Fail to lock the fixture with an input-output error."""
            found = os.fstat(descriptor)
            if (found.st_dev, found.st_ino) == (source.st_dev, source.st_ino):
                raise OSError(errno.EIO, os.strerror(errno.EIO))
            real_flock(descriptor, operation)

        with (
            unittest.mock.patch("mutate.fcntl.flock", side_effect=broken_lock_on_the_source),
            self.assertRaises(Refusal) as raised,
        ):
            mutate(self.path, TARGET, TARGET_REPLACEMENT, counting(log, PASSES), self.state_dir)
        self.assertEqual(
            (f"cannot lock {self.path}" in str(raised.exception), log.exists()), (True, False)
        )

    def test_frees_the_lock_after_a_run(self):
        """A lock kept after the run would refuse every later one."""
        self.run_mutate(PASSES)
        self.assertTrue(lock_is_free(self.state_dir))

    def test_frees_the_lock_after_a_refusal(self):
        """A refusal is an exit like any other, and must not keep the lock."""
        with self.assertRaises(Refusal):
            mutate(self.path, "if missing:", REPLACEMENT, PASSES, self.state_dir)
        self.assertTrue(lock_is_free(self.state_dir))

    def test_leaves_the_source_alone_when_the_anchor_is_absent(self):
        """The fixture that every other case mutates must be recoverable untouched."""
        with self.assertRaises(Refusal):
            mutate(self.path, "if missing:", REPLACEMENT, PASSES, self.state_dir)
        self.assertEqual(self.source(), SOURCE)


class SignalTests(ToolProcessTestCase):
    """Integration tests: the tool, run as a subprocess, restores on the signals it can catch."""

    def assert_restores_on(self, number: signal.Signals) -> None:
        """Signal the tool mid-run; the file, the state directory, and the exit must be clean."""
        tool = self.start_tool(sleeping(self.pid_file, passes_while=self.path))
        self.wait_for_grandchild(tool)
        tool.send_signal(number)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertEqual(
            (self.source(), self.state_entries(), tool.returncode), (SOURCE, [], -number)
        )

    def test_restores_on_sigterm(self):
        """What a harness or `timeout` sends to stop a long command."""
        self.assert_restores_on(signal.SIGTERM)

    def test_restores_on_sighup(self):
        """What a closing terminal sends to the jobs it started."""
        self.assert_restores_on(signal.SIGHUP)

    def test_restores_on_sigint(self):
        """What Ctrl-C sends; it arrives as KeyboardInterrupt and must still exit by the signal."""
        self.assert_restores_on(signal.SIGINT)

    def test_stops_the_suite_on_a_signal(self):
        """The suite runs in its own session, so a handler killing only the direct child
        leaves the rest of the suite running against a file already put back."""
        tool = self.start_tool(sleeping(self.pid_file, passes_while=self.path))
        grandchild = self.wait_for_grandchild(tool)
        tool.send_signal(signal.SIGTERM)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertTrue(
            stopped(grandchild), f"the suite's child {grandchild} outlived the tool"
        )

    def test_stops_the_suite_when_interrupted_during_the_baseline(self):
        """Ctrl-C arrives as KeyboardInterrupt, which the baseline's own cleanup must handle."""
        tool = self.start_tool(sleeping(self.pid_file))
        grandchild = self.wait_for_grandchild(tool)
        tool.send_signal(signal.SIGINT)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertEqual(
            (stopped(grandchild), self.source(), self.state_entries()), (True, SOURCE, [])
        )

    def assert_stops_the_baseline_on(self, number: signal.Signals) -> None:
        """Signal the tool during the baseline; the suite's grandchild must not outlive it."""
        tool = self.start_tool(sleeping(self.pid_file))
        grandchild = self.wait_for_grandchild(tool)
        tool.send_signal(number)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertTrue(
            stopped(grandchild), f"the suite's child {grandchild} outlived the tool"
        )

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

    def drive(self, *setup: str) -> subprocess.CompletedProcess:
        """Run `mutate.mutate` on the fixture in a subprocess, stopping it at the mutation.

        The mutating write to the fixture sends SIGTERM to the driver's own process
        straight after it writes. Matched on the path as well as the bytes, because the
        copy holds the same bytes and is written first. `setup` lines run before the call.
        """
        driver = "\n".join(
            [
                "import os, signal, sys, unittest.mock",
                "from pathlib import Path",
                f"sys.path.insert(0, {str(SKILL_DIR)!r})",
                "import mutate",
                "write_bytes = Path.write_bytes",
                "def write_then_stop(self, data):",
                "    written = write_bytes(self, data)",
                f"    if str(self) == {str(self.path)!r} and data == {MUTATED_SOURCE.encode()!r}:",
                "        os.kill(os.getpid(), signal.SIGTERM)",
                "    return written",
                "Path.write_bytes = write_then_stop",
                *setup,
                (
                    f"mutate.mutate(Path({str(self.path)!r}), {TARGET!r}, "
                    f"{TARGET_REPLACEMENT!r}, {PASSES!r}, Path({str(self.state_dir)!r}))"
                ),
            ]
        )

        def reset_signals() -> None:
            """Give the driver default dispositions, as the tool gets."""
            for number in TOOL_SIGNALS:
                signal.signal(number, signal.SIG_DFL)

        return subprocess.run(
            (sys.executable, "-c", driver),
            capture_output=True,
            check=False,
            env=self.environment(),
            preexec_fn=reset_signals,
            text=True,
            timeout=WAIT_SECONDS,
        )

    def test_can_restore_from_the_moment_it_writes(self):
        """A signal straight after the mutating write is caught, so the handlers come first."""
        driven = self.drive()
        self.assertEqual((driven.returncode, self.source()), (-signal.SIGTERM, SOURCE))

    def test_dies_by_the_signal_when_the_restore_fails(self):
        """A failed restore inside the handler must not turn a kill into an exit 1 verdict."""
        driven = self.drive(
            "mutate.put_back = unittest.mock.Mock(side_effect=OSError('disk full'))"
        )
        copy = copy_dir(self.state_dir, self.path)
        self.assertEqual(
            (driven.returncode, copy.is_dir(), "--restore" in driven.stderr),
            (-signal.SIGTERM, True, True),
        )

    def test_dies_by_the_signal_when_the_message_cannot_be_written(self):
        """Whatever reporting the failed restore raises, the handler must still re-raise."""
        driven = self.drive(
            "mutate.put_back = unittest.mock.Mock(side_effect=OSError('disk full'))",
            "mutate.write_stderr = unittest.mock.Mock(side_effect=RuntimeError('reentrant call'))",
        )
        self.assertEqual(driven.returncode, -signal.SIGTERM)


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

    def test_exits_refused_where_stderr_has_no_reader(self):
        """The message cannot be printed, and the exit code must still say it was a refusal."""
        for unbuffered in (False, True):
            with self.subTest(unbuffered=unbuffered):
                done = self.run_tool_with_dead_stderr(
                    "if missing:", PASSES, unbuffered=unbuffered
                )
                self.assertEqual((done.returncode, self.source()), (EXIT_REFUSED, SOURCE))

    def test_gives_its_verdict_where_stderr_has_no_reader(self):
        """The line saying where the copy is cannot be printed, and the run must go on."""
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
                        self.state_entries(),
                    ),
                    (0, [VERDICT_CAUGHT], SOURCE, []),
                )

    def test_returns_the_refusal_exit_code_while_another_file_has_a_copy(self):
        """A copy for any file refuses the run with exit 2 and names the file it is for."""
        self.leave_mutated(self.tool_state_dir)
        other = self.path.parent / "other.py"
        other.write_bytes(SOURCE.encode("utf-8"))
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(
                ["--file", str(other), "--anchor", TARGET, "--with", TARGET_REPLACEMENT, "--"]
                + list(PASSES)
            )
        self.assertEqual(
            (code, str(self.path.resolve()) in err.getvalue(), other.read_bytes()),
            (EXIT_REFUSED, True, SOURCE.encode("utf-8")),
        )

    def test_returns_the_refusal_exit_code_for_a_command_that_cannot_start(self):
        """A missing test program is a refusal the caller can script on, not a traceback."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(
                ["--file", str(self.path), "--anchor", TARGET, "--with", TARGET_REPLACEMENT]
                + ["--", "definitely-not-a-command"]
            )
        self.assertEqual(code, EXIT_REFUSED)
        self.assertIn("Error:", err.getvalue())
        self.assertEqual(self.source(), SOURCE)

    def test_returns_not_restored_when_the_restore_cannot_write(self):
        """Exit 3 cannot be read as a verdict, and the message is the way back."""
        err = io.StringIO()
        with (
            unittest.mock.patch("mutate.put_back", side_effect=OSError("disk full")),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            code = main(
                [
                    "--file",
                    str(self.path),
                    "--anchor",
                    TARGET,
                    "--with",
                    TARGET_REPLACEMENT,
                    "--",
                ]
                + list(PASSES)
            )
        copy = copy_dir(self.tool_state_dir, self.path)
        self.assertEqual(
            (code, str(copy) in err.getvalue(), "--restore" in err.getvalue(), copy.is_dir()),
            (EXIT_NOT_RESTORED, True, True, True),
        )

    def test_says_the_file_is_back_when_only_the_copy_remains(self):
        """Exit 3 with `--discard`, not `--restore`: the file itself was put back."""
        err = io.StringIO()
        with (
            unittest.mock.patch("mutate.delete_copy", side_effect=OSError("read-only")),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            code = main(
                [
                    "--file",
                    str(self.path),
                    "--anchor",
                    TARGET,
                    "--with",
                    TARGET_REPLACEMENT,
                    "--",
                ]
                + list(PASSES)
            )
        self.assertEqual(
            (code, "--discard" in err.getvalue(), self.source()),
            (EXIT_NOT_RESTORED, True, SOURCE),
        )

    def crash(self) -> tuple[int, str]:
        """Run main() on the fixture with `mutate` failing unexpectedly; return code and stderr."""
        err = io.StringIO()
        with (
            unittest.mock.patch("mutate.mutate", side_effect=RuntimeError("boom")),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            code = main(
                ["--file", str(self.path), "--anchor", TARGET, "--with", "x", "--", "y"]
            )
        return code, err.getvalue()

    def test_exits_not_restored_on_an_unexpected_failure(self):
        """Exit 1 means a verdict, so a crash must exit 3 with the traceback."""
        code, message = self.crash()
        self.assertEqual(
            (code, "RuntimeError: boom" in message, "failed unexpectedly" in message),
            (EXIT_NOT_RESTORED, True, True),
        )

    def test_says_the_file_was_not_left_mutated_where_a_crash_left_no_copy(self):
        """Nothing was written, so telling the reader the file may be mutated is false."""
        _, message = self.crash()
        self.assertEqual(
            ("was not left mutated" in message, RESTORE_FLAG in message), (True, False)
        )

    def test_gives_the_restore_command_where_a_crash_left_a_copy(self):
        """The copy store is asked, and a copy there means the file may hold the mutation."""
        self.leave_mutated(self.tool_state_dir)
        _, message = self.crash()
        self.assertIn(recovery_arguments(self.path, RESTORE_FLAG), message)

    def test_returns_the_refusal_exit_code_where_the_mutated_run_cannot_start(self):
        """As at the baseline: a command that cannot be started tested nothing, cleanly."""
        err = io.StringIO()
        with (
            unittest.mock.patch(
                "mutate.run_tests",
                side_effect=[(0, "", PASSES_OUTPUT), CommandNotStarted(OSError("no memory"))],
            ),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            code = main(
                ["--file", str(self.path), "--anchor", TARGET, "--with", TARGET_REPLACEMENT]
                + ["--", *PASSES]
            )
        self.assertEqual(
            (code, self.source(), self.state_entries()), (EXIT_REFUSED, SOURCE, [])
        )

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
                    (done.returncode, self.source(), self.state_entries()),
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
                    (done.returncode, self.source(), self.state_entries()),
                    (EXIT_NOT_CAUGHT, SOURCE, []),
                    done.stderr,
                )

    def test_restores_with_exit_0_where_stdout_has_no_reader(self):
        """The file is back whether or not the line saying so can be printed."""
        for unbuffered in (False, True):
            with self.subTest(unbuffered=unbuffered):
                self.leave_mutated(self.tool_state_dir)
                done = self.run_tool_with_dead_stdout(RESTORE_FLAG, unbuffered=unbuffered)
                self.assertEqual(
                    (done.returncode, self.source(), self.state_entries()),
                    (0, SOURCE, []),
                    done.stderr,
                )

    def test_discards_with_exit_0_where_stdout_has_no_reader(self):
        """The copy is gone whether or not the line saying so can be printed."""
        for unbuffered in (False, True):
            with self.subTest(unbuffered=unbuffered):
                # Discarding leaves the file mutated, so each pass starts from the original.
                self.path.write_bytes(SOURCE.encode("utf-8"))
                self.leave_mutated(self.tool_state_dir)
                done = self.run_tool_with_dead_stdout(DISCARD_FLAG, unbuffered=unbuffered)
                self.assertEqual((done.returncode, self.state_entries()), (0, []), done.stderr)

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

    def recover(self, flag: str) -> tuple[int, str]:
        """Run main() with `flag` on the fixture, returning its exit code and its stderr."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(["--file", str(self.path), flag])
        return code, err.getvalue()

    def test_refuses_to_recover_while_a_run_holds_the_lock(self):
        """Putting the file back under a live run makes that run test the original and
        report MISSED; the copy that exists then is the live run's own."""
        copy = self.leave_mutated(self.tool_state_dir)
        hold_lock(self, self.tool_state_dir)
        for flag in (RESTORE_FLAG, DISCARD_FLAG):
            with self.subTest(flag=flag):
                code, message = self.recover(flag)
                self.assertEqual(
                    (code, f"`kill {HOLDER_PID}`" in message, self.source(), copy.is_dir()),
                    (EXIT_REFUSED, True, MUTATED_SOURCE, True),
                )

    def test_holds_the_lock_for_the_whole_of_a_recovery(self):
        """Tested and let go, the lock would let a run start while the file is half put back."""
        for flag, action in (
            (RESTORE_FLAG, "restore_from_copy"),
            (DISCARD_FLAG, "discard_copy"),
        ):
            self.leave_mutated(self.tool_state_dir)
            held = []
            real = getattr(mutate_module, action)

            def spy(
                state_dir: Path,
                path: Path,
                real: Callable[[Path, Path], str] = real,
                held: list[bool] = held,
            ) -> str:
                """Record whether the run lock is held, then recover as usual."""
                held.append(not lock_is_free(state_dir))
                return real(state_dir, path)

            with (
                self.subTest(flag=flag),
                unittest.mock.patch(f"mutate.{action}", side_effect=spy),
            ):
                code, _ = self.recover(flag)
                self.assertEqual((code, held), (0, [True]))

    def test_frees_the_lock_after_a_recovery(self):
        """A lock kept after the recovery would refuse the run it was made for."""
        self.leave_mutated(self.tool_state_dir)
        self.recover(RESTORE_FLAG)
        self.assertTrue(lock_is_free(self.tool_state_dir))

    def test_makes_no_state_directory_to_find_nothing_to_restore(self):
        """Where no run ever started there is no lock to take, and nothing to write."""
        code, message = self.recover(RESTORE_FLAG)
        self.assertEqual(
            (code, "nothing to restore" in message, self.tool_state_dir.exists()),
            (EXIT_REFUSED, True, False),
        )

    def test_refuses_to_restore_under_a_live_run_and_finds_nothing_once_it_ends(self):
        """The path a timed-out foreground command takes: the run is still alive, so
        `--restore` names it and leaves the file alone; stopped, it puts the file back itself.
        """
        tool = self.start_tool(sleeping(self.pid_file, passes_while=self.path))
        self.wait_for_grandchild(tool)
        during = self.recover(RESTORE_FLAG)
        mutated_during = self.source()
        tool.send_signal(signal.SIGTERM)
        tool.wait(timeout=WAIT_SECONDS)
        after = self.recover(RESTORE_FLAG)
        self.assertEqual(
            (
                during[0],
                f"`kill {tool.pid}`" in during[1],
                mutated_during,
                after[0],
                "nothing to restore" in after[1],
                self.source(),
            ),
            (EXIT_REFUSED, True, MUTATED_SOURCE, EXIT_REFUSED, True, SOURCE),
        )

    def test_refuses_a_file_a_run_under_another_state_directory_is_mutating(self):
        """Two state directories share no lock and no copy, so only the file's own lock
        stops the second run taking the first one's mutation for the original."""
        tool = self.start_tool(sleeping(self.pid_file, passes_while=self.path))
        self.wait_for_grandchild(tool)
        other_state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        err = io.StringIO()
        with (
            unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(other_state)}),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            code = main(
                [
                    "--file",
                    str(self.path),
                    "--anchor",
                    "pass\nif guard:",
                    "--with",
                    "pass\nif 0:",
                ]
                + ["--", *PASSES]
            )
        mutated_during = self.source()
        tool.send_signal(signal.SIGTERM)
        tool.wait(timeout=WAIT_SECONDS)
        self.assertEqual(
            (code, "is mutating" in err.getvalue(), mutated_during, self.source()),
            (EXIT_REFUSED, True, MUTATED_SOURCE, SOURCE),
        )

    def test_refuses_where_no_home_directory_can_be_found(self):
        """No state directory to use is a refusal with exit 2, not a traceback and exit 1."""
        err = io.StringIO()
        # A relative spelling of a temp directory, so a tool that stopped ignoring a
        # relative value writes there and not into the tree the suite was started from.
        relative = os.path.relpath(self.state_dir, Path.cwd())
        with (
            unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": relative}),
            unittest.mock.patch.object(
                mutate_module.Path, "home", side_effect=RuntimeError("no home directory")
            ),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(err),
        ):
            code = main(
                ["--file", str(self.path), "--anchor", TARGET, "--with", TARGET_REPLACEMENT]
                + ["--", *PASSES]
            )
        self.assertEqual(
            (code, "Error:" in err.getvalue(), self.source()), (EXIT_REFUSED, True, SOURCE)
        )

    def test_refuses_an_anchor_without_a_replacement(self):
        """Without `--with` there is nothing to put in the anchor's place."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(["--file", str(self.path), "--anchor", TARGET, "--", *PASSES])
        self.assertEqual(
            (code, "--with is missing" in err.getvalue(), self.state_entries(), self.source()),
            (EXIT_REFUSED, True, [], SOURCE),
        )

    def test_refuses_a_replacement_without_an_anchor(self):
        """Without `--anchor` there is nothing to replace."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(["--file", str(self.path), "--with", TARGET_REPLACEMENT, "--", *PASSES])
        self.assertEqual(
            (
                code,
                "--anchor is missing" in err.getvalue(),
                self.state_entries(),
                self.source(),
            ),
            (EXIT_REFUSED, True, [], SOURCE),
        )

    def test_restore_puts_the_file_back_after_a_kill(self):
        """SIGKILL cannot be caught, so `--restore` is the way back, and it reopens the file.

        The new run also shows that a killed run leaves no lock behind.
        """
        tool = self.start_tool(sleeping(self.pid_file, passes_while=self.path))
        grandchild = self.wait_for_grandchild(tool)
        tool.kill()
        tool.wait(timeout=WAIT_SECONDS)
        os.killpg(os.getpgid(grandchild), signal.SIGKILL)
        self.assertTrue(stopped(grandchild))
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            restored = main(["--file", str(self.path), "--restore"])
        self.assertEqual((restored, self.source()), (0, SOURCE))
        code, _ = self.run_main("--", *reacting(self.path, REAL_FAILURE, 1))
        self.assertEqual(code, 0)

    def test_refuses_flags_that_do_not_combine(self):
        """A recovery flag beside a mutation's flags is ambiguous, so nothing is done.

        A copy is waiting, so a flag acted on rather than refused would change the file or
        delete the copy.
        """
        copy = self.leave_mutated(self.tool_state_dir)
        file = ["--file", str(self.path)]
        for argv in (
            file + ["--restore", "--anchor", "x", "--with", "y"],
            file + ["--restore", "--discard"],
            file + ["--discard", "--anchor", "x", "--with", "y"],
            file + ["--restore", "--", *PASSES],
            file + ["--with", "y", "--", *PASSES],
        ):
            with self.subTest(argv=argv):
                with (
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    code = main(argv)
                self.assertEqual(
                    (code, self.source(), copy.exists()), (EXIT_REFUSED, MUTATED_SOURCE, True)
                )


class GitRepoTestCase(unittest.TestCase):
    """A real Git repository in a temporary directory, holding one committed `module.py`.

    No identity is configured, and `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` point at the
    null device for the whole test, so a test passing proves the tool needs none. Only the
    fixture's own commits name one.
    """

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
        self.repo = self.make_repo()
        self.path = self.repo / "module.py"
        self.path.write_text(SOURCE, encoding="utf-8")
        self.git("add", "module.py")
        self.commit("add module")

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
        """A file Git cannot hash raises `Refusal` with Git's own message."""
        tracked = locate(self.path)
        self.path.unlink()
        with self.assertRaises(Refusal) as caught:
            take_snapshot(tracked)
        self.assertIn("module.py", str(caught.exception))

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


class RecoveryCommandsTests(unittest.TestCase):
    """Unit tests for ``recovery_commands()`` and ``recovery_text()``."""

    def test_lists_diff_restore_and_delete_in_order(self):
        """Three lines, four-space indented: the diff, the restore, then the ref's deletion."""
        top = Path("/work/tree")
        self.assertEqual(
            recovery_commands(top, REF_PREFIX + "abc", "pkg/mod.py"),
            f"    git -C /work/tree diff {REF_PREFIX}abc -- pkg/mod.py\n"
            f"    git -C /work/tree restore --source={REF_PREFIX}abc --worktree -- pkg/mod.py\n"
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


# What only the live-run refusal says; the dead-run text also says "wait", for the index lock.
WAIT_FOR_LIVE_RUN = "wait for it to exit"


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

    def test_leaves_a_ref_that_points_elsewhere_and_raises_not_restored(self):
        """A ref moved to HEAD is not ours to delete: it stays, and the message says so."""
        snapshot = take_snapshot(self.tracked)
        claim_ref(self.tracked, snapshot)
        self.git("update-ref", self.tracked.ref, "HEAD")
        with self.assertRaises(NotRestored) as caught:
            release_ref(self.tracked, snapshot)
        self.assertEqual(
            (
                self.git("rev-parse", self.tracked.ref),
                "was put back" in str(caught.exception),
                f"update-ref -d {self.tracked.ref}" in str(caught.exception),
            ),
            (self.git("rev-parse", "HEAD"), True, True),
        )


if __name__ == "__main__":
    unittest.main()
