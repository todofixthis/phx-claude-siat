# The mutation tool works only for Python, `unittest` and POSIX, and has known gaps there

> Recorded 2026-12-01, from the design, build and reviews of the `mutation-testing` skill
> (`skills/mutation-testing/`). The design listed the first group below; the build and its
> reviews found the rest. Not a GitHub issue (ADR 020).

## What

[`mutate.py`][] replaces one check in a consumer's file, runs a test command, puts the
file back, and reports a verdict. [`SKILL.md`][] tells the agent how to use it. Each item
below either stops the tool working on another stack or platform, or is a gap on the stack
it supports today.

### What stops it working elsewhere

Known when the skill was designed:

- The verdicts parse `python -m unittest` output only. Under any other runner, a real
  failure reports UNKNOWN.
- INVALID relies on the wording `unittest` uses for an import failure,
  `Failed to import test module`.
- The tool is POSIX-only. It sets the suite's limits through `preexec_fn`, and Windows has
  no `resource` module, so the import fails there.
- The 300-second timeout for each run is fixed.
- The 2 GiB cap limits address space, not resident memory, so a suite that starts a JVM or
  Node may fail under it.
- The bytecode handling is specific to CPython. Another stack has its own build cache, and
  coverage data or snapshot files a mutated run writes are not cleaned up on any stack.
- One mutation of a file can run at a time, and the restore overwrites anything else
  written to the file during the run.
- Each invocation runs its own baseline. A batch mode that takes several mutations and runs
  one baseline would cut the runs from 2N to N+1 where a suite is slow.

### Gaps on the stack it supports

Found during the build and reviews, 2026-12-01:

- Hash-based `.pyc` files are not handled. The tool moves the mutated file's modification
  time to another second, which invalidates only timestamp-based bytecode. CPython never
  checks an unchecked hash-based `.pyc` against its source, so a mutated run can execute
  the original's bytecode and report MISSED.
- A test command that drops the environment, such as `python -I` or `-E`, ignores the
  `PYTHONDONTWRITEBYTECODE` the tool sets for the mutated run, so it can write bytecode
  from the mutated source. Only the restored modification time then keeps that bytecode
  from running. `SKILL.md` states this as a limit.
- A harness may stop a long command with a signal the tool cannot catch. Which signal
  Claude Code sends was not established beyond one observation of `SIGTERM` on an explicit
  stop. `SKILL.md` tells the agent to set a time limit above the tool's own bound, or to
  run in the background.
- A kill inside `save_copy` or `delete_copy` can leave a stray `.saving-*` or `.deleting-*`
  directory in the state directory (`$XDG_STATE_HOME/phx-mutation-testing`). Nothing
  reads or removes them.
- A signal that arrives after the suite starts but before the tool records its process (in
  `run_tests`, between `Popen` and the `started` callback) restores the file but leaves the
  suite running in its own session, with no timeout over it.
- Where the tool is embedded in another Python process, and that process had installed a
  Python-level `SIGTERM` handler that returns rather than exits, the handler the tool
  re-raises into returns and the run carries on after the file was put back.
- A file the user can write but does not own makes every run fail. `os.utime` with an
  explicit time needs ownership, so `set_mtime` fails after the mutated bytes are written,
  and the restore fails at the same call after the original bytes are written back. The
  tool then exits 3 saying the file may still hold the mutation, which is misleading. The
  bytes are back, and only the modification time is wrong. `SKILL.md` states the
  ownership requirement as a limit.
- The end-to-end tests in [`test_end_to_end.py`][] bound each run of the tool with a
  timeout. That timeout stops the tool, but not a suite the tool started in its own
  session, so a hung suite outlives the failed test.

## Why it is still worth doing

The tool is the one way the skill lets an agent mutate a file, and the skill tells the
agent to stop where the tool does not fit. Each item above is either a stack where the
agent stops, or a case where the tool's report or clean-up is wrong on the stack it does
support. None has bitten in use yet. The ownership and environment items produce a wrong
message rather than a wrong verdict.

## Complications

- ADR 036 admitted this tool's edit to a consumer's file on the strength of one mutation
  of one file at a time, for Python with `unittest`. Its `revisit-when` names a stack
  whose caches the tool cannot clear, and more than one edit to a file at once. Supporting
  either reopens that decision first.
- ADR 017 requires `SKILL.md` and the code to stay coupled. The drift test in
  [`test_skill_drift.py`][] asserts the verdict words, limits, recovery flags and exit
  codes, so a change to any of them changes the skill in the same commit.

## Acceptance

Each item is done on its own, and the branch that does it removes it from this file.

- A stack the tool adds has its own verdict parsing, its caches named in
  `HANDLED_CACHES`, and an end-to-end test with a real suite.
- Stray `.saving-*` and `.deleting-*` directories are removed by a later run, or reported
  by it.
- A signal between `Popen` and the `started` callback still stops the suite, shown by a
  test.
- A file the user does not own is refused before anything is written, with a message that
  says why.
- The end-to-end tests stop the suite's session as well as the tool when they time out.

[`SKILL.md`]: ../../skills/mutation-testing/SKILL.md
[`mutate.py`]: ../../skills/mutation-testing/mutate.py
[`test_end_to_end.py`]: ../../skills/mutation-testing/tests/test_end_to_end.py
[`test_skill_drift.py`]: ../../skills/mutation-testing/tests/test_skill_drift.py
