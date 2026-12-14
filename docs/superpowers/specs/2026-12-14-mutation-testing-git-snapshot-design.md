# Let Git hold the mutation tool's safety copy

> Design for a rework of `skills/mutation-testing/` on the branch that adds the skill.
> Written 2026-12-14, after the review of pull request 118. Delete this file on the
> branch before the pull request merges.

## The problem

`skills/mutation-testing/mutate.py` edits a source file in place, runs the tests, and
puts the file back. To survive a kill between the edit and the restore, the tool keeps
its own record of the original: a copy under `$XDG_STATE_HOME/phx-mutation-testing`.
That copy needs a hash, a refusal while any copy exists, a lock on the state directory,
handlers for three signals, and the `--restore` and `--discard` flags. Most of the faults
that reviews found were in that machinery.

The copy also conflicts with ADR 039, which landed while the branch was open. ADR 039
puts a skill's per-user state under the plugin's data directory, falls back to the
temporary directory, and forbids skill text from naming a state directory. A copy that
is the only record of a user's file fits none of those.

## Three constraints that the maintainer set

1. **The caller owns the run.** If the tool ends early, the agent that called it puts the
   file back. If the harness ends before the agent can, the user does.
2. **One harness for one run.** Starting a run in one harness and recovering in another
   is not supported.
3. **Git is the backstop.** The tool works only on a file that Git tracks, so one Git
   command undoes the worst case. Recovery handles the common failures and the fairly
   unusual ones, and no more.

## The design

The tool asks Git for a snapshot before it edits, and points a ref at the snapshot.
Recovery is `git restore` from that ref. The tool keeps no state of its own.

### One run, step by step

1. **Check the file.** The tool refuses, with exit 2, unless the file is inside a Git
   work tree, Git tracks the file, and the repository has a commit. A file added with
   `git add -N` counts as untracked. The refusal says to `git add` the file.
2. **Take the snapshot.** The tool runs `git stash create`. That command builds a commit
   that holds every tracked file as it is now, staged and unstaged changes included. It
   changes no file, leaves the index alone, and adds nothing to `git stash list`. Where
   the tree has no changes, `git stash create` prints nothing, and the tool makes the
   commit from the tree of `HEAD` with `git commit-tree`. Either way the commit's message
   names the file.
3. **Claim the ref.** The tool creates `refs/worktree/mutation-testing/snapshot`, which
   points at the snapshot. It creates the ref only where none exists, which Git does
   atomically. Where the ref exists, the tool refuses with exit 2: an earlier run in this
   work tree is still going, or did not finish.
4. **Run the baseline.** This step is unchanged. Where the baseline refuses, the tool
   deletes the ref first.
5. **Check the file again.** The tool runs `git diff --quiet` between the snapshot and
   the file. Where they differ, the file changed during the baseline. The tool deletes
   the ref and refuses.
6. **Mutate, test, and put back.** The tool writes the mutation, runs the tests, and
   writes the original bytes back from memory, as it does today. It then deletes the
   ref.
7. **Report.** The verdicts and their exit codes are unchanged.

The ref sits under `refs/worktree/` so that each linked work tree has its own. A ref
anywhere else under `refs/` is shared by every work tree of the repository. One run
would then block the others, and a recovery command run in the wrong work tree would
restore the wrong copy of the file.

### When the run ends early

**A signal the tool can catch.** `SIGINT`, `SIGTERM`, and `SIGHUP` stop the test command,
put the file back, and delete the ref. The tool then exits with 128 plus the signal's
number. It no longer re-raises the signal to die by it.

**Anything else.** The ref stays. The next run in that work tree refuses and prints the
commands to run:

```
git diff refs/worktree/mutation-testing/snapshot -- <file>
git restore --source=refs/worktree/mutation-testing/snapshot --worktree -- <file>
git update-ref -d refs/worktree/mutation-testing/snapshot
```

The first command shows what the restore will undo. The file can hold the mutation, or
it can hold the user's own later edits, and only the user can tell which. The second
puts the file back to the snapshot and leaves the index alone. The third releases the
work tree for the next run.

The tool also prints those commands on stderr when it claims the ref, so a caller that
sees the run die has them without a second invocation.

**The write-back fails.** The tool exits 3, as today, and prints the same commands.

### What the tool no longer has

- The copy store, its hash, and its staging directories.
- The state directory, and every use of `XDG_STATE_HOME`.
- `--restore` and `--discard`.
- The lock on the state directory, and the lock on the source file. The ref is the
  lock, for one work tree, and two work trees do not share a file.
- The refusal while any copy exists, for any file in any project.
- The signal handler that restores from inside the handler, with the rules that keep it
  safe there.

### What stays as it is

- The baseline run and its refusals.
- The runner: bounded output, the deadline, and the stop of the test command's group.
- The parser, the four verdicts, and exit codes 0, 1, and 2.
- An early check that the user can write the file. Today the lock on the source file
  makes that check as a side effect, so the rework makes it directly.
- The bytecode handling: the moved modification time and `PYTHONDONTWRITEBYTECODE`.
- The refusal of a file the user does not own.

## What was checked

These were run in a scratch repository on Git 2.43, on Linux:

- `git stash create` left file modification times and the index unchanged, including
  for a file with both staged and unstaged changes, and `git stash list` stayed empty.
- The snapshot held the file's working-tree bytes. After a mutation, `git restore
  --source=<snapshot> --worktree` put the file back byte for byte and left the index
  unchanged.
- A commit that only the ref reaches survived `git gc --prune=now`.
- Creating the ref a second time failed with "reference already exists".
- A ref under `refs/worktree/` in the main work tree was not visible from a linked work
  tree. A ref under `refs/mutation-testing/` was.
- `git stash create` printed nothing for a clean tree, failed for a file added with
  `git add -N`, left out an untracked file, and failed in a repository with no commit.

Not yet checked: that `git gc` in a linked work tree keeps a commit that only that work
tree's ref reaches. The plan checks it before any code depends on it.

## What this does to the decisions

- **ADR 042** is rewritten on this branch, not superseded, because it has not merged.
  Its condition changes from "save a copy outside the consumer's tree" to "edit only a
  file that Git tracks, after a ref points at a snapshot of it". It gains one permitted
  write: the ref, inside `.git`.
- **ADR 039** stands as written. The tool has no per-user state, and `SKILL.md` and the
  README stop naming a state directory.
- **Git becomes a prerequisite** of the skill, beside Python.

## What this does to the backlog

`docs/backlog/generalise-the-mutation-tool.md` has items that exist only because of the
copy store: the stray staging directories, the per-user state directory that blocks
every project, the directory that is not a readable copy, the copy whose recorded path
resolves differently, the refusal that names one copy of several, and the run under
another state directory. The plan deletes each item the rework closes, and rewords the
ones it changes.

`docs/backlog/investigate-not-editing-the-file-in-place.md` lists the copy store's guards
as the case for a design that never writes the file. The plan rewrites that list. The
comparison is still worth making, because the tree is still wrong for any other reader
while a run is in progress.

## What a consumer loses

- A file outside a Git repository cannot be mutated.
- A new file must be added to the index first.
- A second run in the same work tree waits for the first, as today. Runs in other
  projects, and in other work trees of the same repository, no longer wait.
- After a kill, recovery is three Git commands that the tool printed, not one flag.

## Open question: the caps on the test command

The tool caps the test command's address space at 2 GiB and its CPU time at 600 seconds.
macOS rejects the address-space cap, so every run there refuses (backlog item 26). The
CPU cap exists to stop a test command that outlives a killed tool.

The constraints above make both caps less necessary: a kill is now recoverable, and
`SKILL.md` already tells the caller how to find and stop a test command left running.
The address-space cap still protects a Linux machine from a mutation that allocates
without bound.

Recommendation: apply each cap where the operating system accepts it, and carry on
without it where the system refuses. The tool then runs on macOS, and Linux keeps its
protection. `SKILL.md` says which cap each platform has. This needs the maintainer's
decision, since backlog item 26 routes platform support to an ADR of its own.

## How it is tested

- The unit tests for the copy store, the state-directory lock, `--restore`, and
  `--discard` are deleted with the code.
- New tests cover each refusal in step 1, the clean tree, the claimed ref, the ref's
  release on every refusal and every caught signal, and the printed recovery commands.
  Each fixture is a real Git repository in a temporary directory.
- An end-to-end test kills the tool with `SIGKILL` during the mutated run, runs the
  three printed commands, and compares the file with its original bytes.
- One end-to-end test runs in a linked work tree, and shows that a run in the main work
  tree is not refused.
- The drift test keeps `SKILL.md` and `mutate.py` in agreement on the ref's name and on
  the recovery commands.
- Each new check is mutation-tested with the tool, as `.agents/rules/testing.md`
  requires.
