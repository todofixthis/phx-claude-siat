# The mutation tool works only for Python, `unittest` and POSIX, and has known gaps there

> Recorded 2026-12-01, from the design, build and reviews of the `mutation-testing` skill
> (`skills/mutation-testing/`). Updated 2026-12-05 after the skill's first review round
> and the final review's fix wave, and 2026-12-06 with the findings of that fix wave's
> review. The footprint watchdog item was first written after measurements on a Mac.
> Rewritten 2026-12-14, when the tool moved its safety copy into Git: the items that
> existed only because of the copy store, the state directory, the run lock, `--restore`
> or `--discard`, and two on signal handling that the rework closed, were deleted, the
> rest renumbered, the footprint watchdog item rewritten after ADR 043, and three items
> added from the rework's design. The rework's final fix wave closed the item on the
> narrow exception handler in `unexpected_failure_message` and deleted it, renumbering
> the items after it. The skill's design listed items 1 to 8, its build and reviews found
> items 9 to 21, and the rework's design added items 22 to 24. Not a GitHub issue
> (ADR 020).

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
3. The tool is POSIX-only: ADR 043 makes Linux and macOS the supported platforms. It sets
   the suite's limits through `preexec_fn`, and Windows has no `resource` module, so the
   import fails there.
4. The 300-second timeout for each run is fixed.
5. The 2 GiB cap limits address space, not resident memory, so a suite that starts a JVM
   or Node may fail under it.
6. The bytecode handling is specific to CPython. Another stack has its own build cache,
   and coverage data or snapshot files a mutated run writes are not cleaned up on any
   stack.
7. The tool's put-back overwrites anything else written to the file during the run.
8. Each invocation runs its own baseline. A batch mode that takes several mutations and
   runs one baseline would cut the runs from 2N to N+1 where a suite is slow.

### Gaps on the stack it supports

Items 9 to 21 were found during the build and reviews, 2026-12-01 to 2026-12-06. Items 22
to 24 come from the design of the move to Git, 2026-12-14. Every path below is under
`skills/mutation-testing/`.

9. Hash-based `.pyc` files are not handled. The tool moves the mutated file's
   modification time to another second, which invalidates only timestamp-based bytecode,
   and sets `PYTHONDONTWRITEBYTECODE` for the mutated run. CPython never checks an
   unchecked hash-based `.pyc` against its source, so a mutated run can execute the
   original's bytecode and report MISSED. A test command that drops the environment, such
   as `python -I` or `-E`, ignores `PYTHONDONTWRITEBYTECODE` and can write bytecode from
   the mutated source; the restored modification time invalidates that file unless it is
   hash-based.
10. A suite orphaned by a kill the tool cannot catch keeps running on the mutated code in
    its own session. `bound_child` in `mutate.py` caps its CPU time at twice the timeout,
    which stops a suite spinning in an endless loop. That cap is a stopgap: an orphaned
    suite that is waiting, not spinning, never stops, and `SKILL.md` tells the agent to
    find and stop it by hand. The fuller fix is to record the suite's process group where
    the next run in that work tree finds it, such as in the snapshot commit, so that the
    refusal for a run that did not finish can stop it.
11. A file whose modification time the user cannot set cannot be mutated. `mutate.py`
    refuses a file the user does not own before the baseline, unless it runs as root.
    Where root lacks the capability, as in some user namespaces, setting the mutated
    file's time fails and the tool refuses after putting the file back. What stays open is
    a way to mutate such a file at all. Both paths are tested only with mocks, because the
    build container ran as root with the capability.
12. The end-to-end tests in [`test_end_to_end.py`][] bound each run of the tool with a
    timeout. That timeout stops the tool, but not a suite the tool started in its own
    session, so a hung suite outlives the failed test.
13. The CPU cap in `mutate.py`, twice the timeout in CPU seconds, kills a suite that keeps
    more than two cores busy for the whole 300 seconds, since CPU time counts every
    thread. `ended_like_the_cpu_cap` reads a `SIGKILL` or a `SIGXCPU`, seen directly or as
    a wrapper's exit 137 or 152, as the cap. `check_baseline`'s refusal then names the cap
    as the likely cause, and the UNKNOWN verdict line as a possible cause where the run
    took minutes. The kernel's out-of-memory killer also sends `SIGKILL`, so that guess
    can be wrong, and nothing tells the two apart. The cap sends `SIGKILL` on Linux; which
    signal it sends on macOS stays unverified until the first real run on a Mac
    (item 18). The memory cap, where it applies, does not kill: under it Python raises
    `MemoryError`, which shows as failing tests.
14. One run at a time in each work tree is the work tree's ref: `refuse_existing_ref` and
    `claim_ref` in `mutate.py` refuse while it exists. Running several mutations in one
    work tree at once needs each run isolated from the others, so that one run's mutation
    is not loaded by another's suite.
15. `mutate.py` never prints how long the baseline took, so `SKILL.md` cannot tell the
    agent to compare a timed-out mutated run with it. The skill's guidance for a run that
    timed out says to narrow the test command, and has no instruction for a test command
    that is already the narrowest one that covers the check.
16. On Python 3.12 on macOS, which ADR 043 supports, `os.waitid` does not exist, so
    `child_has_exited` in `mutate.py` reaps the test command to see that it exited.
    `stop_group` then leaves the command's process group alone, and a process the suite
    left in that group runs on. The fallback is tested only with `os.waitid` patched away,
    on Linux.
17. unittest prints several unexpected successes under one `=` rule, and
    `RE_FAILING_TEST` in `mutate.py` reads one test from each rule. A CAUGHT run then
    names the first and counts one. The verdict and the exit code are still right.
18. **The footprint watchdog.** On macOS the test command runs with no memory cap.
    `memory_cap_applies` in `mutate.py` probes for the address-space cap before the
    baseline, macOS rejects it, and the tool then drops it and keeps only the CPU cap, as
    ADR 043 decides. A runaway mutation on macOS has no memory bound until the 300-second
    timeout. Before that ADR, the tool was checked on macOS 27.2, arm64, with Python 3.13,
    3.14 and 3.15. With the address-space cap set, `bound_child` failed in `preexec_fn`,
    and every run refused at the baseline with "the test command could not be started
    (Exception occurred in preexec_fn.)". With only that cap taken out of a scratch copy,
    each version gave a verdict, and the suite passed apart from the test of that cap.
    The CPU cap, `RLIMIT_CPU`, works on macOS.

    The tool as it stands has never run on a Mac. The probe and the path without
    `os.waitid` (items 16 and 20) are tested on Linux with the system calls stubbed, and
    every `pr.yml` job runs on Linux.

    macOS has no kernel cap an unprivileged process can use. These facts come from the
    public XNU source and were tested on that Mac:

    - `RLIMIT_AS` and `RLIMIT_DATA` both limit the whole virtual map, not memory in use.
      The kernel rejects any value below the map's current size. That size is about
      466 GiB for a fresh Python on arm64, because of the address space it reserves.
    - `RLIMIT_RSS` is an alias of `RLIMIT_AS` in the SDK's `sys/resource.h`, so it fails
      the same way. `ulimit -v` fails for the same reason.
    - Jetsam is not compiled into macOS kernels. The per-process limits of
      `memorystatus_control` are private API and return `EPERM` without root.
    - The private `posix_spawnattr_setjetsam_ext` accepts a limit but did not enforce it:
      a child given 100 MB allocated 600 MB and exited 0.

    The one bound that works without privilege is a watchdog in the tool. It polls the
    memory footprint of every process in the suite's group, through `proc_pid_rusage`
    from `libproc` via `ctypes`, and stops the group with `SIGKILL` once the total passes
    the cap. This was tested on that Mac: a child holding 300 MiB read as a 305 MiB
    footprint. It differs from the cap on Linux in three ways:

    - It is soft: a child can allocate past it between two polls.
    - It measures footprint, which is close to memory in use, where `RLIMIT_AS` measures
      address space. A suite that fails under the Linux cap for its address space alone,
      as item 5 describes, would run under the watchdog. `SKILL.md` names the cap on
      address space, and the drift test in [`test_skill_drift.py`][] asserts it, so both
      change with the wording.
    - It kills rather than failing an allocation. On Linux a runaway mutation meets
      `MemoryError`, its tests fail, and the run reports CAUGHT. Under the watchdog the
      suite dies with no failing test named, which `report` reads as UNKNOWN. The tool
      knows when the watchdog fired, so it can name the memory cap for certain. That is
      unlike the CPU cap, which the tool guesses at from a `SIGKILL` (item 13).

    The watchdog makes a memory bound required on every platform, which reverses ADR 043,
    so building it needs a new ADR that supersedes that one.
19. `check_baseline` in `mutate.py` refuses a baseline where the skipped count is at
    least the count of tests run. A skip raised in `setUpClass` or `setUpModule` counts
    as skipped but not as run, so one passing test beside two such skips is refused as
    "every test the command ran was skipped". Narrowing the test command avoids it.
20. Where the tool's parent ignores `SIGCHLD`, `child_has_exited` in `mutate.py` raises
    `ECHILD`, and the run ends with exit 3 as an unexpected failure. That holds where
    `os.waitid` exists. Without it, as on Python 3.12 on macOS, `child_has_exited` calls
    `Popen.poll()`, and CPython turns `ECHILD` into an exit code of 0. The tool then reads
    a run whose tests failed as one that passed, and can report MISSED.
21. A process the suite started in another session can keep writing to stderr during the
    two seconds `read_until_exit` in `mutate.py` waits after the test command exits. Enough
    of it pushes the `Ran N tests` line out of the kept output, and the run reports
    UNKNOWN.
22. A work tree that is moved or renamed after a run that did not finish is not refused.
    `ref_name` in `mutate.py` names the ref for the resolved path of the work tree's top
    directory, so the moved work tree gets another ref name, and the next run there finds
    no ref. A run on the file left mutated usually refuses because its anchor no longer
    matches, but a run on another file takes the mutated one for the original, and its
    baseline and verdict test the mutation. The old ref stays, and so does the ref of a
    work tree that is removed; `git for-each-ref refs/mutation-testing` lists both.
    `SKILL.md` tells the reader to recover before moving a work tree.
23. A program that saves the file by renaming a new file over it, as most editors do,
    moves the file off the inode that `file_lock` in `mutate.py` holds the lock on.
    `file_is_locked` then reads the lock as free while the run is live, so a second run's
    refusal, from `existing_ref_message`, says that the earlier run did not finish and
    prints the recovery commands. A restore under the live run gives it a wrong verdict.
    The tool assumes that nothing else writes the file during a run, and the live run's
    own put-back overwrites the saved file (item 7). A live run whose file is deleted
    gives the same result: `file_is_locked` cannot open a missing path, so a second run
    prints the recovery commands instead of saying to wait. Today the reader is guarded
    only by `SKILL.md`: the first recovery command, the diff, shows the whole file
    removed, and `SKILL.md` says to stop and ask the user where the diff shows more than
    the mutation. A candidate fix, from the rework's final review: tell liveness by a
    lock on a file in the Git directory named for the ref, which survives both a
    rename-style save and a deletion. ADR 042 lets the tool write only the ref and the
    snapshot's objects there today, so that needs a clause added to it first.
24. Bytecode compiled from the mutation can run after a `git restore` that lands in the
    mutated file's second. The tool sets the mutated file's modification time
    `MUTATED_MTIME_OFFSET_NS` past the original's in `mutate.py`, and sets the original
    time back with the file. After a kill, the reader puts the file back with
    `git restore`, which gives it the current time instead. CPython trusts a cached `.pyc`
    whose recorded source size and whole-second time match the file. So the restored
    original runs as the mutation where three things hold: bytecode was compiled from the
    mutation, which the mutated run's `PYTHONDONTWRITEBYTECODE` prevents unless the test
    command drops the environment, as `python -I` does; the mutation kept the file's size;
    and the restore lands in the same second as the mutated file's time. That second is
    the original's time plus two seconds, so the restore must come about two seconds
    after the original was last written or, for an original stamped ahead of the clock,
    whenever the clock reaches that second. `SKILL.md` now has the reader delete the
    file's cached bytecode under `__pycache__` after the restore. That step misses a
    cache that `PYTHONPYCACHEPREFIX` moves elsewhere, and no test covers it.

## Why it is still worth doing

The tool is the one way the skill lets an agent mutate a file, and the skill tells the
agent to stop where the tool does not fit. Items 1 to 8 are stacks or uses where the agent
stops. Items 9 to 24 are cases where the tool's verdict, its clean-up or its report is
wrong or thin on the platforms it supports. Items 9, 20, 22, 23 and 24 can produce a wrong
verdict, and item 18 leaves a runaway mutation on a Mac with no memory bound. The rest
leave a process, a refusal or a message to deal with.

## Complications

- ADR 042 admitted this tool's edit to a consumer's file on the strength of one mutation
  of one file at a time, for Python with `unittest`. Its `revisit-when` names a stack
  whose caches the tool cannot clear, and more than one edit in progress in a work tree
  at once.
- ADR 017 requires `SKILL.md` and the code to stay coupled. The drift test in
  [`test_skill_drift.py`][] asserts the verdict words, limits, ref prefix, recovery
  commands and exit codes, so a change to any of them changes the skill in the same
  commit.

## Acceptance

Each item is done on its own, and the branch that does it removes it from this file.
An item marked "decision first" starts with a decision recorded against
`docs/adr/042-let-a-shipped-tool-write-what-it-owns-or-reverses.md` (a new ADR, or a
`## Revisit watch` entry saying why its `revisit-when` has not fired), unless the item
names another ADR.

1. Decision first: whether another runner, pytest included, is a new stack under that
   ADR, and whether `.pytest_cache` is a cache its revisit condition names. Then the tool
   parses that runner's output, and an end-to-end test runs a real suite under it.
2. A mutation that will not import reports INVALID whether the test command names a
   module or discovers tests, and a test pins unittest's ERROR line to each supported
   Python version.
3. Decision first, as a revision of
   `docs/adr/043-apply-the-memory-cap-only-where-the-system-accepts-it.md`, which records
   the supported platforms. Then the tool runs on Windows, or refuses there with a message
   rather than an import error, shown by a test. Every `pr.yml` job runs on Linux today,
   so a job on Windows that runs that test is part of done.
4. The timeout can be set per run, and `SKILL.md` and the drift test name the flag.
5. The memory cap limits resident memory, or can be set per run, shown by a test.
6. Decision first, as item 1. Then each cache the new stack keeps is named in
   `HANDLED_CACHES` and kept from running stale, shown by an end-to-end test. `SKILL.md`
   still says which other output of a mutated run the reader must regenerate.
7. A write that another process makes to the file during the run is kept, or the tool
   exits 3 and names it, rather than the restore overwriting it, shown by a test.
8. One invocation takes several mutations, runs one baseline, and reports each verdict,
   shown by a test.
9. A mutated run cannot execute stale hash-based bytecode, nor leave any behind, shown by
   an end-to-end test that compiles hash-based `.pyc` files and one with `python -I`.
10. After a run killed with `SIGKILL` mid-run, the next run in that work tree stops the
    orphaned suite, waiting or spinning, or names its process group, without touching the
    suite of a run that is still live, shown by a test.
11. A file whose time the user cannot set can be mutated, with the bytecode guarantee
    kept another way, or the refusal stays and this item is deleted as decided.
12. The end-to-end tests stop the suite's session as well as the tool when they time out.
13. A suite that uses several cores is not killed before the wall-clock timeout. A kill at
    the CPU cap says that the cap was the cause, and a `SIGKILL` from anything else does
    not name the cap, each shown by a test, in the tool's baseline refusal and its
    verdict line alike.
14. Decision first: the ADR's revisit condition on more than one edit in progress in a
    work tree. Then two runs at once in one work tree, on one file or two, each report a
    verdict about their own mutation only, shown by a test.
15. The tool prints how long the baseline took, and `SKILL.md` says what to do with a run
    that timed out where the test command is already the narrowest that covers the check.
16. A process the suite left in its group is stopped on Python 3.12 on macOS, shown by a
    test run there, or the supported floor on macOS is raised to a version that has
    `os.waitid`. The `pr.yml` job on macOS that item 18 adds runs that test.
17. A CAUGHT run names and counts every unexpected success, shown by a test with two.
18. Three parts, each done on its own. A first real run of the tool on a Mac ends with a
    verdict, the tool saying once that the test command runs without a cap on address
    space; where it does not, ADR 043's `revisit-when` has fired, and that ADR is
    revisited first. That run, or another on that Mac, records which signal the CPU cap
    delivers there, and covers a `--file` given in the wrong letter case below the top
    and a parent directory whose name differs in Unicode normalisation. A `pr.yml` job
    on macOS runs the skill's whole suite. The watchdog is decision first, as a new ADR
    that supersedes
    `docs/adr/043-apply-the-memory-cap-only-where-the-system-accepts-it.md`; then a suite
    on macOS whose footprint passes the cap is stopped and the verdict names the memory
    cap, shown by a test, and `SKILL.md` and the drift test describe the bound each
    platform has.
19. A baseline with one passing test and a class-level skip is accepted, shown by a test.
20. A run whose parent ignores `SIGCHLD` ends with the right verdict, or refuses because
    it cannot read the exit code, with or without `os.waitid`, shown by a test. A
    fallback that reads the exit code as 0 does not count.
21. Output written after the test command exits cannot displace the summary the verdict
    is read from, shown by a test.
22. A run in a work tree moved after a run killed with `SIGKILL` refuses with the
    recovery commands, or recovers the file, shown by a test; and the ref a removed work
    tree leaves is reported by a later run, or removed.
23. While a live run's file has been replaced by a rename, or deleted, a second run in
    that work tree says to wait rather than printing the recovery commands, each shown by
    a test.
24. After a run killed with `SIGKILL` and the recovery `SKILL.md` gives, no bytecode
    compiled from the mutation can run, shown by a test that writes such bytecode and
    lands the restore in the mutated file's second.

[`SKILL.md`]: ../../skills/mutation-testing/SKILL.md
[`mutate.py`]: ../../skills/mutation-testing/mutate.py
[`test_end_to_end.py`]: ../../skills/mutation-testing/tests/test_end_to_end.py
[`test_skill_drift.py`]: ../../skills/mutation-testing/tests/test_skill_drift.py
