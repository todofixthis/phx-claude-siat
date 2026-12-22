# Simplify the mutation tool: two changes

**Date:** 2026-12-22
**Branch:** `claude/exciting-edison-mtyejm` (pull request 118, not yet merged)
**Changes:** `skills/mutation-testing/`, ADR 038, `.agents/rules/testing.md`, `README.md`, both mutation items in `docs/backlog/`

## Why

`skills/mutation-testing/mutate.py` is about 1,780 lines. Two mechanisms account for
much of its review cost, and each has a simpler replacement under the constraints the
maintainer set on 2026-12-14: the caller owns the run and its recovery, a run and its
recovery use one harness, and Git is the backstop.

This spec replaces those two mechanisms. It changes no verdict, no exit code, no
recovery command, and nothing about the snapshot, the ref, or the lock on the
source file.

A first draft also dropped the lock on the source file. The maintainer decided on
2026-12-22 to keep it: without it, a recovery run under a live run could leave a later
run with a false verdict, and in a narrow window leave the file mutated with no ref.

A review of the drafts ran each change against copies of the tool, and "What the
review changed" lists what it altered.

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

`run_claimed` has this shape, with one local flag in place of `Progress`:

1. Claim the ref, outside the `try`. A claim that fails changes nothing and raises.
2. In the `try`: baseline, the checks before the write, the mutating write, the mutated
   run.
3. In the `finally`: put the file back only where the mutating write began, then
   release the ref with `release_ref`, which is unchanged.

The tool runs each of its own Git commands in a session of its own
(`start_new_session=True`), as it already runs the test command, and blocks the caught
signals around the call. Both are needed, as the implementation's fuzz showed:

- **The session** keeps Git, and what its hooks run, out of the group a terminal's
  Ctrl-C goes to. A session and not only a process group: a filter or hook that prompts
  on the terminal from a background group is stopped by the kernel and hangs.
- **The blocked signals** cover the gap between the fork and the new session, about
  0.1 ms per Git command. With the session alone, 1 of 800 runs under paired signals
  left the ref behind. The child sets its mask back once it has the session, so Git
  and a consumer's hooks run with an ordinary mask.

A signal that arrives while the claim is being refused leaves the refusal's exit `2`
standing, because the claim is outside the `try`.

Unchanged:

- The tool exits `128` plus the signal's number, and prints
  `stopped by signal <NAME>; the file is as it was`.
- A signal inherited as ignored stays ignored.
- The handlers are installed before the claim.

### What it costs

- A signal that arrives while a Git command runs is acted on when that command
  returns. The tool's Git commands take well under a second, unless a hook or a
  content filter of the consumer's holds one up: with a 6-second smudge filter, a
  Ctrl-C ended the old tool in 0.02 s and ends the new one in 6 s. Today a signal interrupts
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

ADR 038's condition that no later run executes the edited code holds as far as it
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
  ADR 038's condition on what the tool writes outside the repository does not allow.

Backlog item 9 stays open and records the prefix, with these costs, as its candidate
fix.

## What the review changed

| Finding | Where it is answered |
|---|---|
| A Ctrl-C to the foreground group killed Git during the release, leaving the ref | Change 1: Git commands run in their own session |
| A separate process group hung Git where a filter prompted on the terminal | Change 1: a session, not only a group |
| The stamping loop had no bound and no rule for failure | Change 2: the 5-second bound and the two failure rules |
| A signal late in the run was never read, so the tool reported a verdict | Change 1: polls when the read loop ends and after the release |
| "One `try`/`finally`" could run the put-back where nothing was written | Change 1: the stated shape of `run_claimed` |
| The bytecode directory slowed every Python start and had three other faults | Change 2: replaced by the write-in-a-new-second rule |

## Documents

- **ADR 038** changes in place, since it has not merged. Its conditions stand. Its
  consequence on the modification time is rewritten for Change 2, as are its
  references to backlog items by number. That edits a consequence and not the
  decision, so the review passes of `phx:writing-adrs` are not owed again; a reader
  checks the rewritten text against the code.
- **`SKILL.md`** loses the ownership prerequisite and the bytecode clean-up step. Its
  prerequisites gain write access to the file's directory, and its "Limits" gain the
  owner change on a recovery by hand. An agent-audience reader reviews it.
- **`.agents/rules/testing.md`**, **`README.md`**, and the pull-request description are
  checked against the two changes and corrected.
- **`docs/backlog/generalise-the-mutation-tool.md`** loses items 11 and 24, gains the
  prefix as item 9's candidate fix, and is renumbered.
- **ADR 039** is unaffected.

## Tests

- Tests of the removed code go with it: the signal mask, `Progress`, the second pass,
  the chosen modification times, and ownership.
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
- The drift test in `test_skill_drift.py` follows `SKILL.md`.
- Each new or changed check is mutated with the tool, and the suite must catch it.
- The signal fuzz from the last review is repeated, with signals sent to the process
  group as well as to the tool: every run must leave the file identical with no ref.

## Out of scope

- The lock on the source file, which stays, and with it backlog item 23.
- The memory-cap probe and the rare-failure messages, which the maintainer did not
  select.
- A rebase onto `develop`, which the branch needs before it merges and which is done
  separately.
