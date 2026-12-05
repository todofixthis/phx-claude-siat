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
2. INVALID relies on the ERROR line `unittest` prints for a test module it could not
   load, whose test id sits in `unittest.loader._FailedTest`. unittest prints that line for
   an `ImportError` whether the test command names a module or discovers tests. Where the
   test command names a module, a `SyntaxError` or any other exception raised while
   importing it escapes unittest as a bare traceback with no `Ran N tests` line, which
   reports UNKNOWN.
3. The tool is POSIX-only. It sets the suite's limits through `preexec_fn`, and Windows
   has no `resource` module, so the import fails there.
4. The 300-second timeout for each run is fixed.
5. The 2 GiB cap limits address space, not resident memory, so a suite that starts a JVM
   or Node may fail under it.
6. The bytecode handling is specific to CPython. Another stack has its own build cache,
   and coverage data or snapshot files a mutated run writes are not cleaned up on any
   stack.
7. The restore overwrites anything else written to the file during the run.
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
    suite spinning in an endless loop. That cap is a stopgap: an orphaned suite that is
    waiting, not spinning, never stops, and `SKILL.md` tells the agent to find and stop it
    by hand. The fuller fix is to record the suite's process group in the copy, so that
    `--restore` can stop it.
12. A signal that arrives after the suite starts but before the tool records its process
    (in `run_tests`, between `Popen` and the `started` callback) restores the file but
    leaves the suite running in its own session, bounded only by the CPU cap.
13. A kill inside `save_copy` or `delete_copy` can leave a stray `.saving-*` or
    `.deleting-*` directory in the state directory (`$XDG_STATE_HOME/phx-mutation-testing`).
    Nothing reads or removes them.
14. Where the tool is embedded in another Python process, and that process had installed a
    Python-level `SIGTERM` handler that returns rather than exits, the handler the tool
    re-raises into returns and the run carries on after the file was put back.
15. A file whose modification time the user cannot set cannot be mutated. The tool
    refuses a file the user does not own before the baseline, unless it runs as root. Where
    root lacks the capability, as in some user namespaces, setting the mutated file's time
    fails and the tool refuses after putting the file back. What stays open is a way to
    mutate such a file at all. Both paths are tested only with mocks, because the build
    container ran as root with the capability.
16. The end-to-end tests in [`test_end_to_end.py`][] bound each run of the tool with a
    timeout. That timeout stops the tool, but not a suite the tool started in its own
    session, so a hung suite outlives the failed test.
17. The CPU cap, twice the timeout in CPU seconds, kills a suite that keeps more than two
    cores busy for the whole 300 seconds, since CPU time counts every thread. The verdict
    then reads "killed by SIGKILL", and nothing in it says that the CPU cap was the cause.
    The memory cap does not kill: under it Python raises `MemoryError`, which shows as
    failing tests.
18. One run at a time per state directory is a lock (`.lock`, held with `flock`). Running
    several mutations safely at once needs each run isolated from the others, so that one
    run's mutation is not loaded by another's suite.
19. `--restore` takes no lock, so that it can recover a file whatever else is running.
    Run on a file while a live run is mutating that file, it puts the original back
    mid-run: that run's tests then execute the original, and its verdict is about no
    mutation. `SKILL.md` sends the agent to `--restore` only after a run has ended.

## Why it is still worth doing

The tool is the one way the skill lets an agent mutate a file, and the skill tells the
agent to stop where the tool does not fit. Items 1 to 8 are stacks or uses where the agent
stops. Items 9 to 19 are cases where the tool's verdict, its clean-up or its report is
wrong or thin on the stack it does support. Item 9 can produce a wrong verdict; the rest
leave a process, a directory or a message to deal with.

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
2. A mutation that will not import reports INVALID whether the test command names a
   module or discovers tests, and a test pins unittest's ERROR line to each supported
   Python version.
3. Decision first, as item 1. Then the tool runs on Windows, or refuses there with a
   message rather than an import error, shown by a test.
4. The timeout can be set per run, and `SKILL.md` and the drift test name the flag.
5. The memory cap limits resident memory, or can be set per run, shown by a test.
6. Decision first, as item 1. Then each cache the new stack keeps is named in
   `HANDLED_CACHES` and kept from running stale, shown by an end-to-end test.
7. A write to the file during the run is kept, or refused, rather than overwritten by the
   restore, shown by a test.
8. One invocation takes several mutations, runs one baseline, and reports each verdict.
9. A mutated run cannot execute stale hash-based bytecode, nor leave any behind, shown by
   an end-to-end test that compiles hash-based `.pyc` files and one with `python -I`.
10. The signal Claude Code sends on a timeout is measured and recorded in `SKILL.md`.
11. `--restore` stops a suite recorded in the copy, waiting or spinning, shown by a test
    that kills the tool with `SIGKILL` mid-run.
12. A signal between `Popen` and the `started` callback still stops the suite, shown by a
    test.
13. Stray `.saving-*` and `.deleting-*` directories are removed by a later run, or
    reported by it.
14. An embedded run whose previous `SIGTERM` handler returns still stops, shown by a test.
15. A file whose time the user cannot set can be mutated, with the bytecode guarantee
    kept another way, or the refusal stays and this item is deleted as decided.
16. The end-to-end tests stop the suite's session as well as the tool when they time out.
17. A suite that uses several cores is not killed before the wall-clock timeout, and a
    kill at the CPU cap says that the cap was the cause, shown by a test.
18. Decision first: the ADR's revisit condition on more than one edit in progress. Then
    two runs at once, on one file or two, each report a verdict about their own mutation
    only, shown by a test.
19. `--restore` on a file that a live run is mutating refuses and says that the run is in
    progress, and still recovers a file once no run holds it, shown by a test.

[`SKILL.md`]: ../../skills/mutation-testing/SKILL.md
[`mutate.py`]: ../../skills/mutation-testing/mutate.py
[`test_end_to_end.py`]: ../../skills/mutation-testing/tests/test_end_to_end.py
[`test_skill_drift.py`]: ../../skills/mutation-testing/tests/test_skill_drift.py
