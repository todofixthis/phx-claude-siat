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
(`~/.local/state/phx-mutation-testing` where that is unset), outside your tree, and says
where. It puts the file back on a return, an exception, Ctrl-C, `SIGTERM` and `SIGHUP`,
then deletes the copy. While a copy exists for any file, the tool refuses to mutate: that
file may still hold its mutation, which every later run's tests could load.

After a kill the tool cannot catch, such as `SIGKILL` or an out-of-memory kill, the file
may still hold the mutation. Put it back with the tool, not by hand:

    python3 mutate.py --file path/to/module.py --restore

That restores the original where the file still holds the mutation, is missing, or holds
the first part of the mutated or the original bytes, which is what a kill part-way
through a write leaves. It refuses where the file changed after the mutation, and exits
3 where the copy itself is damaged or unreadable. `--discard` deletes the copy and leaves
the file as it is.

Imports nothing beyond the standard library, so it runs with no install step. The test
command must be a `python -m unittest` run: the verdicts read its output alone.
"""

import argparse
import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import FrameType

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
def print_stderr(text: str) -> None:
    """Print `text` to stderr, or nothing where stderr cannot take it.

    Never raises for the stream's sake: an exception here would skip the step after the
    message, or escape `main` and exit 1, which means a verdict. Where stderr was closed
    at startup it is None, and `print(file=None)` would write to stdout, where a script
    reads the verdict. Where it is a pipe whose reader has gone the write raises OSError,
    and where it was closed since, ValueError.
    """
    if sys.stderr is not None:
        with contextlib.suppress(OSError, ValueError):
            print(text, file=sys.stderr)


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

# Held with `flock` for the whole of a mutation run, so only one runs at a time: while one
# file holds a mutation, every other run's baseline and verdict would test it. The kernel
# releases it when the process dies, so a kill cannot leave it held. Its name cannot be a
# copy's, which is a hash in hex.
LOCK_FILE_NAME = ".lock"

# The files in a copy directory: the original bytes, the mutated bytes a restore compares
# the file against, and the modification time and path.
COPY_ORIGINAL = "original"
COPY_MUTATED = "mutated"
COPY_META = "meta.json"

# Prefixes for directories a copy passes through on the way in and out. A rename between
# them and the copy's own name is atomic, so a copy is either whole or absent.
STAGING_PREFIX = ".saving-"
DELETING_PREFIX = ".deleting-"

# unittest names each failing case on its own line. The whole identity is captured, not
# the leading word: two failures can share a method name across classes, and the
# maintainer pasting this into a pull request needs to know which one caught the change.
RE_FAILING_TEST = re.compile(r"^(?:FAIL|ERROR): (.+)$", re.MULTILINE)

# unittest's own ERROR line for a test module it could not load, which is what a mutation
# breaking the syntax produces under discovery: the test id sits in
# `unittest.loader._FailedTest`. Matching the bare exception name would call a *passing*
# mutation invalid whenever a test legitimately raises ImportError, and matching unittest's
# "Failed to import test module" wording anywhere would do the same to a real catch whose
# assertion message quotes it.
RE_COLLECTION_ERROR = re.compile(r"^ERROR: \S+ \(unittest\.loader\._FailedTest\.", re.MULTILINE)

# unittest's summary line. Its absence means the command was not a unittest run that
# finished (a pytest usage error, a typo that exits 0), so no verdict can rest on it.
RE_RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)


class Refusal(Exception):
    """A request the tool will not act on; `str()` of it is the message for the user."""


class NotRestored(Exception):
    """Putting things back did not finish; `str()` says what is left and what to run.

    Either the file may still hold the mutation and the copy is kept, or the file was put
    back and only the copy could not be removed.
    """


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


def default_state_dir() -> Path:
    """Return where copies are kept: under `$XDG_STATE_HOME`, or its default where unset."""
    base = os.environ.get("XDG_STATE_HOME")
    if not base:
        return Path.home() / ".local" / "state" / STATE_DIR_NAME
    return Path(base) / STATE_DIR_NAME


def copy_dir(state_dir: Path, path: Path) -> Path:
    """Return the copy directory for `path`, one for every spelling of the same file.

    Keyed on the resolved path, so a relative spelling, an absolute one and a symlink all
    find the one copy, and a second run cannot mutate a file the first left mutated.
    """
    return state_dir / hashlib.sha256(os.fsencode(path.resolve())).hexdigest()


def copy_exists_message(path: Path | str, copy: Path) -> str:
    """Say that `path` already has a copy, and how to recover or discard it."""
    return (
        f"{path} has a saved original at {copy}, so a run on it did not finish and the "
        "file may still hold its mutation. Run this tool with "
        f"`--file {path} {RESTORE_FLAG}` to put the original back (it refuses where the file "
        f"changed since), or `--file {path} {DISCARD_FLAG}` to delete the copy and keep the "
        "file as it is"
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
    """Say that `path` could not be put back, where its original is, and how to retry."""
    return (
        f"could not put {path} back ({error}), so it may still hold the mutation; the "
        f"original is kept at {copy}. Once the cause is fixed, run this tool with "
        f"`--file {path} {RESTORE_FLAG}`"
    )


def copy_not_removed_message(path: Path, copy: Path, error: OSError) -> str:
    """Say that `path` was put back but its copy is left over, and how to remove it."""
    return (
        f"{path} was put back, but its copy at {copy} could not be removed ({error}). "
        f"Once the cause is fixed, run this tool with `--file {path} {DISCARD_FLAG}`"
    )


def untrusted_copy_message(path: Path, copy: Path, reason: str) -> str:
    """Say that the copy of `path` cannot be used, and the way out that does not need it."""
    return (
        f"the copy at {copy} cannot be trusted ({reason}), so it was not written over "
        f"{path}, which may still hold the mutation. Undo the mutation by hand: replace "
        "the `--with` text with the `--anchor` text. Then run this tool with "
        f"`--file {path} {DISCARD_FLAG}`"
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

    Restores only what this tool can have left: the mutation, a missing file, or a proper
    prefix of the mutated or the original bytes, the empty file included. Opening a file
    to write truncates it before the bytes land, so a kill inside either write leaves such
    a prefix. Anything else was changed after the mutation, and writing the original over
    it would lose that change.
    """
    copy = copy_dir(state_dir, path)
    if not copy.is_dir():
        raise Refusal(f"{path} has no saved original under {state_dir}; nothing to restore")
    original, mutated, mtime_ns = read_copy(path, copy)
    try:
        try:
            current = path.read_bytes()
        except FileNotFoundError:
            current = None
        if current == original:
            set_mtime_or_warn(path, mtime_ns)
            done = f"{path} already held the original; set its modification time back"
        # `startswith` takes in the whole mutation as well as its prefixes; the original
        # itself was handled above, so only its proper prefixes reach here.
        elif current is None or mutated.startswith(current) or original.startswith(current):
            put_back(path, original, mtime_ns)
            done = f"restored {path} from {copy}"
        else:
            raise Refusal(
                f"{path} changed after the mutation, so restoring would overwrite that "
                f"change; the original is kept at {copy}. Once the file is as you want it, "
                f"`--file {path} {DISCARD_FLAG}` removes the copy"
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
        raise Refusal(f"{path} has no saved original under {state_dir}; nothing to discard")
    try:
        delete_copy(copy)
    except OSError as error:
        raise NotRestored(
            f"could not delete the copy at {copy} ({error}); the copy is kept and {path} "
            "was left as it is. Once the cause is fixed, run this tool with "
            f"`--file {path} {DISCARD_FLAG}` again, or with `--file {path} {RESTORE_FLAG}` if the "
            "file still holds the mutation"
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
    """
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)


def run_tests(
    command: tuple[str, ...],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    *,
    started: Callable[[subprocess.Popen], None] | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> tuple[int | None, str]:
    """Run the suite, returning its exit code (None on a timeout) and both streams joined.

    On a timeout the output is what the suite printed before it was stopped, followed by a
    line saying it timed out.

    None rather than a number marks the timeout, since every negative number is already
    the code of a child killed by that signal.

    unittest writes its whole result block to stderr, so a caller reading stdout alone
    sees nothing and reports every run as having caught no tests.

    Bounded in both time and memory, because the mutation being tested is by definition
    a deliberate breakage: disabling a loop guard is a normal thing to try, and the
    result is a suite that never returns. Unbounded, that ends as an out-of-memory kill
    — which is a SIGKILL, the one signal the restore cannot catch, so the run that most
    needs the source put back is the one that leaves it mutated.

    `started` receives the child once it exists, so a signal handler can stop it. However
    this exits, a child still running is killed with its group: an interrupt must not
    leave the suite running in a session of its own.

    `extra_env` adds variables to the child's environment; it cannot override the ones
    this function sets itself.
    """
    guard_against_recursion(command)
    # Its own session, so a timeout can kill the whole group: `uv run` spawns the
    # interpreter rather than exec'ing it, and SIGKILL to `uv` alone orphans the suite.
    # preexec_fn is unsafe only alongside threads, and this process starts none.
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        # Replaced rather than strict: a byte that is not UTF-8 must still give a verdict.
        encoding="utf-8",
        errors="replace",
        preexec_fn=bound_child,  # noqa: PLW1509
        start_new_session=True,
        # Colour codes on the `FAIL:` line would hide a real catch from RE_FAILING_TEST,
        # and Python 3.14 colours it where FORCE_COLOR is set.
        env=os.environ
        | dict(extra_env or {})
        | {RECURSION_FLAG: json.dumps(list(command)), "PYTHON_COLORS": "0", "NO_COLOR": "1"},
    )
    try:
        if started is not None:
            started(process)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            stop_group(process)
            # Kept: what the suite printed before it was stopped names the test that hung.
            stdout, stderr = process.communicate()
            return None, f"{stdout}{stderr}\ntimed out after {timeout:g}s without finishing\n"
        return process.returncode, stdout + stderr
    finally:
        stop_group(process)


def check_baseline(
    command: tuple[str, ...],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    *,
    started: Callable[[subprocess.Popen], None] | None = None,
) -> None:
    """Run the command once on the unmutated source, refusing where it does not pass.

    `started` receives the child, as `run_tests` gives it, so a signal handler can stop it.

    A suite that already fails reports CAUGHT for a check no test covers, and one that
    runs nothing reports MISSED for a check that is covered, so neither can be judged
    against a mutation.

    Where the command failed, was killed by `SIGKILL`, or printed no `Ran N tests` line,
    the end of its output goes to stderr first: the refusal says that it failed, and only
    the output says why.
    """
    try:
        code, output = run_tests(command, timeout, started=started)
    except (OSError, subprocess.SubprocessError) as error:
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
    if code == -signal.SIGKILL:
        show_tail(output)
        raise Refusal(
            f"the test command {how_it_ended(code)} on the unmutated file; nothing was "
            f"mutated. The tool's cap of {CPU_LIMIT_SECONDS} seconds of CPU time is the "
            "likely cause. Narrow it to the tests that cover the check"
        )
    ran = RE_RAN.search(output)
    if not ran:
        show_tail(output)
        raise Refusal(
            "the test command printed no `Ran N tests` line; nothing was mutated. The tool "
            "reads `python -m unittest` output only, so run the tests with it"
        )
    # Before the exit code: Python 3.12 and newer exit 5 when no tests ran.
    if int(ran.group(1)) == 0:
        raise Refusal(
            "the test command ran 0 tests; nothing was mutated. Fix the command so that it "
            "selects tests that cover the check"
        )
    if code != 0:
        show_tail(output)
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


def show_tail(output: str) -> None:
    """Print the end of the test command's output to stderr, under a header saying so.

    At most the last `OUTPUT_TAIL_LINES` lines, and at most `OUTPUT_TAIL_BYTES` of them.
    Where there is no output, the header says that instead, so the reader is not sent to
    read an empty block.
    """
    tail = output.splitlines()[-OUTPUT_TAIL_LINES:]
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
    return f"exited {code}"


def report(code: int | None, output: str) -> int:
    """Print the verdict and return the exit code the caller should use.

    A timed-out run (`code` None) is UNKNOWN whatever it printed before it was stopped: a
    failure it had already named was not the run's result. INVALID and UNKNOWN show the end of
    the output on stderr, since what to do next depends on it; the verdict line stays the
    only thing on stdout.
    """
    if code is None:
        print(
            f"{VERDICT_UNKNOWN}  the test command timed out, so it proves nothing either "
            "way; read its output"
        )
        show_tail(output)
        return EXIT_NOT_CAUGHT
    if RE_COLLECTION_ERROR.search(output):
        print(
            f"{VERDICT_INVALID}  the mutated source does not import; the mutation is not a check"
        )
        show_tail(output)
        return EXIT_NOT_CAUGHT
    if not RE_RAN.search(output):
        # No `Ran N tests` line: the command was not a unittest run that finished, so a
        # pass proves nothing was tested and a failure proves nothing was caught.
        print(
            f"{VERDICT_UNKNOWN}  the test command {how_it_ended(code)} with no `Ran N tests` "
            "line, so it did not run `python -m unittest` to the end; read its output"
        )
        show_tail(output)
        return EXIT_NOT_CAUGHT
    if code == 0:
        print(f"{VERDICT_MISSED}   every test passed without the check, so no test covers it")
        return EXIT_NOT_CAUGHT
    caught = RE_FAILING_TEST.findall(output)
    if not caught:
        # The suite failed without naming a case: it was killed or it crashed. Calling
        # that CAUGHT would report the check as covered on the strength of a timeout.
        print(
            f"{VERDICT_UNKNOWN}  the test command {how_it_ended(code)} but named no failing "
            "test; read its output"
        )
        show_tail(output)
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
    than tested against this one's mutation.
    """
    with run_lock(state_dir):
        return mutate_locked(path, anchor, replacement, command, state_dir)


@contextlib.contextmanager
def run_lock(state_dir: Path) -> Iterator[None]:
    """Hold the state directory's run lock, refusing where another run holds it."""
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(state_dir / LOCK_FILE_NAME, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as error:
        raise Refusal(cannot_save_message(state_dir, error)) from error
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Refusal(
                f"another mutation run is in progress (it holds {state_dir / LOCK_FILE_NAME});"
                " only one runs at a time, because while one file holds a mutation every other"
                " run's baseline and verdict would test it. Run this one after it exits"
            ) from error
        except OSError as error:
            raise Refusal(
                f"cannot lock {state_dir / LOCK_FILE_NAME} ({error}): the state directory's "
                "file system cannot take a lock, so nothing was mutated. Set `XDG_STATE_HOME` "
                "to a directory on a file system that can"
            ) from error
        yield
    finally:
        os.close(descriptor)


def mutate_locked(
    path: Path,
    anchor: str,
    replacement: str,
    command: tuple[str, ...],
    state_dir: Path,
) -> int:
    """The body of `mutate`, run while the run lock is held."""
    refuse_existing_copy(state_dir, path)
    original, mutated, mtime_ns = plan_mutation(path, anchor, replacement)
    refuse_unowned(path, path.stat().st_uid, os.geteuid())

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
        check_baseline(command, started=suite.append)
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
        # Whether the test command may have run against the mutation.
        tested = True
        try:
            print_stderr(f"original saved to {copy}")
            path.write_bytes(mutated)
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
            code, output = run_tests(
                command, started=suite.append, extra_env={"PYTHONDONTWRITEBYTECODE": "1"}
            )
        finally:
            # The file first, the handlers after. Restoring the handlers first opens a
            # window where the source is still mutated and a SIGTERM would take the
            # default action; this way a signal arriving mid-restore is caught by
            # `restore_and_resume`, which writes the same bytes again and tolerates the
            # copy being gone. Before the write, this puts back what is already there.
            restore_and_delete_copy(path, original, mtime_ns, copy, warn=tested)
    finally:
        reinstate_handlers(previous)
    return report(code, output)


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
    state_dir = default_state_dir()
    try:
        if args.restore or args.discard:
            refuse_flags_beside_recovery(args)
            recover = restore_from_copy if args.restore else discard_copy
            print(recover(state_dir, args.file))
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
    # Exit 1 means a verdict, so any other failure exits 3 with the way back named.
    except Exception:  # noqa: BLE001
        print_stderr(traceback.format_exc().rstrip("\n"))
        print_stderr(
            "Error: the tool failed unexpectedly; the file may still hold the mutation. If a "
            f"later run names a saved copy, run this tool with `--file {args.file} "
            f"{RESTORE_FLAG}` to put the file back"
        )
        return EXIT_NOT_RESTORED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
