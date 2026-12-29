# Compare the mutation tool's in-place edit with two designs that never write the file

> Recorded 2026-12-05, from the final review of the `mutation-testing` skill
> (`skills/mutation-testing/`). Phoenix decided that day to finish the in-place design
> and then investigate the alternatives as a possible pivot. The in-place tool may still
> be released if it works reliably enough. The list of guards was rewritten 2026-12-14,
> when the tool moved its safety copy into Git. Not a GitHub issue (ADR 020).

## What

[`mutate.py`][] writes the mutation into the consumer's source file, runs the test
command, and puts the file back. ADR 038 admitted that edit as its Option 2. The work
here is to compare two alternatives with the in-place tool on real suites, and record a
decision. A spike has done that for the import overlay, and its results are below. The
copy of the tree is still to build. Rebuild the overlay only where the decision needs a
mutation that the table below lacks.

The alternatives:

- **A copy of the tree.** This is ADR 038's Option 3. The tool copies the consumer's
  tree to a temporary directory, mutates the copy, and runs the test command there.
- **An import overlay.** The tool writes the mutated source to a scratch file outside
  the tree. It puts a `sitecustomize.py` on `PYTHONPATH` for the mutated run. That
  module makes the import system compile the scratch file in place of the real one. The
  consumer's file is never written.

## Why it is still worth doing

Building the in-place design took more guards than ADR 038 foresaw, and each guards a
state that exists only because the tool writes the real file. On 2026-12-14 the tool moved
its safety copy into Git, which removed the copy store, the state directory, its run lock,
`--restore` and `--discard`. The guards that remain:

- a snapshot of the file committed under a ref in `refs/mutation-testing/`, named for the
  work tree, and a refusal while that ref exists;
- a lock on the source file, which tells a live run from one that did not finish;
- handlers for `SIGINT`, `SIGTERM`, and `SIGHUP` that put the file back and delete the
  ref;
- three Git commands, printed by the tool, to recover after a kill it cannot catch;
- refusals of a file that Git does not track or cannot restore byte for byte, and of a
  file system that cannot lock;
- a moved modification time and `PYTHONDONTWRITEBYTECODE`, to keep stale bytecode from
  running;
- a cap on the test command's CPU time, so that a test command orphaned by a kill stops;
- a cap on its address space where the system accepts one, so that a runaway mutation
  cannot take the host's memory.

The move to Git also added a cost that a design which never writes the file would not
have: the file must be tracked, in a repository with a commit. And as before, every other
reader of the tree sees the mutation while a run is in progress, or after one that did not
finish.

A test analyst found ten faults in the tool on 2026-12-05. Four of them existed only
because the tool edits the real file:

- two runs under different state directories left one file mutated with no copy;
- `--restore` during a live run gave that run a wrong verdict;
- the tool found out only after the baseline that the user could not write the file, and
  it left a copy that refused every later run;
- a relative `XDG_STATE_HOME` put the copy inside the consumer's tree.

The fixes that followed closed all four, and the move to Git removed the state
directory that the first and last depended on. Its own design left new cases open: a work
tree moved after a kill is not refused, and an editor's rename-style save moves the file
off the locked inode. `docs/backlog/generalise-the-mutation-tool.md` lists both.

The final reviewer wrote an overlay prototype of about 20 lines. It ran the mutated code
although a valid, stale `.pyc` for the original existed. The file's checksum did not
change. The prototype worked through `uv run`. When the test command ran `python -I`,
which ignores `PYTHONPATH`, the overlay did not load, and the prototype could tell that
it had not loaded.

In a control run, an agent without the skill was asked the same question answered by
the skill. It answered correctly, and it did so by mutating copies of the files in a
scratch directory.

## What the overlay spike found

On 2026-12-06 a spike ran the overlay beside the in-place tool on 15 mutations across
this repository's five suites: `skills/nz-english/`, `skills/writing-adrs/`,
`skills/creative-commits/`, `skills/mutation-testing/` and `scripts/`. The spike reused
the in-place tool's runner and verdict logic, so only the way the mutation reaches the
suite differed. The spike's code was not kept. Its mechanisms are described here.

The tool wrote the mutated source to a scratch file, and put a directory holding its
`sitecustomize.py` first on `PYTHONPATH` for the mutated run. Three environment
variables told that module the target's resolved path, the scratch file, and a marker
file to which it appended a line each time it loaded or served the mutation. A run in
which the marker showed that the mutation was never served was reported as UNKNOWN.

- **Imports.** A patched `SourceFileLoader.get_code` compiles the scratch file when the
  loader's path resolves to the target. This also covers `python -m` and a symlink to
  the target, such as `scripts/frontmatter.py`.
- **Script runs.** `python target.py` reads the file in C, past every import hook. An
  audit hook on the `cpython.run_file` event runs the mutated code as `__main__` and
  raises `SystemExit` with its exit code. For any other exception, the hook prints the
  traceback without its own frame and raises `SystemExit(1)`. Exit codes, `atexit`
  handlers, and tracebacks came through unchanged.
- **A project's own `sitecustomize`.** The overlay's module shadows it, so the module
  walks `sys.path` past its own directory and runs the first `sitecustomize.py` it
  finds.

The results:

- All four verdicts appeared, and 14 of 15 matched the in-place tool's. The run times
  matched too.
- One verdict was wrong. A test in `skills/nz-english/tests/` copies `scan.py` to a
  temporary directory and runs the copy. The copy holds the original, so the overlay
  reported MISSED where the in-place tool reported CAUGHT.
- One matching CAUGHT hid the same fault. A test in `skills/writing-adrs/tests/` copies
  the plugin tree and runs the copy, so 12 tests failed under the overlay and 13 in
  place.
- The overlay errs in one direction only. Where the overlay does not reach code, the
  original runs, so the overlay can report a false MISSED but not a false CAUGHT.
- An audit hook on the `open` event can count reads of the target's bytes. It counted
  them in 11 of the 15 runs, and in four of the six runs that ended MISSED. A tool that
  flagged every such MISSED as uncertain would flag most of them in this repository.
- The overlay must not set `sys.dont_write_bytecode`. It needs no bytecode measure at
  all, and the setting leaked into every Python process the suite started. The leaked
  setting failed three of the mutation tool's own tests for any mutation.
- A project's own `sitecustomize` module still ran when the overlay chained to it.

Each mutation ran from the working directory shown, with the test command
`uv run python -m unittest discover -s tests -t .`. The one in `.` ran
`uv run python -m unittest discover -s scripts -t . -p 'test_*.py'`.

| Working directory | File | Anchor | Replacement | In place | Overlay |
|---|---|---|---|---|---|
| `skills/nz-english` | `scan.py` | `self.exit(EXIT_USAGE,` | `self.exit(EXIT_ERROR,` | CAUGHT | CAUGHT |
| `skills/nz-english` | `scan.py` | `raise SystemExit(EXIT_ERROR) from exc` | `raise SystemExit(1) from exc` | CAUGHT | MISSED |
| `skills/nz-english` | `scan.py` | `return "\n".join(lines), EXIT_ERROR` | `return "\n".join(lines), EXIT_USAGE` | MISSED | MISSED |
| `skills/nz-english` | `scan.py` | `EXIT_USAGE = 3` | `EXIT_USAGE = = 3` | INVALID | INVALID |
| `skills/writing-adrs` | `adr.py` | `return max(numbers, default=0) + 1` | `return max(numbers, default=0) + 2` | CAUGHT, 13 tests | CAUGHT, 12 tests |
| `skills/writing-adrs` | `adr.py` | `PYTHON_FLOOR = (3, 10)` | `PYTHON_FLOOR = (3, 11)` | MISSED | MISSED |
| `skills/writing-adrs` | `hook.py` | `the ADR checks are off until it is.` | `the ADR checks are off.` | MISSED | MISSED |
| `skills/writing-adrs` | `frontmatter.py` | `return "comment"`, with its indentation | `return "commentx"` | MISSED | MISSED |
| `.` | `skills/writing-adrs/frontmatter.py` | as the row above | as the row above | MISSED | MISSED |
| `skills/creative-commits` | `seed.py` | `for _ in range(3):` | `for _ in range(1):` | CAUGHT | CAUGHT |
| `skills/creative-commits` | `seed.py` | `"-25"` | `"-24"` | MISSED | MISSED |
| `skills/creative-commits` | `seed.py` | `import random`, with its newline | `import os; os._exit(0)` | UNKNOWN | UNKNOWN |
| `skills/creative-commits` | `seed.py` | `import emoji`, with its newline | `import emojix` | INVALID | INVALID |
| `skills/mutation-testing` | `mutate.py` | `EXIT_REFUSED = 2` | `EXIT_REFUSED = 5` | CAUGHT | CAUGHT |
| `skills/mutation-testing` | `mutate.py` | `OUTPUT_TAIL_LINES = 40` | `OUTPUT_TAIL_LINES = 41` | CAUGHT | CAUGHT |

The sources were at commit `46b9101`. If an anchor no longer matches because its file
changed, pick a mutation that gives the same in-place verdict.

The spike did not decide the question. The overlay removes every state guarded by the
in-place design, but in this repository it gives a wrong or uncertain answer wherever a
test copies the source file. A copy of the tree does not have that fault, because the
copied file is a real file.

## Complications

The overlay's remaining weakness is fidelity. The mutated code runs only where the
interpreter loads it through the overlay:

- a test that reads or copies the target's bytes sees the original, as the spike found.
  `inspect.getsource` and `runpy.run_path` read the original for the same reason;
- a subprocess that the suite starts with a scrubbed environment loses `PYTHONPATH`, and
  runs the original. A test command that runs `python -I` loses it too, though the tool
  can tell, because the overlay then never loads.

The tree copy has the costs ADR 038 lists under Option 3: anything ignored by Git must
be copied or rebuilt, and a test command that uses an absolute path runs against the
original. In this repository the ignored `.venv` is 75 MB.

## Acceptance

- The tree copy is run against the 15 mutations in the table above, and its verdicts
  are added to that table.
- Each difference in a verdict is explained.
- A decision between the three designs is recorded as an ADR that supersedes or
  confirms `docs/adr/038-let-a-shipped-tool-write-what-it-owns-or-reverses.md`.

[`mutate.py`]: ../../skills/mutation-testing/mutate.py
