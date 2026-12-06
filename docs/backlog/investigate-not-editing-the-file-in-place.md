# Compare the mutation tool's in-place edit with two designs that never write the file

> Recorded 2026-12-05, from the final review of the `mutation-testing` skill
> (`skills/mutation-testing/`). Phoenix decided that day to finish the in-place design
> and then investigate the alternatives as a possible pivot. The in-place tool may still
> be released if it works reliably enough. Not a GitHub issue (ADR 020).

## What

[`mutate.py`][] writes the mutation into the consumer's source file, runs the test
command, and puts the file back. ADR 036 admitted that edit as its Option 2. The work
here is to build each of two alternatives far enough to run a real suite, compare their
verdicts with the in-place tool's, and record a decision.

The alternatives:

- **A copy of the tree.** This is ADR 036's Option 3. The tool copies the consumer's
  tree to a temporary directory, mutates the copy, and runs the test command there.
- **An import overlay.** The tool writes the mutated source to a scratch file outside
  the tree. It puts a `sitecustomize.py` on `PYTHONPATH` for the mutated run. That
  module makes the import system compile the scratch file in place of the real one. The
  consumer's file is never written.

## Why it is still worth doing

Building the in-place design took more guards than ADR 036 foresaw, and each guards a
state that exists only because the tool writes the real file:

- a saved copy of the original under the user's state directory, with a hash;
- a refusal while any saved copy exists;
- a run lock on the state directory, and a second lock on the source file;
- handlers for `SIGINT`, `SIGTERM`, and `SIGHUP`;
- `--restore` and `--discard`;
- a moved modification time and `PYTHONDONTWRITEBYTECODE`, to keep stale bytecode from
  running;
- caps on the suite's CPU time and address space, so that an orphaned suite stops.

A test analyst found ten faults in the tool on 2026-12-05. Four of them exist only
because the tool edits the real file:

- two runs under different state directories left one file mutated with no copy;
- `--restore` during a live run gave that run a wrong verdict;
- a file the user could not write was found out only after the baseline, and left a
  copy that refused every later run;
- a relative `XDG_STATE_HOME` put the copy inside the consumer's tree.

The final fix wave closed all four. One case stays open: a run killed under one state
directory, followed by a run under another, sees no lock and no copy.

The final reviewer wrote an overlay prototype of about 20 lines. It ran the mutated code
although a valid, stale `.pyc` for the original existed. The file's checksum did not
change. The prototype worked through `uv run`. When the test command ran `python -I`,
which ignores `PYTHONPATH`, the overlay did not load, and the prototype could tell.

In a control run, an agent without the skill was asked the same question the skill
answers. It answered correctly, and it did so by mutating copies of the files in a
scratch directory.

## What the overlay spike found

On 2026-12-06 a spike ran the overlay beside the in-place tool on 15 mutations across
this repository's five suites: `skills/nz-english/`, `skills/writing-adrs/`,
`skills/creative-commits/`, `skills/mutation-testing/` and `scripts/`. The spike reused
the in-place tool's runner and verdict logic, so only the way the mutation reaches the
suite differed. The spike's code was not kept. Its two mechanisms are described here.

- **Imports.** A patched `SourceFileLoader.get_code` compiles the scratch file when the
  loader's path resolves to the target. This also covers `python -m` and a symlink to
  the target, such as `scripts/frontmatter.py`.
- **Script runs.** `python target.py` reads the file in C, past every import hook. An
  audit hook on the `cpython.run_file` event runs the mutated code as `__main__` and
  raises `SystemExit` with its exit code. Exit codes, `atexit` handlers and tracebacks
  came through unchanged.

The results:

- All four verdicts appeared, and 14 of 15 matched the in-place tool's. The run times
  matched too.
- One verdict was wrong. A test in `skills/nz-english/tests/` copies `scan.py` to a
  temporary directory and runs the copy. The copy holds the original, so the overlay
  reported MISSED where the in-place tool reported CAUGHT.
- One matching CAUGHT hid the same fault. A test in `skills/writing-adrs/tests/` copies
  the plugin tree and runs the copy, so 12 tests failed under the overlay and 13 in
  place.
- The overlay errs in one direction only. Code it does not reach runs the original, so
  it can report a false MISSED but not a false CAUGHT.
- An audit hook on the `open` event can count reads of the target's bytes. It counted
  them in 11 of the 15 runs, and in four of the six runs that ended MISSED. A tool that
  flagged every such MISSED as uncertain would flag most of them in this repository.
- The overlay must not set `sys.dont_write_bytecode`. It needs no bytecode measure at
  all, and the setting leaked into every Python process the suite started, which failed
  three of the mutation tool's own tests for any mutation.
- A project's own `sitecustomize` module still ran when the overlay chained to it.

The spike did not decide the question. The overlay removes every state that the
in-place design guards, but in this repository it gives a wrong or uncertain answer
wherever a test copies the source file. A copy of the tree does not have that fault,
because the copied file is a real file.

## Complications

The overlay's remaining weakness is fidelity. The mutated code runs only where the
interpreter loads it through the overlay:

- a test that reads or copies the target's bytes sees the original, as the spike found.
  `inspect.getsource` and `runpy.run_path` read the original for the same reason;
- a subprocess that the suite starts with a scrubbed environment loses `PYTHONPATH`, and
  runs the original. A test command that runs `python -I` loses it too, though the tool
  can tell, because the overlay then never loads.

The tree copy has the costs ADR 036 lists under Option 3: what Git ignores must be
copied or rebuilt, and a test command that names an absolute path runs against the
original. In this repository the ignored `.venv` is 75 MB.

## Acceptance

- The tree copy is run against this repository's five suites and the spike's 15
  mutations, and its verdicts are compared with the in-place tool's.
- Each difference in a verdict is explained.
- A decision between the three designs is recorded as an ADR that supersedes or
  confirms `docs/adr/036-let-a-shipped-tool-write-what-it-owns-or-reverses.md`.

[`mutate.py`]: ../../skills/mutation-testing/mutate.py
