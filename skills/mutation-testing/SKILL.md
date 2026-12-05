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
- A POSIX system.
- `python3` 3.12 or newer to run the tool.
- The file to mutate owned by the user running the tool, because the tool sets the file's
  modification time. The tool refuses a file it does not own, unless it runs as root.

Where any of these does not hold, say so and stop. Don't mutate the file by hand instead.

## Run it

Run from the directory the test command expects. `${CLAUDE_SKILL_DIR}` is substituted
before you see this text:

```
python3 ${CLAUDE_SKILL_DIR}/mutate.py --file src/pkg/module.py \
    --anchor 'if not target.exists():' --with 'if False:' \
    -- python3 -m unittest tests.test_module
```

`--anchor` is the exact text to replace, indentation included, and must appear once in
the file; where it appears more often, extend it with surrounding lines. `--with` is its
replacement. The test command goes last, after `--`.

The tool runs the test command twice: once on the unmutated file, which must pass and run
at least one test, then once on the mutation. So pass the narrowest test command that
covers the check, usually one test module.

Each run stops at 300 seconds, so one invocation can take just over 600 seconds. Run the
tool in the background and wait for it to exit. Run it in the foreground only where two
runs of the test command are known to fit inside the shell tool's time limit. The test
command's address space is capped at 2 GiB.

Pick a mutation that still parses: `if False:` in place of a condition, `pass` in place
of a statement, never a deleted line.

The verdict is the first word of the only line on stdout, and everything else goes to
stderr; exit 1 covers three verdicts, so a script reads that word as well as the code.

## Read the exit code

- `0` — CAUGHT. A test failed, and the tool names each one. The check is covered; no
  second run is needed.
- `1` — MISSED, INVALID or UNKNOWN. The check is not shown to be covered. Act on the
  verdict below; never read exit 1 as a pass.
- `2` — a refusal: this run mutated nothing. Read the message. Where it names a saved
  copy, go to "After a run that did not finish". Where it says the test command must pass
  first, narrow the test command to tests that pass on the unmutated file; where that
  cannot be done, report it and stop. Never fix unrelated failing tests to get a run.
  Otherwise fix what the message names.
- `3` — the tool could not finish putting things back. Act on what the message says:
  - the file may still hold the mutation: fix the cause it names, then run `--restore`;
  - the file was put back and only the copy is left: fix the cause, then run `--discard`;
  - the copy cannot be trusted: put the mutated text back by hand, then run `--discard`.

**MISSED**: every test passed without the check. Where the test command was narrower than
the whole suite, run again with the whole suite before believing MISSED: a narrow command
shows only that it does not cover the check. Where the whole suite cannot finish inside
300 seconds, the tool refuses with exit 2; report that the narrower command does not cover
the check and that the whole suite could not run under the limit, and leave the suite as
it is. Once the whole suite reports MISSED, suspect the test before the check: the usual
cause is an assertion that holds for the correct and the mutated code alike. Read it again
and ask what value it takes under both, rather than adding a second test beside it.

**INVALID**: the mutated source does not import, so it tested nothing. The tool prints the
last 40 lines of the test command's output to stderr, under a header, and the import error
is there. Choose a replacement that parses and run again.

**UNKNOWN**: the test command named no failing test, or printed no `Ran N tests` line. The
verdict line says how it ended: timed out, killed by a named signal, or its exit code. The
tool prints the last 40 lines of the test command's output to stderr, or says it printed
none. Act on the first of these that applies:

- It timed out: the mutation removed a loop guard or an exit condition. Pick another
  mutation for that check.
- The output ends in a `SyntaxError` or `ImportError` raised from the mutated file: the
  mutation does not import, as for INVALID. A test command that names a module, rather
  than discovering tests, reports this as UNKNOWN. Choose a replacement that parses.
- Anything else is a crash. Read the output, or with none, the exit code or signal,
  before deciding anything.

## After a run that did not finish

Before it writes the mutation, the tool saves the original to a copy outside your tree
and prints the copy's directory. It puts the file back on any exit it can catch, `SIGTERM`
included. A kill it cannot catch, such as `SIGKILL` or an out-of-memory kill, leaves the
file mutated and the copy in place, and the next run on that file refuses and names the
copy.

Where a run ended without one of the four exit codes above, or a refusal names a copy,
run this from the same directory, with the same `--file`, as the run:

```
python3 ${CLAUDE_SKILL_DIR}/mutate.py --file src/pkg/module.py --restore
```

Exit 0 means the file is back. A refusal saying there is nothing to restore means only
that no copy is recorded for that path as given from that directory, not that the file is
clean; check that the path and directory match the run.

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

After a kill, the test command may still be running on the mutated code, in a session of
its own. It stops by itself after 600 seconds of CPU time. To stop it sooner, find it by
its command line, for example with `pgrep -af`, and kill it.

## Limits

- The tool keeps one cache of the mutated code from running stale:
  CPython bytecode (`__pycache__`). Coverage data, snapshot files and other output a
  mutated run writes stay as written; delete or regenerate them yourself.
- One mutation of a file at a time. Putting the file back overwrites anything else
  written to it during the run, so leave it alone until the tool exits.

## Report

Say which checks you mutated, the replacement for each, and the test that caught it, or
the verdict where none did.
