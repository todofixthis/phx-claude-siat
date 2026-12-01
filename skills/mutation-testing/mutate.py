"""Disable one check in place, run the suite, and report whether a test caught it.

Run it as:

    python3 mutate.py --file path/to/module.py --anchor 'if not target.exists():' \
        --with 'if False:' -- python3 -m unittest discover -s tests -t .

The file to mutate comes from `--file`; the test command after `--` runs in the working
directory you launch the tool from, so launch it from the directory the suite expects.

Exits 0 when the mutation is CAUGHT (some test failed, so the check is guarded), 1 when
it is not (MISSED: every test passed without it; INVALID: the mutated source would not
import; UNKNOWN: the run proved nothing either way), and 2 when the tool refuses the
request or is misused. That mapping lets a sequence of mutations be scripted and checked
by exit code rather than read by eye.

Doing this by hand is four shell lines that must not be got wrong: the source is
restored in a `finally` and on the signals a shell sends, because a mutated file left
behind is the input to whatever runs next, and that is usually a commit.

Imports nothing beyond the standard library, so it runs with no install step. The test
command must be a `python -m unittest` run: the verdicts read its output alone.
"""

import argparse
import json
import os
import re
import resource
import signal
import subprocess
import sys
from pathlib import Path
from types import FrameType

# The exit codes a scripted sequence of mutations keys on: only CAUGHT is a success, and a
# refusal is told apart from a mutation that was not caught.
EXIT_CAUGHT = 0
EXIT_NOT_CAUGHT = 1
EXIT_REFUSED = 2

# The floor the skill's `pyproject.toml` declares and CI tests.
MINIMUM_PYTHON = (3, 12)


# Called before any function definition, and written without `X | Y` annotations, so an older
# Python reaches the message and not a TypeError.
def require_python(found: tuple) -> None:
    """Exit 2 with a message where `found` is older than the supported floor."""
    if found < MINIMUM_PYTHON:
        sys.stderr.write(
            "Error: mutate.py needs Python "
            f"{'.'.join(map(str, MINIMUM_PYTHON))} or newer; this is "
            f"{'.'.join(map(str, found[:3]))}\n"
        )
        raise SystemExit(EXIT_REFUSED)


require_python(sys.version_info)

VERDICT_CAUGHT = "CAUGHT"
VERDICT_INVALID = "INVALID"
VERDICT_MISSED = "MISSED"
VERDICT_UNKNOWN = "UNKNOWN"

# A suite that has not finished by now is not going to: the mutation broke a loop guard
# or an exit condition. Generous enough that a slow real suite still reports honestly.
DEFAULT_TIMEOUT_SECONDS = 300.0

# Generous for a unit-test suite, and far below what it takes to trouble the machine.
MEMORY_LIMIT_BYTES = 2 * 1024 * 1024 * 1024

# Set in the child's environment to the command it is running, as JSON; seeing the same
# command again means a nested run of the suite already in progress, which would spawn
# itself without end.
RECURSION_FLAG = "MUTATE_IN_PROGRESS"

# Restored on the signals a shell or a timeout sends. SIGINT already arrives as
# KeyboardInterrupt, which the `finally` handles.
RESTORE_SIGNALS = (signal.SIGTERM, signal.SIGHUP)

# unittest names each failing case on its own line. The whole identity is captured, not
# the leading word: two failures can share a method name across classes, and the
# maintainer pasting this into a pull request needs to know which one caught the change.
RE_FAILING_TEST = re.compile(r"^(?:FAIL|ERROR): (.+)$", re.MULTILINE)

# unittest's own wording when a module will not import, which is what a mutation breaking
# the syntax produces. Matching the bare exception name instead would call a *passing*
# mutation invalid whenever a test legitimately raises ImportError.
RE_COLLECTION_ERROR = re.compile(r"Failed to import test module")

# unittest's summary line. Its absence means the command was not a unittest run that
# finished (a pytest usage error, a typo that exits 0), so no verdict can rest on it.
RE_RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)


class Refusal(Exception):
    """A request the tool will not act on; `str()` of it is the message for the user."""


def find_occurrences(haystack: str, needle: str) -> list[int]:
    """Return the start index of each non-overlapping occurrence of `needle`.

    An empty needle returns nothing rather than looping: `find` matches it at every
    position and advances by its length, so the search would never terminate. The
    caller rejects one with a better message, and this keeps that guard from being the
    only thing standing between a typo and a hang.
    """
    if not needle:
        return []
    positions = []
    start = haystack.find(needle)
    while start != -1:
        positions.append(start)
        start = haystack.find(needle, start + len(needle))
    return positions


def plan_mutation(path: Path, anchor: str, replacement: str) -> tuple[bytes, bytes, int]:
    """Plan replacing the anchor, which must match exactly once; write nothing.

    Returns the original bytes, the mutated bytes, and the file's modification time in
    nanoseconds. Nothing is written, so a refusal further on leaves the file untouched.

    Uniqueness is required rather than offering an index to pick between matches, for
    the reason the edit tools take the same line: an index is derived from a count the
    caller made separately, so miscounting mutates a different check and the run still
    prints a plausible verdict. An ambiguous anchor fails instead, and the caller adds
    surrounding lines until it identifies one place.

    Bytes rather than text, so the restore is exact: reading and writing as text
    translates line endings, which would silently rewrite every line of a CRLF file
    the tool promised only to put back.
    """
    if not anchor:
        raise Refusal("--anchor is empty; give the exact text to replace")
    if anchor == replacement:
        raise Refusal(
            "--anchor and --with are identical, so the run would report MISSED "
            "against a source that never changed"
        )
    if not path.is_file():
        raise Refusal(f"{path} is not a file")

    original = path.read_bytes()
    mtime = path.stat().st_mtime_ns
    try:
        text = original.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Refusal(f"{path} is not UTF-8 text, so it cannot be mutated") from error
    positions = find_occurrences(text, anchor)
    if not positions:
        raise Refusal(
            f"{path} does not contain the anchor; copy it exactly from the source, "
            "including indentation"
        )
    if len(positions) > 1:
        raise Refusal(
            f"the anchor appears {len(positions)} times in {path}; extend it with "
            "surrounding lines until it identifies one place, as you would for an edit"
        )

    index = positions[0]
    mutated = text[:index] + replacement + text[index + len(anchor) :]
    return original, mutated.encode("utf-8"), mtime


def guard_against_recursion(command: tuple[str, ...]) -> None:
    """Refuse to run the command that is already running this mutation.

    If a test reaches `run_tests` with the command that started the run — because a guard
    it relied on has just been mutated away — the suite spawns the suite, and each copy
    spawns more. That is a fork bomb produced by testing a guard, so it is stopped here
    rather than left to every test to remember.

    Only the same command is refused. A different one is a deliberate choice, and the
    tests in this module pass harmless ones from inside exactly this situation.
    """
    if os.environ.get(RECURSION_FLAG) == json.dumps(list(command)):
        raise Refusal(
            "that command is already running this mutation; a nested run would spawn "
            "itself without end"
        )


def bound_child() -> None:
    """Cap the child's address space, so a runaway mutation cannot take the machine.

    Mutating this away reports MISSED rather than CAUGHT, and the test is still worth
    keeping. A mutation run is itself capped, so its child inherits the same limit and a
    grandchild reports it either way — the effect is unobservable from inside an already
    capped process. Run standalone the test does catch removal, and the cap was verified
    directly: a child asking for 3 GiB raises MemoryError instead of taking the host.
    """
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))


def run_tests(
    command: tuple[str, ...], timeout: float = DEFAULT_TIMEOUT_SECONDS
) -> tuple[int, str]:
    """Run the suite, returning its exit code and both streams joined.

    unittest writes its whole result block to stderr, so a caller reading stdout alone
    sees nothing and reports every run as having caught no tests.

    Bounded in both time and memory, because the mutation being tested is by definition
    a deliberate breakage: disabling a loop guard is a normal thing to try, and the
    result is a suite that never returns. Unbounded, that ends as an out-of-memory kill
    — which is a SIGKILL, the one signal the restore cannot catch, so the run that most
    needs the source put back is the one that leaves it mutated.
    """
    guard_against_recursion(command)
    # Its own session, so a timeout can kill the whole group: `uv run` spawns the
    # interpreter rather than exec'ing it, and SIGKILL to `uv` alone orphans the suite.
    # preexec_fn is unsafe only alongside threads, and this process starts none.
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        preexec_fn=bound_child,  # noqa: PLW1509
        start_new_session=True,
        # Colour codes on the `FAIL:` line would hide a real catch from RE_FAILING_TEST,
        # and Python 3.14 colours it where FORCE_COLOR is set.
        env=os.environ
        | {RECURSION_FLAG: json.dumps(list(command)), "PYTHON_COLORS": "0", "NO_COLOR": "1"},
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        return -1, f"timed out after {timeout:g}s without finishing"
    return process.returncode, stdout + stderr


def check_baseline(command: tuple[str, ...], timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
    """Run the command once on the unmutated source, refusing where it does not pass.

    A suite that already fails reports CAUGHT for a check no test covers, and one that
    runs nothing reports MISSED for a check that is covered, so neither can be judged
    against a mutation.
    """
    must_pass = "the test command must pass on the unmutated source first"
    try:
        code, output = run_tests(command, timeout)
    except OSError as error:
        raise Refusal(
            f"the test command could not be started ({error}); {must_pass}"
        ) from error
    if code == -1:
        raise Refusal(f"the test command did not finish within the time limit; {must_pass}")
    ran = RE_RAN.search(output)
    if not ran:
        raise Refusal(
            f"the test command printed no `Ran N tests` line; {must_pass}, and the tool "
            "reads `python -m unittest` output only"
        )
    if code != 0:
        raise Refusal(f"the test command exited {code} on the unmutated source; {must_pass}")
    if int(ran.group(1)) == 0:
        raise Refusal(f"the test command ran 0 tests; {must_pass}")


def report(code: int, output: str) -> int:
    """Print the verdict and return the exit code the caller should use."""
    if RE_COLLECTION_ERROR.search(output):
        print(
            f"{VERDICT_INVALID}  the mutated source does not import; the mutation is not a check"
        )
        return EXIT_NOT_CAUGHT
    if not RE_RAN.search(output):
        # No `Ran N tests` line: the command was not a unittest run that finished, so a
        # pass proves nothing was tested and a failure proves nothing was caught.
        print(
            f"{VERDICT_UNKNOWN}  the output has no `Ran N tests` line, so the command "
            "did not run `python -m unittest` to the end; read its output"
        )
        return EXIT_NOT_CAUGHT
    if code == 0:
        print(f"{VERDICT_MISSED}   every test passed without the check, so no test covers it")
        return EXIT_NOT_CAUGHT
    caught = RE_FAILING_TEST.findall(output)
    if not caught:
        # The suite failed without naming a case: it was killed or it crashed. Calling
        # that CAUGHT would report the check as covered on the strength of a timeout.
        print(
            f"{VERDICT_UNKNOWN}  the suite exited {code} but named no failing test; read its output"
        )
        return EXIT_NOT_CAUGHT
    print(f"{VERDICT_CAUGHT}   {len(caught)} failing test(s)")
    for name in caught:
        print(f"         {name}")
    return EXIT_CAUGHT


def resolve_command(words: list[str]) -> tuple[str, ...]:
    """Turn the trailing command-line words into the command to run.

    argparse leaves the `--` separator on the front of REMAINDER; only that first one is
    dropped, since a later `--` belongs to the command being passed through. No command
    is a refusal: the tool has no default, because the verdict rests on the suite the
    caller means.
    """
    if words and words[0] == "--":
        words = words[1:]
    if not words:
        raise Refusal("no test command; pass it last, after `-- <test command>`")
    return tuple(words)


def mutate(
    path: Path,
    anchor: str,
    replacement: str,
    command: tuple[str, ...],
) -> int:
    """Mutate, test, restore, report. The source is restored however this exits."""
    original, mutated, _ = plan_mutation(path, anchor, replacement)
    check_baseline(command)
    if path.read_bytes() != original:
        raise Refusal(f"{path} changed while the baseline ran; nothing was mutated")
    path.write_bytes(mutated)

    def restore_and_resume(number: int, _frame: FrameType | None) -> None:
        """Put the file back, then let the signal do what it would have done."""
        path.write_bytes(original)
        signal.signal(number, signal.SIG_DFL)
        signal.raise_signal(number)

    previous = {number: signal.signal(number, restore_and_resume) for number in RESTORE_SIGNALS}
    try:
        code, output = run_tests(command)
    finally:
        # The file first, the handlers after. Restoring the handlers first opens a window
        # where the source is still mutated and a SIGTERM would take the default action;
        # this way a signal arriving mid-write is caught by `restore_and_resume`, which
        # writes the same bytes again and re-raises.
        path.write_bytes(original)
        for number, handler in previous.items():
            signal.signal(number, handler)
    return report(code, output)


def main(argv: list[str]) -> int:
    """Parse arguments and run one mutation."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", required=True, type=Path, help="source file to mutate")
    parser.add_argument(
        "--anchor",
        required=True,
        help="exact text to replace; must match once, indentation included",
    )
    parser.add_argument(
        "--with", dest="replacement", required=True, help="text to put in the anchor's place"
    )
    # REMAINDER rather than nargs="+", so a command carrying its own flags — which most
    # test runners do — is passed through instead of being parsed as this script's.
    parser.add_argument(
        "test_command",
        nargs=argparse.REMAINDER,
        help="the `python -m unittest` command to run, last and after a `--`",
    )
    args = parser.parse_args(argv)
    try:
        return mutate(
            args.file, args.anchor, args.replacement, resolve_command(args.test_command)
        )
    except Refusal as refusal:
        print(f"Error: {refusal}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
