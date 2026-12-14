# The mutation tool works only for Python, `unittest` and POSIX, and has known gaps there

> Recorded 2026-12-01, from the design, build and reviews of the `mutation-testing` skill
> (`skills/mutation-testing/`). Updated 2026-12-05 after the skill's first review round,
> and again that day after the final review's fix wave, which closed some items and added
> the findings that until then were recorded only in the build's working notes. Items 25
> to 32 were added 2026-12-06, from the review of that fix wave. Item 26 was
> rewritten 2026-12-15, after the tool was first run on a Mac, and items 3 and 28 were
> changed to match. The design
> listed the first group below; the build and its reviews found the rest. Not a GitHub
> issue (ADR 020).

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
   has no `resource` module, so the import fails there. It does not run on macOS either,
   because macOS rejects its memory cap: see item 26, listed with the later findings.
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

Found during the build and reviews, 2026-12-01 to 2026-12-05. Every path below is under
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
    find and stop it by hand. The fuller fix is to record the suite's process group in
    the copy, so that `--restore` can stop it.
11. A signal that arrives after the suite starts but before the tool records its process
    (in `run_tests` in `mutate.py`, between `Popen` and the `started` callback) restores
    the file but leaves the suite running in its own session, bounded only by the CPU cap.
12. A kill inside `save_copy` or `delete_copy` in `mutate.py` can leave a stray
    `.saving-*` or `.deleting-*` directory in the state directory
    (`$XDG_STATE_HOME/phx-mutation-testing`). Nothing reads or removes them.
13. Where `mutate.py` is embedded in another Python process, and that process had
    installed a Python-level `SIGTERM` handler that returns rather than exits, the handler
    the tool re-raises into returns and the run carries on after the file was put back.
14. A file whose modification time the user cannot set cannot be mutated. `mutate.py`
    refuses a file the user does not own before the baseline, unless it runs as root.
    Where root lacks the capability, as in some user namespaces, setting the mutated
    file's time fails and the tool refuses after putting the file back. What stays open is
    a way to mutate such a file at all. Both paths are tested only with mocks, because the
    build container ran as root with the capability.
15. The end-to-end tests in [`test_end_to_end.py`][] bound each run of the tool with a
    timeout. That timeout stops the tool, but not a suite the tool started in its own
    session, so a hung suite outlives the failed test.
16. The CPU cap in `mutate.py`, twice the timeout in CPU seconds, kills a suite that keeps
    more than two cores busy for the whole 300 seconds, since CPU time counts every
    thread. The tool then names the CPU cap as the likely cause of any `SIGKILL`. The
    kernel's out-of-memory killer also sends `SIGKILL`, so that guess can be wrong, and
    nothing tells the two apart. The memory cap does not kill: under it Python raises
    `MemoryError`, which shows as failing tests.
17. One run at a time is a lock (`.lock` in the state directory, held with `flock` by
    `run_lock` in `mutate.py`). Running several mutations safely at once needs each run
    isolated from the others, so that one run's mutation is not loaded by another's suite.
18. The state directory is per user, not per project. One killed run leaves a copy that
    makes `mutate.py` refuse every mutation run in every project for that user until
    somebody runs `--restore` or `--discard` on the file the refusal names.
19. A directory in the state directory that is not a copy `mutate.py` can read, such as a
    stray directory or a copy whose `meta.json` is gone, blocks every run. The refusal
    says to delete it by hand, and no flag removes it.
20. `copy_dir` in `mutate.py` keys a copy on the resolved path of the file. Where that
    path now resolves differently, as after a symlink or a mount moved, the copy still
    blocks every run, and `--restore` and `--discard` on the path the refusal names look
    under another key and find nothing.
21. Where the state directory holds several copies, `refuse_existing_copy` in `mutate.py`
    names only the first. The reader recovers that file, runs again, and meets the next.
22. A run killed under one state directory, followed by a run on the same file under
    another, sees no lock and no copy. The lock `file_lock` takes on the source file in
    `mutate.py` is gone with the killed process, and the copy is in the first state
    directory. The second run takes the mutation the first left for the original.
23. `mutate.py` never prints how long the baseline took, so `SKILL.md` cannot tell the
    agent to compare a timed-out mutated run with it. The skill's guidance for a run that
    timed out says to narrow the test command, and has no instruction for a test command
    that is already the narrowest one that covers the check.
24. On Python 3.12 on macOS, `os.waitid` does not exist, so `child_has_exited` in
    `mutate.py` reaps the test command to see that it exited. `stop_group` then leaves the
    command's process group alone, and a process the suite left in that group runs on.
    The fallback is tested only with `os.waitid` patched away, on Linux.
25. unittest prints several unexpected successes under one `=` rule, and
    `RE_FAILING_TEST` in `mutate.py` reads one test from each rule. A CAUGHT run then
    names the first and counts one. The verdict and the exit code are still right.
26. The tool cannot run on macOS on any Python version. `bound_child` in `mutate.py` sets
    `RLIMIT_AS` to 2 GiB in the child, and macOS rejects it, so every run refuses at the
    baseline with "the test command could not be started (Exception occurred in
    preexec_fn.)". That message tells the reader to check their command, which is not the
    cause. Nothing is left mutated. Checked on macOS 27.2, arm64, with Python 3.13, 3.14
    and 3.15. With only the memory cap taken out of a scratch copy, each version gave a
    verdict, and the suite passed apart from the test of that cap. The CPU cap,
    `RLIMIT_CPU`, works on macOS and stays.

    Because of this item, nothing reaches the code path that runs without `os.waitid`,
    which today only Python 3.12 on macOS would take: item 24 and the second half of
    item 28 cannot be reached yet. Where this item is closed by refusing on macOS, delete
    item 24, and remove every mention of the path without `os.waitid` from item 28 and
    its done-criterion.
    Windows has no `os.waitid` either, so whether to keep the fallback in
    `child_has_exited` and its test belongs to the platform decision. However this item
    closes, update item 3's sentence on macOS and the two mentions of this item in "Why
    it is still worth doing", all of which point here.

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

    The one option that works without privilege is a watchdog in the tool. It polls the
    memory footprint of every process in the suite's group, through `proc_pid_rusage`
    from `libproc` via `ctypes`, and stops the group with `SIGKILL` once the total passes
    the cap. This was tested on that Mac: a child holding 300 MiB read as a 305 MiB
    footprint. It differs from the cap on Linux in three ways, each of which the decision
    has to accept or work around:

    - It is soft: a child can allocate past it between two polls.
    - It measures footprint, which is close to memory in use, where `RLIMIT_AS` measures
      address space. A suite that fails under the Linux cap for its address space alone,
      as item 5 describes, would run under the watchdog. `SKILL.md` says "address space"
      in two places, and the drift test in [`test_skill_drift.py`][] asserts the limits,
      so both change with the wording.
    - It kills rather than failing an allocation. On Linux a runaway mutation meets
      `MemoryError`, its tests fail, and the run reports CAUGHT. Under the watchdog the
      suite dies with no failing test named, which `report` reads as UNKNOWN. The tool
      knows when the watchdog fired, so it can name the memory cap for certain. That is
      unlike the CPU cap, whose message guesses from any `SIGKILL` (item 16).

    `EPERM` from `killpg` after the test command exits, which macOS returns for a group
    that holds only exited, unreaped processes, was confirmed on that Mac and is now
    tolerated, with a test.
27. `check_baseline` in `mutate.py` refuses a baseline where the skipped count is at
    least the count of tests run. A skip raised in `setUpClass` or `setUpModule` counts
    as skipped but not as run, so one passing test beside two such skips is refused as
    "every test the command ran was skipped". Narrowing the test command avoids it.
28. Where the tool's parent ignores `SIGCHLD`, `child_has_exited` in `mutate.py` raises
    `ECHILD`, and the run ends with exit 3 as an unexpected failure. That holds where
    `os.waitid` exists. Without it, as on Python 3.12 on macOS, `child_has_exited` calls
    `Popen.poll()`, and CPython turns `ECHILD` into an exit code of 0. The tool then reads
    a run whose tests failed as one that passed, and can report MISSED.
29. `run_lock` in `mutate.py` writes its process ID after it takes the lock. A refusal in
    that moment names the previous holder, which may have exited.
30. `unexpected_failure_message` in `mutate.py` catches only `OSError` while it resolves
    the path. Another exception there leaves `main` as a traceback and exit 1.
31. A process the suite started in another session can keep writing to stderr during the
    two seconds `read_until_exit` in `mutate.py` waits after the test command exits. Enough
    of it pushes the `Ran N tests` line out of the kept output, and the run reports
    UNKNOWN.
32. `--discard` on a file that was deleted during the run prints that the file "is as it
    was".

## Why it is still worth doing

The tool is the one way the skill lets an agent mutate a file, and the skill tells the
agent to stop where the tool does not fit. Items 1 to 8 are stacks or uses where the agent
stops, and so is item 26, which stops it on every Mac. Items 9 to 24 are cases where the
tool's verdict, its clean-up or its report is wrong or thin on the stack it does support;
item 24 waits on item 26. Item 9 can produce a wrong verdict, and item
22 can leave a file mutated and then give a wrong verdict about it. The rest leave a
process, a directory, a refusal or a message to deal with.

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
`## Revisit watch` entry saying why its `revisit-when` has not fired), unless the item
names another ADR.

1. Decision first: whether another runner, pytest included, is a new stack under that
   ADR, and whether `.pytest_cache` is a cache its revisit condition names. Then the tool
   parses that runner's output, and an end-to-end test runs a real suite under it.
2. A mutation that will not import reports INVALID whether the test command names a
   module or discovers tests, and a test pins unittest's ERROR line to each supported
   Python version.
3. Decision first, in the ADR recording which platforms the tool supports, which item 26
   calls for: a revision of it where that ADR already exists. Then the tool runs on
   Windows, or refuses there with a message rather than an import error, shown by a test.
   Every `pr.yml` job runs on Linux today, so a job on Windows that runs that test is
   part of done.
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
10. `--restore` stops a suite recorded in the copy, waiting or spinning, shown by a test
    that kills the tool with `SIGKILL` mid-run.
11. A signal between `Popen` and the `started` callback still stops the suite, shown by a
    test.
12. Stray `.saving-*` and `.deleting-*` directories are removed by a later run, or
    reported by it, shown by a test.
13. An embedded run whose previous `SIGTERM` handler returns still stops, shown by a test.
14. A file whose time the user cannot set can be mutated, with the bytecode guarantee
    kept another way, or the refusal stays and this item is deleted as decided.
15. The end-to-end tests stop the suite's session as well as the tool when they time out.
16. A suite that uses several cores is not killed before the wall-clock timeout. A kill at
    the CPU cap says that the cap was the cause, and a `SIGKILL` from anything else does
    not name the cap, each shown by a test.
17. Decision first: the ADR's revisit condition on more than one edit in progress. Then
    two runs at once, on one file or two, each report a verdict about their own mutation
    only, shown by a test.
18. A copy left by a killed run in one project does not refuse a run in another project,
    shown by a test. The other way to close this item is a decision by Phoenix that the
    refusal stays: then the `README.md` note gains the reason that `SKILL.md` already
    gives, and this item is deleted.
19. A flag removes a directory in the state directory that is not a readable copy, or a
    later run removes it, shown by a test; no message tells the reader to delete a
    directory by hand.
20. `--restore` and `--discard` find a copy whose recorded path resolves differently now,
    shown by a test that moves a symlink between the run and the recovery.
21. The refusal names every file that has a copy, shown by a test with two.
22. A run on a file that a run under another state directory left mutated refuses, or
    recovers it, shown by a test that kills the first run with `SIGKILL`.
23. The tool prints how long the baseline took, and `SKILL.md` says what to do with a run
    that timed out where the test command is already the narrowest that covers the check.
24. A process the suite left in its group is stopped on Python 3.12 on macOS, shown by a
    test run there, or the supported floor on macOS is raised to a version that has
    `os.waitid`. Every `pr.yml` job runs on Linux today, so a job on macOS that runs that
    test is part of done.
25. A CAUGHT run names and counts every unexpected success, shown by a test with two.
26. Decision first, recorded as a new ADR, since platform support is not a question
    ADR 036 covers: whether the tool supports macOS with a memory cap that works there,
    or refuses on macOS with a message naming the platform. Then either one mutation run
    on macOS ends with a verdict, with `SKILL.md` and the drift test describing the cap
    each platform has, or the refusal names macOS rather than the command and the
    prerequisites in `SKILL.md` exclude macOS. A `pr.yml` job on macOS shows the result:
    the whole suite where the tool supports macOS, or, where it refuses, the test of that
    refusal, with the tests that need a real run skipped on macOS by one mechanism.
27. A baseline with one passing test and a class-level skip is accepted, shown by a test.
28. A run whose parent ignores `SIGCHLD` ends with the right verdict, or refuses because
    it cannot read the exit code, with or without `os.waitid`, shown by a test. A
    fallback that reads the exit code as 0 does not count.
29. A refusal never names a process that held the lock before the current holder, shown
    by a test.
30. Any exception while the unexpected-failure message is built still ends as exit 3
    with that message, shown by a test.
31. Output written after the test command exits cannot displace the summary the verdict
    is read from, shown by a test.
32. `--discard` on a deleted file says that the file is gone and the copy was deleted.

[`SKILL.md`]: ../../skills/mutation-testing/SKILL.md
[`mutate.py`]: ../../skills/mutation-testing/mutate.py
[`test_end_to_end.py`]: ../../skills/mutation-testing/tests/test_end_to_end.py
[`test_skill_drift.py`]: ../../skills/mutation-testing/tests/test_skill_drift.py
