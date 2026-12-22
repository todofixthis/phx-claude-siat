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
whether the file may still hold the mutation or only the ref is left over, and what to
run. That mapping lets a sequence of mutations be scripted and checked by exit code rather
than read by eye. A signal the tool catches exits 128 plus the signal's number, with the
file back.

Doing this by hand is four shell lines that must not be got wrong: a mutated file left
behind is the input to whatever runs next, and that is usually a commit. So the tool needs
Git, and works only on a file that Git tracks, in a repository with a commit, and that
Git can put back byte for byte. Before it writes, it commits a snapshot of that one file,
as it is on disk, and points a ref under `refs/mutation-testing/`, named for the work
tree, at it. The snapshot changes nothing in the work tree and does not touch the index,
and the tool keeps no state of its own. It puts the file back from memory on a return, an
exception, `SIGINT`, `SIGTERM` and `SIGHUP`, then deletes the ref.

One run happens at a time in each work tree: while the ref exists, the tool refuses.
Where the run that made the ref is still going, the refusal says to wait. That run puts
the file back itself, so wait for it, or stop it with `kill` and never `kill -9`.

After a kill the tool cannot catch, such as `SIGKILL` or an out-of-memory kill, the file
may still hold the mutation, and the ref stays. The tool prints three commands as soon as
it holds the ref, and the next run's refusal prints them again:

    git --literal-pathspecs --no-pager -C <top> diff <ref> -- <path>
    git --literal-pathspecs -C <top> restore --source=<ref> --worktree -- <path>
    git -C <top> update-ref -d <ref>

The first shows what the restore will undo, the second puts the file back from the
snapshot and leaves the index alone, and the third frees the work tree for the next run.
Never put the file back from the index instead: that discards an unstaged check.

Imports nothing beyond the standard library, so it runs with no install step. The test
command must be a `python -m unittest` run: the verdicts read its output alone.
"""

import argparse
import collections
import contextlib
import dataclasses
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
# Never a verdict: the file may still hold the mutation, and the ref is kept.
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

# Said where the test command ended as the CPU cap ends it: a guess, since the
# out-of-memory killer's SIGKILL looks the same. The baseline refusal says it outright;
# the verdict line, which may follow a kill seconds into the run, only where it took minutes.
CPU_CAP_CAUSE = f"the tool's cap of {CPU_LIMIT_SECONDS} seconds of CPU time is the likely cause"
CPU_CAP_POSSIBLE_CAUSE = (
    f"where the run took minutes, the tool's cap of {CPU_LIMIT_SECONDS} seconds of CPU time "
    "is a possible cause"
)

# What the probe runs under the tool's own interpreter: nothing, so only the set-up can fail.
PROBE_SCRIPT = "pass"

# Generous for an interpreter start; a probe that takes longer is killed and counts as failed.
PROBE_TIMEOUT_SECONDS = 30.0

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

# The same for a child killed by SIGXCPU.
WRAPPED_SIGXCPU_EXIT = 128 + signal.SIGXCPU

# How much of the test command's output UNKNOWN and INVALID show: the end is where a
# crash, an import error or the timeout says what happened. Bounded in bytes too, so one
# enormous line cannot flood the reader.
OUTPUT_TAIL_LINES = 40
OUTPUT_TAIL_BYTES = 8192

# Set in the child's environment to the command it is running, as JSON; seeing the same
# command again means a nested run of the suite already in progress, which would spawn
# itself without end.
RECURSION_FLAG = "MUTATE_IN_PROGRESS"

# The signals the tool catches. Each stops the test command, puts the file back and
# releases the ref, and the tool then exits 128 plus the signal's number.
CAUGHT_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

# Printed above the recovery commands as soon as the run holds the ref.
KILLED_RUN_NOTE = (
    "If this run is killed, check that no run of this tool is still going, then put the "
    "file back with:"
)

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

# Printed once per run, before the baseline, where the system rejects the memory cap.
MEMORY_CAP_REJECTED_NOTE = (
    "this system does not accept a cap on address space, so the test command runs without one"
)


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
    return (
        "git is not installed, and the tool relies on Git to put the file back after a "
        f"kill; {NOTHING_DONE}"
    )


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


def relative_to_top(resolved: Path, top: Path) -> str:
    """Return the POSIX path of `resolved` from `top`, refusing where it is not under `top`.

    Git can report a top that does not hold the path: `core.worktree` aimed elsewhere, or
    on a file system that ignores case, a path spelled in another case than on disk.
    """
    try:
        return resolved.relative_to(top).as_posix()
    except ValueError as error:
        raise Refusal(
            f"{resolved} is not under the work tree Git reports, {top}; give the path as "
            f"it is spelled on disk; {NOTHING_DONE}"
        ) from error


def refuse_leftover_ref(resolved: Path) -> None:
    """Refuse with the existing-ref message where the work tree that would hold `resolved`
    has its ref; return where it has none, or where no work tree holds it.

    `resolved` is not a file, so the work tree is found from the nearest directory above
    it that still exists.
    """
    directory = resolved.parent
    while not directory.is_dir():
        directory = directory.parent
    top_result = git(directory, "rev-parse", "--show-toplevel")
    if top_result.returncode != 0:
        return
    top = Path(os.fsdecode(top_result.stdout.rstrip(b"\n"))).resolve()
    relative = relative_to_top(resolved, top)
    refuse_existing_ref(Tracked(path=resolved, top=top, relative=relative, ref=ref_name(top)))


def locate(path: Path) -> Tracked:
    """Find the work tree holding `path`, and refuse unless Git can restore the file exactly.

    Refuses a path that is not a file, a file outside a work tree, a repository with no
    commit, a file Git does not track, and a file whose index entry carries the
    assume-unchanged or skip-worktree bit, since Git would not put those back.

    A path that is not a file is refused with the existing-ref message where its work
    tree's ref exists: a file deleted after a kill is brought back by the same commands.
    """
    resolved = path.resolve()
    if not resolved.is_file():
        refuse_leftover_ref(resolved)
        raise Refusal(f"{path} is not a file")
    top_result = git(resolved.parent, "rev-parse", "--show-toplevel")
    if top_result.returncode != 0:
        reason = top_result.stderr.decode("utf-8", "replace").strip()
        raise Refusal(f"{path} is not inside a Git work tree ({reason}); {NOTHING_DONE}")
    top = Path(os.fsdecode(top_result.stdout.rstrip(b"\n"))).resolve()
    if git(top, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        raise Refusal(f"the repository at {top} has no commit yet; {NOTHING_DONE}")
    relative = relative_to_top(resolved, top)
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
        if listing.returncode != 0:
            reason = listing.stderr.decode("utf-8", "replace").strip()
            raise Refusal(
                f"git ls-files failed, so the mode of {tracked.path} is not known: {reason}; "
                f"{NOTHING_DONE}"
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
            # The command's own name, which an option such as `--literal-pathspecs` precedes.
            name = next(word for word in arguments if not word.startswith("-"))
            reason = result.stderr.decode("utf-8", "replace").strip()
            raise Refusal(f"git {name} failed: {reason}; {NOTHING_DONE}")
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
    if result.returncode != 0:
        reason = result.stderr.decode("utf-8", "replace").strip()
        raise Refusal(
            f"Git cannot restore {tracked.path}: git cat-file failed: {reason}; "
            f"{NOTHING_DONE}"
        )
    if result.stdout != original:
        raise Refusal(
            f"Git cannot restore {tracked.path} byte for byte: what it would write back "
            f"differs from the file. Mixed line endings under `core.autocrlf`, or a "
            f"`filter` or `ident` attribute, are the usual causes; {NOTHING_DONE}"
        )


def recovery_commands(top: Path, ref: str, relative: str) -> str:
    """Return the three commands that undo a run that did not finish, one per line.

    In order: show what the restore will undo, put the file back from the snapshot, delete
    the ref. Each is indented four spaces and quoted for a shell, since the reader pastes
    them, and `-C` makes them work from any directory. The two that take the path take it
    literally: as a pattern, `m[1].py` also matches `m1.py`, which the restore would
    delete, since the snapshot holds only the one file.
    """
    directory = shlex.quote(str(top))
    name = shlex.quote(relative)
    return "\n".join(
        f"    {command}"
        for command in (
            # Without `--no-pager`, a diff to a terminal waits on a pager for a keypress.
            f"git --literal-pathspecs --no-pager -C {directory} diff {ref} -- {name}",
            f"git --literal-pathspecs -C {directory} restore --source={ref} --worktree -- {name}",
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


def ref_target(tracked: Tracked) -> str | None:
    """Return the commit the work tree's snapshot ref points at, or None where Git cannot say.

    The empty string means there is no such ref. `rev-parse --verify --quiet` exits 0 for
    a ref that resolves and 1 for one that is missing. Any other exit is a failure of
    Git's own, and says nothing about the ref.
    """
    result = git(tracked.top, "rev-parse", "--verify", "--quiet", tracked.ref)
    if result.returncode == 0:
        return result.stdout.decode("ascii", "replace").strip()
    if result.returncode == 1:
        return ""
    return None


def ref_exists(tracked: Tracked) -> bool | None:
    """Return whether the work tree's snapshot ref exists, or None where Git cannot say."""
    target = ref_target(tracked)
    return None if target is None else bool(target)


def ref_resolves(tracked: Tracked) -> bool:
    """Return whether the work tree's snapshot ref is known to exist."""
    return ref_exists(tracked) is True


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
    # A signal that stops Git inside this command can leave `<ref>.lock` behind. Nothing
    # here removes it: later claims then refuse with Git's own words, which name the file.
    result = git(tracked.top, "update-ref", tracked.ref, snapshot, "")
    if result.returncode == 0:
        return
    if ref_resolves(tracked):
        raise Refusal(existing_ref_message(tracked, holds_lock=True))
    reason = result.stderr.decode("utf-8", "replace").strip()
    raise Refusal(f"git update-ref failed: {reason}; {NOTHING_DONE}")


def release_ref(tracked: Tracked, snapshot: str) -> None:
    """Delete the ref this run claimed; raise `NotRestored` where it is left behind.

    Returns where the ref is missing. A ref pointing at anything but `snapshot` is not
    this run's, whatever moved it: it is left, and the message never says to delete it,
    since it may be all a live run has to recover with. Where Git cannot say what the ref
    points at, the delete is tried all the same, and its failure is the one reported.
    Deleting with the snapshot as the old value leaves a ref that moves meanwhile.
    """
    target = ref_target(tracked)
    if target == "":
        return
    if target is not None and target != snapshot:
        raise NotRestored(
            f"{tracked.path} holds its original bytes, but the ref {tracked.ref} no longer "
            "points at this run's snapshot, so something else moved it and it was left "
            "alone. Run the tool again to be told what the ref holds now"
        )
    result = git(tracked.top, "update-ref", "-d", tracked.ref, snapshot)
    if result.returncode != 0:
        reason = result.stderr.decode("utf-8", "replace").strip()
        raise NotRestored(
            f"{tracked.path} holds its original bytes, but the ref {tracked.ref} was not "
            f"deleted ({reason}). Delete it with:\n"
            f"{recovery_commands(tracked.top, tracked.ref, tracked.relative).splitlines()[2]}"
        )


class CommandNotStarted(Exception):
    """The test command did not start; `str()` is the error that stopped it.

    Kept apart from an error raised once the command is running, which is the tool's own
    fault and must not be reported as a fault in the command.
    """


class NotRestored(Exception):
    """Putting things back did not finish; `str()` says what is left and what to run.

    Either the file may still hold the mutation and the ref is kept, or the file was put
    back and only the ref could not be deleted.
    """


class Interrupted(BaseException):
    """A signal the tool catches arrived; `number` is that signal's.

    Derived from `BaseException`, so no `except Exception` on the way out swallows it and
    every `finally` runs: those stop the test command, put the file back and release the
    ref.
    """

    def __init__(self, number: int) -> None:
        super().__init__(number)
        self.number = number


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


def write_durably(path: Path, data: bytes) -> None:
    """Write `data` to `path` and flush it to the disk before returning."""
    with path.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def set_mtime(path: Path, mtime_ns: int) -> None:
    """Set the modification time of `path`, leaving its access time as it is."""
    os.utime(path, ns=(path.stat().st_atime_ns, mtime_ns))


def set_mtime_or_warn(path: Path, mtime_ns: int) -> None:
    """Set the original modification time back, warning rather than raising where it fails.

    Called once the original bytes are back. Failing the run for the time alone would
    keep the ref over a file that needs nothing put back.
    """
    try:
        set_mtime(path, mtime_ns)
    except OSError as error:
        print_stderr(
            f"Warning: {path} holds its original bytes, but its modification time could "
            f"not be set back ({error}). Delete the `__pycache__` entry for this module, "
            "or stale bytecode from the mutation could run"
        )


def put_back(path: Path, original: bytes, mtime_ns: int, *, warn: bool = True) -> None:
    """Write the original bytes back to `path`, then its modification time.

    Flushed to the disk, because the ref is deleted next: a power loss must not leave a
    truncated file with nothing that says how to restore it.

    `warn` is False only where nothing ran against the mutation: a time that cannot be set
    back then leaves no stale bytecode to warn of.
    """
    write_durably(path, original)
    if warn:
        set_mtime_or_warn(path, mtime_ns)
    else:
        with contextlib.suppress(OSError):
            set_mtime(path, mtime_ns)


def not_put_back_message(tracked: Tracked, error: OSError) -> str:
    """Say that the file could not be put back, that the ref is kept, and the way out."""
    return (
        f"could not put {tracked.path} back ({error}), so it may still hold the mutation; "
        f"the ref {tracked.ref} is kept. Fix the cause first. "
        f"{recovery_text(tracked.top, tracked.ref, tracked.relative)}"
    )


def unexpected_failure_message(path: Path) -> str:
    """Say what an unexpected failure left behind, by asking whether the work tree's ref exists.

    The ref is claimed before the file is written and released only once the file is
    back, so a ref means a file may still hold a mutation, and no ref means none does.
    The commands name the file the ref was taken of: this run's own, unless an earlier
    run left the ref. Where Git cannot say whether the ref exists, the message says so,
    and gives the way to find out.
    """
    try:
        tracked = locate(path)
        left = ref_exists(tracked)
        relative = (snapshot_path(tracked.top, tracked.ref) or tracked.relative) if left else ""
    # Any exception: one escaping here would leave `main` as exit 1, which is a verdict.
    except Exception as error:  # noqa: BLE001
        left = None
        reason = f" ({error})"
    else:
        reason = ""
    if left is None:
        return (
            f"the tool failed unexpectedly, and could not check whether {path} was left "
            f"mutated{reason}. Run this tool again with the same arguments: where a run did "
            "not finish, it refuses and prints the commands that put the file back"
        )
    if not left:
        return (
            f"the tool failed unexpectedly. The ref {tracked.ref} does not exist, so the "
            "file was not left mutated"
        )
    return (
        f"the tool failed unexpectedly. The ref {tracked.ref} exists, so "
        f"{tracked.top / relative} may still hold the mutation. "
        f"{recovery_text(tracked.top, tracked.ref, relative)}"
    )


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


def bound_child(memory: bool) -> None:
    """Cap the child's CPU time, and its address space where `memory` is set, so a runaway
    mutation cannot take the machine, nor spin for ever once a kill the tool cannot catch
    has orphaned it.

    `memory` is what `memory_cap_applies` found: macOS rejects the address-space cap, and
    setting it there would stop the test command starting at all.

    Mutating this away reports MISSED rather than CAUGHT, and the test is still worth
    keeping. A mutation run is itself capped, so its child inherits the same limit and a
    grandchild reports it either way — the effect is unobservable from inside an already
    capped process. Run standalone the test does catch removal, and the cap was verified
    directly: a child asking for 3 GiB raises MemoryError instead of taking the host.
    """
    # ADR 039: never set the address-space cap where the system rejects it.
    if memory:
        set_capped_limit(resource.RLIMIT_AS, MEMORY_LIMIT_BYTES)
    set_capped_limit(resource.RLIMIT_CPU, CPU_LIMIT_SECONDS)


def start_child(mask: set[signal.Signals], memory: bool) -> None:
    """Run in the child before the test command: set its signal mask to `mask`, then cap it.

    The tool blocks the signals it catches while it forks, and a mask is inherited through
    the fork and the exec, so without this the test command would never see an interrupt.
    `memory` is passed to `bound_child`.
    """
    signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    bound_child(memory)


def probe_starts(memory: bool) -> bool:
    """Return whether a throwaway child runs `PROBE_SCRIPT` to exit 0 after the same
    `start_child` call the test command gets, with `memory` passed through.

    A child that cannot be started, exits non-zero, or outlasts `PROBE_TIMEOUT_SECONDS` is
    a failure; one that times out is killed. The caps are set in that child only, so the
    tool's own limits are never touched.
    """
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        probe = subprocess.run(
            (sys.executable, "-c", PROBE_SCRIPT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            preexec_fn=functools.partial(start_child, mask, memory),
            check=False,
            timeout=PROBE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def memory_cap_applies() -> bool:
    """Return whether the test command should get the address-space cap.

    False only where a child fails with the cap and the same call without it succeeds: the
    cap alone is what the system rejects. Where the child fails both ways the fault is not
    the cap's, so the cap stays on and the baseline's own refusal reports what is wrong.
    """
    if probe_starts(memory=True):
        return True
    # ADR 039: drop the cap only where it alone stops the child, never on any other failure.
    return not probe_starts(memory=False)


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
    memory_cap: bool,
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

    Bounded in time, in the memory the suite may take where `memory_cap` is set, and in the
    output the tool holds, because the mutation being tested is by definition a deliberate
    breakage: disabling a loop guard is a normal thing to try, and the result is a suite
    that never returns, never stops allocating, or never stops printing. A suite that is
    killed is seen here, and the file is put back. Unbounded, the host can thrash first,
    and the out-of-memory killer may pick the tool itself: a SIGKILL the tool cannot catch,
    which leaves the file mutated.

    The suite's stdin is at end-of-file: a mutated path that reaches `input()` must fail
    at once, not wait out the timeout on the tool's own stdin.

    `started` receives the child once it exists, for a caller that needs to reach it.
    However this exits, a caught signal's `Interrupted` included, the child's process
    group is stopped: an interrupt must not leave the suite running in a session of its
    own, and a suite that has finished must not leave a process running the mutated code.

    `extra_env` adds variables to the child's environment; it cannot override the ones
    this function sets itself.

    Raises `CommandNotStarted` where the child cannot be started, its limits included;
    any error after that propagates unchanged.
    """
    guard_against_recursion(command)
    # Its own session, so a timeout can kill the whole group: `uv run` spawns the
    # interpreter rather than exec'ing it, and SIGKILL to `uv` alone orphans the suite.
    # preexec_fn is unsafe only alongside threads, and this process starts none.
    process = None
    # The caught signals are blocked while the child is made. `Popen` runs Python after
    # the fork, so a handler raising `Interrupted` in there would leave a child that no
    # variable names and `stop_group` never reaches. The mask is set back as soon as
    # `process` is bound, inside the `try` that stops the group, since that call is where
    # a signal that arrived meanwhile raises. The child sets its own mask back.
    earlier = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        try:
            signal.pthread_sigmask(signal.SIG_BLOCK, CAUGHT_SIGNALS)
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                preexec_fn=functools.partial(start_child, earlier, memory_cap),  # noqa: PLW1509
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
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, earlier)
        if started is not None:
            started(process)
        timed_out, stdout, stderr = read_until_exit(process, timeout)
        # After its group was stopped, so the group ID was the child's own until here.
        code = process.wait()
    finally:
        if process is not None:
            stop_group(process)
            process.stdout.close()
            process.stderr.close()
    if timed_out:
        return None, stdout, f"{stderr}\ntimed out after {timeout:g}s without finishing\n"
    return code, stdout, stderr


def ended_like_the_cpu_cap(code: int) -> bool:
    """Return whether `code` is how a test command stopped by the CPU cap ends.

    That is SIGKILL, or SIGXCPU, which the kernel sends for that cap alone and which macOS
    is expected to send; each seen directly or through a wrapper such as `uv run` or
    `sh -c`, which exits 128 plus the signal's number where the process it ran was killed.
    """
    return code in (
        -signal.SIGKILL,
        WRAPPED_SIGKILL_EXIT,
        -signal.SIGXCPU,
        WRAPPED_SIGXCPU_EXIT,
    )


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
    memory_cap: bool,
) -> tuple[int, int]:
    """Run the command once on the unmutated source, refusing where it does not pass.

    Returns how many tests it ran and how many of those it skipped, for the mutated run
    to be compared with.

    A suite that already fails reports CAUGHT for a check no test covers, and one that
    runs nothing, or skips everything it runs, reports MISSED for a check that is covered,
    so none of them can be judged against a mutation.

    Where the command failed, ended as the CPU cap ends it, or printed no `Ran N tests` line,
    the end of its output goes to stderr first: the refusal says that it failed, and only
    the output says why. `memory_cap` is passed to `run_tests`, and only where it is set
    does a failing suite's refusal name that cap as the likely cause.
    """
    try:
        code, stdout, stderr = run_tests(command, timeout, memory_cap=memory_cap)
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
    if ended_like_the_cpu_cap(code):
        show_tail(stdout, stderr)
        raise Refusal(
            f"the test command {how_it_ended(code)} on the unmutated file; nothing was "
            f"mutated; {CPU_CAP_CAUSE}. Narrow it to the tests that cover the check"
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
        # which fails tests, and never ends the suite by a signal. Only where the cap was
        # set: a suite run without it cannot have failed under it.
        if code > 0 and memory_cap:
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


def cpu_cap_clause(code: int) -> str:
    """Return a clause naming the CPU cap where `code` ended as the cap ends a run, else ""."""
    return f"; {CPU_CAP_POSSIBLE_CAUSE}" if ended_like_the_cpu_cap(code) else ""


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
            "line, so it did not run `python -m unittest` to the end"
            f"{cpu_cap_clause(code)}; read its output"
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
            f"test{cpu_cap_clause(code)}; read its output"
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
    """Install `handler` for each caught signal, recording what it replaced in `previous`.

    A signal inherited as ignored keeps being ignored: `nohup` asked for a run that
    outlives the terminal, and a handler would end it.
    """
    for number in CAUGHT_SIGNALS:
        if signal.getsignal(number) is not signal.SIG_IGN:
            previous[number] = signal.signal(number, handler)


def handler_or_default(handler: SignalHandler) -> SignalHandler:
    """Return `handler`, or SIG_DFL in place of None.

    `signal.getsignal` reports a handler installed from outside Python as None, and
    `signal.signal` will not reinstall None.
    """
    return signal.SIG_DFL if handler is None else handler


def ignore_caught_signals() -> None:
    """Set every signal the tool catches to be ignored."""
    for caught in CAUGHT_SIGNALS:
        signal.signal(caught, signal.SIG_IGN)


def raise_interrupted(number: int, _frame: FrameType | None) -> None:
    """Ignore the caught signals from here on, then raise `Interrupted` for this one.

    Ignored first, so no second signal interrupts the `finally` blocks that stop the test
    command, put the file back and release the ref. `reinstate_handlers` undoes it.
    """
    ignore_caught_signals()
    raise Interrupted(number)


def reinstate_handlers(previous: dict[int, SignalHandler]) -> None:
    """Put back the handlers `install_handlers` replaced."""
    for number, handler in previous.items():
        signal.signal(number, handler_or_default(handler))


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Hold a lock on the file to mutate itself, refusing where it cannot be written.

    The file is locked with `flock` from before the snapshot until the file is back and
    the ref released, so a second run sees a live one and not a dead one's leftovers.

    Opened for reading and writing, which is also how a file the user cannot write is
    found before the baseline runs and before the ref is claimed. The descriptor is not
    inheritable, so the test command never holds the lock.

    Where the file system cannot lock at all, the run is refused: the lock is how a live
    run is told from one that did not finish.
    """
    try:
        descriptor = os.open(path, os.O_RDWR)
    except OSError as error:
        raise Refusal(
            f"{path} cannot be written ({error}), so it cannot be mutated; {NOTHING_DONE}"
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
                    f"tell a live run from one that did not finish; {NOTHING_DONE}"
                ) from error
            raise Refusal(f"cannot lock {path} ({error}); {NOTHING_DONE}") from error
        yield
    finally:
        os.close(descriptor)


@dataclasses.dataclass
class Progress:
    """How far a run is from leaving the work tree as it found it.

    `restored` is whether the file holds what its owner left: true until the mutating
    write, and again once the file is put back. `released` is whether the work tree's ref
    is none of this run's: true until the claim, and again once the ref is deleted. Kept
    in one object so that a second pass through `put_back_and_release`, made after a
    signal, does only what the first left undone.
    """

    restored: bool = True
    released: bool = True


def put_back_and_release(
    tracked: Tracked,
    snapshot: str,
    original: bytes,
    mtime_ns: int,
    progress: Progress,
    *,
    warn: bool,
) -> None:
    """Put the file back unless it is, then release the ref unless it is, with signals blocked.

    The caught signals are blocked for the whole of it, and the earlier mask is set back
    afterwards, so none lands inside the write, which opens by truncating the file, nor
    between the write and the release. A signal that arrives meanwhile is delivered as
    the mask is set back, once the file is back and the ref is gone, and raises
    `Interrupted` from here.

    `progress` says what is left to do and is updated as each step finishes, before the
    mask is set back. A step it records as done is never done again: writing the file a
    second time would truncate a file that is already right, after the ref that could
    restore it has gone. `warn` is passed to `put_back`.

    Where the write fails the ref is kept, as the only way back, and `NotRestored` gives
    the commands. Whatever fails in here stands: an `Interrupted` raised as the mask is
    set back is dropped, so the exit says what was left behind and not which signal came.
    """
    # Read first and changed inside the `try`, so the mask is set back even where a
    # signal that was already waiting raises from the call that blocks.
    earlier = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        signal.pthread_sigmask(signal.SIG_BLOCK, CAUGHT_SIGNALS)
        if not progress.restored:
            try:
                put_back(tracked.path, original, mtime_ns, warn=warn)
            except OSError as error:
                raise NotRestored(not_put_back_message(tracked, error)) from error
            progress.restored = True
        if not progress.released:
            release_ref(tracked, snapshot)
            progress.released = True
    except BaseException:
        with contextlib.suppress(Interrupted):
            signal.pthread_sigmask(signal.SIG_SETMASK, earlier)
        raise
    signal.pthread_sigmask(signal.SIG_SETMASK, earlier)


def run_claimed(
    tracked: Tracked,
    snapshot: str,
    original: bytes,
    mutated: bytes,
    mtime_ns: int,
    command: tuple[str, ...],
    *,
    memory_cap: bool,
) -> tuple[int | None, str, str, tuple[int, int]]:
    """Claim the ref, run the baseline, write `mutated`, run the tests, put `original` back.

    Returns the mutated run's exit code, stdout and stderr, and the baseline's counts,
    for `report`. The caller holds the lock on the file and has installed the handlers.
    `memory_cap` is passed to both runs.

    However this exits once the claim is made, the file is back and the ref is released,
    or the ref is kept and `NotRestored` says how to recover. The put-back and the release
    are one section, so nothing releases the ref over a file still mutated.
    """
    path = tracked.path
    progress = Progress()
    # Whether `claim_ref` has yet to return, so the ref may or may not be this run's.
    claiming = True
    # Whether the test command may have run against the mutation.
    tested = False
    try:
        claim_ref(tracked, snapshot)
        claiming = False
        progress.released = False
        print_stderr(
            f"{KILLED_RUN_NOTE}\n{recovery_text(tracked.top, tracked.ref, tracked.relative)}"
        )
        baseline = check_baseline(command, memory_cap=memory_cap)
        try:
            unchanged = path.read_bytes() == original
        except FileNotFoundError:
            unchanged = False
        if not unchanged:
            raise Refusal(
                f"{path} changed or was deleted while the baseline ran; nothing was mutated"
            )
        # Set before the write, so a signal landing inside it still puts the file back.
        progress.restored = False
        path.write_bytes(mutated)
        tested = True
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
                command, memory_cap=memory_cap, extra_env={"PYTHONDONTWRITEBYTECODE": "1"}
            )
        except CommandNotStarted as error:
            # A refusal, as at the baseline; the `finally` below puts the file back.
            raise Refusal(
                f"the test command could not be started on the mutated file ({error}); "
                "the file was put back and nothing was tested. Run this again"
            ) from error
    finally:
        # The claim refused, or a signal cut it short. The ref is this run's only where it
        # points at this run's snapshot; any other ref is another run's way back.
        if claiming and ref_target(tracked) == snapshot:
            progress.released = False
        try:
            put_back_and_release(tracked, snapshot, original, mtime_ns, progress, warn=tested)
        except Interrupted:
            # The signal landed before the section had blocked it, or was delivered as
            # the section ended. The handler has set the caught signals to be ignored, so
            # this second pass cannot be interrupted; it does only what `progress` says
            # is left, which is nothing where the first pass finished.
            put_back_and_release(tracked, snapshot, original, mtime_ns, progress, warn=tested)
            raise
    return code, stdout, stderr, baseline


def mutate(path: Path, anchor: str, replacement: str, command: tuple[str, ...]) -> int:
    """Mutate, test, restore, report. The source is restored however this exits.

    The file must be one Git tracks and can put back byte for byte: a snapshot of it is
    committed and the work tree's ref pointed at it before the file is written, so that
    after a kill the tool cannot catch, the caller can put the file back with Git.

    A ref that exists is refused before the file is read: after a kill the file may hold
    the mutation, so the anchor lookup or the baseline would otherwise refuse for the
    wrong reason and never say how to recover. Then come the other refusals that need
    nothing run: an anchor that does not match once, a file the user does not own, a file
    that cannot be written or that another run holds locked, and a file whose snapshot
    Git would not restore exactly.

    Raises `NotRestored` where putting the file back or releasing the ref fails, and
    `Interrupted` where a caught signal stopped the run, with the file back by then.
    """
    tracked = locate(path)
    refuse_existing_ref(tracked)
    original, mutated, mtime_ns = plan_mutation(tracked.path, anchor, replacement)
    refuse_unowned(tracked.path, tracked.path.stat().st_uid, os.geteuid())
    with file_lock(tracked.path):
        snapshot = take_snapshot(tracked)
        refuse_unrestorable(tracked, snapshot, original)
        # ADR 039: a cap the system rejects is dropped, never a reason to refuse the run.
        memory_cap = memory_cap_applies()
        if not memory_cap:
            print_stderr(MEMORY_CAP_REJECTED_NOTE)
        previous: dict[int, SignalHandler] = {}
        try:
            # Installed before the claim, so from the moment the ref exists a signal
            # releases it, and long before the write, so the file is put back too.
            install_handlers(raise_interrupted, previous)
            code, stdout, stderr, baseline = run_claimed(
                tracked, snapshot, original, mutated, mtime_ns, command, memory_cap=memory_cap
            )
        finally:
            reinstate_handlers(previous)
    return report(code, stdout, stderr, baseline)


def main(argv: list[str]) -> int:
    """Parse arguments and run one mutation."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", required=True, type=Path, help="source file to mutate")
    parser.add_argument(
        "--anchor", help="exact text to replace; must match once, indentation included"
    )
    parser.add_argument("--with", dest="replacement", help="text to put in the anchor's place")
    # REMAINDER rather than nargs="+", so a command carrying its own flags — which most
    # test runners do — is passed through instead of being parsed as this script's.
    parser.add_argument(
        "test_command",
        nargs=argparse.REMAINDER,
        help="the `python -m unittest` command to run, last and after a `--`",
    )
    args = parser.parse_args(argv)
    try:
        if args.anchor is None:
            raise Refusal("--anchor is missing; give the exact text to replace")
        if args.replacement is None:
            raise Refusal("--with is missing; give the text to put in the anchor's place")
        return mutate(
            args.file, args.anchor, args.replacement, resolve_command(args.test_command)
        )
    except Refusal as refusal:
        print_stderr(f"Error: {refusal}")
        return EXIT_REFUSED
    except NotRestored as failure:
        print_stderr(f"Error: {failure}")
        return EXIT_NOT_RESTORED
    except Interrupted as interrupted:
        # The handlers are reinstated by now, and the exit is by this signal whatever
        # comes next, so a second one must not raise while the message prints.
        ignore_caught_signals()
        name = signal.Signals(interrupted.number).name
        print_stderr(f"stopped by signal {name}; the file is as it was")
        return 128 + interrupted.number
    # Exit 1 means a verdict, so any other failure exits 3, saying what it left behind.
    except Exception:  # noqa: BLE001
        print_stderr(traceback.format_exc().rstrip("\n"))
        print_stderr(f"Error: {unexpected_failure_message(args.file)}")
        return EXIT_NOT_RESTORED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
