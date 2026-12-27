---
name: mutation-testing
description: Use when you have added or changed a check in Python code and need to know whether a unittest test would fail without it — before committing the check.
---

# Mutation testing

A bundled tool replaces one check in a file, runs the test command, puts the file back,
and reports whether a test failed. You choose the check and the replacement, and act on
the verdict.

## When to use it

After adding or changing a check, before committing it. The tool needs:

- Python code, with tests run by `python -m unittest`. Under any other runner the
  tool's first run of the test command prints no `Ran N tests` line, and the tool refuses
  before mutating anything.
- Git, and a file to mutate that Git tracks, in a repository with at least one commit.
  Run `git add` on a new file first.
- A POSIX system: Linux or macOS. The tool is tested on Linux, and on macOS with Python
  3.13 to 3.15. Python 3.12 on macOS is untested: use it if it is what you have, and say
  in your report that the run was on that untested combination. macOS rejects the tool's
  memory cap, so there the tool runs the test command without it.
- `python3` 3.12 or newer to run the tool.
- The file to mutate owned by the user running the tool, because the tool sets the file's
  modification time. The tool refuses a file it does not own, unless it runs as root.

Where any of these does not hold, say so and stop. Don't mutate the file by hand instead.

## Run it

This skill's directory is `${CLAUDE_SKILL_DIR}`. If that shows a variable's name and
not a path, your harness has not filled it in: wherever the name appears below, use
the directory your harness reported for this skill, the one holding this `SKILL.md`.

Run from the directory the test command expects:

```
python3 ${CLAUDE_SKILL_DIR}/mutate.py --file src/pkg/module.py \
    --anchor 'if not target.exists():' --with 'if False:' \
    -- python3 -m unittest tests.test_module
```

`--anchor` is the exact text to replace, indentation included, and must appear once in
the file; where it appears more often, extend it with surrounding lines. `--with` is its
replacement. Where either value starts with `-`, join it to its flag with `=`, as in
`--with=-x`. The test command goes last, after `--`. The tool reads the verdict from the
test command's stderr, where unittest writes its results, so never redirect the test
command's stderr.

The tool runs the test command twice: once on the unmutated file, which must pass and run
at least one test that is not skipped, then once on the mutation. So pass the narrowest
test command that covers the check, usually one test module.

Each run of the test command stops at 300 seconds, so allow 660 seconds for one run of
the tool. Run the tool in the background and wait for it to exit. Run it in the
foreground only where two runs of the test command are known to fit inside the shell
tool's time limit. The test command's CPU time is capped at 600 seconds, and its address
space at 2 GiB where the system accepts that cap. macOS was measured to reject it; where
a system does, the tool drops the cap and says so once on stderr.

Pick a mutation that still parses: `if False:` in place of a condition, `pass` in place
of a statement, never a deleted line.

The verdict is the first word of the first line of stdout; exit 1 covers three verdicts,
so a script reads that word as well as the exit code. To check several mutations, write a
script that runs them one after another, never in parallel: the tool refuses a second run
in a work tree while one is in progress there. Stop the script at the first exit other
than 0 or 1.
Run the script in the background, allow 660 seconds for each mutation in it, and split a
long list so that each script fits inside the shell tool's limit on a background command.

## Read the exit code

- `0` — CAUGHT. A test failed, and the tool names the failing tests. A test marked as an
  expected failure that passed under the mutation counts as failed; of several such tests,
  the tool names only the first. The check is covered; no
  second run is needed.
- `1` — MISSED, INVALID or UNKNOWN. The check is not shown to be covered. Act on the
  verdict below; never read exit 1 as a pass.
- `2` — a refusal: this run left nothing mutated. The message says why and what to do; do
  that. Where the test command failed on the unmutated file, or printed no `Ran N tests`
  line, the end of its output is on stderr above the message. Where the message names a
  cap, follow the last paragraph of "Limits". Where the message says another run is
  mutating a file, or that an earlier run did not finish, go to "After a run that did not
  finish". Where it says the file "does not contain the anchor", you have not edited the
  file since your last run, and the file holds the `--with` text, that run may not have
  finished: go to "After the work tree moved", under "After a run that did not finish".
  Never fix unrelated failing tests to get a run.
- `3` — the tool could not finish putting things back, or failed unexpectedly. The file
  may still hold the mutation, or the tool's ref may be left. Fix the cause the message
  names, then go to "After a run that did not finish". Where the tool failed unexpectedly,
  also report the traceback, and stop once the file is back.
- `128 + N` — a signal the tool catches stopped it: 129 for `SIGHUP`, 130 for `SIGINT`,
  143 for `SIGTERM`. It prints "stopped by signal …; the file is as it was" on stderr and
  nothing on stdout. The file is back and the ref is gone. There is no verdict: run it
  again.

**MISSED**: every test passed without the check. Where the test command was narrower than
the whole suite, run again with the whole suite before believing MISSED: a narrow command
shows only that it does not cover the check. Where you already know the whole suite takes
longer than 300 seconds to run, don't run it to prove that: widen the test command to the
test modules that import the file instead. Where the wider run is refused for any reason,
widen instead to the passing test classes in the modules that import the file. Where that
cannot be done, report the MISSED as "not covered by <the narrower command>", say that the
wider run was refused and why, and stop. Once the widest run you could make reports
MISSED, suspect the test before the check: the usual cause is an assertion that holds for
the correct and the mutated code alike. Read it again and ask what value it takes under
both, rather than adding a second test beside it. Where no test reaches the check at all,
write one.

**INVALID**: the mutated source does not import, so it tested nothing. The tool prints up
to the last 40 lines of the test command's output, and at most 8192 bytes, to stderr under
a header, and the import error is there. Choose a replacement that parses and run again.

**UNKNOWN**: the run proved nothing either way. The verdict line says why: the test
command timed out, was killed by a named signal, exited with a code but named no failing
test, printed no `Ran N tests` line, or passed with different counts from the unmutated
run. The tool prints the end of the test command's output to stderr, as for INVALID, or
says it printed none. Act on the first of these that applies:

- Every test passed, but the counts differ: under the mutation the test command ran fewer
  tests than on the unmutated file, or skipped more. A test that did not run did not test
  the mutation. The output shows which tests were skipped. Pick another mutation for that
  check, one that leaves the tests' skip conditions alone.
- It timed out, and the same test command takes most of the 300 seconds on the unmutated
  file: it was only slow on the mutation. Narrow the test command and run again.
- It timed out otherwise: the mutation removed a loop guard or an exit condition. The
  output shows where the test command was when it stopped. Pick another mutation for that
  check.
- The output ends in a `SyntaxError`, or another exception raised while importing the
  mutated file: the mutation does not import. A test command that names a module rather
  than discovering tests reports this as UNKNOWN; an `ImportError` still reports INVALID.
  Choose a replacement that parses.
- The verdict line names the tool's cap on CPU time, and the run took minutes: the test
  command was killed by `SIGKILL` or `SIGXCPU`, or exited 137 or 152, and most likely
  reached that cap, which a test command that keeps several cores busy reaches sooner.
  A wrapper's exit 137 is `SIGKILL`, and its exit 152 is `SIGXCPU`. The cap sends
  `SIGKILL` on Linux and `SIGXCPU` on macOS. Where the signal is the other platform's,
  something else sent it, though the verdict line still names the cap: treat it as the
  crash below. Otherwise, narrow the test command and run again. Where it cannot be
  narrowed, report that the tests use more CPU time than the tool allows, and stop.
  Where the run ended within seconds, the cap was not the cause: treat it as the crash
  below.
- Anything else is a crash. Run the same command once more. If it reports UNKNOWN again,
  pick a different mutation of the same check, and say in your report that the first one
  crashed the test command.

## After a run that did not finish

Before it writes the mutation, the tool commits a snapshot of the file as it is on disk,
uncommitted changes included, and points a ref under `refs/mutation-testing/`, named for
the work tree, at it. The snapshot changes neither the work tree nor the index. The tool
puts the file back and deletes the ref on any exit it can catch, `SIGTERM` included. A
kill it cannot catch, such as `SIGKILL` or an out-of-memory kill, can leave the file
mutated, and leaves the ref. While the ref exists, the tool refuses every run in that work
tree.

As soon as it holds the ref, the tool prints the commands that put the file back. Never
run them from that output: a harness can move a long command to the background without
any signal, so a run that seems to have ended may still be going, and a restore under a
live run gives it a wrong verdict.

Instead, run the tool again with the same arguments, from the same directory. Where its
refusal says that another run is mutating a file, that run is alive and puts the file
back itself: wait for it to exit, then run again, and never recover under it. The file
it names, as a path from the top of the work tree, can be another file than yours. Where
you cannot wait, stop that run with `kill <pid>`, never `kill -9`, and wait for it to
exit. To find its process ID, filter by the file name at the end of that path:

```
ps -Ao pid,ppid,args | grep -F -- 'module.py' | cut -c1-300
```

Stop only a `mutate.py` line whose `--file` is that file. Ignore the `grep` line itself,
and any shell whose command line merely contains the name.

Where the refusal says that an earlier run did not finish, it prints three commands, with
the work tree's top directory, the ref and the file's path filled in:

```
git --literal-pathspecs --no-pager -C <top> diff refs/mutation-testing/<id> -- <path>
git --literal-pathspecs -C <top> restore --source=refs/mutation-testing/<id> --worktree -- <path>
git -C <top> update-ref -d refs/mutation-testing/<id>
```

Run them in order, as printed. The first shows what the restore will undo, and exits 0
whatever it shows, so read its output. Where it shows anything beyond the `--anchor` text
replaced by the `--with` text, the file holds later edits that the restore would lose:
stop and ask the user before the second command. The second puts the file back from the
snapshot and leaves the index alone. Where it reports that the index is locked, wait for
the other Git command and run it again; where it still reports the lock after a minute
and no Git process is running, stop and ask the user. The third deletes the ref.

Then stop any test command the killed run left running on the mutated code, in a session
of its own. A test command using CPU stops by itself after 600 seconds of CPU time; one
that is waiting never stops. Find it by words from its command line:

```
ps -Ao pid,ppid,args | grep -F -- 'unittest tests.test_module' | cut -c1-300
```

Ignore the `grep` line itself, and any shell whose command line merely contains the words.
A line is the killed run's only where no `mutate.py` process is among its ancestors: a
wrapper such as `uv run` puts a process between a live run and its test command. Follow
a line's parent IDs up, with its process ID in place of `<pid>`:

```
p=<pid>; while [ "${p:-0}" -gt 1 ]; do ps -o pid=,args= -p "$p" | cut -c1-300; p=$(ps -o ppid= -p "$p" | tr -d ' '); done
```

Stop the line, with `kill <pid>`, only where no `mutate.py` line appears in what that
prints.

Last, delete the bytecode cached for the file: the restore does not set the file's
modification time back, so bytecode compiled from the mutation can still pass for
current. Where `<path>` is `<directory>/<name>.py`, run this, quoting `<top>` and
`<directory>` as the printed commands quote the path, and dropping `<directory>/` for a
file at the top. `<name>` is
matched as written, so a name holding `[` or `*` needs no escaping:

```
find <top>/<directory>/ -maxdepth 2 -path '*/__pycache__/*.pyc' | grep -F -- '/__pycache__/<name>.' | while IFS= read -r f; do rm -f -- "$f"; done
```

It prints nothing where there is nothing to delete, and exits 0, or 1 in a shell that has
`pipefail` set. Then run the refused mutation again.

Never use a plain `git restore <file>`: it restores from the index and discards the check
under test.

### After the work tree moved

Where the work tree was moved or renamed after the kill, the run finds no ref, as
"Limits" says. First run the filter above with `mutate.py` as the pattern: a live run in
another work tree of the repository holds a ref that the next command lists too, so wait
until no run of the tool is going. A run whose `--file` is in another repository does
not count. Where a run is still listed after 11 minutes, the longest one run can take, or
you cannot tell whether a listed run is in this repository, stop and ask the user. Then
list the tool's refs, and print the path of the file the ref names:

```
git -C <top> for-each-ref refs/mutation-testing/
git -C <top> log -1 --format=%B <ref>
```

Where the first lists no ref, no run was left unfinished: copy the anchor again. Where it
lists one, run the three commands above with that ref, that path and the new top
directory, then stop the test command and delete the bytecode as above. Where it lists
more than one, stop and ask the user: the refs of the repository's other work trees are
listed too.

## Limits

- One mutation run at a time in each work tree. While one file holds a mutation, every
  other run's baseline and verdict in that work tree would test it. Runs in other work
  trees and other repositories don't wait for each other.
- During a run, and after one that did not finish, `git push --mirror` sends the ref, and
  with it the snapshot of that one file, uncommitted changes included. A plain `git push`
  does not.
- The ref is named for the work tree's path. After a run that did not finish, a work tree
  that is moved or renamed gets another ref name, so the next run there finds no ref and
  takes the file as it stands for the original. Recover before moving a work tree.
- The tool keeps one cache of the mutated code from running stale:
  CPython bytecode (`__pycache__`). It does not handle unchecked hash-based `.pyc`
  files, which a project has to opt into: where the project compiles them, a MISSED can
  be false. Coverage data, snapshot files and other output the test command writes on the
  mutation stay as written; delete or regenerate them yourself.
- Putting the file back overwrites anything else written to it during the run, so leave it
  alone until the tool exits.
- Recovery after a run that did not finish recreates the file with the second printed
  command, so it keeps the file's executable bit but not its other permission bits, its
  hard links or its extended attributes.

A test command that passes when you run it by hand can fail under the tool's caps, and the
refusal names the cap that is the likely cause. Where the test command was killed within
seconds, or by the signal the cap on CPU time does not send on this platform, that cap
was not the cause, whatever the refusal says: treat it as a crash in the test command.
That cap sends `SIGKILL`, which a wrapper reports as exit 137, on Linux, and `SIGXCPU`,
which a wrapper reports as exit 152, on macOS.
Otherwise narrow the test command first, because a narrower one may fit under the cap.
Where the narrowest test command that still covers the check also fails only under the
tool, report the cap that refusal names, and stop: that the tests need more address space
than the tool allows where it names the 2 GiB cap on address space, or more CPU time than
the tool allows where it names the cap on CPU time.

## Report

Say which checks you mutated, the replacement for each, and the test that caught it, or
the verdict where none did.
