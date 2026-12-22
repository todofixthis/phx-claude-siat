# Simplify the mutation tool: three changes

**Date:** 2026-12-22
**Branch:** `claude/exciting-edison-mtyejm` (pull request 118, not yet merged)
**Changes:** `skills/mutation-testing/`, ADR 042, `.agents/rules/testing.md`, `README.md`, both mutation items in `docs/backlog/`

## Why

`skills/mutation-testing/mutate.py` is about 1,780 lines. Three mechanisms account for
most of its review cost, and each has a simpler replacement under the constraints the
maintainer set on 2026-12-14: the caller owns the run and its recovery, a run and its
recovery use one harness, and Git is the backstop.

This spec replaces those three mechanisms. It changes no verdict, no exit code, no
recovery command, and nothing else about how the snapshot is built.

A review of the first draft ran each change against copies of the tool. It found that
two of them, as first written, could leave a file mutated or a ref behind. The fixes
are part of the changes below, and "What the review changed" lists them.

## Change 1: the signal handler records the signal and does not raise

### Today

The handler for `SIGINT`, `SIGTERM`, and `SIGHUP` raises `Interrupted`, a
`BaseException`, on whatever line the signal lands. Four pieces of code exist only
because of that:

- `run_tests` blocks the signals while it starts the test command, and the child sets
  its mask back.
- `Progress` records whether the file is back and whether the ref is released.
- `put_back_and_release` blocks the signals for the put-back and the release.
- `run_claimed` runs `put_back_and_release` a second time when `Interrupted` escapes
  the first, and tracks whether the claim had returned.

### After

The handler stores the signal's number and returns. Nothing raises asynchronously, so
the four pieces above go. The handler stays installed until the file is back and the
ref is released, so a second signal only stores its number again.

The tool reads the stored number at fixed points and raises `Interrupted`, now an
ordinary `Exception`, from there:

- In `read_until_exit`, on each pass of its loop while the test command runs, and once
  more when the loop ends. While the command runs the loop wakes at least every
  `EXIT_POLL_SECONDS` (20 ms). It stops the test command's process group first, as it
  does on a timeout.
- In `run_claimed`: as the first step inside the `try`, after the baseline, before the
  mutating write, and after the ref is released. The last one means a signal that arrives during the
  put-back still ends the run with the signal's exit code and not a verdict.
  `NotRestored` takes precedence over it.

`run_claimed` has this shape, with two local flags in place of `Progress`:

1. Claim the ref, outside the `try`. A claim that fails changes nothing and raises.
2. In the `try`: baseline, the checks before the write, the mutating write, the mutated
   run.
3. In the `finally`: put the file back only where the mutating write began, then
   release the ref. What a ref that is no longer this run's means depends on whether
   the mutating write began:
   - **It had not begun:** the ref is left alone, and the refusal or signal exit that
     ended the run stands. This run changed nothing, so it has nothing to report.
   - **It had begun:** a ref that points elsewhere exits `3`, as today, and a missing
     ref counts as released.

The tool runs each of its own Git commands in a session of its own
(`start_new_session=True`), as it already runs the test command. A Ctrl-C from a
terminal goes to the whole foreground group, and today the blocked mask keeps it from
Git. Without the mask, the separate session does. A session and not only a process
group: a filter or hook that prompts on the terminal from a background group is stopped
by the kernel and hangs, where in a new session it fails to open the terminal and Git
returns at once.

Unchanged:

- The tool exits `128` plus the signal's number, and prints
  `stopped by signal <NAME>; the file is as it was`.
- A signal inherited as ignored stays ignored.
- The handlers are installed before the claim.

### What it costs

- A signal that arrives while a Git command runs is acted on when that command
  returns. The tool's Git commands take well under a second, unless a hook of the
  consumer's, such as `reference-transaction`, holds one up. Today a signal interrupts
  that wait, and after this change it does not.
- A signal that arrives during the memory-cap probe ends the tool by the signal's
  default action, as it does today: the probe runs before the handlers are installed
  and before the claim, so nothing is left behind.

## Change 2: keep bytecode honest by the second the file is written in

### Today

CPython trusts a cached `.pyc` while the source's size and whole-second modification
time match it. To keep the original's bytecode from running in place of a same-length
mutation, and the mutation's from running after the put-back, the tool:

- moves the mutated file's modification time two seconds ahead of the original's, and
  sets the original time back afterwards;
- refuses a file the user does not own, because only the owner can set a file's time
  to a chosen value;
- warns where the time cannot be set back;
- has `SKILL.md` tell the agent to delete the file's `__pycache__` entries after a
  recovery by hand, because the stamp two seconds ahead can match the second that
  recovery lands in.

### After

The tool stops choosing times. A write stamps the file with the current time, so the
tool only makes sure that each of its two writes lands in a different whole second
from the stamp before it:

- After the mutating write, while the file's modification time is in the same whole
  second as the original's was, the tool waits and stamps the file again with the
  current time.
- After the put-back, it does the same against the mutated file's stamp.

Stamping a file with the current time needs write permission, not ownership. The loop
compares the stamps the file system reports, so it also holds on a file system with
2-second resolution. The wait is at most that resolution, and happens only where the
tool's write follows the earlier stamp within it: a file edited in the second the
mutation is written, or a mutated run that takes under a second.

The loop gives up after 5 seconds, for a clock or a file system whose reported time
does not advance, and treats that as it treats an error from the stamping call:

- **After the mutating write:** the tool refuses, puts the file back, and tests
  nothing, as it does today where it cannot set the time. The put-back then skips
  the stamp check: it applies only where the mutated run was started.
- **After the put-back:** the file holds its original bytes, so the tool warns that
  stale bytecode of the mutation may run and names the `__pycache__` entry to delete,
  releases the ref, and reports the verdict.

`PYTHONDONTWRITEBYTECODE=1` on the mutated run stays as it is.

This removes:

- `MUTATED_MTIME_OFFSET_NS`, `set_mtime`, `refuse_unowned`, the `warn` parameter of
  `put_back`, and the modification time that `plan_mutation` returns and `run_claimed`
  passes on;
- the ownership prerequisite in `SKILL.md`;
- the bytecode clean-up step in the recovery section of `SKILL.md`, since the mutated
  file's stamp is now the real time of the write, and a recovery by hand lands in
  that second only where a script kills the run and recovers within it;
- backlog items 11 and 24.

ADR 042's condition that no later run executes the edited code holds as far as it
does today, with unchecked hash-based `.pyc` files still the exception, and by the
same argument: bytecode of the mutation carries the mutated file's stamp, and
the file that is put back never has that stamp.

### What it costs

- After a run the file holds its original bytes and the time of the put-back, not its
  original time. A build tool that goes by times sees the file as changed.
- A wait per write in the cases above: up to one second, or two on a file system with
  2-second resolution.
- A recovery with `git restore` replaces the file, so a file someone else owns comes
  back owned by the user. Today the tool refuses such a file. `SKILL.md` names this
  under "Limits".
- With the ownership check gone, the tool accepts a file the user can write in a
  directory the user cannot. `git restore` replaces the file, so the recovery commands
  would fail there. The tool refuses that case: it checks write access to the file and
  to its directory before the snapshot.

### Rejected: a separate bytecode directory

The first draft set `PYTHONPYCACHEPREFIX` to an empty temporary directory for the
mutated run. Measured on Python 3.12 to 3.14, it makes Python ignore stale bytecode in
the tree, unchecked hash-based `.pyc` files included, which would also close backlog
item 9. It is rejected as a simplification because the review found that it adds more
than it removes:

- With `PYTHONDONTWRITEBYTECODE`, every Python start recompiles the standard library:
  start-up went from about 110 ms to about 500 ms. A suite that starts Python
  processes can then time out, or fail a timeout of its own, which reports a false
  `CAUGHT`.
- A test that asserts a `__pycache__` path passes the baseline and fails the mutated
  run, unless both runs get the prefix.
- A test that starts Python with a scrubbed environment, or with `-E` or `-I`, loses
  the prefix and with it the protection that the modification time gives today.
- The directory exists during the edit and is left behind after a `SIGKILL`, which
  ADR 042's condition on what the tool writes outside the repository does not allow.

Backlog item 9 stays open and records the prefix, with these costs, as its candidate
fix.

## Change 3: no lock on the source file

### Today

The tool holds a `flock` on the file from before the snapshot until the ref is
released. A second run uses that lock to tell a live run, where it says to wait, from a
dead one, where it prints the recovery commands. The lock fails where a program saves
the file by renaming a new file over it, or deletes it: backlog item 23. A file system
that cannot lock is refused.

### After

The lock goes: `file_lock`, `file_is_locked`, and the `holds_lock` branch of
`existing_ref_message`. The ref is the only lock. Two additions make it carry what the
file lock did:

- **Each run's snapshot is unique.** Today two snapshots of the same bytes taken in the
  same second are the same commit, so a ref cannot say whose it is. The tool puts a
  random token in the snapshot's committer name.
- **The run checks its ref again before the mutating write.** It refuses, with nothing
  written, unless the ref still points at its own snapshot. This covers a recovery run
  under a live run's baseline: without the check, that run would go on to mutate with
  no ref, and a later run would take the mutated bytes for the original.

Where the ref exists, a new run refuses with one message for both cases. It names the
file the ref was taken of, says that a run on it is still going or did not finish,
says to check for a running `mutate.py` before recovering, and prints the three
recovery commands. `SKILL.md` gives the `ps` command for that check, in the same form
as the one it already gives for a leftover test command, and says:

- where a run is listed, wait for it to exit and run the tool again, and after
  11 minutes stop and ask the user, as the moved-work-tree section already says;
- where none is listed, run the recovery commands.

This removes backlog item 23 and the refusal on a file system that cannot lock.

### What it costs

The tool no longer says "wait". An agent that skips the check and recovers under a
live run causes one of these, by where the live run is:

- **In its baseline:** the live run refuses at the check before the write. Nothing was
  mutated.
- **In its mutated run:** the recovery puts the original back under the running tests,
  so that run's verdict is wrong. The file ends correct. The live run then finds its
  ref gone, which it treats as released. A third run started before the live one ends
  can claim the ref: the live run's put-back then erases the third run's mutation, so
  the third run can report a false `MISSED`, and the live run exits `3` because the
  ref is no longer its own.
- **Between that run's check and its write:** where the ref is deleted inside that
  window, which is one Git command wide, the run mutates with no ref. A third run
  started at any time before that run ends would take the mutated bytes for the
  original. Today's lock closes this case, and after this change nothing does.

ADR 042 already records that nothing stops a recovery under a live run.

## What the review changed

| Finding | Where it is answered |
|---|---|
| Recovery under a baseline, then a third run, left the file mutated with no ref | Change 3: unique snapshots and the check before the write; the window that remains is stated |
| A Ctrl-C to the foreground group killed Git during the release, leaving the ref | Change 1: Git commands run in their own session |
| A separate process group hung Git where a filter prompted on the terminal | Change 1: a session, not only a group |
| The stamping loop had no bound and no rule for failure | Change 2: the 5-second bound and the two failure rules |
| A run that lost its ref before its mutating write exited `3` with a false message | Change 1: before the write, a ref that is not this run's is left alone and the run's own exit stands |
| A signal late in the run was never read, so the tool reported a verdict | Change 1: polls when the read loop ends and after the release |
| "One `try`/`finally`" could overwrite another run's file or delete its ref | Change 1: the stated shape of `run_claimed`; Change 3: unique snapshots |
| The bytecode directory slowed every Python start and had three other faults | Change 2: replaced by the write-in-a-new-second rule |
| ADR 042 conditions the first draft broke without saying | Change 2 now keeps both; the Documents section lists what does change |

## Documents

- **ADR 042** changes in place, since it has not merged. Its condition that the
  refusal "tells a run still in progress from one that did not finish" becomes: the
  refusal prints the recovery commands and tells the caller to check that no run is
  still going. Its consequences on the file-system lock and on the modification time
  are rewritten to match, as are its references to backlog items by number. Both
  review passes of `phx:writing-adrs` run again.
- **`SKILL.md`** loses the ownership prerequisite and the bytecode clean-up step, and
  its section on a refusal changes as Change 3 says. Its prerequisites gain write
  access to the file and its directory, and its "Limits" gain the owner change on a
  recovery by hand. An agent-audience reader reviews
  it.
- **`.agents/rules/testing.md`**, **`README.md`**, and the pull-request description are
  checked against the three changes and corrected.
- **`docs/backlog/generalise-the-mutation-tool.md`** loses items 11, 23, and 24, gains
  the prefix as item 9's candidate fix, and is renumbered.
  **`docs/backlog/investigate-not-editing-the-file-in-place.md`** cites the lock on the
  source file and is corrected.
- **ADR 043** is unaffected.

## Tests

- Tests of the removed code go with it: the signal mask, `Progress`, the second pass,
  the chosen modification times, ownership, and the file lock.
- The signal tests that remain assert the same outcomes as today: for each caught
  signal, at the baseline and at the mutated run, the file is byte-identical, the ref
  is gone, no test process is left, and the exit code is `128` plus the number.
- New tests for Change 1: a signal stored before the mutating write stops the run with
  nothing written; a signal stored during the put-back gives exit `128` plus the
  number with the file back and the ref gone; a signal sent to the tool's whole
  process group while a slowed release runs still deletes the ref.
- New tests for Change 2: a mutated file and a put-back file each carry a stamp in a
  different whole second from the one before; a stamp that never advances refuses
  after the mutating write and warns after the put-back, each within the bound; an end-to-end run with a same-length
  mutation written in the original's second reports `CAUGHT`; a file the user does
  not own but can write is mutated; a file in a directory the user cannot write is
  refused before the baseline.
- New tests for Change 3: two snapshots of the same bytes in the same second differ;
  a run whose ref is deleted during its baseline, or replaced by another run's,
  refuses with exit `2`, nothing written, and the other run's ref left in place; a
  run whose baseline fails after its ref was replaced exits `2` with the baseline's
  refusal and leaves that ref in place; the
  refusal on an existing ref prints the commands whether or not another run is live.
- The drift test in `test_skill_drift.py` follows `SKILL.md`.
- Each new or changed check is mutated with the tool, and the suite must catch it.
- The signal fuzz from the last review is repeated, with signals sent to the process
  group as well as to the tool: every run must leave the file identical with no ref.

## Out of scope

- The memory-cap probe and the rare-failure messages, which the maintainer did not
  select.
- A rebase onto `develop`, which the branch needs before it merges and which is done
  separately.
