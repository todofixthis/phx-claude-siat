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

- Python code, with a suite run by `python -m unittest`. Under any other runner the
  tool's first run of the test command prints no `Ran N tests` line, and the tool refuses
  before mutating anything.
- A POSIX system. The tool is tested on Linux only.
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

Each run stops at 300 seconds, so allow 660 seconds for one invocation. Run the tool in
the background and wait for it to exit. Run it in the foreground only where two runs of
the test command are known to fit inside the shell tool's time limit. The test command's
address space is capped at 2 GiB, and its CPU time at 600 seconds.

Pick a mutation that still parses: `if False:` in place of a condition, `pass` in place
of a statement, never a deleted line.

The verdict is the first word of the first line of stdout; exit 1 covers three verdicts,
so a script reads that word as well as the exit code. To check several mutations, write a
script that runs them one after another, never in parallel: the tool refuses a second run
while one is in progress. Stop the script at the first exit 2 or 3. Run the script in the
background, allow 660 seconds for each mutation in it, and split a long list so that each
script fits inside the shell tool's limit on a background command.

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
  cap, follow the last paragraph of "Limits". Where the message says a run is in
  progress, or names a saved copy, go to "After a run that did not finish". Never fix
  unrelated failing tests to get a run.
- `3` — the tool could not finish putting things back, or failed unexpectedly. Act on
  what the message says:
  - the file may still hold the mutation: fix the cause it names, then run `--restore`;
  - the file was put back and only the copy is left: fix the cause, then run `--discard`;
  - the file's directory no longer exists: run `--discard` once the copy is not needed;
  - the copy cannot be trusted: undo the mutation by hand, replacing the `--with` text
    with the `--anchor` text, then run `--discard`;
  - the tool failed unexpectedly: the message says whether a copy was saved. Where it
    names a `--restore` command, run that command. Then report the traceback, and stop.

**MISSED**: every test passed without the check. Where the test command was narrower than
the whole suite, run again with the whole suite before believing MISSED: a narrow command
shows only that it does not cover the check. Where you already know the whole suite takes
longer than 300 seconds, don't run it to prove that: widen the test command to the test
modules that import the file instead. Where the wider run is refused for any reason, widen
instead to the passing test classes in the modules that import the file. Where that cannot
be done, report the MISSED as "not covered by <the narrower command>", say that the wider
run was refused and why, and stop. Once the widest run you could make
reports MISSED, suspect the test before the check: the usual cause is an assertion that
holds for the correct and the mutated code alike. Read it again and ask what value it
takes under both, rather than adding a second test beside it. Where no test reaches the
check at all, write one.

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
  file: the mutated run was only slow. Narrow the test command and run again.
- It timed out otherwise: the mutation removed a loop guard or an exit condition. The
  output shows where the suite was when it stopped. Pick another mutation for that check.
- The output ends in a `SyntaxError`, or another exception raised while importing the
  mutated file: the mutation does not import. A test command that names a module rather
  than discovering tests reports this as UNKNOWN; an `ImportError` still reports INVALID.
  Choose a replacement that parses.
- It was killed by `SIGKILL`, or exited 137, after running for minutes: it most likely
  reached the tool's cap on CPU time, which a suite that keeps several cores busy reaches
  sooner. Narrow the test command and run again. Where it cannot be narrowed, report that
  the suite uses more CPU time than the tool allows, and stop.
- Anything else is a crash. Run the same command once more. If it reports UNKNOWN again,
  pick a different mutation of the same check, and say in your report that the first one
  crashed the suite.

## After a run that did not finish

Before it writes the mutation, the tool saves the original to a copy outside your tree
and prints the copy's directory. It puts the file back on any exit it can catch, `SIGTERM`
included. A kill it cannot catch, such as `SIGKILL` or an out-of-memory kill, leaves the
file mutated and the copy in place. While a copy from an earlier run exists for any file,
the tool refuses every mutation run, on that file or another, because the tests would
load the file left mutated. The refusal names the file the copy belongs to, and the
`--file` and `--restore` to run the tool with.

First find out whether the run is still alive. A foreground command that reaches the shell
tool's time limit is moved to the background and keeps running, so a run that seems to
have ended may not have. A refusal saying that a run is in progress means that run is
alive, and that run puts the file back itself. The refusal names its process ID. Wait for
that run to exit. Where you cannot wait, stop it with the `kill <pid>` the refusal gives,
never `kill -9`, and wait for it to exit: it puts the file back first. Then go on.
`--restore` and `--discard` give the same refusal while a run is in progress, and change
nothing.

Where a refusal names a copy, run the tool with the `--file` and `--restore` that refusal
gives. Then stop any test command the killed run left running, as described below, and
run the refused mutation again. Where a run ended without one of the four exit
codes above, run this from the same directory, with the same `--file`, as the run:

```
python3 ${CLAUDE_SKILL_DIR}/mutate.py --file src/pkg/module.py --restore
```

Exit 0 means the file holds the original, and the line the tool prints says what it
found: the mutation, which it put back, or the original already there. A refusal saying
that a run is in progress is covered above. A refusal saying there is nothing to restore
means that no copy is recorded for that path as given from that directory. Where the
directory and `--file` do match the run, the tool had already put the file back. Where
they don't, run `--restore` again with the ones the run used.

Never use `git restore` on the file: the check under test is usually uncommitted, and
`git restore` discards it with the mutation. Never move the copy into place by hand:
the tool also resets the file's modification time, without which stale bytecode from the
mutation can run.

`--restore` refuses where the file changed some other way after the mutation, because
writing the copy over it would lose that change. Then edit the mutated text back to the
original by hand, comparing against the file named `original` in the copy's directory,
never write the copy over the file, and run:

```
python3 ${CLAUDE_SKILL_DIR}/mutate.py --file src/pkg/module.py --discard
```

`--restore` also refuses where the file no longer exists, because the tool never deletes
the file and will not undo a deletion. Report that the file was deleted during the run,
say where the refusal says the original is kept, and stop.

After a kill, the test command may still be running on the mutated code, in a session of
its own. A suite using CPU stops by itself after 600 seconds of CPU time; one that is
waiting never stops. Find it by its command line and stop it:

```
pgrep -af 'unittest tests.test_module'
kill <pid>
```

The pattern can also match other processes, such as another run of the tool or of the
same tests. Stop only the lines that are the killed run's test command.

## Limits

- One mutation run at a time for each user, across every project. The tool refuses a
  second run while one is in progress, because while one file holds a mutation, every
  other run's baseline and verdict would test it. For the same reason it refuses every
  mutation run while a copy from an earlier run exists for any file, in any project.
- The lock and the copies live under `$XDG_STATE_HOME/phx-mutation-testing`, or
  `~/.local/state/phx-mutation-testing` where `XDG_STATE_HOME` is unset or is not an
  absolute path. Never change `XDG_STATE_HOME` between runs, or between a run and its
  `--restore`. The tool also locks the file it mutates, so two runs under different state
  directories cannot mutate one file at once. That lock ends with the run: after a kill
  under one state directory, a run under another sees no lock and no copy, and takes the
  mutation left in the file for the original.
- The tool keeps one cache of the mutated code from running stale:
  CPython bytecode (`__pycache__`). It does not handle unchecked hash-based `.pyc`
  files, which a project has to opt into: where the project compiles them, a MISSED can
  be false. Coverage data, snapshot files and other output a
  mutated run writes stay as written; delete or regenerate them yourself.
- Putting the file back overwrites anything else written to it during the run, so leave it
  alone until the tool exits.

A test command that passes when you run it by hand can fail under the tool's caps, and the
refusal names the cap that is the likely cause. Narrow the test command first, because a
narrower one may fit under the cap. Where the narrowest test command that still covers the
check also fails only under the tool, report the cap that refusal names, and stop: that
the suite needs more address space than the tool allows where it names the 2 GiB cap on
address space, or more CPU time than the tool allows where it names the cap on CPU time.

## Report

Say which checks you mutated, the replacement for each, and the test that caught it, or
the verdict where none did.
