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

## Complications

The overlay's known weakness is fidelity. The mutated code runs only where the import
system loads it through the overlay:

- a file run as a script is not imported, so the overlay does not replace it;
- a subprocess that the suite starts with a scrubbed environment loses `PYTHONPATH`, and
  runs the original;
- a project that already has a `sitecustomize` module needs the overlay to chain to it.

The tree copy has the costs ADR 036 lists under Option 3: what Git ignores must be
copied or rebuilt, and a test command that names an absolute path runs against the
original.

## Acceptance

- The overlay is run against this repository's real suites, on a set of mutations that
  gives the in-place tool each of its four verdicts, and its verdicts are compared with
  the in-place tool's.
- The tree copy is run against the same suites and mutations, and its verdicts are
  compared the same way.
- Each difference in a verdict is explained.
- A decision is recorded as an ADR that supersedes or confirms
  `docs/adr/036-let-a-shipped-tool-write-what-it-owns-or-reverses.md`.

[`mutate.py`]: ../../skills/mutation-testing/mutate.py
