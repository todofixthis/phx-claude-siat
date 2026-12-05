# The mutation tool works only for Python, `unittest` and POSIX, and has known gaps there

> Recorded 2026-12-01, from the design, build and reviews of the `mutation-testing` skill
> (`skills/mutation-testing/`), and updated 2026-12-05 after the skill's first review
> round. The design listed the first group below; the build and its reviews found the
> rest. Not a GitHub issue (ADR 020).

## What

[`mutate.py`][] replaces one check in a consumer's file, runs a test command, puts the
file back, and reports a verdict. [`SKILL.md`][] tells the agent how to use it. Each item
below either stops the tool working on another stack or platform, or is a gap on the stack
it supports today.

### What stops it working elsewhere

Known when the skill was designed:

1. The verdicts parse `python -m unittest` output only. Under any other runner, the
   tool's first run of the test command prints no `Ran N tests` line, so the tool refuses
   with exit 2 before mutating anything.
2. INVALID relies on the wording `unittest` uses for an import failure,
   `Failed to import test module`.
3. The tool is POSIX-only. It sets the suite's limits through `preexec_fn`, and Windows
   has no `resource` module, so the import fails there.
4. The 300-second timeout for each run is fixed.
5. The 2 GiB cap limits address space, not resident memory, so a suite that starts a JVM
   or Node may fail under it.
6. The bytecode handling is specific to CPython. Another stack has its own build cache,
   and coverage data or snapshot files a mutated run writes are not cleaned up on any
   stack.
7. One mutation of a file can run at a time, and the restore overwrites anything else
   written to the file during the run.
8. Each invocation runs its own baseline. A batch mode that takes several mutations and
   runs one baseline would cut the runs from 2N to N+1 where a suite is slow.

### Gaps on the stack it supports

Found during the build and reviews, 2026-12-01 to 2026-12-05:

9. Hash-based `.pyc` files are not handled. The tool moves the mutated file's
   modification time to another second, which invalidates only timestamp-based bytecode,
   and sets `PYTHONDONTWRITEBYTECODE` for the mutated run. CPython never checks an
   unchecked hash-based `.pyc` against its source, so a mutated run can execute the
   original's bytecode and report MISSED. A test command that drops the environment, such
   as `python -I` or `-E`, ignores `PYTHONDONTWRITEBYTECODE` and can write bytecode from
   the mutated source; the restored modification time invalidates that file unless it is
   hash-based.
10. A harness may stop a long command with a signal the tool cannot catch. Which signal
    Claude Code sends was not established beyond one observation of `SIGTERM` on an
    explicit stop. `SKILL.md` tells the agent to run the tool in the background by
    default.
11. A suite orphaned by a kill the tool cannot catch keeps running on the mutated code in
    its own session. `bound_child` caps its CPU time at twice the timeout, which stops a
    suite spinning in an endless loop. That cap is a stopgap. It does not stop a suite
    that sleeps or waits, and a heavily multi-threaded suite may reach it early, since CPU
    time counts every thread. The fuller fix is to record the suite's process group in the
    copy, so that `--restore` can stop it.
12. A signal that arrives after the suite starts but before the tool records its process
    (in `run_tests`, between `Popen` and the `started` callback) restores the file but
    leaves the suite running in its own session, bounded only by the CPU cap.
13. A kill inside `save_copy` or `delete_copy` can leave a stray `.saving-*` or
    `.deleting-*` directory in the state directory (`$XDG_STATE_HOME/phx-mutation-testing`).
    Nothing reads or removes them.
14. Where the tool is embedded in another Python process, and that process had installed a
    Python-level `SIGTERM` handler that returns rather than exits, the handler the tool
    re-raises into returns and the run carries on after the file was put back.
15. A file the user can write but does not own cannot be mutated. The tool sets the
    file's modification time, which needs ownership, so it refuses such a file before the
    baseline unless it runs as root. Where only setting the time fails during a restore,
    the tool warns and finishes rather than exiting 3. What stays open is a way to mutate
    such a file at all.
16. INVALID matches `Failed to import test module` anywhere in the output. A test whose
    failure message quotes that wording, as an `assertIn` on it does, makes a real catch
    read as INVALID. The tool's own suite met this in the first review round and rewrote
    the test.
17. UNKNOWN for a run with no `Ran N tests` line does not report the test command's exit
    code or signal. A suite that dies without printing, such as through `os._exit`, shows
    an empty tail.
18. The end-to-end tests in [`test_end_to_end.py`][] bound each run of the tool with a
    timeout. That timeout stops the tool, but not a suite the tool started in its own
    session, so a hung suite outlives the failed test.

## Why it is still worth doing

The tool is the one way the skill lets an agent mutate a file, and the skill tells the
agent to stop where the tool does not fit. Items 1 to 8 are stacks or uses where the agent
stops. Items 9 to 18 are cases where the tool's verdict, its clean-up or its report is
wrong or thin on the stack it does support. Items 9 and 16 can produce a wrong verdict;
the rest leave a process, a directory or a message to deal with.

## Complications

- ADR 036 admitted this tool's edit to a consumer's file on the strength of one mutation
  of one file at a time, for Python with `unittest`. Its `revisit-when` names a stack
  whose caches the tool cannot clear, and more than one edit to a file at once.
- ADR 017 requires `SKILL.md` and the code to stay coupled. The drift test in
  [`test_skill_drift.py`][] asserts the verdict words, limits, recovery flags and exit
  codes, so a change to any of them changes the skill in the same commit.

## Acceptance

Each item is done on its own, and the branch that does it removes it from this file.
An item marked "decision first" starts with a decision recorded against
`docs/adr/036-let-a-shipped-tool-write-what-it-owns-or-reverses.md` (a new ADR, or a
`## Revisit watch` entry saying why its `revisit-when` has not fired).

1. Decision first: whether another runner, pytest included, is a new stack under that
   ADR, and whether `.pytest_cache` is a cache its revisit condition names. Then the tool
   parses that runner's output, and an end-to-end test runs a real suite under it.
2. INVALID rests on a signal other than the wording, or a test pins the wording to each
   supported Python version.
3. Decision first, as item 1. Then the tool runs on Windows, or refuses there with a
   message rather than an import error, shown by a test.
4. The timeout can be set per run, and `SKILL.md` and the drift test name the flag.
5. The memory cap limits resident memory, or can be set per run, shown by a test.
6. Decision first, as item 1. Then each cache the new stack keeps is named in
   `HANDLED_CACHES` and kept from running stale, shown by an end-to-end test.
7. Decision first: the ADR's revisit condition on more than one edit in progress. Then two
   runs on one file at once both report and leave the file as it was.
8. One invocation takes several mutations, runs one baseline, and reports each verdict.
9. A mutated run cannot execute stale hash-based bytecode, nor leave any behind, shown by
   an end-to-end test that compiles hash-based `.pyc` files and one with `python -I`.
10. The signal Claude Code sends on a timeout is measured and recorded in `SKILL.md`.
11. `--restore` stops a suite recorded in the copy, shown by a test that kills the tool
    with `SIGKILL` mid-run.
12. A signal between `Popen` and the `started` callback still stops the suite, shown by a
    test.
13. Stray `.saving-*` and `.deleting-*` directories are removed by a later run, or
    reported by it.
14. An embedded run whose previous `SIGTERM` handler returns still stops, shown by a test.
15. A file the user does not own can be mutated without setting its time, with the
    bytecode guarantee kept another way, or the refusal stays and this item is deleted as
    decided.
16. A failing test whose message quotes the import-failure wording reports CAUGHT, shown
    by a test.
17. UNKNOWN reports the test command's exit code or signal, shown by a test.
18. The end-to-end tests stop the suite's session as well as the tool when they time out.

[`SKILL.md`]: ../../skills/mutation-testing/SKILL.md
[`mutate.py`]: ../../skills/mutation-testing/mutate.py
[`test_end_to_end.py`]: ../../skills/mutation-testing/tests/test_end_to_end.py
[`test_skill_drift.py`]: ../../skills/mutation-testing/tests/test_skill_drift.py
