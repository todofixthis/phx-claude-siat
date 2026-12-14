"""Disable one check in place, run the suite, and report whether a test caught it.

Run it as:

    python3 mutate.py --file path/to/module.py --anchor 'if not target.exists():' \
        --with 'if False:' -- python3 -m unittest discover -s tests -t .

The file to mutate comes from `--file`; the test command after `--` runs in the working
directory you launch the tool from, so launch it from the directory the suite expects.

Exits 0 when the mutation is CAUGHT (some test failed, so the check is guarded), 1 when
it is not (MISSED: every test passed without it; INVALID: the mutated source would not
import; UNKNOWN: the run proved nothing either way), 2 when the tool refuses the request
or is misused, and 3 when it could not finish putting things back: the message says
whether the file may still hold the mutation or only its copy is left over, and what to
run. That mapping lets a
sequence of mutations be scripted and checked by exit code rather than read by eye.

Doing this by hand is four shell lines that must not be got wrong: a mutated file left
behind is the input to whatever runs next, and that is usually a commit. So before it
writes, the tool saves the original to a copy under `$XDG_STATE_HOME/phx-mutation-testing`
(`~/.local/state/phx-mutation-testing` where that is unset, empty or not an absolute
path), outside your tree, and says where. It puts the file back on a return, an
exception, Ctrl-C, `SIGTERM` and `SIGHUP`, then deletes the copy. While a copy exists for
any file, the tool refuses to mutate: that file may still hold its mutation, which every
later run's tests could load.

One run happens at a time for each user, whatever the project: a run holds a lock in the
state directory, and a second run, `--restore` and `--discard` are refused while it is
held. The refusal names the process that holds it. That run puts the file back itself, so
wait for it, or stop it with `kill` and never `kill -9`.

After a kill the tool cannot catch, such as `SIGKILL` or an out-of-memory kill, the file
may still hold the mutation. Put it back with the tool, not by hand:

    python3 mutate.py --file path/to/module.py --restore

That restores the original where the file still holds the mutation, or holds the first
part of the mutated or the original bytes, which is what a kill part-way through a write
leaves, and it says which it found. It refuses where the file changed after the mutation
or is missing, and exits 3 where the copy itself is damaged or unreadable. `--discard`
deletes the copy and leaves the file as it is.

Imports nothing beyond the standard library, so it runs with no install step. The test
command must be a `python -m unittest` run: the verdicts read its output alone.
"""

import argparse
import collections
import contextlib
import errno
import fcntl
import functools
import hashlib
import json
import math
import os
import re
import resource
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import FrameType
from typing import NamedTuple

# The exit codes a scripted sequence of mutations keys on: only CAUGHT is a success, and a
# refusal is told apart from a mutation that was not caught.
EXIT_CAUGHT = 0
EXIT_NOT_CAUGHT = 1
EXIT_REFUSED = 2
# Never a verdict: the file may still hold the mutation, and the copy is kept.
EXIT_NOT_RESTORED = 3

# The floor the skill's `pyproject.toml` declares and CI tests.
MINIMUM_PYTHON = (3, 12)


# Defined before `require_python`, which prints through it, and so written, like that
# function, without `X | Y` annotations.
def silence_stream(name: str) -> None:
    """Point `sys.stdout` or `sys.stderr` at the null device, so no write to it fails again.

    `name` is "stdout" or "stderr". The descriptor is replaced where there is one, because
    text still in the buffer is flushed at exit and must have somewhere to go: a flush
    that fails there replaces the exit code with 120. Where there is none to replace, as
    with a stream that is closed, the stream becomes None, which `print` writes nothing to.
    """
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(null, getattr(sys, name).fileno())
        finally:
            os.close(null)
    except (OSError, ValueError):
        setattr(sys, name, None)


def print_stderr(text: str) -> None:
    """Print `text` to stderr, or stop writing to stderr where it cannot take it.

    Never raises for the stream's sake: an exception here would skip the step after the
    message, or escape `main` and exit 1, which means a verdict. Where stderr was closed
    at startup it is None, and `print(file=None)` would write to stdout, where a script
    reads the verdict. Where it is a pipe whose reader has gone the write raises OSError,
    and where it was closed since, ValueError. Python flushes stderr at each line, so the
    failure happens here; what the failed write left in the buffer is why the stream is
    then silenced.
    """
    if sys.stderr is None:
        return
    try:
        print(text, file=sys.stderr)
    except (OSError, ValueError):
        silence_stream("stderr")


# Called before any function definition but `print_stderr`'s, and written without `X | Y`
# annotations, so an older Python reaches the message and not a TypeError.
def require_python(found: tuple) -> None:
    """Exit 2 with a message where `found` is older than the supported floor."""
    if found < MINIMUM_PYTHON:
        print_stderr(
            "Error: mutate.py needs Python "
            f"{'.'.join(map(str, MINIMUM_PYTHON))} or newer; this is "
            f"{'.'.join(map(str, found[:3]))}"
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

# CPU seconds after which the suite is stopped by the kernel, not by the tool. The timeout
# covers a suite the tool is watching; this covers one orphaned by a kill the tool cannot
# catch, which would otherwise spin in the mutation's endless loop with nothing over it.
CPU_LIMIT_SECONDS = int(2 * DEFAULT_TIMEOUT_SECONDS)

# How long the tool goes on reading the test command's pipes once the command has exited
# or been stopped. What the command wrote is already in the pipes by then; the wait is for
# end-of-file, which never comes while a process in another session holds a pipe open.
DRAIN_GRACE_SECONDS = 2.0

# How often the tool looks for the test command's exit while its pipes are quiet.
EXIT_POLL_SECONDS = 0.02

# The most the tool asks a pipe for in one read.
READ_CHUNK_BYTES = 65536

# The most the tool holds of each of the test command's two streams: the end of it, where
# unittest's summary and any crash are. A mutated loop can print without end, and holding
# it all would end in the out-of-memory kill of the tool itself, with the file mutated.
# Generous: a summary of several thousand failing tests fits.
OUTPUT_CAPTURE_BYTES = 4 * 1024 * 1024

# Put in front of a stream whose start was dropped to stay under that cap.
DROPPED_HEAD_NOTE = "[the start of this output was dropped; the tool keeps only its end]\n"

# What one invocation can take, for the skill to name: two runs of the test command, each
# to the timeout and the drain grace, and half a minute for starting, stopping and the
# writes between, rounded up to a whole minute.
INVOCATION_ALLOWANCE_SECONDS = (
    math.ceil((2 * (DEFAULT_TIMEOUT_SECONDS + DRAIN_GRACE_SECONDS) + 30) / 60) * 60
)

# The exit code a wrapper such as `uv run` or `sh -c` gives for a child killed by SIGKILL.
WRAPPED_SIGKILL_EXIT = 128 + signal.SIGKILL

# How much of the test command's output UNKNOWN and INVALID show: the end is where a
# crash, an import error or the timeout says what happened. Bounded in bytes too, so one
# enormous line cannot flood the reader.
OUTPUT_TAIL_LINES = 40
OUTPUT_TAIL_BYTES = 8192

# The flags that recover a file after a run that did not finish, for the parser, the
# messages and the skill to spell alike.
RESTORE_FLAG = "--restore"
DISCARD_FLAG = "--discard"

# Set in the child's environment to the command it is running, as JSON; seeing the same
# command again means a nested run of the suite already in progress, which would spawn
# itself without end.
RECURSION_FLAG = "MUTATE_IN_PROGRESS"

# Restored on the signals a shell or a timeout sends. SIGINT already arrives as
# KeyboardInterrupt, which the `finally` handles.
RESTORE_SIGNALS = (signal.SIGTERM, signal.SIGHUP)

# What `signal.signal` returns and accepts: a function, SIG_DFL or SIG_IGN, or None for a
# handler installed from outside Python.
SignalHandler = Callable[[int, FrameType | None], object] | int | None

# Added to the original's modification time while the file is mutated. CPython trusts a
# cached `.pyc` while the source's size and whole-second time match it, so a same-length
# mutation written within the original's second would otherwise run as the original. Two
# seconds, not one: on a file system with 2-second time resolution, such as FAT, a 1-second
# offset rounds back onto the original's stamp.
MUTATED_MTIME_OFFSET_NS = 2_000_000_000

# The caches of the mutated code the tool keeps from running stale, for the skill to name.
HANDLED_CACHES = ("CPython bytecode (`__pycache__`)",)

# Under the user's state directory, which a restart does not clear: the copy must outlive
# a kill of the tool and of the machine.
STATE_DIR_NAME = "phx-mutation-testing"

# Held with `flock` for the whole of a mutation run and of a recovery, so only one happens
# at a time: while one file holds a mutation, every other run's baseline and verdict would
# test it, and a recovery would put the file back under the run that mutated it. The
# kernel releases it when the process dies, so a kill cannot leave it held. The file holds
# the process ID of whichever run holds the lock, for a refusal to name. Its name cannot
# be a copy's, which is a hash in hex.
LOCK_FILE_NAME = ".lock"

# The most the tool reads of the lock file for the holder's process ID.
LOCK_HOLDER_BYTES = 32

# The files in a copy directory: the original bytes, the mutated bytes a restore compares
# the file against, and the modification time and path.
COPY_ORIGINAL = "original"
COPY_MUTATED = "mutated"
COPY_META = "meta.json"

# Prefixes for directories a copy passes through on the way in and out. A rename between
# them and the copy's own name is atomic, so a copy is either whole or absent.
STAGING_PREFIX = ".saving-"
DELETING_PREFIX = ".deleting-"

# unittest names each failing case on its own line, under a rule of `=`. The rule is
# required: a logger formatted `LEVEL: message` starts lines with `ERROR: ` too, and those
# name no test. An unexpected success is a failing case: a test marked as an expected
# failure passed. The whole identity is captured, not the leading word: two failures can
# share a method name across classes, and the maintainer pasting this into a pull request
# needs to know which one caught the change.
RE_FAILING_TEST = re.compile(r"^=+\n(?:ERROR|FAIL|UNEXPECTED SUCCESS): (.+)$", re.MULTILINE)

# unittest's own ERROR line for a test module it could not load, which is what a mutation
# breaking the syntax produces under discovery: the test id sits in
# `unittest.loader._FailedTest`. Matching the bare exception name would call a *passing*
# mutation invalid whenever a test legitimately raises ImportError, and matching unittest's
# "Failed to import test module" wording anywhere would do the same to a real catch whose
# assertion message quotes it.
RE_COLLECTION_ERROR = re.compile(
    r"^=+\nERROR: \S+ \(unittest\.loader\._FailedTest\.", re.MULTILINE
)

# unittest's summary line. Its absence means the command was not a unittest run that
# finished (a pytest usage error, a typo that exits 0), so no verdict can rest on it.
RE_RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)

# The count of skipped tests on unittest's result line, which follows the summary line.
RE_SKIPPED = re.compile(
    r"^(?:FAILED|NO TESTS RAN|OK) \((?:[^)\n]*, )?skipped=(\d+)", re.MULTILINE
)


def print_stdout(text: str) -> None:
    """Print `text` to stdout and flush it, or stop writing to stdout where it cannot take it.

    Never raises for the stream's sake: the verdict's exit code must stand whether or not
    its line can be printed, as when the reader of a pipeline has gone. Flushed here, so a
    failure happens now and not when the interpreter flushes at exit, which would replace
    the exit code with 120. Where stdout was closed at startup it is None.
    """
    if sys.stdout is None:
        return
    try:
        print(text)
        sys.stdout.flush()
    except (OSError, ValueError):
        silence_stream("stdout")


class Refusal(Exception):
    """A request the tool will not act on; `str()` of it is the message for the user."""


# The namespace the tool keeps its snapshot refs in, and how many hex digits of the
# top directory's digest name one.
REF_PREFIX = "refs/mutation-testing/"
REF_ID_LENGTH = 16

# The identity the tool's own Git objects carry, so no configured identity is needed.
GIT_IDENTITY: Mapping[str, str] = {
    "GIT_AUTHOR_EMAIL": "mutation-testing@localhost",
    "GIT_AUTHOR_NAME": "mutation-testing",
    "GIT_COMMITTER_EMAIL": "mutation-testing@localhost",
    "GIT_COMMITTER_NAME": "mutation-testing",
}

# Ends every refusal that comes before the tool has touched anything.
NOTHING_DONE = "nothing was mutated and the test command was not run"


class Tracked(NamedTuple):
    """A file Git tracks, and where to find it."""

    # The file, with symbolic links resolved.
    path: Path
    # The top of the work tree holding it, resolved.
    top: Path
    # The file's POSIX path from `top`.
    relative: str
    # The ref the snapshot of this work tree is kept under.
    ref: str


@functools.cache
def local_environment_names() -> tuple[str, ...]:
    """Return the names of the environment variables Git treats as local to a repository."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--local-env-vars"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as error:
        raise Refusal(git_missing_message()) from error
    return tuple(result.stdout.decode("utf-8", "replace").split())


def git_missing_message() -> str:
    """The refusal text for a machine with no `git` on its path."""
    return f"git is not installed, so the tool has no safety copy to rely on; {NOTHING_DONE}"


def git(
    directory: Path, *arguments: str, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Run `git -C directory ...` and return the result, whatever its exit code.

    Standard input is at end-of-file and both streams are captured as bytes. `env` is
    added to the environment, after every variable Git reads as pointing at one
    repository is removed from it: a `GIT_DIR` left by a hook would otherwise win over
    `-C` and aim these commands at another repository.
    """
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in local_environment_names()
    }
    environment.update(env or {})
    try:
        return subprocess.run(
            ["git", "-C", str(directory), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            env=environment,
        )
    except FileNotFoundError as error:
        raise Refusal(git_missing_message()) from error


def ref_name(top: Path) -> str:
    """Return the ref this work tree's snapshot lives under.

    The name is the prefix and the first 16 hex digits of the SHA-256 of the resolved top
    directory, so one work tree has one ref however its path is spelled.
    """
    digest = hashlib.sha256(str(top.resolve()).encode("utf-8")).hexdigest()
    return REF_PREFIX + digest[:REF_ID_LENGTH]


def locate(path: Path) -> Tracked:
    """Find the work tree holding `path`, and refuse unless Git can restore the file exactly.

    Refuses a path that is not a file, a file outside a work tree, a repository with no
    commit, a file Git does not track, and a file whose index entry carries the
    assume-unchanged or skip-worktree bit, since Git would not put those back.
    """
    resolved = path.resolve()
    if not resolved.is_file():
        raise Refusal(f"{path} is not a file")
    top_result = git(resolved.parent, "rev-parse", "--show-toplevel")
    if top_result.returncode != 0:
        reason = top_result.stderr.decode("utf-8", "replace").strip()
        raise Refusal(f"{path} is not inside a Git work tree ({reason}); {NOTHING_DONE}")
    top = Path(os.fsdecode(top_result.stdout.rstrip(b"\n"))).resolve()
    if git(top, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        raise Refusal(f"the repository at {top} has no commit yet; {NOTHING_DONE}")
    relative = resolved.relative_to(top).as_posix()
    listing = git(
        top, "--literal-pathspecs", "ls-files", "-v", "-z", "--error-unmatch", "--", relative
    )
    if listing.returncode != 0:
        raise Refusal(
            f"Git does not track {path}; run `git add` on it first, since the tool relies on "
            f"Git to put it back; {NOTHING_DONE}"
        )
    # An empty listing never reaches here: `--error-unmatch` has already failed for it.
    tag = listing.stdout[:1].decode("ascii", "replace")
    if tag.islower() or tag == "S":
        raise Refusal(
            f"{path} has the assume-unchanged or skip-worktree bit set, so Git would not "
            f"restore it; clear it with `git update-index`; {NOTHING_DONE}"
        )
    return Tracked(path=resolved, top=top, relative=relative, ref=ref_name(top))


def file_mode(tracked: Tracked) -> str:
    """Return the Git mode to record for the file: `100755` or `100644`.

    The mode comes from the file itself, since an unstaged `chmod` is the change the
    snapshot must keep. Where `core.fileMode` is false the file system's bits mean
    nothing, so the mode the index holds is used instead.
    """
    setting = git(tracked.top, "config", "--type=bool", "core.fileMode")
    if setting.stdout.strip() == b"false":
        listing = git(
            tracked.top, "--literal-pathspecs", "ls-files", "-s", "--", tracked.relative
        )
        fields = listing.stdout.split(maxsplit=1)
        if fields and fields[0] == b"100755":
            return "100755"
        return "100644"
    if tracked.path.stat().st_mode & 0o111:
        return "100755"
    return "100644"


def take_snapshot(tracked: Tracked) -> str:
    """Commit the file as it is on disk, alone, and return the commit's full hash.

    The tree is built in a temporary index outside the repository, so the repository's
    own index is neither read nor written and a lock on it does not matter. The commit's
    message is the file's path from the top of the work tree.
    """

    def run(*arguments: str, env: Mapping[str, str] | None = None) -> str:
        result = git(tracked.top, *arguments, env=env)
        if result.returncode != 0:
            reason = result.stderr.decode("utf-8", "replace").strip()
            raise Refusal(f"git {arguments[0]} failed: {reason}; {NOTHING_DONE}")
        return result.stdout.decode("utf-8", "replace").strip()

    blob = run(
        "--literal-pathspecs",
        "hash-object",
        "-w",
        f"--path={tracked.relative}",
        "--",
        str(tracked.path),
    )
    with tempfile.TemporaryDirectory() as directory:
        index = {"GIT_INDEX_FILE": str(Path(directory) / "index")}
        run(
            "update-index",
            "--add",
            "--cacheinfo",
            f"{file_mode(tracked)},{blob},{tracked.relative}",
            env=index,
        )
        tree = run("write-tree", env=index)
    return run("commit-tree", tree, "-p", "HEAD", "-m", tracked.relative, env=GIT_IDENTITY)


def snapshot_path(top: Path, ref: str) -> str | None:
    """Return the file path a snapshot ref was taken of, or `None` where it does not resolve."""
    result = git(top, "log", "-1", "--format=%B", ref, "--")
    if result.returncode != 0:
        return None
    return os.fsdecode(result.stdout).rstrip("\n")


def refuse_unrestorable(tracked: Tracked, snapshot: str, original: bytes) -> None:
    """Refuse unless Git would give back exactly `original` from the snapshot."""
    result = git(tracked.top, "cat-file", "--filters", f"{snapshot}:{tracked.relative}")
    if result.returncode != 0 or result.stdout != original:
        raise Refusal(
            f"Git cannot restore {tracked.path} byte for byte: what it would write back "
            f"differs from the file. Mixed line endings under `core.autocrlf`, or a "
            f"`filter` or `ident` attribute, are the usual causes; {NOTHING_DONE}"
        )


def recovery_commands(top: Path, ref: str, relative: str) -> str:
    """Return the three commands that undo a run that did not finish, one per line.

    In order: show what the restore will undo, put the file back from the snapshot, delete
    the ref. Each is indented four spaces and quoted for a shell, since the reader pastes
    them, and `-C` makes them work from any directory.
    """
    directory = shlex.quote(str(top))
    name = shlex.quote(relative)
    return "\n".join(
        f"    {command}"
        for command in (
            f"git -C {directory} diff {ref} -- {name}",
            f"git -C {directory} restore --source={ref} --worktree -- {name}",
            f"git -C {directory} update-ref -d {ref}",
        )
    )


def recovery_text(top: Path, ref: str, relative: str) -> str:
    """Say what the recovery commands do, give them, and say what to do on an index lock."""
    return (
        "Run these in order; the first shows what the restore will undo:\n"
        f"{recovery_commands(top, ref, relative)}\n"
        "If the second command reports that the index is locked, wait for the other Git "
        "command and run it again."
    )


def file_is_locked(path: Path) -> bool:
    """Return whether another descriptor holds the lock on `path`.

    Tries the lock on a fresh descriptor and releases it at once. True only where the lock
    is held; a file that is missing or cannot be opened holds none we can see.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    finally:
        os.close(descriptor)
    return False


def ref_resolves(tracked: Tracked) -> bool:
    """Return whether the work tree's snapshot ref exists."""
    return git(tracked.top, "rev-parse", "--verify", "--quiet", tracked.ref).returncode == 0


def existing_ref_message(tracked: Tracked, *, holds_lock: bool) -> str:
    """Say why the ref's presence stops this run, and what to do about it.

    A lock held on the file the ref names means a live run is mutating it: wait, with no
    commands, since the restore would undo that run's mutation under it. Otherwise the run
    died, and the commands put its file back. `flock` conflicts between two descriptors in
    one process, so where `holds_lock` and the ref names this run's own file, the lock seen
    is this run's: it says nothing about the earlier run, which is taken as dead.
    """
    path = snapshot_path(tracked.top, tracked.ref)
    if not path:
        return (
            f"the ref {tracked.ref} exists but names no file, so a run did not finish and "
            "some file may still hold its mutation; nothing was changed. "
            f"{recovery_text(tracked.top, tracked.ref, tracked.relative)}"
        )
    own_lock = holds_lock and path == tracked.relative
    if not own_lock and file_is_locked(tracked.top / path):
        return (
            f"another run of this tool is mutating {path} in this work tree; nothing was "
            "changed. That run puts the file back itself: wait for it to exit, then run "
            "this one again"
        )
    return (
        f"an earlier run on {path} did not finish, so that file may still hold its "
        f"mutation; nothing was changed. {recovery_text(tracked.top, tracked.ref, path)}"
    )


def refuse_existing_ref(tracked: Tracked) -> None:
    """Refuse where the work tree's snapshot ref exists.

    Called before the file is read or locked: after a kill the file holds the mutation, so
    the anchor lookup would otherwise refuse for the wrong reason.
    """
    if ref_resolves(tracked):
        raise Refusal(existing_ref_message(tracked, holds_lock=False))


def claim_ref(tracked: Tracked, snapshot: str) -> None:
    """Point the ref at `snapshot`, refusing where the ref already exists.

    The empty old value makes Git refuse an existing ref, so this is the guard against a
    race lost after `refuse_existing_ref` looked. The caller holds the file's lock.
    """
    result = git(tracked.top, "update-ref", tracked.ref, snapshot, "")
    if result.returncode == 0:
        return
    if ref_resolves(tracked):
        raise Refusal(existing_ref_message(tracked, holds_lock=True))
    reason = result.stderr.decode("utf-8", "replace").strip()
    raise Refusal(f"git update-ref failed: {reason}; {NOTHING_DONE}")


def release_ref(tracked: Tracked, snapshot: str) -> None:
    """Delete the ref this run claimed; raise `NotRestored` where Git will not.

    Returns where the ref does not resolve, since a signal can arrive before the claim
    lands. Deleting with the snapshot as the old value leaves a ref that has moved.
    """
    if not ref_resolves(tracked):
        return
    result = git(tracked.top, "update-ref", "-d", tracked.ref, snapshot)
    if result.returncode != 0:
        reason = result.stderr.decode("utf-8", "replace").strip()
        raise NotRestored(
            f"{tracked.path} was put back, but the ref {tracked.ref} was not deleted "
            f"({reason}). Delete it with:\n"
            f"{recovery_commands(tracked.top, tracked.ref, tracked.relative).splitlines()[2]}"
        )


class CommandNotStarted(Exception):
    """The test command did not start; `str()` is the error that stopped it.

    Kept apart from an error raised once the command is running, which is the tool's own
    fault and must not be reported as a fault in the command.
    """


class NotRestored(Exception):
    """Putting things back did not finish; `str()` says what is left and what to run.

    Either the file may still hold the mutation and the copy is kept, or the file was put
    back and only the copy could not be removed.
    """


def find_occurrences(haystack: str, needle: str) -> list[int]:
    """Return the start index of each occurrence of `needle`, overlapping ones included.

    Overlapping matches count separately: an anchor that overlaps itself names more than
    one place, and the caller must refuse it as it does any other ambiguous anchor.

    An empty needle returns nothing: it matches at every position, and the caller rejects
    one with a better message.
    """
    if not needle:
        return []
    positions = []
    start = haystack.find(needle)
    while start != -1:
        positions.append(start)
        start = haystack.find(needle, start + 1)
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
    # A byte on the command line that is not UTF-8 arrives as a lone surrogate.
    for flag, value in (("--anchor", anchor), ("--with", replacement)):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise Refusal(
                f"{flag} is not valid UTF-8, so it cannot be text in a UTF-8 file; nothing "
                "was mutated"
            ) from error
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


def default_state_dir() -> Path:
    """Return where copies are kept: under `$XDG_STATE_HOME`, or its default.

    The default applies where the variable is unset, empty or not an absolute path. A
    relative value would put the copy and the lock in whatever tree the tool was started
    from, where the copy must never be, and where a `--restore` started from another
    directory would not find it.
    """
    base = os.environ.get("XDG_STATE_HOME")
    if base and os.path.isabs(base):
        return Path(base) / STATE_DIR_NAME
    try:
        home = Path.home()
    except RuntimeError as error:
        raise Refusal(
            f"cannot find a home directory to keep the saved original under ({error}), so "
            "nothing was mutated. Set `XDG_STATE_HOME` to an absolute path"
        ) from error
    return home / ".local" / "state" / STATE_DIR_NAME


def copy_dir(state_dir: Path, path: Path) -> Path:
    """Return the copy directory for `path`, one for every spelling of the same file.

    Keyed on the resolved path, so a relative spelling, an absolute one and a symlink all
    find the one copy, and a second run cannot mutate a file the first left mutated.
    """
    return state_dir / hashlib.sha256(os.fsencode(path.resolve())).hexdigest()


def recovery_arguments(path: Path | str, flag: str) -> str:
    """Return the arguments that run recovery `flag` on `path`, for a message to give.

    The path is quoted for a shell, since the reader pastes these: unquoted, a path with a
    space in it names two files.
    """
    return f"`--file {shlex.quote(str(path))} {flag}`"


def copy_exists_message(path: Path | str, copy: Path) -> str:
    """Say that `path` already has a copy, how to recover or discard it, and how to tell
    whether the file still holds the mutation."""
    return (
        f"{path} has a saved original at {copy}, so a run on it did not finish and the "
        "file may still hold its mutation. Run this tool with "
        f"{recovery_arguments(path, RESTORE_FLAG)}: it puts the file back only where it "
        "still holds the mutation, and says which it found, and it refuses where the file "
        f"changed since. Or run it with {recovery_arguments(path, DISCARD_FLAG)} to delete "
        "the copy and keep the file as it is"
    )


def unnamed_copy_message(copy: Path) -> str:
    """Say that a copy exists whose metadata does not name its file, and how to recover."""
    return (
        f"the copy at {copy} does not record which file it was saved for, so a run on "
        "some file did not finish and that file may still hold its mutation. Run this tool "
        f"with `--file <path> {RESTORE_FLAG}`, where <path> is the file that run mutated. "
        f"The file named `{COPY_ORIGINAL}` in that directory, where there is one, holds the "
        "bytes of the file it was saved for, to identify it by. Where no file still holds "
        "a mutation, delete that directory"
    )


def saved_copies(state_dir: Path) -> list[Path]:
    """Return every copy directory under `state_dir`, in name order.

    The lock is a file, and a directory an interrupted save or delete left is not a copy:
    nothing removes those, so counting them would refuse every later run.
    """
    return sorted(
        entry
        for entry in state_dir.iterdir()
        if not entry.name.startswith((STAGING_PREFIX, DELETING_PREFIX)) and entry.is_dir()
    )


def copy_owner(copy: Path) -> str | None:
    """Return the path of the file `copy` was saved for, or None where it does not say."""
    try:
        owner = json.loads((copy / COPY_META).read_text(encoding="utf-8"))["path"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return owner if isinstance(owner, str) else None


def refuse_existing_copy(state_dir: Path, path: Path) -> None:
    """Refuse while any file has a copy: an earlier run may have left that file mutated.

    Any file, not only `path`: a file left mutated is loaded by every later run's tests,
    whichever file that run mutates. The message names the file the copy belongs to, from
    the copy's metadata, and this run's own file as it was given where the copy is its own.
    """
    try:
        copies = saved_copies(state_dir)
    except OSError as error:
        raise Refusal(cannot_save_message(state_dir, error)) from error
    if not copies:
        return
    own = copy_dir(state_dir, path)
    if own in copies:
        raise Refusal(copy_exists_message(path, own))
    owner = copy_owner(copies[0])
    if owner is None:
        raise Refusal(unnamed_copy_message(copies[0]))
    raise Refusal(
        f"{copy_exists_message(owner, copies[0])}. No mutation run starts while any file "
        f"has a saved original, so {path} was not mutated; run this one again afterwards"
    )


def cannot_save_message(state_dir: Path, error: OSError) -> str:
    """Say that the copy could not be saved, so nothing was mutated."""
    return f"cannot save the original under {state_dir} ({error}); nothing was mutated"


def write_durably(path: Path, data: bytes) -> None:
    """Write `data` to `path` and flush it to the disk before returning."""
    with path.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def sync_directory(directory: Path) -> None:
    """Flush a directory's entries to the disk, so a rename into it survives a crash."""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def save_copy(
    state_dir: Path, path: Path, original: bytes, mutated: bytes, mtime_ns: int
) -> Path:
    """Save what a restore needs under `state_dir`, returning the copy directory.

    Written into a sibling directory and renamed into place, so a kill leaves the copy
    whole or absent, never a copy without its original. Every file and both directories
    are flushed to the disk, and the original's hash is saved beside it, so a copy a
    crash damaged is detected rather than written over the file. The rename also
    refuses where a copy appeared since `refuse_existing_copy` looked, rather than
    replace it.
    """
    copy = copy_dir(state_dir, path)
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=state_dir))
    except OSError as error:
        raise Refusal(cannot_save_message(state_dir, error)) from error
    try:
        write_durably(staging / COPY_ORIGINAL, original)
        write_durably(staging / COPY_MUTATED, mutated)
        meta = {
            "mtime_ns": mtime_ns,
            "original_sha256": hashlib.sha256(original).hexdigest(),
            "path": str(path.resolve()),
        }
        write_durably(staging / COPY_META, json.dumps(meta).encode("utf-8"))
        sync_directory(staging)
        staging.rename(copy)
    except OSError as error:
        shutil.rmtree(staging, ignore_errors=True)
        if error.errno in (errno.EEXIST, errno.ENOTEMPTY):
            raise Refusal(copy_exists_message(path, copy)) from error
        raise Refusal(cannot_save_message(state_dir, error)) from error
    try:
        sync_directory(state_dir)
    except OSError as error:
        # Best effort: the file is untouched, and a copy left behind is named by the
        # next run's refusal, which `--restore` clears.
        with contextlib.suppress(OSError):
            delete_copy(copy)
        raise Refusal(cannot_save_message(state_dir, error)) from error
    return copy


def delete_copy(copy: Path) -> None:
    """Delete a copy, tolerating one already gone.

    Renamed aside before it is removed, so a kill part-way leaves the copy whole or absent.
    Tolerant because a signal can arrive while the `finally` is deleting it, and the
    handler then deletes it again.
    """
    try:
        trash = Path(tempfile.mkdtemp(prefix=DELETING_PREFIX, dir=copy.parent))
    except FileNotFoundError:
        return
    try:
        with contextlib.suppress(FileNotFoundError):
            copy.rename(trash)
    finally:
        shutil.rmtree(trash, ignore_errors=True)


def set_mtime(path: Path, mtime_ns: int) -> None:
    """Set the modification time of `path`, leaving its access time as it is."""
    os.utime(path, ns=(path.stat().st_atime_ns, mtime_ns))


def set_mtime_or_warn(path: Path, mtime_ns: int) -> None:
    """Set the original modification time back, warning rather than raising where it fails.

    Called once the original bytes are back. Failing the restore for the time alone would
    keep the copy, and every `--restore` after would fail the same way.
    """
    try:
        set_mtime(path, mtime_ns)
    except OSError as error:
        write_stderr(
            f"Warning: {path} holds its original bytes, but its modification time could "
            f"not be set back ({error}). Delete the `__pycache__` entry for this module, "
            "or stale bytecode from the mutation could run\n"
        )


def put_back(path: Path, original: bytes, mtime_ns: int, *, warn: bool = True) -> None:
    """Write the original bytes back to `path`, then its modification time.

    Flushed to the disk, because the copy is deleted next: a power loss must not leave a
    truncated file with nothing to restore it from.

    `warn` is False only where nothing ran against the mutation: a time that cannot be set
    back then leaves no stale bytecode to warn of.
    """
    write_durably(path, original)
    if warn:
        set_mtime_or_warn(path, mtime_ns)
    else:
        with contextlib.suppress(OSError):
            set_mtime(path, mtime_ns)


def not_restored_message(path: Path, copy: Path, error: OSError) -> str:
    """Say that `path` could not be put back, where its original is, and the way out.

    Where the file's directory is gone the way out is `--discard`: `--restore` refuses a
    file that is missing, so it cannot be the retry.
    """
    if not path.parent.is_dir():
        return (
            f"could not put {path} back ({error}): its directory no longer exists. The "
            f"original is kept at {copy / COPY_ORIGINAL}. Once you no longer need it, run "
            f"this tool with {recovery_arguments(path, DISCARD_FLAG)} to delete the copy"
        )
    return (
        f"could not put {path} back ({error}), so it may still hold the mutation; the "
        f"original is kept at {copy}. Once the cause is fixed, run this tool with "
        f"{recovery_arguments(path, RESTORE_FLAG)}"
    )


def copy_not_removed_message(path: Path, copy: Path, error: OSError) -> str:
    """Say that `path` was put back but its copy is left over, and how to remove it."""
    return (
        f"{path} was put back, but its copy at {copy} could not be removed ({error}). "
        f"Once the cause is fixed, run this tool with {recovery_arguments(path, DISCARD_FLAG)}"
    )


def unexpected_failure_message(state_dir: Path | None, path: Path) -> str:
    """Say what an unexpected failure left behind, by asking whether `path` has a copy.

    The copy is saved before the file is written and deleted only once the file is back,
    so a copy means the file may still hold the mutation, and no copy means it does not.
    `state_dir` is None where the failure came before the state directory was known.
    Where the copies cannot be looked at, the message says so and gives `--restore`, which
    settles it either way.
    """
    try:
        copy = None if state_dir is None else copy_dir(state_dir, path)
        saved = None if copy is None else copy.is_dir()
    except OSError:
        saved = None
    if saved is None:
        return (
            f"the tool failed unexpectedly, and could not check whether {path} has a saved "
            f"copy. Run this tool with {recovery_arguments(path, RESTORE_FLAG)}: a refusal "
            "saying there is nothing to restore means the file was not left mutated"
        )
    if saved:
        return (
            f"the tool failed unexpectedly. {path} has a saved original at {copy}, so the "
            "file may still hold the mutation. Run this tool with "
            f"{recovery_arguments(path, RESTORE_FLAG)} to put it back"
        )
    return (
        f"the tool failed unexpectedly. No saved copy exists for {path}, so the file was "
        "not left mutated"
    )


def untrusted_copy_message(path: Path, copy: Path, reason: str) -> str:
    """Say that the copy of `path` cannot be used, and the way out that does not need it."""
    return (
        f"the copy at {copy} cannot be trusted ({reason}), so it was not written over "
        f"{path}, which may still hold the mutation. Undo the mutation by hand: replace "
        "the `--with` text with the `--anchor` text. Then run this tool with "
        f"{recovery_arguments(path, DISCARD_FLAG)}"
    )


def no_copy_message(state_dir: Path, path: Path, flag: str) -> str:
    """Say that `path` has no copy for the recovery `flag` asks for to act on."""
    return (
        f"{path} has no saved original under {state_dir}; nothing to "
        f"{flag.removeprefix('--')}"
    )


def read_copy(path: Path, copy: Path) -> tuple[bytes, bytes, int]:
    """Return the original bytes, mutated bytes and modification time in `path`'s copy.

    The original is checked against the hash saved beside it, so a copy a crash damaged
    is never written over the file. Neither fault clears on a retry, so the message names
    the way out by hand.
    """
    try:
        original = (copy / COPY_ORIGINAL).read_bytes()
        mutated = (copy / COPY_MUTATED).read_bytes()
        meta = json.loads((copy / COPY_META).read_text(encoding="utf-8"))
        mtime_ns = int(meta["mtime_ns"])
        expected = meta["original_sha256"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise NotRestored(
            untrusted_copy_message(path, copy, f"it cannot be read: {error}")
        ) from error
    if hashlib.sha256(original).hexdigest() != expected:
        raise NotRestored(
            untrusted_copy_message(path, copy, "the original does not match its saved hash")
        )
    return original, mutated, mtime_ns


def restore_from_copy(state_dir: Path, path: Path) -> str:
    """Put `path` back from its copy after a run that did not finish; return what was done.

    Restores only what this tool can have left: the mutation, or a proper prefix of the
    mutated or the original bytes, the empty file included. Opening a file to write
    truncates it before the bytes land, so a kill inside either write leaves such a
    prefix. Anything else was changed after the mutation, and writing the original over it
    would lose that change. A file that is missing is refused too: the tool never deletes
    the file, so somebody removed it, and writing it again would undo that.

    What is returned says which the file held: the mutation, an unfinished write, or the
    original already.
    """
    copy = copy_dir(state_dir, path)
    if not copy.is_dir():
        raise Refusal(no_copy_message(state_dir, path, RESTORE_FLAG))
    original, mutated, mtime_ns = read_copy(path, copy)
    try:
        try:
            current = path.read_bytes()
        except FileNotFoundError as error:
            raise Refusal(
                f"{path} no longer exists. The tool never deletes the file, so it was "
                "removed after the mutation, and nothing was restored. The original is "
                f"kept at {copy / COPY_ORIGINAL}. Once you no longer need it, run this tool "
                f"with {recovery_arguments(path, DISCARD_FLAG)} to delete the copy"
            ) from error
        if current == original:
            set_mtime_or_warn(path, mtime_ns)
            done = f"{path} already held the original; set its modification time back"
        elif current == mutated:
            put_back(path, original, mtime_ns)
            done = f"{path} still held the mutation; restored it from {copy}"
        # The original and the whole mutation were handled above, so only proper prefixes
        # of either reach here.
        elif mutated.startswith(current) or original.startswith(current):
            put_back(path, original, mtime_ns)
            done = f"{path} held an unfinished write; restored it from {copy}"
        else:
            raise Refusal(
                f"{path} changed after the mutation, so restoring would overwrite that "
                f"change; the original is kept at {copy}. Once the file is as you want it, "
                f"run this tool with {recovery_arguments(path, DISCARD_FLAG)} to remove "
                "the copy"
            )
    except OSError as error:
        raise NotRestored(not_restored_message(path, copy, error)) from error
    try:
        delete_copy(copy)
    except OSError as error:
        raise NotRestored(copy_not_removed_message(path, copy, error)) from error
    return f"{done} and deleted the copy"


def discard_copy(state_dir: Path, path: Path) -> str:
    """Delete the copy of `path` and leave the file as it is; return what was done."""
    copy = copy_dir(state_dir, path)
    if not copy.is_dir():
        raise Refusal(no_copy_message(state_dir, path, DISCARD_FLAG))
    try:
        delete_copy(copy)
    except OSError as error:
        raise NotRestored(
            f"could not delete the copy at {copy} ({error}); the copy is kept and {path} "
            "was left as it is. Once the cause is fixed, run this tool with "
            f"{recovery_arguments(path, DISCARD_FLAG)} again, or with "
            f"{recovery_arguments(path, RESTORE_FLAG)} if the file still holds the mutation"
        ) from error
    return f"deleted the copy at {copy}; {path} is as it was"


def refuse_unowned(path: Path, owner: int, euid: int) -> None:
    """Refuse a file whose owner is not the effective user, unless that user is root.

    The tool sets the file's modification time on the way in and out, and only the owner
    or root may set it. Refused before the baseline, so nothing runs or changes.
    """
    if euid != 0 and owner != euid:
        raise Refusal(
            f"{path} is owned by user {owner}, not by you (user {euid}); the tool must set "
            "the file's modification time, which only its owner can, so nothing was mutated"
        )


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


def capped_limit(wanted: int, hard: int) -> int:
    """Return `wanted`, or the hard limit where that is lower.

    Raising a limit above the hard limit fails in the child, which stops the test command
    starting at all; a sandbox may already hold the tool under a lower one.
    """
    if hard == resource.RLIM_INFINITY or wanted <= hard:
        return wanted
    return hard


def set_capped_limit(kind: int, wanted: int) -> None:
    """Set both limits of `kind` to `wanted`, capped by the current hard limit."""
    limit = capped_limit(wanted, resource.getrlimit(kind)[1])
    resource.setrlimit(kind, (limit, limit))


def bound_child() -> None:
    """Cap the child's address space and CPU time, so a runaway mutation cannot take the
    machine, nor spin for ever once a kill the tool cannot catch has orphaned it.

    Mutating this away reports MISSED rather than CAUGHT, and the test is still worth
    keeping. A mutation run is itself capped, so its child inherits the same limit and a
    grandchild reports it either way — the effect is unobservable from inside an already
    capped process. Run standalone the test does catch removal, and the cap was verified
    directly: a child asking for 3 GiB raises MemoryError instead of taking the host.
    """
    set_capped_limit(resource.RLIMIT_AS, MEMORY_LIMIT_BYTES)
    set_capped_limit(resource.RLIMIT_CPU, CPU_LIMIT_SECONDS)


def stop_group(process: subprocess.Popen) -> None:
    """SIGKILL the child's whole process group, unless the child has already been reaped.

    Decided by `returncode` rather than by probing the PID: once the child is reaped its
    PID, and so its group ID, may belong to an unrelated process. Until then the group ID
    cannot be reused, because the unreaped child still holds it.

    macOS answers EPERM, not success, for a group that holds only exited, unreaped
    processes, which is the group after any suite that left nothing behind. A group with a
    live process in it is still stopped there.
    """
    if process.returncode is None:
        with contextlib.suppress(PermissionError, ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)


def child_has_exited(process: subprocess.Popen) -> bool:
    """Return whether the child has exited, leaving it unreaped where the platform can.

    Unreaped, the child still holds its process group ID, so `stop_group` can then stop
    what the child left in its group. Python 3.12 on macOS has no `os.waitid`; there the
    child is reaped here, and `stop_group` then leaves its group alone.
    """
    waitid = getattr(os, "waitid", None)
    if waitid is None:
        return process.poll() is not None
    return waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None


class OutputTail:
    """The end of one stream of the test command's output, at most `limit` bytes of it."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.chunks: collections.deque[bytes] = collections.deque()
        self.size = 0
        self.dropped = False

    def add(self, data: bytes) -> None:
        """Take in `data`, dropping the oldest chunks no longer inside the last `limit` bytes."""
        self.chunks.append(data)
        self.size += len(data)
        while self.size - len(self.chunks[0]) >= self.limit:
            self.size -= len(self.chunks.popleft())
            self.dropped = True

    def text(self) -> str:
        """Return what was kept as text, under a note where the start was dropped.

        Bytes that are not UTF-8 are replaced, not refused: they must still give a verdict.
        Where the start was dropped, the note and the kept bytes together stay within
        `limit`, and the kept bytes start at a whole line: the remains of a line cut in two
        could otherwise start with text the verdict takes for unittest's own.
        """
        data = b"".join(self.chunks)
        if not self.dropped and len(data) <= self.limit:
            return data.decode("utf-8", "replace")
        data = data[len(data) - self.limit + len(DROPPED_HEAD_NOTE) :]
        data = data[data.find(b"\n") + 1 :]
        return DROPPED_HEAD_NOTE + data.decode("utf-8", "replace")


def read_until_exit(process: subprocess.Popen, timeout: float) -> tuple[bool, str, str]:
    """Read the child's two pipes until it exits or `timeout` passes; then stop its group.

    Returns whether it timed out, and the end of what it wrote to stdout and to stderr.
    The child is left for the caller to reap.

    One thread, reading whichever pipe has data, and holding only the end of each stream.
    The loop ends on the child's exit, not on end-of-file: a process the child left behind
    can hold a pipe open long after, and waiting for it would report a finished suite as
    timed out, or hold the tool, and the file mutated, for as long as that process lives.
    Once the child has exited or the deadline has passed, its process group is stopped,
    before the child is reaped and while the group ID is still its own. Reading then goes
    on until end-of-file, and no longer than `DRAIN_GRACE_SECONDS`.
    """
    tails = {
        process.stdout.fileno(): OutputTail(OUTPUT_CAPTURE_BYTES),
        process.stderr.fileno(): OutputTail(OUTPUT_CAPTURE_BYTES),
    }
    deadline = time.monotonic() + timeout
    timed_out = False
    # Set once the child has exited or been stopped: when to give up on end-of-file.
    drain_until = None
    with selectors.DefaultSelector() as selector:
        for descriptor in tails:
            selector.register(descriptor, selectors.EVENT_READ)
        while True:
            now = time.monotonic()
            if drain_until is None:
                exited = child_has_exited(process)
                # Only where it has not exited: a suite that finished as the deadline fell
                # has a result.
                timed_out = not exited and now >= deadline
                if exited or timed_out:
                    stop_group(process)
                    drain_until = now + DRAIN_GRACE_SECONDS
            if drain_until is None:
                wait = min(EXIT_POLL_SECONDS, deadline - now)
            elif selector.get_map() and now < drain_until:
                wait = drain_until - now
            else:
                break
            if not selector.get_map():
                # Both pipes are closed and the child runs on; a selector with nothing
                # registered does not wait on every platform.
                time.sleep(wait)
                continue
            for key, _ in selector.select(wait):
                data = os.read(key.fd, READ_CHUNK_BYTES)
                if data:
                    tails[key.fd].add(data)
                else:
                    selector.unregister(key.fd)
    stdout, stderr = (tail.text() for tail in tails.values())
    return timed_out, stdout, stderr


def run_tests(
    command: tuple[str, ...],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    *,
    started: Callable[[subprocess.Popen], None] | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> tuple[int | None, str, str]:
    """Run the suite, returning its exit code (None on a timeout), its stdout and its stderr.

    The two streams come back apart, because the verdict reads stderr alone: unittest
    writes its whole result block there, and what a test prints to stdout must not be
    read as part of it. Each is the end of the stream, at most `OUTPUT_CAPTURE_BYTES`,
    under `DROPPED_HEAD_NOTE` where its start was dropped. On a timeout, stderr ends with
    a line saying so, after what the suite wrote before it was stopped.

    None rather than a number marks the timeout, since every negative number is already
    the code of a child killed by that signal.

    Bounded in time, in the memory the suite may take and in the output the tool holds,
    because the mutation being tested is by definition a deliberate breakage: disabling a
    loop guard is a normal thing to try, and the result is a suite that never returns, or
    never stops printing. Unbounded, either ends as an out-of-memory kill — which is a
    SIGKILL, the one signal the restore cannot catch, so the run that most needs the
    source put back is the one that leaves it mutated.

    The suite's stdin is at end-of-file: a mutated path that reaches `input()` must fail
    at once, not wait out the timeout on the tool's own stdin.

    `started` receives the child once it exists, so a signal handler can stop it. However
    this exits, the child's process group is stopped: an interrupt must not leave the
    suite running in a session of its own, and a suite that has finished must not leave a
    process running the mutated code.

    `extra_env` adds variables to the child's environment; it cannot override the ones
    this function sets itself.

    Raises `CommandNotStarted` where the child cannot be started, its limits included;
    any error after that propagates unchanged.
    """
    guard_against_recursion(command)
    # Its own session, so a timeout can kill the whole group: `uv run` spawns the
    # interpreter rather than exec'ing it, and SIGKILL to `uv` alone orphans the suite.
    # preexec_fn is unsafe only alongside threads, and this process starts none.
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            preexec_fn=bound_child,  # noqa: PLW1509
            start_new_session=True,
            # Colour codes on the `FAIL:` line would hide a real catch from
            # RE_FAILING_TEST, and Python 3.14 colours it where FORCE_COLOR is set.
            env=os.environ
            | dict(extra_env or {})
            | {
                RECURSION_FLAG: json.dumps(list(command)),
                "PYTHON_COLORS": "0",
                "NO_COLOR": "1",
            },
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise CommandNotStarted(error) from error
    try:
        if started is not None:
            started(process)
        timed_out, stdout, stderr = read_until_exit(process, timeout)
        # After its group was stopped, so the group ID was the child's own until here.
        code = process.wait()
    finally:
        stop_group(process)
        process.stdout.close()
        process.stderr.close()
    if timed_out:
        return None, stdout, f"{stderr}\ntimed out after {timeout:g}s without finishing\n"
    return code, stdout, stderr


def killed_by_sigkill(code: int) -> bool:
    """Return whether `code` is a kill by SIGKILL, seen directly or through a wrapper.

    A wrapper such as `uv run` or `sh -c` exits 128 plus the signal's number where the
    process it ran was killed.
    """
    return code in (-signal.SIGKILL, WRAPPED_SIGKILL_EXIT)


def summary_counts(stderr: str) -> tuple[int, int] | None:
    """Return how many tests unittest ran and skipped, or None where it printed no summary.

    Read from the last `Ran N tests` line and the result line after it: a test can write
    such a line of its own to stderr, and unittest's comes after everything a test wrote.
    """
    summaries = list(RE_RAN.finditer(stderr))
    if not summaries:
        return None
    skipped = RE_SKIPPED.search(stderr, summaries[-1].end())
    return int(summaries[-1].group(1)), int(skipped.group(1)) if skipped else 0


def check_baseline(
    command: tuple[str, ...],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    *,
    started: Callable[[subprocess.Popen], None] | None = None,
) -> tuple[int, int]:
    """Run the command once on the unmutated source, refusing where it does not pass.

    Returns how many tests it ran and how many of those it skipped, for the mutated run
    to be compared with.

    `started` receives the child, as `run_tests` gives it, so a signal handler can stop it.

    A suite that already fails reports CAUGHT for a check no test covers, and one that
    runs nothing, or skips everything it runs, reports MISSED for a check that is covered,
    so none of them can be judged against a mutation.

    Where the command failed, was killed by `SIGKILL`, or printed no `Ran N tests` line,
    the end of its output goes to stderr first: the refusal says that it failed, and only
    the output says why.
    """
    try:
        code, stdout, stderr = run_tests(command, timeout, started=started)
    except CommandNotStarted as error:
        raise Refusal(
            f"the test command could not be started ({error}); nothing was mutated. Check "
            "the command: its program must exist and run from this directory"
        ) from error
    if code is None:
        raise Refusal(
            f"the test command did not finish within {timeout:g} seconds on the unmutated "
            "file; nothing was mutated. Narrow it to the tests that cover the check"
        )
    # Before the summary line is looked for: a suite killed mid-run has not printed one.
    if killed_by_sigkill(code):
        show_tail(stdout, stderr)
        raise Refusal(
            f"the test command {how_it_ended(code)} on the unmutated file; nothing was "
            f"mutated. The tool's cap of {CPU_LIMIT_SECONDS} seconds of CPU time is the "
            "likely cause. Narrow it to the tests that cover the check"
        )
    counts = summary_counts(stderr)
    if counts is None:
        show_tail(stdout, stderr)
        raise Refusal(
            "the test command printed no `Ran N tests` line on stderr; nothing was mutated. "
            "The tool reads `python -m unittest` output only, which unittest writes to "
            "stderr, so run the tests with it and leave its stderr where it is"
        )
    ran, skipped = counts
    # Before the exit code: Python 3.12 and newer exit 5 when no tests ran.
    if ran == 0:
        raise Refusal(
            "the test command ran 0 tests; nothing was mutated. Fix the command so that it "
            "selects tests that cover the check"
        )
    if code != 0:
        show_tail(stdout, stderr)
        message = (
            f"the test command {how_it_ended(code)} on the unmutated file, so it fails "
            "without the mutation; nothing was mutated. Narrow it to tests that pass"
        )
        # Only for an exit code: under the address-space cap Python raises MemoryError,
        # which fails tests, and never ends the suite by a signal.
        if code > 0:
            message += (
                ". Where the tests pass when run by hand, the tool's "
                f"{MEMORY_LIMIT_BYTES // 2**30} GiB cap on address space is the likely cause"
            )
        raise Refusal(message)
    # At least, not exactly: a skip raised for a whole class or module counts no test run.
    if skipped >= ran:
        raise Refusal(
            f"every test the command ran was skipped ({skipped} skipped, {ran} run), so "
            "nothing ran that could catch a mutation; nothing was mutated. Fix the command "
            "so that it selects tests that run"
        )
    return ran, skipped


def show_tail(stdout: str, stderr: str) -> None:
    """Print the end of the test command's output to stderr, under a header saying so.

    Its stdout, then its stderr: at most the last `OUTPUT_TAIL_LINES` lines of the two
    together, and at most `OUTPUT_TAIL_BYTES` of them. Where there is no output, the
    header says that instead, so the reader is not sent to read an empty block.
    """
    tail = (stdout + stderr).splitlines()[-OUTPUT_TAIL_LINES:]
    if not tail:
        print_stderr("--- the test command printed no output ---")
        return
    data = "\n".join(tail).encode("utf-8")
    text = data[-OUTPUT_TAIL_BYTES:].decode("utf-8", "replace")
    print_stderr("--- the end of the test command's output ---")
    print_stderr(text)


def how_it_ended(code: int | None) -> str:
    """Say how the test command ended: timed out, killed by a named signal, or its code."""
    if code is None:
        return "timed out"
    if code < 0:
        with contextlib.suppress(ValueError):
            return f"was killed by {signal.Signals(-code).name}"
    if code == WRAPPED_SIGKILL_EXIT:
        return (
            f"exited {code}, which is how a wrapper such as `uv run` or `sh -c` reports "
            "that the process it ran was killed by SIGKILL,"
        )
    return f"exited {code}"


def report(code: int | None, stdout: str, stderr: str, baseline: tuple[int, int]) -> int:
    """Print the verdict and return the exit code the caller should use.

    The verdict reads the suite's stderr alone, where unittest writes its result block;
    its stdout is only shown. `baseline` is how many tests the unmutated run ran and
    skipped.

    A timed-out run (`code` None) is UNKNOWN whatever it printed before it was stopped: a
    failure it had already named was not the run's result. A run that passed is MISSED
    only where it ran as many tests as the unmutated run and skipped no more: a test the
    mutation kept from running, or made skip itself, did not test the mutation. INVALID
    and UNKNOWN show the end of the output on stderr, since what to do next depends on it;
    the verdict line stays the only thing on stdout.
    """
    if code is None:
        print_stdout(
            f"{VERDICT_UNKNOWN}  the test command timed out, so it proves nothing either "
            "way; read its output"
        )
        show_tail(stdout, stderr)
        return EXIT_NOT_CAUGHT
    if RE_COLLECTION_ERROR.search(stderr):
        print_stdout(
            f"{VERDICT_INVALID}  the mutated source does not import; the mutation is not a check"
        )
        show_tail(stdout, stderr)
        return EXIT_NOT_CAUGHT
    counts = summary_counts(stderr)
    if counts is None:
        # No `Ran N tests` line: the command was not a unittest run that finished, so a
        # pass proves nothing was tested and a failure proves nothing was caught.
        print_stdout(
            f"{VERDICT_UNKNOWN}  the test command {how_it_ended(code)} with no `Ran N tests` "
            "line, so it did not run `python -m unittest` to the end; read its output"
        )
        show_tail(stdout, stderr)
        return EXIT_NOT_CAUGHT
    if code == 0:
        ran, skipped = counts
        if ran < baseline[0] or skipped > baseline[1]:
            print_stdout(
                f"{VERDICT_UNKNOWN}  every test passed, but the counts differ: the mutated "
                f"run ran {ran} and skipped {skipped}, where the unmutated run ran "
                f"{baseline[0]} and skipped {baseline[1]}. A test that did not run did not "
                "test the mutation; read its output"
            )
            show_tail(stdout, stderr)
            return EXIT_NOT_CAUGHT
        print_stdout(
            f"{VERDICT_MISSED}   every test passed without the check, so no test covers it"
        )
        return EXIT_NOT_CAUGHT
    caught = RE_FAILING_TEST.findall(stderr)
    if not caught:
        # The suite failed without naming a case: it was killed or it crashed. Calling
        # that CAUGHT would report the check as covered on the strength of a timeout.
        print_stdout(
            f"{VERDICT_UNKNOWN}  the test command {how_it_ended(code)} but named no failing "
            "test; read its output"
        )
        show_tail(stdout, stderr)
        return EXIT_NOT_CAUGHT
    print_stdout(f"{VERDICT_CAUGHT}   {len(caught)} failing test(s)")
    for name in caught:
        print_stdout(f"         {name}")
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


def install_handlers(
    handler: Callable[[int, FrameType | None], None], previous: dict[int, SignalHandler]
) -> None:
    """Install `handler` for each restore signal, recording what it replaced in `previous`.

    A signal inherited as ignored keeps being ignored: `nohup` asked for a run that
    outlives the terminal, and a handler would end it.
    """
    for number in RESTORE_SIGNALS:
        if signal.getsignal(number) is not signal.SIG_IGN:
            previous[number] = signal.signal(number, handler)


def handler_or_default(handler: SignalHandler) -> SignalHandler:
    """Return `handler`, or SIG_DFL in place of None.

    `signal.getsignal` reports a handler installed from outside Python as None, and
    `signal.signal` will not reinstall None.
    """
    return signal.SIG_DFL if handler is None else handler


def reinstate_handlers(previous: dict[int, SignalHandler]) -> None:
    """Put back the handlers `install_handlers` replaced."""
    for number, handler in previous.items():
        signal.signal(number, handler_or_default(handler))


def write_stderr(text: str) -> None:
    """Write `text` to stderr unbuffered, ignoring failure.

    Safe inside a signal handler: `print` goes through stderr's buffered writer, which
    raises RuntimeError where the signal interrupted a write already inside it.
    """
    with contextlib.suppress(OSError):
        os.write(2, text.encode("utf-8", "backslashreplace"))


def restore_and_delete_copy(
    path: Path, original: bytes, mtime_ns: int, copy: Path, *, warn: bool = True
) -> None:
    """Put the file back, then delete its copy; where the write fails, the copy stays.

    Raises `NotRestored` saying which step failed: a failed write leaves the file perhaps
    still mutated, while a failed delete leaves only the copy over a restored file. `warn`
    is passed to `put_back`.
    """
    try:
        put_back(path, original, mtime_ns, warn=warn)
    except OSError as error:
        raise NotRestored(not_restored_message(path, copy, error)) from error
    try:
        delete_copy(copy)
    except OSError as error:
        raise NotRestored(copy_not_removed_message(path, copy, error)) from error


def lock_holder(descriptor: int) -> int | None:
    """Return the process ID the lock file records, or None where it records none."""
    try:
        return int(os.pread(descriptor, LOCK_HOLDER_BYTES, 0))
    except (OSError, ValueError):
        return None


def run_in_progress_message(lock: Path, holder: int | None) -> str:
    """Say that another run holds the run lock, which process it is, and what to do."""
    if holder is None:
        which = f"it holds {lock}, and has not yet recorded its process ID there"
        stop = "run this again to read its process ID"
    else:
        which = f"process {holder}, which holds {lock}"
        stop = (
            f"stop it with `kill {holder}`, never `kill -9`, which would leave the file "
            "mutated"
        )
    return (
        f"another run of this tool is in progress ({which}), so nothing was changed. That "
        f"run puts the file back itself: wait for it to exit, or {stop}. Only one run "
        "happens at a time, because while one file holds a mutation every other run's "
        "baseline and verdict would test it"
    )


@contextlib.contextmanager
def run_lock(state_dir: Path) -> Iterator[None]:
    """Hold the state directory's run lock, refusing where another run holds it.

    The holder's process ID is written to the lock file once the lock is taken, so the
    refusal another run gets can name it.
    """
    lock = state_dir / LOCK_FILE_NAME
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as error:
        raise Refusal(cannot_save_message(state_dir, error)) from error
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Refusal(run_in_progress_message(lock, lock_holder(descriptor))) from error
        except OSError as error:
            raise Refusal(
                f"cannot lock {lock} ({error}): the state directory's file system cannot "
                "take a lock, so nothing was mutated. Set `XDG_STATE_HOME` to a directory "
                "on a file system that can"
            ) from error
        # Best effort: the lock is held either way, and a refusal says so where no ID is.
        with contextlib.suppress(OSError):
            os.ftruncate(descriptor, 0)
            os.pwrite(descriptor, str(os.getpid()).encode("ascii"), 0)
        yield
    finally:
        os.close(descriptor)


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Hold a lock on the file to mutate itself, refusing where it cannot be written.

    The file is locked with `flock` from before the baseline until the file is back and
    its copy deleted, so a second run sees a live one and not a dead one's leftovers.

    Opened for reading and writing, which is also how a file the user cannot write is
    found before the baseline runs and before a copy is saved. The descriptor is not
    inheritable, so the test command never holds the lock.

    Where the file system cannot lock at all, the run is refused: the lock is how a live
    run is told from one that did not finish.
    """
    try:
        descriptor = os.open(path, os.O_RDWR)
    except OSError as error:
        raise Refusal(
            f"{path} cannot be written ({error}), so it cannot be mutated; nothing was "
            "mutated and the test command was not run"
        ) from error
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Refusal(
                f"another run of this tool is mutating {path} in this work tree; nothing was "
                "changed. That run puts the file back itself: wait for it to exit, then run "
                "this one again"
            ) from error
        except OSError as error:
            if error.errno in (errno.ENOLCK, errno.EOPNOTSUPP):
                raise Refusal(
                    f"this file system cannot lock {path}, and the tool needs the lock to "
                    "tell a live run from one that did not finish; nothing was mutated and "
                    "the test command was not run"
                ) from error
            raise Refusal(
                f"cannot lock {path} ({error}); nothing was mutated and the test "
                "command was not run"
            ) from error
        yield
    finally:
        os.close(descriptor)


def mutate(
    path: Path,
    anchor: str,
    replacement: str,
    command: tuple[str, ...],
    state_dir: Path,
) -> int:
    """Mutate, test, restore, report. The source is restored however this exits.

    A copy that exists, for any file, is refused before the file is read: after a kill
    this file may hold the mutation, so the anchor lookup or the baseline would otherwise
    refuse for the wrong reason and never say how to recover. Raises `NotRestored` where
    putting the file back fails.

    Holds the state directory's run lock throughout, so a second run is refused rather
    than tested against this one's mutation. Inside it, and before the baseline, come
    the refusals that need nothing run: a copy that exists, an anchor that does not match
    once, a file the user does not own, and a file that cannot be written or that another
    run holds locked.
    """
    with run_lock(state_dir):
        refuse_existing_copy(state_dir, path)
        original, mutated, mtime_ns = plan_mutation(path, anchor, replacement)
        refuse_unowned(path, path.stat().st_uid, os.geteuid())
        with file_lock(path):
            return mutate_locked(path, original, mutated, mtime_ns, command, state_dir)


def mutate_locked(
    path: Path,
    original: bytes,
    mutated: bytes,
    mtime_ns: int,
    command: tuple[str, ...],
    state_dir: Path,
) -> int:
    """Run the baseline, write `mutated`, run the tests and put `original` back.

    The body of `mutate`, run while the run lock and the lock on the file are held.
    """
    suite: list[subprocess.Popen] = []
    # The copy, once saved; until then a signal has nothing to put back.
    saved: list[Path] = []
    previous: dict[int, SignalHandler] = {}

    def restore_and_resume(number: int, _frame: FrameType | None) -> None:
        """Stop the suite, put the file back, then let the signal do what it would have."""
        try:
            for process in suite:
                stop_group(process)
            if saved:
                restore_and_delete_copy(path, original, mtime_ns, saved[0])
        except NotRestored as failure:
            write_stderr(f"Error: {failure}\n")
        finally:
            # Whatever failed above, the process must still die by the signal.
            reinstate_handlers(previous)
            # Set even where installing this handler had not yet been recorded, so
            # re-raising cannot call this handler again.
            signal.signal(number, handler_or_default(previous.get(number)))
            signal.raise_signal(number)

    # Installed before the baseline, so a signal during either run stops the suite, and
    # long before the write, so the file can be put back from the moment it changes.
    install_handlers(restore_and_resume, previous)
    try:
        baseline = check_baseline(command, started=suite.append)
        try:
            unchanged = path.read_bytes() == original
        except FileNotFoundError:
            unchanged = False
        if not unchanged:
            raise Refusal(
                f"{path} changed or was deleted while the baseline ran; nothing was mutated"
            )
        copy = save_copy(state_dir, path, original, mutated, mtime_ns)
        saved.append(copy)
        # Whether the test command may have run against the mutation: not until the
        # mutation is written.
        tested = False
        try:
            print_stderr(f"original saved to {copy}")
            path.write_bytes(mutated)
            tested = True
            # Inside the `try`, so a failure to set the time still puts the file back.
            try:
                set_mtime(path, mtime_ns + MUTATED_MTIME_OFFSET_NS)
            except OSError as error:
                tested = False
                raise Refusal(
                    f"cannot set the modification time of {path} ({error}), which the tool "
                    "needs to keep stale bytecode from running; the file was put back and "
                    "nothing was tested"
                ) from error
            # Bytecode compiled from the mutation is not written, so no later run can find
            # it; the restored modification time covers a cache written all the same.
            try:
                code, stdout, stderr = run_tests(
                    command, started=suite.append, extra_env={"PYTHONDONTWRITEBYTECODE": "1"}
                )
            except CommandNotStarted as error:
                # A refusal, as at the baseline; the `finally` below puts the file back.
                raise Refusal(
                    f"the test command could not be started on the mutated file ({error}); "
                    "the file was put back and nothing was tested. Run this again"
                ) from error
        finally:
            # The file first, the handlers after. Restoring the handlers first opens a
            # window where the source is still mutated and a SIGTERM would take the
            # default action; this way a signal arriving mid-restore is caught by
            # `restore_and_resume`, which writes the same bytes again and tolerates the
            # copy being gone. Before the write, this puts back what is already there.
            restore_and_delete_copy(path, original, mtime_ns, copy, warn=tested)
    finally:
        reinstate_handlers(previous)
    return report(code, stdout, stderr, baseline)


def recover(state_dir: Path, path: Path, flag: str) -> str:
    """Restore or discard the copy of `path`, as `flag` says; return what was done.

    The run lock is taken, not only tested, and held for the whole of the recovery: a
    recovery under a live run puts the file back while that run's tests are running, and a
    run starting mid-recovery reads a file half put back. While a run holds the lock, the
    only copy there can be is that run's own, so refusing loses nothing. Only the run lock:
    the file may be missing, so it cannot be locked.

    Where the state directory does not exist, no run ever started under it, and there is
    no lock to take and nothing to make.
    """
    if not state_dir.is_dir():
        raise Refusal(no_copy_message(state_dir, path, flag))
    with run_lock(state_dir):
        if flag == RESTORE_FLAG:
            return restore_from_copy(state_dir, path)
        return discard_copy(state_dir, path)


def refuse_flags_beside_recovery(args: argparse.Namespace) -> None:
    """Refuse `--restore` or `--discard` beside each other or a mutation's flags."""
    if args.restore and args.discard:
        raise Refusal(f"{RESTORE_FLAG} and {DISCARD_FLAG} cannot be combined; give one")
    flag = RESTORE_FLAG if args.restore else DISCARD_FLAG
    if args.anchor is not None or args.replacement is not None or args.test_command:
        raise Refusal(f"{flag} takes --file alone; drop --anchor, --with and the test command")


def main(argv: list[str]) -> int:
    """Parse arguments and run one mutation, or recover from a run that did not finish."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", required=True, type=Path, help="source file to mutate")
    parser.add_argument(
        "--anchor", help="exact text to replace; must match once, indentation included"
    )
    parser.add_argument("--with", dest="replacement", help="text to put in the anchor's place")
    parser.add_argument(
        RESTORE_FLAG,
        action="store_true",
        help="put the file back from the copy a run that did not finish left behind",
    )
    parser.add_argument(
        DISCARD_FLAG,
        action="store_true",
        help="delete the copy a run that did not finish left behind, and keep the file",
    )
    # REMAINDER rather than nargs="+", so a command carrying its own flags — which most
    # test runners do — is passed through instead of being parsed as this script's.
    parser.add_argument(
        "test_command",
        nargs=argparse.REMAINDER,
        help="the `python -m unittest` command to run, last and after a `--`",
    )
    args = parser.parse_args(argv)
    # Known only once it is found, which can itself fail.
    state_dir = None
    try:
        state_dir = default_state_dir()
        if args.restore or args.discard:
            refuse_flags_beside_recovery(args)
            flag = RESTORE_FLAG if args.restore else DISCARD_FLAG
            print_stdout(recover(state_dir, args.file, flag))
            return 0
        if args.anchor is None:
            raise Refusal(
                "--anchor is missing; give the exact text to replace, or "
                f"{RESTORE_FLAG} or {DISCARD_FLAG} to recover a file"
            )
        if args.replacement is None:
            raise Refusal("--with is missing; give the text to put in the anchor's place")
        return mutate(
            args.file,
            args.anchor,
            args.replacement,
            resolve_command(args.test_command),
            state_dir,
        )
    except Refusal as refusal:
        print_stderr(f"Error: {refusal}")
        return EXIT_REFUSED
    except NotRestored as failure:
        print_stderr(f"Error: {failure}")
        return EXIT_NOT_RESTORED
    # Exit 1 means a verdict, so any other failure exits 3, saying what it left behind.
    except Exception:  # noqa: BLE001
        print_stderr(traceback.format_exc().rstrip("\n"))
        print_stderr(f"Error: {unexpected_failure_message(state_dir, args.file)}")
        return EXIT_NOT_RESTORED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
