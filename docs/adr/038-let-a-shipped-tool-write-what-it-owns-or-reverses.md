---
status: Accepted
date: 2026-11-27
scope: [.agents/skills/, hooks/, scripts/frontmatter.py, skills/]
summary: A tool shipped with a skill may write what it wholly owns — a generated index, a field with one right value given the command, a filename or heading number, its own fixed template, and text the agent passed to it verbatim — and the mutation tool may make an edit to a consumer's file that the agent specified verbatim, provided the file is one Git tracks and can restore byte for byte, the tool first points a ref under refs/mutation-testing/ at a snapshot of it and refuses where that ref exists, so one such edit is in progress in a work tree at a time, writes nothing else in the work tree, keeps no state outside the repository, and puts the file back before every exit it can catch, leaving the caller to run git restore from the ref after any other; no shipped tool leaves any other text in a consumer's file changed, a second tool making such an edit needs its own ADR, and the repository reaches the ADR frontmatter parser through a symlink into the skill, not a copy or an import by path.
revisit-when: A shipped tool needs to leave text outside the kinds listed here changed after it exits; a file a shipped tool edited and should have put back reaches a commit still changed; a shipped tool needs more than one such edit in progress in a work tree at once; a shipped tool needs to make such an edit to a file Git does not track or cannot restore exactly; a tool that makes such an edit must support a stack whose caches of the edited code it cannot clear; another tool needs to make such an edit; or nothing under scripts/ imports the frontmatter parser any longer.
---

# 038: Let a shipped tool write what it owns, or what it reverses

## Context

[ADR 017][] required code shipped with a skill to report rather than edit. [ADR 023][]
narrowed that clause to four kinds of write a tool wholly owns, and kept one prohibition:
a shipped tool never rewrites a sentence the agent wrote. Its `revisit-when` named the
condition that would reopen it: "A shipped tool needs to rewrite a sentence the agent
wrote".

[`mutate.py`][] met that condition. It is the mutation tool
[`.agents/rules/testing.md`][] requires after adding a check. The agent names a file, the
exact text of one check, and a replacement. The tool replaces that text in the file, runs
a test command, writes the original bytes back, and reports whether a test failed. When
this ADR was written it lived in `scripts/dev/`, outside the paths ADR 017 and ADR 023
bind. Shipping it as a `mutation-testing` skill would move it under both.

The replacement is "A value the agent passed on the command line, written verbatim",
which is ADR 023's fourth kind. The file is not the tool's. It is a consumer's source
file, and the text replaced is a line somebody wrote. ADR 023 argued its prohibition from
prose, and its reasoning applies to any text a tool does not own. Read that way, ADR 023
forbids the tool.

The same steps by hand are an edit, a test run, and a restore. The restore is the step
that fails: a mutated file left behind is the input to whatever runs next, and that is
usually a commit. `mutate.py` restored from a `finally` and from handlers for `SIGTERM`
and `SIGHUP`, with three gaps:

- It could not restore after a kill it cannot catch, such as `SIGKILL`. Its documentation
  prescribed `git restore`, which also discards the check under test where that check is
  unstaged, as it is when the mutation runs before the commit.
- It wrote the mutated file before it installed the handlers, so a signal between the two
  left the file mutated.
- Putting the bytes back did not put the tree back. CPython accepts a cached bytecode
  file where the source has the same size and the same modification time in whole
  seconds. A same-length mutation restored within one second left the mutated bytecode
  valid, and the next run executed it. A review of this ADR reproduced that on Python
  3.13.

## Options

### Option 1: Do nothing

Keep ADR 023 as written. The mutation tool stays in `scripts/dev/` and does not ship, or
ships as a reporter that prints the steps for the agent to carry out.

**Pros:** One rule covers every shipped tool, and no shipped tool writes to a consumer's
file.
**Cons:** A consumer's agent makes the edit and the restore by hand, which is the failure
the tool was written to remove.
**Risks:** An agent forgets the restore.

### Option 2: Admit an edit the tool reverses (Accepted)

A fifth kind of write joins ADR 023's four. The mutation tool may edit a consumer's file
where all of these hold:

- The agent passes the file, the text to replace, and the replacement, and the tool
  writes the replacement verbatim. The text to replace must match exactly once, and the
  tool refuses where it does not.
- The file is one that Git tracks and can put back byte for byte, the executable bit
  included. The tool checks this before the edit, and refuses where it does not hold.
- Before the edit, the tool stores a snapshot of the file in the repository and points
  a ref under `refs/mutation-testing/`, named for the work tree, at it. It refuses
  where that ref already exists. The refusal tells a run still in progress from one
  that did not finish, and for the second it prints the commands that put the file
  back.
- The tool puts the file back and deletes the ref before it exits, on every exit it can
  catch: a return, an exception, and the signals `SIGINT`, `SIGTERM`, and `SIGHUP`.
  After any other exit the caller puts the file back, with `git restore` from the ref.
  The caller is the agent that ran the tool, or the user where the agent's harness
  ended first.
- Where the tool cannot write the file back, it keeps the ref, says so, and exits with
  a code of its own.
- Once the tool has put the file back, no later run executes the edited code. The tool
  handles every cache from which a later run would, on the stack it supports, and names
  those caches.
- The tool writes nothing else in the consumer's work tree. In the repository it writes
  the ref and the snapshot's objects, and not the index. Outside the repository it
  writes only a temporary file that it deletes before the edit, and it keeps no state.
  What the command it runs writes is the command's, as it would be in a run without the
  tool.

A run may make several such edits one after another. Each meets the conditions in turn.

**Pros:** The agent's judgement stays where it was, in choosing the check and the
replacement. The edit a consumer can lose work to is made by code with tests, not typed.
**Cons:** A shipped tool writes to a file it does not own. For the length of one test
run, the working tree holds a change nobody asked to keep. Only one such edit can be in
progress in a work tree, and putting the file back overwrites anything an editor, a
formatter, or another agent wrote to it during the run.
**Risks:** A kill the tool cannot catch leaves the file edited until the caller runs the
recovery commands, or the next run in that work tree refuses. An output that no later
run executes, such as coverage data or a snapshot file, keeps what the test command
derived from the edited code. While the ref exists, `git push --mirror` sends the
snapshot, and the snapshot's objects stay in the repository until Git prunes them.
Nothing stops the caller running the recovery commands under a run that is still going,
which gives that run a wrong verdict; `git restore` takes no lock of the tool's. A later
tool cites this kind for an edit it only mostly reverses.

### Option 3: Mutate a copy of the tree

Copy the consumer's tree to a temporary directory, mutate the copy, and run the test
command there. The tool never touches the consumer's file.

**Pros:** ADR 023 stands as written. No kill can leave the consumer's file mutated. The
copy is discarded, so no cache in the consumer's tree holds the mutated code, nothing
written to the file during the run is overwritten, and runs do not block each other.
**Cons:** The check under test is uncommitted, so a `git worktree` would not hold it, and
the copy must take the working tree as it stands. A suite also needs what Git ignores,
such as a virtual environment or installed packages, and the tool must either copy that
or rebuild it on every run. A test command that names an absolute path runs against the
original.
**Risks:** A copy that differs from the tree reports a verdict about code the consumer
does not have.

## Decision

Option 2. ADR 023 drew its line "at the sentence the agent wrote, because that is where a
single right answer stops". A reversed edit leaves one right answer behind, the bytes the
file held before, and the tool holds them. What ADR 023 protected was the content of a
consumer's file after the tool exits, and that protection stands.

Option 3 removes the risks that Option 2 only bounds, and it costs more than it buys at
this size. The skill's first version runs one mutation on one file at a time, for Python
with `unittest`. There the tool handles the one cache that matters, CPython's bytecode,
and a snapshot of one file covers what a copy of the tree would. The snapshot lets the
caller undo an edit that outlived the tool. It does not stop the edited file being
committed first, and noticing depends on the agent seeing the kill or on a later run in
the same work tree.

Git holds the snapshot, and the tool holds nothing. The skill as first built kept the
original in a per-user state directory and put the file back itself after a kill. That
copy needed a hash, two locks, a refusal that blocked every project while any copy
existed, and two recovery flags, and most faults that reviews found were in that
machinery. The maintainer set three constraints that remove it: the
caller owns the run and its recovery, a run and its recovery use one harness, and Git
is the backstop. Recovery therefore covers the common failures and no more.
The revisit conditions about a commit, about edits in progress at once, and about
another stack name the arrivals that would move this decision to Option 3.

The fifth kind is admitted for the mutation tool. A second tool that needs to make such
an edit records that in its own ADR, which says whether these conditions fit it.

This ADR supersedes ADR 023 rather than sitting beside it. ADR 023 said "never", and a
second decision in force that says "except" would leave a reader of either with half the
rule. "A sentence the agent wrote" is read here as any text in a consumer's file outside
the kinds listed. ADR 023's four kinds carry forward unchanged:

- A file generated from other files, such as the index.
- A field with one right value given the command: `status`, `superseded-by`,
  `revisit-discharged-by`, a filename, a heading number, or a reference-link target that
  names a renumbered file.
- The skill's own fixed template.
- A value the agent passed on the command line, written verbatim.

Striking through a spent condition, moving the `(Accepted)` marker, and writing citations
stay with the agent. So do ADR 023's rules for the tools it covered:

- Every subcommand of the ADR tool documents its write set, and the skill's tests assert
  that `check` and `for` write nothing.
- The ADR tool regenerates the index behind the agent only after the agent's own edit
  under `docs/adr/`, or from a command the agent ran. A hook that checks after a shell
  command reports and does not write.
- The repository reaches the ADR frontmatter parser through the symlink
  `scripts/frontmatter.py`. A copy in each place, held identical by a test, brings back
  the duplication that [ADR 011][] retired. An import across the boundary by path makes a
  script's imports depend on how it was invoked, and feeds the shipped tree from the
  unshipped one. The `scope` names the symlink because replacing it with a file is the
  breach.

Two assumptions sit under the fifth kind. The tool is the only writer of the file for the
length of the run. And the tool runs on a POSIX system, where the signals the conditions
name exist.

## Consequences

- ADR 023 is `Superseded` by this ADR. ADR 017 gains a Consequences bullet that points
  here, and its other two clauses stand as written.
- Citations of ADR 023 in ADR 022, ADR 034, ADR 035, and two backlog items resolve through
  its `superseded-by`. ADR 034 cites the prohibition, which still holds for the ADR tool
  under this ADR. The others cite rules carried forward unchanged.
- The mutation tool changes when it moves into the skill, because the tool in
  `scripts/dev/` does not meet the conditions. It checks that Git can restore the file,
  claims the ref before the edit, installs its handlers before it writes, and keeps a
  later run from executing bytecode compiled from the mutated source.
- The tool's tests must cover each of those, the restore on each exit the tool can
  catch, and a recovery by the printed commands after a `SIGKILL`.
- Git joins Python as a prerequisite of the skill. A file outside a repository, a
  repository with no commit, an untracked file, a file Git cannot restore exactly, and
  a file on a file system that cannot lock cannot be mutated.
- The skill tells the agent to make sure no run is still going before it recovers. A
  harness can move a long command to the background without a signal, and the tool's
  refusal of a second run is what tells a live run from one that did not finish, so the
  check is to start the tool again.
- The skill and `.agents/rules/testing.md` tell the agent to recover after a kill with
  the commands the tool printed, which name the ref. A plain `git restore` of the file
  is still wrong: it restores from the index and discards the check under test.
- A recovery by `git restore` stamps the file with the time of the restore, where the
  tool sets the original time back. Bytecode compiled from the edit, where something
  wrote it in spite of the tool, then stays valid only if the restore lands in the
  second the tool stamped on the mutated file.
- A work tree moved after a run that did not finish gets a new ref name, so the next
  run there is not refused. A removed work tree leaves its ref behind.
- Which signal a harness sends when it stops a long command was not established. One
  observation in Claude Code on 2026-11-27 saw `SIGTERM` on an explicit stop, which the
  tool catches. The skill tells the agent to give the command more time than the tool's
  own bounds allow, so that the tool's timeout fires first.

## Revisit watch

- 2026-12-05: The `mutation-testing` skill was built and reviewed, and it has not been
  released. None of the revisit conditions has fired in use. Three findings from the
  build bear on them.
  - The in-place edit needed these guards: a saved copy of the original with a hash, a
    refusal while any saved copy exists, a run lock on the state directory, a second
    lock on the source file, handlers for `SIGINT`, `SIGTERM`, and `SIGHUP`,
    `--restore` and `--discard`, a moved modification time with
    `PYTHONDONTWRITEBYTECODE`, and caps on the suite's CPU time and address space.
  - A test analyst found four faults that exist only because the tool edits the real
    file. Two runs under different state directories left one file mutated with no
    copy. `--restore` during a live run gave that run a wrong verdict. A file the user
    could not write was found out only after the baseline. A relative `XDG_STATE_HOME`
    put the copy inside the consumer's tree. Each is now closed.
  - The lock on the source file does not close one case: a run killed under one state
    directory, followed by a run under another, sees no lock and no copy.
  - The tool does not clear one cache of the edited code on the stack it supports:
    unchecked hash-based `.pyc` files, which a project has to opt into. This bears on the
    condition about caches the tool cannot clear. It is item 9 of
    [the backlog item on generalising the tool][].

  One measurement of how the Claude Code harness stops a command was taken on
  2026-12-05, in the cloud session that built the skill. A foreground command that
  reached the shell tool's time limit was moved to the background, and no signal was
  sent. An explicit stop sent `SIGTERM`, and a process that ignored `SIGTERM` was gone
  within 5 seconds.

- 2026-12-14: Before the skill merged, this ADR was rewritten to keep the snapshot in
  Git. The saved copy, its hash, the lock on the state directory, the refusal while
  any copy exists, `--restore`, and `--discard` in the entry above are gone, and so are
  the faults that entry lists against state directories. The lock on the source file
  stays, and it now tells a live run from one that did not finish. Three review rounds
  ran the design against Git 2.43. They found that a ref under `refs/worktree/` is not
  kept by `git gc` in another work tree, and that `git stash create` fails on an
  unrelated `git add -N` entry, which is why the snapshot holds one file and the ref is
  shared. macOS rejects the cap on address space, so the tool applies that cap only
  where the system accepts it, as [ADR 039][] records.

  The comparison of this option with Option 3 and with an import overlay is recorded in
  [the backlog item on not editing the file in place][]. The decision stands until that
  work records another.

- 2026-12-30: [ADR 048][] met the first condition. Its ledger tool leaves text outside
  the kinds listed here: files it creates and wholly owns in a directory the user named,
  which may be inside a consumer's work tree. ADR 048 admits that kind for that tool, and
  admits a commit and a push from a clone the tool made itself. Neither is
  an edit to a file that a consumer wrote, so the rule here on such edits is unchanged.
  The condition stays live for the next tool.

[`.agents/rules/testing.md`]: ../../.agents/rules/testing.md
[ADR 011]: 011-make-scripts-a-package.md
[ADR 017]: 017-move-a-skills-deterministic-steps-into-shipped-code.md
[ADR 023]: 023-let-a-shipped-tool-write-what-it-wholly-owns.md
[ADR 039]: 039-apply-a-resource-cap-only-where-the-system-accepts-it.md
[ADR 048]: 048-keep-reflection-s-cross-session-evidence-in-a-ledger-the-user-owns.md
[`mutate.py`]: ../../skills/mutation-testing/mutate.py
[the backlog item on generalising the tool]: ../backlog/generalise-the-mutation-tool.md
[the backlog item on not editing the file in place]: ../backlog/investigate-not-editing-the-file-in-place.md
