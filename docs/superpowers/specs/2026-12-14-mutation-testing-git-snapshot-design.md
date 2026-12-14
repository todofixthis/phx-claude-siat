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

The tool stores a snapshot of the file in Git before it edits, and points a ref at the
snapshot.
Recovery is `git restore` from that ref. The tool keeps no state of its own. Where Git
could not put the file back byte for byte, the tool refuses before it edits anything.

### One run, step by step

Every Git command runs with `git -C` on the directory that holds the file, so a file in
a submodule uses the submodule's repository.

1. **Resolve and check the file.** The tool resolves a symbolic link to the file it
   names, and works on that file from here on. It refuses, with exit 2, unless the file
   is inside a Git work tree, Git tracks the file, and the repository has a commit. The
   refusal says to `git add` the file. It also refuses a file with the skip-worktree or
   assume-unchanged bit, which `git ls-files -v` shows. With either bit, the recovery
   commands fail or show no difference. The tool then takes the lock on the file that it
   takes today, and holds it for the whole run. Where the file system cannot lock the
   file, the tool refuses. Today it carries on without the lock.
2. **Take the snapshot.** The tool builds a commit that holds only this file, from
   Git plumbing. `git hash-object -w --path` writes the file's blob. A temporary index,
   `git update-index --add --cacheinfo`, and `git write-tree` give a tree that holds
   only this path. `git commit-tree` wraps the tree, with `HEAD` as the parent and a
   message that names the file by its path from the top of the work tree. The file's
   mode in the tree comes from the file itself, or from the index where `core.fileMode`
   is false. The tool supplies the author and committer for the commit, so it needs no
   Git identity from the user. None of this reads or writes the repository's own index.
3. **Check that Git can put the file back.** The tool runs
   `git cat-file --filters <snapshot>:<path>`, which prints the bytes that a restore
   from the snapshot would write. It compares them with the file's bytes. Where they
   differ, the tool refuses and says that Git cannot restore this file exactly. This
   check refuses a file with mixed line endings under `core.autocrlf`, and a file whose
   clean filter does not round-trip.
4. **Claim the ref.** The tool creates `refs/mutation-testing/<id>`, which points at its
   commit. `<id>` is a short hash of the resolved path of the work tree's top
   directory, so each work tree of a repository has its own ref. Git creates the ref
   only where none exists, and does so atomically. Where the ref exists, the tool refuses with exit 2, as "When the
   ref is already there" describes. The tool prints the recovery commands on stderr as
   soon as it holds the ref.
5. **Run the baseline.** This step is unchanged.
6. **Check the file again.** The tool compares the file's bytes with the bytes it read,
   as it does today, and refuses where the file changed during the baseline.
7. **Mutate, test, and put back.** The tool writes the mutation, runs the tests, and
   writes the original bytes back from memory, as it does today.
8. **Release the ref and report.** The verdicts and their exit codes are unchanged.

From step 4 on, every way out of the tool that it can catch releases the ref: a
refusal, a caught signal, and an unexpected exception. The tool deletes the ref only
while it still points at this run's commit, which `git update-ref -d <ref> <commit>`
checks. A ref that cannot be deleted is an exit 3, with the commands printed.

### Why the ref is named for the work tree

A ref under `refs/worktree/` is private to one work tree, which is the scope a run
needs. But `git gc --prune=now` in one work tree does not treat another work tree's
private refs as reachable. In a test it deleted the snapshot, and every later `git gc`
in the ref's own work tree then failed. A ref under `refs/mutation-testing/` is shared,
and every work tree's `git gc` keeps what it points at. Naming the ref for the work tree
gives each one its own ref without that fault.

The shared ref has two costs that a private one did not:

- **It can leave the machine.** `git push --mirror` pushes every ref, this one included.
  The ref exists only during a run and after a run that did not finish. In that window,
  a mirror push sends the snapshot, which holds this one file as it stood, uncommitted
  changes included. An ordinary `git push` does not send it.
- **It is tied to the work tree's path.** After a run that did not finish, a work tree
  that is moved or renamed gets a new `<id>`. The next run there finds no ref and takes
  the file as it stands for the original. Recover before moving a work tree. A work
  tree that is removed leaves its ref behind, and
  `git for-each-ref refs/mutation-testing` lists such refs.

### What the snapshot changes

The snapshot adds objects to the repository, which stay until the ref is released and
Git next prunes. It changes no file in the work tree, and it does not touch the index.

### Why not `git stash create`

`git stash create` builds the same kind of commit for the whole tree in one command,
and the design first used it. A review found four costs. It refreshes the index and
runs a `post-index-change` hook. It fails while another Git command holds the index
lock. It fails where any file in the tree is added with `git add -N` or is unmerged,
even an unrelated one. Its snapshot holds every uncommitted change in the tree, which
is what a mirror push would send. The tool restores one file, so a snapshot of one file
is enough.

### When the ref is already there

The ref's commit names a file. The tool tries the lock on that file, without waiting.

**The lock is held.** A run in this work tree is still going. The tool refuses with
exit 2 and says to wait for that run. It prints no recovery commands, because a restore
under a live run gives that run a wrong verdict.

**The lock is free.** An earlier run did not finish. The tool refuses with exit 2 and
prints the commands to run:

```
git -C <top> diff refs/mutation-testing/<id> -- <path>
git -C <top> restore --source=refs/mutation-testing/<id> --worktree -- <path>
git -C <top> update-ref -d refs/mutation-testing/<id>
```

`<top>` is the top directory of the work tree, and `<path>` is the file's path from
there, so the commands work from any directory. The first command shows what the
restore will undo. The file can hold the mutation, or it can hold the user's own later
edits, and only the user can tell which. The second puts the file back to the snapshot
and leaves the index alone. The third releases the work tree for the next run.

The printed text also says to retry where `git restore` fails because another Git
command holds the index lock. The path in each command is required: without it,
`git diff` against a one-path tree lists every other file.

### When the run ends early

**A signal the tool can catch.** `SIGINT`, `SIGTERM`, and `SIGHUP` stop the test command,
put the file back, and release the ref. The tool then exits with 128 plus the signal's
number. It no longer re-raises the signal to die by it.

**Anything else.** The ref stays, and the caller runs the three commands that the tool
printed when it claimed the ref. A caller that lost them gets them again from the next
run's refusal.

**The write-back fails.** The tool exits 3, as today, and prints the same commands.

### What the tool no longer has

- The copy store, its hash, and its staging directories.
- The state directory, and every use of `XDG_STATE_HOME`.
- `--restore` and `--discard`.
- The lock on the state directory, and the process ID written into it.
- The refusal while any copy exists, for any file in any project.
- The signal handler that restores from inside the handler, with the rules that keep it
  safe there.

### What stays as it is

- The baseline run and its refusals.
- The runner: bounded output, the deadline, and the stop of the test command's group.
- The parser, the four verdicts, and exit codes 0, 1, and 2.
- The lock on the source file. It now also tells a live run from one that did not
  finish, and it is how the tool learns early that the user cannot write the file.
- The bytecode handling: the moved modification time and `PYTHONDONTWRITEBYTECODE`.
- The refusal of a file the user does not own.

## What was checked

These were run in scratch repositories on Git 2.43, on Linux:

- The one-file snapshot was built while `.git/index.lock` existed and with a
  `git add -N` entry elsewhere in the tree. The bytes of `.git/index` did not change.
- For a file with staged and unstaged changes, the three recovery commands after a
  mutation put the file back byte for byte, and left `git status` and
  `git diff --cached` unchanged.
- `git cat-file --filters <snapshot>:<path>` matched what `git restore --source` wrote
  in every case tried: plain files, `core.autocrlf` with LF, CRLF and mixed endings, a
  clean filter that does not round-trip, `ident`, and the skip-worktree and
  assume-unchanged bits.
- A commit that only a ref under `refs/mutation-testing/` reaches survived
  `git gc --prune=now` run from another work tree. One that only a ref under
  `refs/worktree/` reaches did not.
- Creating a ref that exists failed, and `git update-ref -d <ref> <old>` refused a ref
  that had moved.
- A command with a relative path failed from another directory. The `git -C <top>` form
  worked.
- Recovery from a one-file snapshot was exact, and changed no other path, for a path
  with spaces and non-ASCII characters, a file in a submodule, a sparse checkout, CRLF
  line endings, and a clean filter that round-trips.
- A fixed mode in the snapshot made recovery turn an executable script into a plain
  file. A mode taken from the index restored an executable bit that the user had
  removed and not staged.
- `git restore --source` failed while `.git/index.lock` existed.
- A `flock` on the file read as held while its holder lived, and as free after the
  holder was killed with `SIGKILL`, even with the holder's child still running.
- With the skip-worktree bit and no local edits, `git restore --source` failed with
  "pathspec did not match". With the assume-unchanged bit, the restore worked but
  `git diff` showed nothing.
- `git push --mirror` pushed the ref.

Known and left to the plan: a program that saves by renaming a new file over the old
one, as most editors do, moves the file off the locked inode. The lock then reads as
free while the run is live. The tool already assumes that nothing else writes the file
during a run, and that assumption stays.

## What this does to the decisions

- **ADR 042** is rewritten on this branch, not superseded, because it has not merged.
  Three parts change. Its condition changes from "save a copy outside the consumer's
  tree" to "edit only a file that Git tracks and can restore exactly, after a ref
  points at a snapshot of it". Its list of what the tool may write gains the ref and
  the snapshot's objects. Its statement that only the tool puts the
  file back, and never `git restore`, becomes: the tool puts the file back on every
  exit it can catch, and after any other exit the caller does, with `git restore` from
  the ref.
- **ADR 039** stands as written. The tool has no per-user state, and `SKILL.md` and the
  README stop naming a state directory.
- **Git becomes a prerequisite** of the skill, beside Python.

## What this does to the backlog

`docs/backlog/generalise-the-mutation-tool.md` has items that exist only because of the
copy store: the stray staging directories, the per-user state directory that blocks
every project, the directory that is not a readable copy, the copy whose recorded path
resolves differently, the refusal that names one copy of several, the run under another
state directory, and the lock that names an earlier holder. The plan deletes each item
the rework closes, and rewords the ones it changes.

`docs/backlog/investigate-not-editing-the-file-in-place.md` lists the copy store's guards
as the case for a design that never writes the file. The plan rewrites that list. The
comparison is still worth making, because the tree is still wrong for any other reader
while a run is in progress.

## What a consumer loses

- A file outside a Git repository cannot be mutated, and a new file must be added to
  the index first.
- A file that Git cannot restore exactly is refused. Steps 1 and 3 list the kinds.
- A file on a file system that cannot lock is refused.
- During a run, and after one that did not finish, `git push --mirror` sends the
  snapshot.
- A work tree moved after a run that did not finish loses the tool's refusal, as "Why
  the ref is named for the work tree" describes.
- After a kill, recovery is three Git commands that the tool printed, not one flag.
- Recovery no longer refuses where the file changed after the mutation. The first
  command shows the difference, and the caller decides.
- A refusal for a live run says to wait, and no longer names that run's process ID.

A consumer gains one thing beyond the simpler tool: runs in other projects, and in
other work trees of the same repository, no longer wait for each other.

## The caps on the test command

The tool caps the test command's address space at 2 GiB and its CPU time at 600 seconds.
macOS rejects the address-space cap, so every run there refuses today (backlog item 26).

The maintainer's decision: the tool applies each cap where the system accepts it. On
macOS the test command runs without a memory cap, and Linux keeps its protection. The
footprint watchdog that backlog item 26 describes stays in the backlog.

These follow from running on macOS at all:

- The cap fails inside `preexec_fn`, so the tool must probe for it before the run, or
  catch the failure there.
- The baseline refusals that name the 2 GiB cap, and the drift test that pins it, apply
  only where the cap does.
- `SKILL.md` and the README say that macOS has no memory cap.
- Python 3.12 on macOS has no `os.waitid`, so the fallback that backlog items 24 and 28
  describe becomes reachable.

This container cannot run macOS. The plan tests the probe and the fallback on Linux
with the system call stubbed, and the maintainer's Mac confirms a real run.

## How it is tested

- The unit tests for the copy store, the state-directory lock, `--restore`, and
  `--discard` are deleted with the code.
- New tests cover each refusal in steps 1 to 4, the file's mode, the claimed ref, the
  ref's release on every caught exit, the live and dead cases of a ref that is already
  there, and the printed recovery commands. Each fixture is a real Git repository in a
  temporary directory.
- One test for each kind of file that step 3 refuses.
- An end-to-end test kills the tool with `SIGKILL` during the mutated run, runs the
  three printed commands from another directory, and compares the file's bytes and
  mode, the index, and `git status` with their state before the run.
- One end-to-end test leaves a ref in a linked work tree, runs `git gc --prune=now` in
  the main work tree, and then recovers. It also shows that a run in the main work tree
  is not refused meanwhile.
- The drift test keeps `SKILL.md` and `mutate.py` in agreement on the ref's prefix and
  on the recovery commands.
- Each new check is mutation-tested with the tool, as `.agents/rules/testing.md`
  requires.
