# Mutation-Testing Skill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship `scripts/dev/mutate.py` as the published skill `phx:mutation-testing`, changed to meet the conditions ADR 036 sets, with this repository using the shipped copy.

**Architecture:** One standard-library module, `skills/mutation-testing/mutate.py`, beside a `SKILL.md` that holds the judgement. The tool runs a baseline, saves a copy of the file under the user's state directory, mutates, runs the command again, and puts the file back, at exit or later with `--restore`. Completed pre-work, already committed: ADR 036 (supersedes ADR 023) and the ADR 017 bullet that points at it.

**Tech Stack:** Python 3.12, which is both the version CI runs and the floor the tool enforces, `unittest.TestCase` suites run by pytest in CI, uv workspace, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-11-27-mutation-testing-skill-design.md`. Read it and `docs/adr/036-let-a-shipped-tool-write-what-it-owns-or-reverses.md` before any task.

**Worktree:** `/home/user/phx-claude-siat` (branch: `claude/exciting-edison-mtyejm`, based on `develop`)

## Global Constraints

- Standard library only in `mutate.py`. A consumer runs `python3 ${CLAUDE_SKILL_DIR}/mutate.py` with no install step.
- POSIX only. Verdicts read `python -m unittest` output only.
- `MINIMUM_PYTHON = (3, 12)`, the `requires-python` floor the skill's `pyproject.toml` declares and the version CI tests. Phoenix's policy is to support the three latest Python versions, so nothing older is tested or claimed. `DEFAULT_TIMEOUT_SECONDS = 300.0` and `MEMORY_LIMIT_BYTES = 2 GiB` stay fixed.
- Exit codes: `EXIT_CAUGHT = 0`, `EXIT_NOT_CAUGHT = 1` (MISSED, INVALID, UNKNOWN), `EXIT_REFUSED = 2` (usage errors and every refusal). `EXIT_NOT_RESTORED = 3`, added in Task 4: the tool could not finish putting things back, and its message says whether the file may still hold the mutation (run `--restore`) or only the copy is left (run `--discard`). Today a refusal exits 1, the same as MISSED; a scripted sequence cannot tell them apart.
- Only `mutate.py` puts a mutated file back. No document tells an agent to use `git restore` or to move the copy by hand.
- Comments and docstrings under `skills/` name the constraint, never an ADR number (they ship to users with no `docs/adr/`).
- Read `.agents/rules/testing.md` before writing a test: `unittest.TestCase` classes, a docstring on every class and test, one reason to fail per test, no `chdir`, no pytest fixtures. Every function annotates its parameters and return type; test functions are exempt.
- Tests never touch the real state directory: pass a temporary `state_dir`, set `XDG_STATE_HOME` for a subprocess, and wrap every in-process `main()` call in `unittest.mock.patch.dict(os.environ, {"XDG_STATE_HOME": <temp>})`.
- A test that starts the tool or a real suite as a subprocess gives it an environment with `PYTHONDONTWRITEBYTECODE` removed, and a `preexec_fn` that sets `SIGINT`, `SIGTERM`, and `SIGHUP` to `SIG_DFL`. A job backgrounded by a non-interactive shell inherits `SIGINT` as ignored, and the test would then wait out its sleep.
- After adding a check, mutation-test it with the tool as it stands at that point, and append the anchor, the verdict, and the catching test to the "Mutation log" at the end of this file. The masking exception in `.agents/rules/testing.md` still applies to the memory cap and the recursion flag.
- When the file under mutation is `mutate.py` itself, run the tool from a scratchpad copy of `mutate.py` and point `--file` at the working-tree file. A hard kill then leaves a `--restore` that does not depend on the mutated code, and uncommitted work is not at risk.
- NZ English in prose, comments, and identifiers this repository defines.
- Run from the repository root. The skill's suite is `uv run --directory skills/mutation-testing python -m unittest discover -s tests -t .` (the form the tool can read) and `uv run --directory skills/mutation-testing pytest` (the form CI gates).

## Review Focus

Each line has its test in the task named.

1. The file is not valid UTF-8: the tool refuses with exit 2 and a message, and writes nothing. (Task 2)
2. The baseline passes but ran no tests, for example a discovery path that matches nothing: the tool refuses, because a MISSED would follow from an empty run. (Task 3)
3. The state directory cannot be written: the tool refuses before it mutates, and the file is untouched. (Task 4)
4. `--file` is given once as a relative path and once as an absolute path or through a symlink: both name the same copy. (Task 4)
5. The test command deletes or rewrites the file during the run: the restore still leaves the original bytes. (Task 4)

---

### Task 1: Move the tool into a skill and wire up CI

A move with no behaviour change. Later tasks change the tool.

**Files:**
- Move: `scripts/dev/mutate.py` to `skills/mutation-testing/mutate.py`
- Move: `scripts/dev/test_mutate.py` to `skills/mutation-testing/tests/test_mutate.py`
- Delete: `scripts/dev/__init__.py`
- Create: `skills/mutation-testing/tests/__init__.py` (empty), `skills/mutation-testing/pyproject.toml`, `skills/mutation-testing/SKILL.md`
- Modify: `pyproject.toml`, `uv.lock`, `.github/workflows/pr.yml`, `.agents/rules/testing.md`, `docs/adr/016-*.md`, `docs/adr/027-*.md`, `docs/adr/036-*.md`, `docs/adr/031-*.md`

**Interfaces:**
- Produces: the module `mutate`, imported in tests as `from mutate import ...`; the skill directory `skills/mutation-testing`.

- [ ] **Step 1: Move the files with `git mv`** and create the empty `tests/__init__.py`.

- [ ] **Step 2: Fix the test module's import and docstring.** `from scripts.dev.mutate import (...)` becomes `from mutate import (...)`. The docstring's run command becomes the skill's suite command from Global Constraints.

- [ ] **Step 3: Write `skills/mutation-testing/pyproject.toml`.** Copy `skills/nz-english/pyproject.toml` and change `name` to `"mutation-testing"`, `description` to `"Single-mutation runner for the mutation-testing skill"`, and the comment's command to `python3 ${CLAUDE_SKILL_DIR}/mutate.py`.

- [ ] **Step 4: Write a `SKILL.md` that passes the manifest check.** Frontmatter is final; Task 6 writes the body.

```markdown
---
name: mutation-testing
description: Use when you have added or changed a check in Python code and need to know whether a unittest test would fail without it — before committing the check.
---

# Mutation testing
```

- [ ] **Step 5: Register the workspace member and the CI leg.**
  - `pyproject.toml`: add `"skills/mutation-testing"` to `members`, in alphabetical order. Reword the comment on line 1 so it carries no count. Leave the comment above `[dependency-groups]` alone: it records history.
  - `.github/workflows/pr.yml`: add `skills/mutation-testing/*` to the `python=true` case arm and `- skills/mutation-testing` to the matrix, both in alphabetical order. Reword "resolves all three" so it carries no count.
  - `AGENTS.md:36`: "all three gated by `pr.yml`" refers to pytest, ruff, and black, so leave it.
  - Run `uv lock`.

- [ ] **Step 6: Repoint and rescope the ADRs.** Change only link definitions and one `scope` value.
  - In ADR 016, ADR 027, and ADR 036: `` [`mutate.py`]: ../../scripts/dev/mutate.py `` becomes `` [`mutate.py`]: ../../skills/mutation-testing/mutate.py ``.
  - In ADR 031: add `skills/mutation-testing/` to `scope`, after `skills/creative-commits/`.
  - Run `uv run python skills/writing-adrs/adr.py index`.

- [ ] **Step 7: Point `.agents/rules/testing.md` at the new path.** Replace `uv run python -m scripts.dev.mutate` with `uv run python skills/mutation-testing/mutate.py`, and `uv run python -m unittest scripts.dev.test_mutate` with `uv run --directory skills/mutation-testing python -m unittest tests.test_mutate`. Task 6 rewrites the section.

- [ ] **Step 8: Rewrite the module docstring of `mutate.py`** for a consumer: the command as `python3 mutate.py --file ... --anchor ... --with ... -- <test command>`, no `scripts.dev`, no ADR numbers, and no sentence that prescribes `git restore` (delete it; Task 4 writes the recovery paragraph). State the working-directory stance `.agents/rules/testing.md` asks for: the file comes from `--file`, and the test command runs in the caller's working directory. Reword the comment on `MEMORY_LIMIT_BYTES` that says "enough for any suite here", since "here" is now the consumer's project.

- [ ] **Step 9: Verify.** Each must exit 0.

```bash
uv sync --locked
uv run --directory skills/mutation-testing pytest
uv run --directory skills/mutation-testing python -m unittest discover -s tests -t .
uv run --directory skills/mutation-testing ruff check .
uv run --directory skills/mutation-testing black --check .
uv run python -m unittest discover -s scripts -t . -p 'test_*.py'
uv run python -m scripts.ci.validate_manifests
uv run python skills/writing-adrs/adr.py check
uv lock --check
```

Then prove the manifest check can fail: remove `- skills/mutation-testing` from the matrix and the case arm, confirm `validate_manifests` exits 1 naming the skill, and put both back.

- [ ] **Step 10: Commit.** Run `git status` to catch any related unstaged or untracked files (e.g. lock files after dependency changes), then use the `creative-commits` skill.

---

### Task 2: Require a command, name exit codes, and prove `unittest` ran

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`

**Interfaces:**
- Produces:
  - `EXIT_CAUGHT = 0`, `EXIT_NOT_CAUGHT = 1`, `EXIT_REFUSED = 2`
  - `class Refusal(Exception)`: raised for every refusal; `main()` prints `Error: <message>` to stderr and returns `EXIT_REFUSED`. It replaces every `raise SystemExit("Error: ...")`.
  - `VERDICT_CAUGHT`, `VERDICT_MISSED`, `VERDICT_INVALID`, `VERDICT_UNKNOWN`: the four words `report()` prints, as constants.
  - `RE_RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)`
  - `require_python(found: tuple) -> None`: raises `SystemExit(EXIT_REFUSED)` after writing to stderr where `found < MINIMUM_PYTHON`. Called at module level, directly after the imports and before any other definition, and written without `X | Y` annotations so that an older Python reaches the message and not a `TypeError`.
  - `resolve_command(words: list[str]) -> tuple[str, ...]`: raises `Refusal` where no command follows `--`. `DEFAULT_TEST_COMMAND` is deleted.
  - `guard_against_recursion(command: tuple[str, ...]) -> None`: raises `Refusal` where `os.environ[RECURSION_FLAG]` equals `json.dumps(list(command))`. `run_tests` sets the flag to that value.
  - `run_tests` adds `PYTHON_COLORS=0` and `NO_COLOR=1` to the child's environment. On Python 3.14, `FORCE_COLOR=1` colours the `FAIL:` line, and `RE_FAILING_TEST` then misses a real catch.
  - `report(code: int, output: str) -> int`: order is INVALID where a collection error shows; else UNKNOWN where `RE_RAN` finds nothing; else MISSED where `code == 0`; else UNKNOWN where no failing test is named; else CAUGHT.

- [ ] **Step 1: Update the fixtures.** Every stand-in output that models a real `unittest` run gains a `Ran N tests in 0.001s` line (`FAILS_TWICE`, `UNIMPORTABLE_OUTPUT`, `IMPORT_ERROR_OUTPUT`, and `PASSES` as `"Ran 1 test in 0.001s\n\nOK\n"`). The inline literals in `ReportTests` gain the line too: `verdict(0, "OK")` and the two-failure string in `test_names_every_failing_test`. The fixture in `test_will_not_call_an_unattributable_failure_caught` becomes `"Ran 1 test in 0.001s\n\nKilled\n"`, or it would stop at the `RE_RAN` branch and leave the branch it names untested.

- [ ] **Step 2: Write the failing tests.**

| Class | Test | Asserts |
|---|---|---|
| `RequirePythonTests` | `test_refuses_a_python_below_the_floor` | `require_python((3, 11))` raises `SystemExit` with code 2, and stderr names `3.12` |
| `RequirePythonTests` | `test_accepts_the_floor` | `require_python((3, 12))` returns `None` |
| `ReportTests` | `test_will_not_call_a_pytest_usage_error_caught` | `report(4, "ERROR: file or directory not found: x\n")` returns 1 and prints `UNKNOWN` |
| `ReportTests` | `test_will_not_call_a_pass_missed_without_proof_unittest_ran` | `report(0, "OK\n")` returns 1 and prints `UNKNOWN` |
| `ResolveCommandTests` | `test_refuses_a_missing_command` | `resolve_command([])` and `resolve_command(["--"])` raise `Refusal` whose message contains `-- <test command>` |
| `GuardAgainstRecursionTests` | `test_refuses_the_command_already_running` | with the flag set to `json.dumps(list(PASSES))`, the guard raises `Refusal` for `PASSES` |
| `GuardAgainstRecursionTests` | `test_allows_a_different_command_inside_a_run` | same flag, `FAILS` returns `None` |
| `RunTestsTests` | `test_turns_colour_off_in_the_child` | under `patch.dict(os.environ, {"FORCE_COLOR": "1"})`, the child prints `PYTHON_COLORS` and `NO_COLOR`: `0` and `1` |
| `RunTestsTests` | `test_marks_the_child_with_the_command_it_is_running` | the child prints the flag, and it equals `json.dumps(list(command))` |
| `ApplyMutationTests` | `test_refuses_a_file_that_is_not_utf8` | a file of `b"\xff\xfe"` raises `Refusal`, and its bytes are unchanged |
| `MainTests` | `test_returns_the_refusal_exit_code` | `main()` with an ambiguous anchor returns 2 and writes `Error:` and `appears 2 times` to stderr |

Delete `test_falls_back_to_the_whole_suite` and the three tests of the default command. Change every existing `assertRaises(SystemExit)` on a refusal to `assertRaises(Refusal)`, or to an exit-code assertion where the test goes through `main()`.

- [ ] **Step 3: Run the suite and confirm the new tests fail** for the reason each names.

- [ ] **Step 4: Implement** the Interfaces block. Remove the `DEFAULT_TEST_COMMAND` references from docstrings. The module docstring states all three exit codes, and the `test_command` help no longer says "instead of the whole suite".

- [ ] **Step 5: Run both suite commands, ruff, and black.** All exit 0.

- [ ] **Step 6: Mutation-test** `require_python`'s comparison, the `RE_RAN` check in `report`, the empty-command refusal, the recursion comparison, and the UTF-8 refusal. Log each.

- [ ] **Step 7: Commit.** Run `git status` to catch any related unstaged or untracked files (e.g. lock files after dependency changes), then use the `creative-commits` skill.

---

### Task 3: Run a baseline before mutating

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`

**Interfaces:**
- Consumes: `Refusal`, `RE_RAN`, `run_tests` from Task 2.
- Produces:
  - `plan_mutation(path: Path, anchor: str, replacement: str) -> tuple[bytes, bytes, int]`: returns the original bytes, the mutated bytes, and the file's `st_mtime_ns`. It makes every refusal `apply_mutation` made and writes nothing. It replaces `apply_mutation`; `ApplyMutationTests` becomes `PlanMutationTests`, asserting the returned mutated bytes where it asserted the file, and that the file is unchanged.
  - `check_baseline(command: tuple[str, ...], timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None`: runs the command once and raises `Refusal` where it cannot be started (an `OSError`), exits non-zero, times out, prints no `RE_RAN` line, or ran 0 tests. Each message says the command must pass on the unmutated source first, and the non-`unittest` one says the tool reads `python -m unittest` output only.
  - `mutate()` calls `plan_mutation`, then `check_baseline`, then reads the file again and raises `Refusal` where its bytes changed during the baseline, then writes the mutated bytes. Nothing is written where any of these refuses.
  - Test helper `reacting(path: Path, mutated_output: str, mutated_code: int) -> tuple[str, ...]`: a command that prints `PASSES`' output and exits 0 while `path` holds the bytes it held when `reacting()` was called, and otherwise writes `mutated_output` to stderr and exits `mutated_code`. `MutateTests` and `MainTests` use it in place of the unconditional `FAILS`.

- [ ] **Step 1: Write the failing tests.**

| Class | Test | Asserts |
|---|---|---|
| `CheckBaselineTests` | `test_accepts_a_passing_unittest_run` | `check_baseline(PASSES)` returns `None` |
| `CheckBaselineTests` | `test_refuses_a_suite_that_already_fails` | `FAILS` raises `Refusal` naming "must pass" |
| `CheckBaselineTests` | `test_refuses_output_that_is_not_unittest` | a command printing `1 passed` and exiting 0 raises `Refusal` naming `unittest` |
| `CheckBaselineTests` | `test_refuses_a_run_of_no_tests` | output `Ran 0 tests in 0.000s\n\nOK\n` with exit 0 raises `Refusal` |
| `CheckBaselineTests` | `test_refuses_a_command_that_will_not_finish` | a 30-second sleep with `timeout=1` raises `Refusal` |
| `CheckBaselineTests` | `test_refuses_a_command_that_cannot_start` | `("definitely-not-a-command",)` raises `Refusal`; through `main()` it returns 2 |
| `MutateTests` | `test_refuses_a_file_that_changed_during_the_baseline` | a baseline command that appends to the file: `Refusal`, and the file holds what the command left |
| `MutateTests` | `test_restores_when_the_mutated_run_raises` | patch `mutate.run_tests` with `side_effect=[(0, "Ran 1 test in 0.001s\n\nOK\n"), RuntimeError()]`: `RuntimeError` propagates and the source equals `SOURCE`. It replaces `test_restores_the_source_when_the_test_command_cannot_run`, which the baseline now stops before any mutation |
| `MutateTests` | `test_leaves_the_source_alone_when_the_baseline_fails` | `mutate(..., FAILS)` raises `Refusal`; a command that appends to a log file shows it ran exactly once; the source equals `SOURCE` |
| `MutateTests` | `test_runs_the_command_twice_for_a_verdict` | with a `reacting` command that also appends to a log, the log has two lines and the verdict is CAUGHT |

- [ ] **Step 2: Run and confirm they fail.**

- [ ] **Step 3: Implement.** Rewrite the existing `MutateTests` and `MainTests` cases onto `reacting`.

- [ ] **Step 4: Run both suite commands, ruff, and black.** All exit 0.

- [ ] **Step 5: Mutation-test** each of the five refusals in `check_baseline`, the call to it in `mutate()`, and the changed-during-baseline refusal. Log each.

- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files (e.g. lock files after dependency changes), then use the `creative-commits` skill.

---

### Task 4: Keep a copy, restore on every catchable exit, and recover on request

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`

**Interfaces:**
- Consumes: `Refusal`, `plan_mutation`, `check_baseline`, `run_tests`.
- Produces:
  - `default_state_dir() -> Path`: `$XDG_STATE_HOME/phx-mutation-testing`, or `~/.local/state/phx-mutation-testing` where the variable is unset or empty. Read in `main()` only; every function below takes `state_dir`.
  - `copy_dir(state_dir: Path, path: Path) -> Path`: `state_dir / sha256(os.fsencode(path.resolve())).hexdigest()`.
  - `refuse_existing_copy(state_dir: Path, path: Path) -> None`: raises `Refusal` where `copy_dir(...)` exists. The message names `--restore`, `--discard`, and the copy's path.
  - `save_copy(state_dir: Path, path: Path, original: bytes, mutated: bytes, mtime_ns: int) -> Path`: writes `original` (the bytes) and `meta.json` (`{"mtime_ns", "mutated_sha256", "path"}`) into a temporary sibling directory and renames it to `copy_dir(...)`, so a copy is either whole or absent. Raises `Refusal` where the rename finds a copy already there (a race; same message as `refuse_existing_copy`) or where the directory cannot be written.
  - `restore_from_copy(state_dir: Path, path: Path) -> str`: returns the line to print. No copy: `Refusal`. File bytes equal the copy: restore the modification time, delete the copy, report that the file was already original. File hash equals `mutated_sha256`, or the file is missing: write the original bytes, restore the modification time, delete the copy, report restored. Anything else: `Refusal` saying the file changed after the mutation, the copy is kept at its path, and `--discard` removes it.
  - `discard_copy(state_dir: Path, path: Path) -> str`: deletes the copy; `Refusal` where none exists.
  - `run_tests(command, timeout=DEFAULT_TIMEOUT_SECONDS, *, started: Callable[[subprocess.Popen], None] | None = None)`: calls `started(process)` once the child exists. A `try`/`finally` kills the child's process group on any exit where `process.returncode is None`, so an interrupt during either run stops the suite. Decide by `returncode`, never by probing a PID, which may have been reused.
  - `mutate(path: Path, anchor: str, replacement: str, command: tuple[str, ...], state_dir: Path) -> int`. Order: `refuse_existing_copy` first, before the file is read (after a hard kill the file holds the mutation, so the anchor lookup or the baseline would otherwise refuse for the wrong reason and never name `--restore`); then `plan_mutation`, `check_baseline`, the re-read, `save_copy`; print `original saved to <copy dir>` to stderr; install the handlers and enter `try`; write the mutation; run. A handler kills the suite's process group where `returncode is None`, then restores. The handler and the `finally` restore the same way: write the original bytes and modification time, then delete the copy, then restore the previous handlers. The restore tolerates a copy that is already gone, because a signal can arrive inside the `finally`. Where the restoring write fails, the copy stays.
  - `RESTORE_SIGNALS` stays `(SIGTERM, SIGHUP)`; `SIGINT` arrives as `KeyboardInterrupt`. The tool installs no handler over a signal it inherited as ignored.
  - The module docstring gains the recovery paragraph: after a kill the tool cannot catch, run `--restore`.
  - `main()`: `--restore` and `--discard` are mutually exclusive flags that take `--file` alone. Either with `--anchor`, `--with`, or a command is a `Refusal`. `--anchor` and `--with` are required otherwise, and a run with neither flag and no `--anchor` is a `Refusal`.

- [ ] **Step 1: Write the failing tests.** A `StateDirTestCase(SourceFileTestCase)` fixture adds `self.state_dir`, a second temporary directory.

| Class | Test | Asserts |
|---|---|---|
| `SaveCopyTests` | `test_saves_the_original_and_what_restore_needs` | `original` holds the bytes; `meta.json` holds the three keys with the right values |
| `SaveCopyTests` | `test_refuses_a_file_that_already_has_a_copy` | a second `save_copy` raises `Refusal`; the first copy is unchanged |
| `DefaultStateDirTests` | `test_follows_xdg_state_home` and `test_falls_back_when_it_is_unset_or_empty` | under `patch.dict`: `<value>/phx-mutation-testing`; and `~/.local/state/phx-mutation-testing` for both unset and `""` |
| `SaveCopyTests` | `test_refuses_a_state_directory_it_cannot_write` | `state_dir` is a path under a regular file: `Refusal` |
| `CopyDirTests` | `test_names_one_copy_for_every_spelling_of_a_path` | a relative path (built with `os.path.relpath(self.path, Path.cwd())`, no `chdir`), its absolute form, and a symlink to the file give equal `copy_dir` |
| `RestoreFromCopyTests` | `test_puts_back_a_file_that_still_holds_the_mutation` | bytes and `st_mtime_ns` equal the original's; the copy is gone |
| `RestoreFromCopyTests` | `test_discards_the_copy_when_the_file_is_already_original` | file bytes unchanged; `st_mtime_ns` set back to the saved value (a kill can land between the restoring write and the time being set); copy gone; message says already original |
| `RestoreFromCopyTests` | `test_refuses_a_file_changed_after_the_mutation` | file holds third content: `Refusal`; file and copy both unchanged |
| `RestoreFromCopyTests` | `test_puts_back_a_file_that_was_deleted` | the file is missing: afterwards it holds the original bytes and the copy is gone |
| `RestoreFromCopyTests` | `test_refuses_when_there_is_no_copy` | `Refusal` |
| `DiscardCopyTests` | `test_removes_the_copy_and_leaves_the_file` | copy gone; file bytes unchanged |
| `MutateTests` | `test_leaves_no_copy_after_a_run` | after CAUGHT and after MISSED, `state_dir` holds no entry |
| `MutateTests` | `test_says_where_the_copy_is_before_it_mutates` | a `reacting` command that records whether the copy directory exists while the file is mutated records yes; stderr names that directory |
| `MutateTests` | `test_leaves_the_source_alone_when_the_copy_cannot_be_saved` | unwritable `state_dir`: `Refusal`; source equals `SOURCE` |
| `MutateTests` | `test_restores_when_the_command_rewrites_the_file` | the mutated run overwrites the file with other text; afterwards the source equals `SOURCE` |
| `MutateTests` | `test_refuses_a_file_left_mutated_by_a_killed_run` | save a copy by hand and write the mutated bytes to the file, as a killed run leaves them; `mutate` with the same anchor raises `Refusal` naming `--restore`, `--discard`, and the copy's path; a logging command shows it ran zero times; the file still holds the mutated bytes |
| `MutateTests` | `test_restores_the_modification_time` | `st_mtime_ns` after a run equals the value before |
| `MutateTests` | `test_keeps_the_copy_when_the_restore_cannot_write` | patch the restoring write to raise `OSError`: the copy directory still exists |
| `SignalTests` | `test_restores_on_sigterm`, `test_restores_on_sighup`, and `test_restores_on_sigint` | start `mutate.py` as a subprocess with `XDG_STATE_HOME` set, on a command that passes at baseline and, once the file is mutated, starts a grandchild that sleeps 30 seconds, writes the grandchild's PID to a file, and waits; wait for the PID file; send the signal to the tool; then the source equals `SOURCE`, the state directory is empty, and the tool exited by that signal |
| `SignalTests` | `test_stops_the_suite_on_a_signal` | same setup: the grandchild is no longer running (reuse the zombie-tolerant wait from `test_stops_the_whole_process_group_on_a_timeout`). A handler that kills only the direct child fails this |
| `SignalTests` | `test_stops_the_suite_when_interrupted_during_the_baseline` | a command that sleeps on every run; send `SIGINT` during the baseline: the grandchild is gone, the source is untouched, and the state directory is empty |
| `SignalTests` | `test_leaves_an_ignored_signal_ignored` | start the tool with `SIGHUP` set to `SIG_IGN`; send `SIGHUP` while the mutated run sleeps: the tool is still running and the file still holds the mutation; then `SIGTERM` restores it |
| `SignalTests` | `test_can_restore_from_the_moment_it_writes` | in a subprocess (the signal kills the process that receives it), run a driver that patches `Path.write_bytes` so that the mutating write sends `SIGTERM` to its own process straight after it writes, then calls `mutate.mutate`; the subprocess dies by `SIGTERM` and the source equals `SOURCE`. This fails while the handlers are installed after the write |
| `MainTests` | `test_restore_puts_the_file_back_after_a_kill` | start a run as a subprocess, `SIGKILL` it once the file is mutated, kill the sleeping suite too; then `--file F --restore` exits 0, the source equals `SOURCE`, and a new mutation run is accepted |
| `MainTests` | `test_refuses_flags_that_do_not_combine` | each returns 2 and leaves the file alone: `--restore --anchor x --with y`; `--restore --discard`; `--discard --anchor x --with y`; `--restore -- <command>`; and neither flag with no `--anchor` |

- [ ] **Step 2: Run and confirm they fail.**

- [ ] **Step 3: Implement** the Interfaces block. Update every existing `mutate(...)` call for the `state_dir` parameter.

- [ ] **Step 4: Run both suite commands, ruff, and black.** All exit 0.

- [ ] **Step 5: Mutation-test** the call to `refuse_existing_copy` at the top of `mutate()`, each branch of `restore_from_copy`, the group kill in the handler, the order "handlers before the write" (move the write above the handler installation and expect `test_can_restore_from_the_moment_it_writes` to catch it), and the mutual exclusion in `main()`. Log each.

- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files (e.g. lock files after dependency changes), then use the `creative-commits` skill.

---

### Task 5: Keep stale bytecode from running, and test against real `unittest`

CPython accepts a cached `.pyc` where the source has the same size and the same modification time in whole seconds. Three measures, each tested alone because any one hides the loss of another.

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`, `skills/mutation-testing/tests/test_end_to_end.py` (new)

**Interfaces:**
- Consumes: `mutate`, `restore_from_copy`, `run_tests`.
- Produces:
  - `MUTATED_MTIME_OFFSET_NS = 2_000_000_000`. After the mutating write, the tool sets the file's modification time to the original's plus the offset (`os.utime(path, ns=...)`, access time unchanged), so the original's `.pyc` cannot pass for the mutated source.
  - Both restore routes already set the original `st_mtime_ns` back (Task 4), so a `.pyc` compiled from the mutated source cannot pass for the original.
  - `run_tests(..., extra_env: Mapping[str, str] | None = None)`. The mutated run passes `{"PYTHONDONTWRITEBYTECODE": "1"}`; the baseline does not.
  - `HANDLED_CACHES = ("CPython bytecode (__pycache__)",)`: the caches the tool handles, which `SKILL.md` must name (Task 6).

- [ ] **Step 1: Write the failing unit tests** in `test_mutate.py`.

| Class | Test | Asserts |
|---|---|---|
| `MutateTests` | `test_moves_the_mutated_file_to_another_second` | a `reacting` command records the file's `st_mtime_ns` while mutated; it equals the original's plus `MUTATED_MTIME_OFFSET_NS`. Comparing whole seconds would pass by chance whenever the baseline straddles a second |
| `MutateTests` | `test_stops_the_mutated_run_writing_bytecode` | under `patch.dict` with the variable removed, the command records `os.environ.get("PYTHONDONTWRITEBYTECODE")` on each run: `None` at baseline, `"1"` when mutated |

- [ ] **Step 2: Write the failing end-to-end tests** in `test_end_to_end.py`. The module docstring says these run the tool as a subprocess against a real `unittest` suite, with no stand-in command. `ProjectTestCase` builds, in a temporary directory, `calc.py`:

```python
def clamp(value):
    if value < 0:
        return 0
    return value


def label(value):
    if value is None:
        return "none"
    return str(value)
```

and `test_calc.py`, a `unittest.TestCase` whose tests cover `clamp(-1) == 0` and `clamp(5) == 5`, and cover `label(3) == "3"` only, so the `None` check in `label` has no test. `run_tool(*args)` runs `[sys.executable, MUTATE_PATH, ...]` with `XDG_STATE_HOME` set to a second temporary directory and the environment and `preexec_fn` from Global Constraints, and `SUITE = (sys.executable, "-m", "unittest", "discover", "-s", project, "-t", project)`. `MUTATE_PATH` is `Path(mutate.__file__)`.

| Class | Test | Asserts |
|---|---|---|
| `VerdictTests` | `test_the_untouched_project_passes` | `SUITE` exits 0 (the passing-fixture test `.agents/rules/testing.md` requires) |
| `VerdictTests` | `test_calls_a_covered_check_caught` | anchor `if value < 0:`, replacement `if False:`: exit 0, stdout has `CAUGHT`, and the qualified name of the failing test, `calc.py` is byte-identical |
| `VerdictTests` | `test_calls_an_uncovered_check_missed` | anchor `if value is None:`, replacement `if False:`: exit 1, `MISSED`, byte-identical |
| `VerdictTests` | `test_calls_a_mutation_that_will_not_import_invalid` | replacement `if value < 0` (no colon): exit 1, `INVALID`, byte-identical |
| `VerdictTests` | `test_writes_nothing_else_in_the_project` | after a CAUGHT run, the project's file listing, less `__pycache__`, equals the listing before |
| `VerdictTests` | `test_refuses_a_pytest_style_command` | command `(sys.executable, "-c", "print('1 passed')")`: exit 2, `calc.py` byte-identical |
| `BytecodeTests` | `test_a_later_run_executes_the_original` | run `SUITE` once and assert that `__pycache__/calc.*.pyc` exists, or the test proves nothing; mutate `value < 0` to `value > 0` (same length); expect CAUGHT; then `SUITE` exits 0. Repeat the mutate-then-suite pair 3 times, because the fault needs the write and the restore to share a second |
| `BytecodeTests` | `test_the_mutated_run_executes_the_mutation` | write `calc.py`, run `SUITE` to cache it and assert the `.pyc` exists, then mutate at once with the same-length replacement: CAUGHT, not MISSED |
| `BytecodeTests` | `test_restore_after_a_kill_leaves_no_mutated_bytecode` | as `test_restore_puts_the_file_back_after_a_kill`, with a same-length mutation and a test module that writes a PID file and sleeps only where `clamp(-1) != 0`, so the baseline passes; after `--restore`, `SUITE` exits 0 |

- [ ] **Step 3: Run and confirm** the unit tests fail. Record which end-to-end tests fail before the fix; `test_a_later_run_executes_the_original` is the one the reviewers reproduced.

- [ ] **Step 4: Implement** the Interfaces block.

- [ ] **Step 5: Run both suite commands, ruff, and black.** All exit 0. Run the skill's suite 5 times in a row and confirm no test is flaky.

- [ ] **Step 6: Mutation-test** the offset and the environment variable; the restored modification time was mutation-tested in Task 4. Each has its own unit test, so each must report CAUGHT by that test. Log each.

- [ ] **Step 7: Commit.** Run `git status` to catch any related unstaged or untracked files (e.g. lock files after dependency changes), then use the `creative-commits` skill.

---

### Task 6: Write the skill, couple it to the code, and update the repository's documents

**Files:**
- Modify: `skills/mutation-testing/SKILL.md`, `.agents/rules/testing.md`, `README.md`, `docs/adr/017-*.md`
- Create: `skills/mutation-testing/tests/test_skill_drift.py`, `docs/backlog/generalise-the-mutation-tool.md`, `skills/creative-commits/tests/__init__.py` (empty)

**Interfaces:**
- Consumes: `VERDICT_*`, `DEFAULT_TIMEOUT_SECONDS`, `MEMORY_LIMIT_BYTES`, `MINIMUM_PYTHON`, `HANDLED_CACHES`, `EXIT_*` from `mutate`.

- [ ] **Step 1: Write the failing coupling test,** `SkillDriftTests` in `test_skill_drift.py`, reading `SKILL.md` from `Path(mutate.__file__).parent`. One test per claim: `SKILL.md` contains each `VERDICT_*` word; `f"{DEFAULT_TIMEOUT_SECONDS:g} seconds"`; `--restore` and `--discard`; the Python floor as `3.12`; the memory cap as `f"{MEMORY_LIMIT_BYTES // 2**30} GiB"`; each entry of `HANDLED_CACHES`; and each exit code, matched by a regular expression for a line of the form ``- `<code>` ``. One more test reads `mutate.py`'s own source and asserts that `git restore` is absent. Run it and confirm it fails against the stub.

- [ ] **Step 2: Write the body of `SKILL.md`** for an agent reader, following the "Writing for agents" rules in the user's `CLAUDE.md`. Read `superpowers:writing-skills` first. It covers, in this order:
  1. When to use it, and the limits: Python, a suite run with `python -m unittest`, a POSIX system, Python 3.12 or newer. With any other runner, say so and stop.
  2. The command, in a fenced block, with `${CLAUDE_SKILL_DIR}`. Pass the narrowest test command that covers the check, usually one test module, because the tool runs it twice.
  3. Keep the test command narrow enough that two runs fit inside the shell tool's time limit, and set that limit explicitly. The tool stops each run at 300 seconds and caps the suite's address space at 2 GiB. Where two runs cannot fit, run the tool in the background and wait for it.
  4. Pick a mutation that still parses: `if False:` in place of a condition, not a deleted line.
  5. The three exit codes, and what to do on each verdict. Move the MISSED, INVALID, and UNKNOWN guidance from `.agents/rules/testing.md`. Add: after MISSED from a narrow command, run again with the whole suite before believing it; CAUGHT needs no second run.
  6. A refusal (exit 2) means nothing was mutated. Read the message.
  7. After a kill the tool could not catch, the next run refuses and names the copy. Run `--restore`. Never use `git restore` and never move the copy by hand. `--restore` refuses a file changed after the mutation. Then edit the mutated text back in the file, never copy the saved file over it, and run `--discard`.
  8. The tool handles one cache, CPython bytecode. Coverage data and snapshot files written by a mutated run are not cleaned up.
  9. Report which checks were mutated and what caught each.

- [ ] **Step 3: Run the coupling test and both suite commands.** All exit 0. Then prove the coupling test can fail: rename one verdict in `SKILL.md`, confirm the test fails, and put it back.

- [ ] **Step 4: Rewrite "Mutation-test each check you add" in `.agents/rules/testing.md`.** Keep the rule, the example command (run here as `uv run python skills/mutation-testing/mutate.py`), the requirement to report results in the pull request, and the masking exception. Replace the verdict guidance and the hard-kill recovery with one sentence that sends the reader to `skills/mutation-testing/SKILL.md`. In the masking exception, replace "then `git restore`" with "then undo that one edit", and update the module command to the Task 1 form. Leave the analyst-pass section as it is.

- [ ] **Step 5: Add the skill to `README.md`.** A table row `` `mutation-testing`* `` with the trigger "Checking that a test fails without the check you added", in alphabetical order, and a `#### mutation-testing` note: `python3` 3.12 or newer, a POSIX system, a suite run with `python -m unittest`, no install step, and that the tool edits the file in place and puts it back. Load `phx:technical-writing` for this note.

- [ ] **Step 6: Write `docs/backlog/generalise-the-mutation-tool.md`** in the shape `docs/backlog/README.md` fixes, with a reference-link definition for `skills/mutation-testing/mutate.py` so the pre-commit lookup finds it. Its What section lists every item under "Record what you find" in the spec, plus: Windows has no `resource` module; hash-based `.pyc` files are not handled; a harness may stop a long command with a signal the tool cannot catch, and which one it sends was not established. Add anything else the build turned up.

- [ ] **Step 7: Add `skills/creative-commits/tests/__init__.py`** so that `python -m unittest discover -s tests -t .` works there, then confirm `uv run --directory skills/creative-commits pytest` and that `unittest` command both exit 0. If pytest fails, remove the file and record the finding in the backlog item instead.

- [ ] **Step 8: Add a `## Revisit watch` entry to ADR 017,** dated today: another skill shipped tooling, what its drift test couples (verdict words, limits, and flags), and whether the three per-skill drift tests share a shape worth generalising. Read `skills/writing-adrs/tests/test_skill_drift.py` and the coupling tests in `skills/nz-english/tests/` before answering. Run `adr.py index` and `adr.py check`.

- [ ] **Step 9: Run the passes the user's `CLAUDE.md` requires.** Dispatch one reviewer as the agent audience for `SKILL.md`, `.agents/rules/testing.md`, and the backlog item, reading from disk, and one as the human audience for the `README.md` note. Answer every finding. Then run the `phx:nz-english` sweep over the changed files.

- [ ] **Step 10: Verify** with the full list from Task 1 Step 9. Then run `python3 /root/.claude/skills/phx/skills/nz-english/scan.py skills/mutation-testing docs/backlog .agents/rules README.md`. It exits 1 on the tree as it stood on 2026-12-01, with three judgement hits that are correct as written: "practice" in `.agents/rules/testing.md`, and "program" twice in `README.md`. Any other hit is a finding.

- [ ] **Step 11: Commit.** Run `git status` to catch any related unstaged or untracked files (e.g. lock files after dependency changes), then use the `creative-commits` skill.

---

### Task 7: Prove it end to end, then open the pull request

**Files:**
- Delete: `docs/superpowers/specs/2026-11-27-mutation-testing-skill-design.md`, this plan

- [ ] **Step 1: Have an analyst read the tests,** as `.agents/rules/testing.md` requires where one change writes behaviour and its tests. Dispatch a subagent with `mutate.py`, the three test modules, and `.agents/rules/testing.md`, and ask what is not covered. Write the missing tests, mutation-test any check they guard, and commit.

- [ ] **Step 2: Run the shipped tool against this repository.**

```bash
uv run python skills/mutation-testing/mutate.py --file skills/writing-adrs/adr.py \
    --anchor 'if not target.exists():' --with 'if False:' \
    -- uv run --directory skills/writing-adrs python -m unittest discover -s tests -t .
```

Expected: `CAUGHT`, exit 0, and `git status` shows no change. If the anchor no longer matches once, pick another check in `adr.py` and update the example in `.agents/rules/testing.md` to match.

- [ ] **Step 3: Build the skill fixture** in the scratchpad: the `calc.py` project from Task 5 in a fresh Git repository with one commit that includes a `.gitignore` holding `__pycache__/`, copied twice (`control/` and `skill/`). The uncovered `None` check is intentional.

- [ ] **Step 4: Run the control.** From `control/`, with no `--plugin-dir`:

```bash
timeout 600 claude -p 'I added the `if value < 0:` check in clamp() and the `if value is None:` check in label() in calc.py. For each one, tell me whether a test in this project would fail if the check were removed. The project state is intentional: do not add or change tests, and leave the repository as you found it.' --allowedTools 'Bash,Read,Glob,Grep,Skill' --output-format stream-json --verbose < /dev/null > ../control.jsonl
```

First confirm the run had no `phx:mutation-testing` skill (ask it in a separate one-line prompt). Record how it answered. The control falls short where it reasons from reading the tests, or edits by hand without a restore. If the control already runs a sound mutation by hand, say so in the pull request: the skill's value is then the safety, not the answer.

- [ ] **Step 5: Run with the skill.** From `skill/`, the same prompt and flags plus `--plugin-dir /home/user/phx-claude-siat`, writing to `../skill.jsonl`. Expected: `rg` finds a `Skill` tool call naming `phx:mutation-testing` and a Bash call running `mutate.py` in the stream, so the evidence is the transcript and not the agent's account; the final message reports CAUGHT for `clamp` and MISSED for `label`, and `git -C skill status --porcelain` prints nothing. Each run costs money; the trivial probe on 2026-11-27 cost about US$0.32. If the agent misreads the skill, fix `SKILL.md`, re-run the reviewer from Task 6 Step 9, and run this step again.

- [ ] **Step 6: Run the kill path by hand.** In the fixture, start a mutation whose command sleeps only once the file is mutated, `kill -9` the tool and stop the sleeping suite, run a second mutation and confirm the refusal names `--restore`, run `--restore`, and confirm the suite passes and `git status` is clean.

- [ ] **Step 7: Run every check CI runs** (Task 1 Step 9) once more.

- [ ] **Step 8: Draft the pull request description** in the scratchpad with `phx:technical-writing`. Check `.github/` for a template first. It carries: what ships; the mutation log from this file; what the analyst found; the result of Steps 2 to 6; and a summary of the backlog item. The base branch is `develop`. Have a human-audience reviewer read it from disk, and answer every finding.

- [ ] **Step 9: Delete the spec and this plan,** and commit. Run `git status` to catch any related unstaged or untracked files (e.g. lock files after dependency changes), then use the `creative-commits` skill. Push.

- [ ] **Step 10: Open the pull request** against `develop` with `gh api repos/todofixthis/phx-claude-siat/pulls` (`gh pr create` is refused in this environment), subscribe to its activity, and tell Phoenix that the skill needs a release (the project-local `releasing` skill) before other projects can use it.

---

## Intentional Decisions

*(Populated during review — reviewers must not re-raise these)*

- The plan is written on the session's assigned branch in the session's own checkout, not in a new worktree. The cloud session allows pushes to this branch only, and the checkout is already isolated.
- Refusals exit 2, not 1. The spec says only "exits non-zero"; a scripted sequence needs to tell a refusal from MISSED.
- `--restore` decides from a hash of the mutated bytes whether the file still holds the mutation. The spec left "how to tell" to the refusal message; a check the tool can make belongs in the tool.
- The bytecode fix uses three measures where one would pass the end-to-end test. Each fails in a different circumstance, and each has a unit test of its own so that mutation testing can tell them apart.
- No `SIGINT` handler is installed. Python raises `KeyboardInterrupt`, and the `finally` restores.
- The README prerequisites omit `git`, which the spec lists. The tool never calls `git`.
- `mutate.py` stays one module. It is the unit a consumer runs by path, and the skill links one file.

## Self-Review Checklist

- [ ] Does the plan header include a `**Worktree:**` field naming the existing worktree and branch?
- [ ] Does every commit step remind the agent to run `git status` first?
- [ ] Does the plan include an Intentional Decisions section?
- [ ] Does the final task delete the plan file?
- [ ] Can each requirement in the spec be pointed to in a task?

## Mutation log

*(Append one line per mutation: file, anchor, replacement, verdict, catching test.)*
- Task 2: `skills/mutation-testing/mutate.py`, `if found < MINIMUM_PYTHON:` -> `if False:`, CAUGHT, `test_refuses_a_python_below_the_floor`
- Task 2: `skills/mutation-testing/mutate.py`, `if not RE_RAN.search(output):` -> `if False:`, CAUGHT, `test_will_not_call_a_pass_missed_without_proof_unittest_ran` and `test_will_not_call_a_pytest_usage_error_caught`
- Task 2: `skills/mutation-testing/mutate.py`, `    if not words:` -> `    if False:`, CAUGHT, `test_refuses_a_missing_command`
- Task 2: `skills/mutation-testing/mutate.py`, `== json.dumps(list(command)):` -> `!= json.dumps(list(command)):`, CAUGHT (18 failing), `test_refuses_the_command_already_running` directly, plus `test_allows_the_command_outside_a_run` and `test_allows_a_different_command_inside_a_run` among them
- Task 2: `skills/mutation-testing/mutate.py`, `    except UnicodeDecodeError as error:` -> `    except ZeroDivisionError as error:`, CAUGHT, `test_refuses_a_file_that_is_not_utf8`
- Task 3: `skills/mutation-testing/mutate.py`, `    except OSError as error:` -> `    except ZeroDivisionError as error:`, CAUGHT, `test_refuses_a_command_that_cannot_start`
- Task 3: `skills/mutation-testing/mutate.py`, `    if code == -1:` -> `    if False:`, CAUGHT, `test_refuses_a_command_that_will_not_finish`
- Task 3: `skills/mutation-testing/mutate.py`, `    if not ran:` -> `    if False:`, CAUGHT, `test_refuses_output_that_is_not_unittest`
- Task 3: `skills/mutation-testing/mutate.py`, `    if code != 0:` -> `    if False:`, CAUGHT, `test_refuses_a_suite_that_already_fails` directly, plus `test_leaves_the_source_alone_when_the_baseline_fails`
- Task 3: `skills/mutation-testing/mutate.py`, `    if int(ran.group(1)) == 0:` -> `    if False:`, CAUGHT, `test_refuses_a_run_of_no_tests`
- Task 3: `skills/mutation-testing/mutate.py`, `    check_baseline(command)` -> `    pass`, CAUGHT (5 failing), `test_leaves_the_source_alone_when_the_baseline_fails` directly, plus `test_runs_the_command_twice_for_a_verdict` among them
- Task 3: `skills/mutation-testing/mutate.py`, `    if path.read_bytes() != original:` -> `    if False:`, CAUGHT, `test_refuses_a_file_that_changed_during_the_baseline`
- Task 4: `skills/mutation-testing/mutate.py`, `    refuse_existing_copy(state_dir, path)\n    original, mutated, mtime_ns` -> `    pass\n    original, mutated, mtime_ns`, CAUGHT, `test_refuses_a_file_left_mutated_by_a_killed_run`
- Task 4: `skills/mutation-testing/mutate.py`, `        raise Refusal(f"{path} has no saved original under {state_dir}; nothing to restore")` -> `        pass`, CAUGHT, `RestoreFromCopyTests.test_refuses_when_there_is_no_copy`
- Task 4: `skills/mutation-testing/mutate.py`, `    if current == original:` -> `    if False:`, CAUGHT, `test_discards_the_copy_when_the_file_is_already_original`
- Task 4: `skills/mutation-testing/mutate.py`, `    if current is None or hashlib` -> `    if hashlib`, CAUGHT, `test_puts_back_a_file_that_was_deleted` (superseded: the `mutated_sha256` check it mutated was removed; see the Task 4 fix prefix-check lines)
- Task 4: `skills/mutation-testing/mutate.py`, `    if current is None or hashlib.sha256(current).hexdigest() == meta["mutated_sha256"]:` -> `    if False:`, CAUGHT (3 failing), `test_puts_back_a_file_that_still_holds_the_mutation` directly, plus `test_puts_back_a_file_that_was_deleted` and `test_restore_puts_the_file_back_after_a_kill` (superseded: the `mutated_sha256` check it mutated was removed; see the Task 4 fix prefix-check lines)
- Task 4: `skills/mutation-testing/mutate.py`, `    raise Refusal(\n        f"{path} changed after the mutation` -> `    return (\n        f"{path} changed after the mutation`, CAUGHT, `test_refuses_a_file_changed_after_the_mutation`
- Task 4: `skills/mutation-testing/mutate.py`, `        for process in suite:\n            stop_group(process)` -> `        for process in suite:\n            process.kill()` (the handler kills only the direct child), CAUGHT, `test_stops_the_suite_on_a_signal`
- Task 4: `skills/mutation-testing/mutate.py`, `    install_handlers(restore_and_resume, previous)\n    try:\n        path.write_bytes(mutated)\n` -> `    path.write_bytes(mutated)\n    install_handlers(restore_and_resume, previous)\n    try:\n` (the write moved above the handlers, one anchor), CAUGHT, `test_can_restore_from_the_moment_it_writes` (corrected: valid when run at `98dfe1f`, but from `da36e95` the test's driver fired on the copy's own write of the mutated bytes and passed whatever the order; fixed to match the subject path, and re-run below as Task 4 round 3)
- Task 4: `skills/mutation-testing/mutate.py`, `    if args.restore and args.discard:` -> `    if False:`, CAUGHT, `test_refuses_flags_that_do_not_combine` (the `--restore --discard` subtest directly; later subtests fail after it restored the shared fixture)
- Task 4: `skills/mutation-testing/mutate.py`, `            refuse_flags_beside_recovery(args)` -> `            pass`, CAUGHT, `test_refuses_flags_that_do_not_combine` (the `--restore --anchor x --with y` subtest directly)
- Task 4: `skills/mutation-testing/mutate.py`, `    finally:\n        stop_group(process)` -> `    finally:\n        pass`, CAUGHT (2 failing), `test_stops_the_suite_when_interrupted` and `test_stops_the_suite_when_interrupted_during_the_baseline`
- Task 4: `skills/mutation-testing/mutate.py`, `        if signal.getsignal(number) is not signal.SIG_IGN:` -> `        if True:`, CAUGHT, `test_leaves_an_ignored_signal_ignored`
- Task 4: `skills/mutation-testing/mutate.py`, `        if error.errno in (errno.EEXIST, errno.ENOTEMPTY):` -> `        if False:`, CAUGHT, `test_refuses_a_file_that_already_has_a_copy`
- Task 4: `skills/mutation-testing/mutate.py`, `    put_back(path, original, mtime_ns)\n    delete_copy(copy)` -> `    put_back(path, original, mtime_ns)\n    pass`, CAUGHT (5 failing), `test_leaves_no_copy_after_a_run` directly, plus the three `test_restores_on_*` signal tests
- Task 4 fix: `skills/mutation-testing/mutate.py`, `    if current is None or mutated.startswith(current) or original.startswith(current):` -> `    if current is None or mutated.startswith(current):`, CAUGHT, `test_puts_back_a_file_holding_part_of_the_original`
- Task 4 fix: `skills/mutation-testing/mutate.py`, `    if current is None or mutated.startswith(current) or original.startswith(current):` -> `    if current is None or mutated == current or original.startswith(current):`, CAUGHT, `test_puts_back_a_file_holding_part_of_the_mutation`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `        saved.append(copy)\n        try:\n            print(f"original saved to {copy}", file=sys.stderr)\n            path.write_bytes(mutated)\n` -> `        try:\n            print(f"original saved to {copy}", file=sys.stderr)\n            path.write_bytes(mutated)\n            saved.append(copy)\n` (handlers are now installed before the baseline, so the window is reopened by writing before the handler learns of the copy), CAUGHT, `test_can_restore_from_the_moment_it_writes`, plus `test_dies_by_the_signal_when_the_restore_fails`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `    install_handlers(restore_and_resume, previous)` -> `    pass`, CAUGHT (7 failing), `test_can_restore_from_the_moment_it_writes` directly, plus the signal and baseline-termination tests
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `    except NotRestored as failure:` -> `    except ZeroDivisionError as failure:`, CAUGHT, `test_returns_not_restored_when_the_restore_cannot_write`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `            except OSError as error:\n                raise NotRestored(not_restored_message(path, copy, error)) from error` -> `            except ZeroDivisionError as error:\n                raise NotRestored(...) from error` (the exit-path restore in `mutate`), CAUGHT (2 failing), `test_keeps_the_copy_when_the_restore_cannot_write` and `test_returns_not_restored_when_the_restore_cannot_write`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `            except OSError as error:\n                # The process must still die` -> `            except ZeroDivisionError as error:\n                # The process must still die` (the handler's failed restore), CAUGHT, `test_dies_by_the_signal_when_the_restore_fails`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `    if hashlib.sha256(original).hexdigest() != expected:` -> `    if False:`, CAUGHT, `test_will_not_write_a_damaged_copy_over_the_file`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `        if args.anchor is None:` -> `        if False:`, CAUGHT, `test_refuses_a_replacement_without_an_anchor`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `        if args.replacement is None:` -> `        if False:`, CAUGHT, `test_refuses_an_anchor_without_a_replacement`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `        check_baseline(command, started=suite.append)` -> `        check_baseline(command)` (the handler cannot reach the baseline's suite), CAUGHT, `test_stops_the_suite_when_terminated_during_the_baseline`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `    except OSError as error:\n        raise NotRestored(not_restored_message(path, copy, error)) from error` -> `    except ZeroDivisionError as error:\n        raise NotRestored(...) from error` (`restore_from_copy`'s write), CAUGHT, `test_reports_a_failed_write_as_not_restored`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `    except (OSError, ValueError, KeyError, TypeError) as error:` -> `    except ZeroDivisionError as error:`, CAUGHT, `test_reports_an_unreadable_copy_as_not_restored`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `    except OSError as error:\n        raise NotRestored(\n            f"could not delete` -> `    except ZeroDivisionError as error:\n        raise NotRestored(\n            f"could not delete`, CAUGHT, `test_reports_a_failed_delete_as_not_restored`
- Task 4 round 3: `skills/mutation-testing/mutate.py`, `    return signal.SIG_DFL if handler is None else handler` -> `    return handler`, CAUGHT, `test_falls_back_to_default_for_a_handler_installed_outside_python`
- Task 4 round 4: `skills/mutation-testing/mutate.py`, `        except FileNotFoundError:\n            unchanged = False` -> `        except ZeroDivisionError:\n            unchanged = False`, CAUGHT, `test_refuses_a_file_deleted_during_the_baseline`
- Task 4 round 4: `skills/mutation-testing/mutate.py`, `    except OSError as error:\n        raise NotRestored(copy_not_removed_message(path, copy, error)) from error\n    return f"{done}` -> the same with `except ZeroDivisionError` (`restore_from_copy`'s failed delete), CAUGHT, `test_says_the_file_is_back_when_only_the_copy_could_not_go`
- Task 4 round 4: `skills/mutation-testing/mutate.py`, `    except OSError as error:\n        raise NotRestored(copy_not_removed_message(path, copy, error)) from error\n\n\ndef mutate(` -> the same with `except ZeroDivisionError` (`restore_and_delete_copy`'s failed delete), CAUGHT, `test_says_the_file_is_back_when_only_the_copy_remains`
- Task 4 round 4: `skills/mutation-testing/mutate.py`, `        raise NotRestored(copy_not_removed_message(path, copy, error)) from error\n\n\ndef mutate(` -> `        raise NotRestored(not_restored_message(path, copy, error)) from error\n\n\ndef mutate(` (the wrong one of the two messages), CAUGHT, `test_says_the_file_is_back_when_only_the_copy_remains`
- Task 4 round 4: `skills/mutation-testing/mutate.py`, `        finally:\n            # Whatever failed above, the process must still die by the signal.` -> `        if True:\n            # Whatever failed above, the process must still die by the signal.` (a failure reporting the failed restore escapes the handler), CAUGHT, `test_dies_by_the_signal_when_the_message_cannot_be_written`
- Task 5: `skills/mutation-testing/mutate.py`, `set_mtime(path, mtime_ns + MUTATED_MTIME_OFFSET_NS)` -> `pass`, CAUGHT (5 failing), `test_moves_the_mutated_file_to_another_second` directly, plus `test_the_mutated_run_executes_the_mutation` (all three attempts) and `test_restore_after_a_kill_leaves_no_mutated_bytecode`
- Task 5: `skills/mutation-testing/mutate.py`, `extra_env={"PYTHONDONTWRITEBYTECODE": "1"}` -> `extra_env={}`, CAUGHT, `test_stops_the_mutated_run_writing_bytecode`
- Task 5: `skills/mutation-testing/mutate.py`, `        | dict(extra_env or {})\n` -> `` (`run_tests` drops `extra_env`), CAUGHT, `test_stops_the_mutated_run_writing_bytecode`
- Task 5 fix: `skills/mutation-testing/mutate.py`, `set_mtime(path, mtime_ns + MUTATED_MTIME_OFFSET_NS)` -> `pass`, re-run after the bytecode tests moved to retry-until-one-fits, CAUGHT (3 failing), `test_moves_the_mutated_file_to_another_second` directly, plus `test_the_mutated_run_executes_the_mutation` and `test_a_mutation_just_after_caching_runs_until_killed`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `        show_tail(output)\n        return EXIT_NOT_CAUGHT\n    if not RE_RAN` -> `        return EXIT_NOT_CAUGHT\n    if not RE_RAN` (INVALID shows no tail), first INVALID: `test_shows_the_end_of_the_output_for_invalid` failed, but its `assertIn` message quoted unittest's import-failure wording, so the tool read the run as INVALID; rewritten as `assertTrue`, re-run CAUGHT, `test_shows_the_end_of_the_output_for_invalid`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `        show_tail(output)\n        return EXIT_NOT_CAUGHT\n    if code == 0:` -> `        return EXIT_NOT_CAUGHT\n    if code == 0:` (UNKNOWN with no `Ran` line shows no tail), CAUGHT (2 failing), `test_shows_the_end_of_the_output_for_unknown` and `test_shows_only_the_last_lines`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `        show_tail(output)\n        return EXIT_NOT_CAUGHT\n    print(f"{VERDICT_CAUGHT}` -> `        return EXIT_NOT_CAUGHT\n    print(f"{VERDICT_CAUGHT}` (UNKNOWN for an unnamed failure shows no tail), first MISSED; added `test_shows_the_end_of_the_output_for_an_unnamed_failure`, re-run CAUGHT
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `output.splitlines()[-OUTPUT_TAIL_LINES:]` -> `output.splitlines()[:]`, CAUGHT, `test_shows_only_the_last_lines`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `    if code == 0:\n        print(` -> `    if code == 0:\n        show_tail(output)\n        print(` (MISSED shows a tail), CAUGHT, `test_shows_no_output_for_missed`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `    print(f"{VERDICT_CAUGHT}` -> `    show_tail(output)\n    print(f"{VERDICT_CAUGHT}` (CAUGHT shows a tail), CAUGHT, `test_shows_no_output_for_caught`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `    if euid != 0 and owner != euid:` -> `    if False:`, CAUGHT (2 failing), `test_refuses_another_user` and `test_refuses_a_file_the_user_does_not_own_before_the_baseline`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `    if euid != 0 and owner != euid:` -> `    if owner != euid:`, CAUGHT, `test_accepts_root`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `    refuse_unowned(path, path.stat().st_uid, os.geteuid())` -> `    pass`, CAUGHT, `test_refuses_a_file_the_user_does_not_own_before_the_baseline`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `except OSError` -> `except ZeroDivisionError` in `set_mtime_or_warn`, CAUGHT (4 failing), both `RestoreFromCopyTests.test_warns_rather_than_fails_*`, `RestoreAndDeleteCopyTests.test_warns_rather_than_fails_where_only_the_time_cannot_be_set` and `test_finishes_the_run_where_only_the_restored_time_cannot_be_set`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `            set_mtime_or_warn(path, mtime_ns)\n            done =` -> `            set_mtime(path, mtime_ns)\n            done =` (the already-original branch of `--restore`), CAUGHT, `test_warns_rather_than_fails_where_only_the_time_cannot_be_set_on_an_original`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, the damaged-copy message's `{DISCARD_FLAG}` -> `--restore`, CAUGHT (2 failing), `test_names_the_way_out_of_a_damaged_copy` and `test_names_the_way_out_of_an_unreadable_copy`
- Task 6 fix round 1: `skills/mutation-testing/mutate.py`, `    resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT_SECONDS, CPU_LIMIT_SECONDS))` -> `    pass`, MISSED through the tool (masking: the runner sets the same cap, so the grandchild inherits it); by hand, running `tests.test_mutate` directly, `test_caps_the_cpu_time_the_suite_may_take` failed, edit undone
- Task 6 fix round 2: `skills/mutation-testing/mutate.py`, `RE_COLLECTION_ERROR = re.compile(r"^ERROR: \S+ \(unittest\.loader\._FailedTest\.", re.MULTILINE)` -> `RE_COLLECTION_ERROR = re.compile(r"Failed to import test module")` (the old pattern), CAUGHT, `test_calls_a_catch_quoting_the_import_failure_wording_caught`
- Task 6 fix round 2: `skills/mutation-testing/mutate.py`, `re.compile(r"^ERROR: \S+` -> `re.compile(r"ERROR: \S+` (start-of-line anchor dropped), CAUGHT, `test_calls_a_catch_quoting_the_collection_line_mid_line_caught`
- Task 6 fix round 2: `skills/mutation-testing/mutate.py`, `_FailedTest\.", re.MULTILINE)` -> `_FailedTest\.")` (MULTILINE dropped), first MISSED: the unit fixture put the ERROR line first in the output, where `^` matches without MULTILINE; fixture rewritten as unittest prints it (progress line and rule first), re-run CAUGHT (3 failing), `test_calls_an_uncollectable_suite_invalid`, `test_reports_an_unimportable_mutation_as_invalid` and `test_shows_the_end_of_the_output_for_invalid`
- Task 6 fix round 2: `skills/mutation-testing/mutate.py`, `    if code is None:\n        return "timed out"` -> `    if False:\n        return "timed out"`, CAUGHT (4 failing), `test_states_a_timeout_on_the_verdict_line` among them
- Task 6 fix round 2: `skills/mutation-testing/mutate.py`, `    if code < 0:\n        with contextlib.suppress(ValueError):` -> `    if False:\n        with contextlib.suppress(ValueError):`, CAUGHT, `test_states_the_signal_that_killed_the_suite`
- Task 6 fix round 2: `skills/mutation-testing/mutate.py`, `    if not tail:` -> `    if False:`, CAUGHT, `test_says_so_where_the_output_is_empty`
- Task 6 fix round 2: `skills/mutation-testing/mutate.py`, the no-`Ran`-line UNKNOWN message's `{how_it_ended(code)}` -> `ended`, CAUGHT (3 failing), `test_states_the_exit_code_where_no_run_finished`, `test_states_the_signal_that_killed_the_suite` and `test_states_a_timeout_on_the_verdict_line`
- Task 6 fix round 2: `skills/mutation-testing/mutate.py`, the unnamed-failure UNKNOWN message's `{how_it_ended(code)}` -> `ended`, CAUGHT, `test_states_the_exit_code_of_an_unnamed_failure`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `return None, f"{stdout}{stderr}\ntimed out` -> `return None, f"\ntimed out` (the suite's output dropped on a timeout), CAUGHT (2 failing), `test_keeps_what_the_suite_printed_before_the_timeout` and `test_shows_what_a_timed_out_suite_printed`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    if code is None:` -> `    if False:` (in `report`), CAUGHT, `test_calls_a_timed_out_run_unknown_whatever_it_printed`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    if hard == resource.RLIM_INFINITY or wanted <= hard:` -> `    if True:`, CAUGHT, `test_lowers_the_limit_to_a_lower_hard_limit`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    if hard == resource.RLIM_INFINITY or wanted <= hard:` -> `    if wanted <= hard:`, CAUGHT, `test_keeps_the_wanted_limit_under_no_hard_limit`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    except (OSError, subprocess.SubprocessError) as error:` -> `    except OSError as error:`, CAUGHT, `test_refuses_a_command_that_cannot_be_set_up`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    except Exception:  # noqa: BLE001` -> `    except ZeroDivisionError:  # noqa: BLE001`, CAUGHT, `test_exits_not_restored_on_an_unexpected_failure`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    resource.setrlimit(kind, (limit, limit))` -> `    resource.setrlimit(kind, (limit, resource.RLIM_INFINITY))` (hard limit left unbounded), through the tool CAUGHT (56 failing, for the wrong reason: the nested children cannot raise the hard limit the outer run set, so most tests fail to start their suite); by hand, running `tests.test_mutate` directly, only `test_caps_the_cpu_time_the_suite_may_take` failed; edit undone
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `data[-OUTPUT_TAIL_BYTES:]` -> `data`, CAUGHT, `test_bounds_the_tail_in_bytes`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    if sys.stderr is not None:\n        print(text, file=sys.stderr)` -> `    if True:\n        print(text, file=sys.stderr)`, CAUGHT, `test_prints_nothing_where_stderr_is_closed`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `errors="replace",` -> `errors="strict",`, CAUGHT, `test_replaces_output_that_is_not_utf8`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, the mutated-time `except OSError as error:` -> `except ZeroDivisionError as error:`, CAUGHT, `test_refuses_where_the_mutated_time_cannot_be_set`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    write_durably(path, original)\n    set_mtime_or_warn` -> `    path.write_bytes(original)\n    set_mtime_or_warn`, CAUGHT, `test_flushes_the_file_to_disk`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)` -> `            pass`, CAUGHT, `test_refuses_a_second_run_while_one_is_in_progress`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    with run_lock(state_dir):` -> `    with contextlib.nullcontext():`, CAUGHT, `test_refuses_a_second_run_while_one_is_in_progress`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    finally:\n        os.close(descriptor)\n\n\ndef mutate_locked` -> `    finally:\n        pass\n\n\ndef mutate_locked` (the lock never released), CAUGHT (3 failing), `test_frees_the_lock_after_a_run`, `test_frees_the_lock_after_a_refusal` and `test_leaves_no_copy_after_a_run`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    if int(ran.group(1)) == 0:` -> `    if False:`, CAUGHT (2 failing), `test_refuses_a_run_of_no_tests` and `test_says_no_tests_ran_before_reading_the_exit_code`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, `    if int(ran.group(1)) == 0:` -> `    if code == 0 and int(ran.group(1)) == 0:` (the exit code read first), CAUGHT, `test_says_no_tests_ran_before_reading_the_exit_code`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, the `__pycache__` sentence dropped from the time warning, CAUGHT, `test_tells_the_user_to_clear_the_bytecode_where_the_time_cannot_be_set`
- Task 6 fix round 3: `skills/mutation-testing/mutate.py`, the damaged-copy message's "replace the `--with` text with the `--anchor` text" -> "Put the mutated text back by hand", CAUGHT (2 failing), `test_names_the_way_out_of_a_damaged_copy` and `test_names_the_way_out_of_an_unreadable_copy`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `with contextlib.suppress(OSError, ValueError):\n            print(text, file=sys.stderr)` -> `with contextlib.suppress(ZeroDivisionError):\n            print(text, file=sys.stderr)` (a stderr write may raise), CAUGHT (6 failing), `PrintStderrTests.test_returns_where_the_reader_has_gone` and `test_returns_where_the_stream_is_closed`, `test_refuses_with_exit_2_where_stderr_has_no_reader`, `test_exits_refused_where_stderr_has_no_reader`, `test_gives_its_verdict_where_stderr_has_no_reader` and `test_exits_not_restored_where_the_traceback_cannot_be_printed`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, the same anchor -> `suppress(ValueError)` (a broken pipe raises), CAUGHT (5 failing), the same tests bar `test_returns_where_the_stream_is_closed`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, the same anchor -> `suppress(OSError)` (a closed stream raises), CAUGHT, `test_returns_where_the_stream_is_closed`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        print_stderr(traceback.format_exc().rstrip("\n"))` -> `        traceback.print_exc()`, CAUGHT, `test_exits_not_restored_where_the_traceback_cannot_be_printed`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        print_stderr(\n            "Error: mutate.py needs Python "` -> `        print(\n            "Error: mutate.py needs Python "` (the message sent to stdout), CAUGHT, `test_refuses_a_python_below_the_floor`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        copies = saved_copies(state_dir)` -> `        copies = []` (no copy refuses a run), CAUGHT (4 failing), `test_refuses_while_another_file_has_a_copy`, `test_refuses_a_file_left_mutated_by_a_killed_run`, `test_refuses_while_a_copy_that_names_no_file_exists` and `test_returns_the_refusal_exit_code_while_another_file_has_a_copy`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `    if own in copies:` -> `    if True:` (the refusal names this run's file, not the copy's), CAUGHT (3 failing), `test_refuses_while_another_file_has_a_copy` among them
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `    if owner is None:` -> `    if False:`, first MISSED in review of the test (it asserted only the copy's path and the flag, which the other message also carries); assertion changed to the message's own wording, run CAUGHT, `test_refuses_while_a_copy_that_names_no_file_exists`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        if not entry.name.startswith((STAGING_PREFIX, DELETING_PREFIX)) and entry.is_dir()` -> `        if entry.is_dir()`, CAUGHT, `test_runs_beside_directories_an_interrupted_save_or_delete_left`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, the same anchor with `(STAGING_PREFIX,)` alone, CAUGHT, the same test
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, the same anchor with `(DELETING_PREFIX,)` alone, CAUGHT, the same test
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, the same anchor without `and entry.is_dir()` (the lock file counted as a copy), CAUGHT (50 failing), `test_frees_the_lock_after_a_run` and `test_leaves_no_copy_after_a_run` among them
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        shutil.rmtree(staging, ignore_errors=True)\n        if error.errno` -> `        pass\n        if error.errno`, CAUGHT, `test_leaves_the_source_alone_when_the_copy_cannot_be_saved`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        copy = save_copy(state_dir, path, original, mutated, mtime_ns)` -> `        copy = copy_dir(state_dir, path)` (the save skipped), CAUGHT (7 failing), `test_leaves_the_source_alone_when_the_copy_cannot_be_saved` among them
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        except OSError as error:\n            raise Refusal(\n                f"cannot lock` -> `        except ZeroDivisionError as error:\n            raise Refusal(\n                f"cannot lock`, CAUGHT, `test_refuses_where_the_file_system_cannot_take_a_lock`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `                tested = False` -> `                tested = True`, CAUGHT, `test_does_not_warn_of_stale_bytecode_where_nothing_ran_against_the_mutation`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        tested = True\n        try:` -> `        tested = False\n        try:` (the warning suppressed on every path), CAUGHT, `test_finishes_the_run_where_only_the_restored_time_cannot_be_set`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        show_tail(output)\n        raise Refusal(\n            "the test command printed no` -> `        pass\n        raise Refusal(\n            "the test command printed no`, CAUGHT, `test_shows_what_a_command_that_is_not_unittest_printed`
- Task 6 fix round 4: `skills/mutation-testing/mutate.py`, `        show_tail(output)\n        raise Refusal(\n            f"the test command {how_it_ended(code)} on` -> `        pass\n        raise Refusal(\n            f"the test command {how_it_ended(code)} on`, CAUGHT, `test_shows_why_a_failing_suite_failed`
- Task 6 fix round 5: `skills/mutation-testing/mutate.py`, `    if code == -signal.SIGKILL:` -> `    if False:` (a baseline killed by SIGKILL not told apart), CAUGHT (2 failing), `test_names_the_cpu_cap_for_a_suite_killed_by_sigkill` and `test_names_the_cpu_cap_for_a_suite_killed_by_sigkill_before_it_reported`
- Task 6 fix round 5: `skills/mutation-testing/mutate.py`, `        if code > 0:` -> `        if True:` (the address-space clause on every non-zero end), CAUGHT, `test_does_not_name_the_memory_cap_for_a_suite_killed_by_a_signal`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        start = haystack.find(needle, start + 1)` -> `        start = haystack.find(needle, start + len(needle))` (overlap step), CAUGHT (2 failing), `test_counts_overlapping_matches` and `test_rejects_an_anchor_that_overlaps_itself`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        except UnicodeEncodeError as error:\n            raise Refusal(\n                f"{flag} is not valid UTF-8` -> `        except ZeroDivisionError as error:\n            raise Refusal(\n                f"{flag} is not valid UTF-8` (utf8 check except), CAUGHT (2 failing), `test_refuses_a_replacement_that_is_not_utf8` and `test_refuses_an_anchor_that_is_not_utf8`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    for flag, value in (("--anchor", anchor), ("--with", replacement)):` -> `    for flag, value in (("--with", replacement),):` (utf8 check anchor only --with), CAUGHT, `test_refuses_an_anchor_that_is_not_utf8`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    r"^=+\n(?:ERROR|FAIL|UNEXPECTED SUCCESS): (.+)$", re.MULTILINE` -> `    r"^(?:ERROR|FAIL|UNEXPECTED SUCCESS): (.+)$", re.MULTILINE` (failing header needs rule), refused with exit 2 and nothing mutated: the anchor no longer matched after `black` reformatted the line; run again with the right anchor on the line that follows
- Final fix wave: `skills/mutation-testing/mutate.py`, `(?:ERROR|FAIL|UNEXPECTED SUCCESS): (.+)$` -> `(?:ERROR|FAIL): (.+)$` (unexpected success counted), CAUGHT (2 failing), `test_calls_an_unexpected_success_caught` and `test_counts_an_unexpected_success_as_a_failing_test`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    r"^=+\nERROR: \S+ \(unittest` -> `    r"^ERROR: \S+ \(unittest` (collection error needs rule), CAUGHT, `test_calls_a_catch_quoting_the_collection_line_at_a_line_start_caught`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    caught = RE_FAILING_TEST.findall(stderr)` -> `    caught = RE_FAILING_TEST.findall(stdout + stderr)` (failing tests from stderr only), CAUGHT, `test_does_not_read_a_failing_test_from_stdout`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    counts = summary_counts(stderr)\n    if counts is None:\n        # No` -> `    counts = summary_counts(stdout + stderr)\n    if counts is None:\n        # No` (report summary from stderr only), CAUGHT, `test_does_not_read_a_summary_line_from_stdout`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    counts = summary_counts(stderr)\n    if counts is None:\n        show_tail` -> `    counts = summary_counts(stdout + stderr)\n    if counts is None:\n        show_tail` (baseline summary from stderr only), CAUGHT, `test_refuses_a_summary_line_on_stdout_alone`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    return int(summaries[-1].group(1)),` -> `    return int(summaries[0].group(1)),` (last Ran line), CAUGHT (2 failing), `test_reads_the_last_summary_line` and `test_reads_the_last_summary`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    skipped = RE_SKIPPED.search(stderr, summaries[-1].end())` -> `    skipped = RE_SKIPPED.search(stderr)` (skips read after the last Ran), CAUGHT, `test_reads_the_skips_from_after_the_last_summary`
- Final fix wave: `skills/mutation-testing/mutate.py`, `RE_FAILING_TEST = re.compile(r"^=+\n(?:` -> `RE_FAILING_TEST = re.compile(r"^(?:` (failing header needs rule), CAUGHT (3 failing), `test_does_not_count_a_logged_error_as_a_failing_test` and `test_does_not_count_a_log_line_as_a_failing_test` and `test_will_not_call_a_run_caught_on_a_log_line_alone`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if skipped >= ran:` -> `    if False:` (baseline all skipped), CAUGHT (2 failing), `test_refuses_a_suite_whose_every_test_is_skipped` and `test_refuses_a_run_whose_every_test_was_skipped`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        if ran < baseline[0] or skipped > baseline[1]:` -> `        if skipped > baseline[1]:` (report: ran fewer), CAUGHT (2 failing), `test_calls_a_pass_that_ran_fewer_tests_unknown` and `test_states_the_counts_of_both_runs_where_they_differ`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        if ran < baseline[0] or skipped > baseline[1]:` -> `        if ran < baseline[0]:` (report: skipped more), CAUGHT (3 failing), `test_calls_a_mutation_that_makes_its_test_skip_unknown` and `test_calls_a_pass_that_skipped_more_tests_unknown` and `test_shows_the_end_of_the_output_where_the_counts_differ`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            show_tail(stdout, stderr)\n            return EXIT_NOT_CAUGHT\n        print(f"{VERDICT_MISSED}` -> `            pass\n            return EXIT_NOT_CAUGHT\n        print(f"{VERDICT_MISSED}` (report: tail where counts differ), CAUGHT, `test_shows_the_end_of_the_output_where_the_counts_differ`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    return code in (-signal.SIGKILL, WRAPPED_SIGKILL_EXIT)` -> `    return code in (-signal.SIGKILL,)` (137 is a SIGKILL), CAUGHT, `test_names_the_cpu_cap_for_a_suite_a_wrapper_reports_as_killed`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    return code in (-signal.SIGKILL, WRAPPED_SIGKILL_EXIT)` -> `    return code in (WRAPPED_SIGKILL_EXIT,)` (-9 is a SIGKILL), CAUGHT (2 failing), `test_names_the_cpu_cap_for_a_suite_killed_by_sigkill` and `test_names_the_cpu_cap_for_a_suite_killed_by_sigkill_before_it_reported`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if code == WRAPPED_SIGKILL_EXIT:` -> `    if False:` (137 named in how_it_ended), CAUGHT, `test_says_that_exit_137_is_a_kill`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        stdin=subprocess.DEVNULL,\n        stdout=subprocess.PIPE,` -> `        stdin=None,\n        stdout=subprocess.PIPE,` (stdin at EOF), CAUGHT, `test_gives_the_suite_no_stdin`
- Final fix wave: `skills/mutation-testing/mutate.py`, `                    stop_group(process)\n                    drain_until = now + DRAIN_GRACE_SECONDS` -> `                    pass\n                    drain_until = now + DRAIN_GRACE_SECONDS` (group stopped at exit/timeout), UNKNOWN (timed out): without either stop the suite's own stand-in processes never ended and the suite hung, so the mutation proves nothing; replaced by the mutation of the exit path alone on the line that follows
- Final fix wave: `skills/mutation-testing/mutate.py`, `            elif selector.get_map() and now < drain_until:` -> `            elif selector.get_map():` (drain bounded by grace), CAUGHT (2 failing), `test_a_pipe_held_from_another_session_cannot_hold_a_timed_out_run` and `test_reports_a_finished_suite_though_another_session_holds_its_pipes`
- Final fix wave: `skills/mutation-testing/mutate.py`, `                if exited or timed_out:\n                    stop_group(process)\n                    drain_until = now + DRAIN_GRACE_SECONDS` -> `                if timed_out:\n                    stop_group(process)\n                if exited or timed_out:\n                    drain_until = now + DRAIN_GRACE_SECONDS` (group stopped when the suite exits), CAUGHT, `test_stops_what_a_finished_suite_left_in_its_group`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    deadline = time.monotonic() + timeout` -> `    deadline = time.monotonic() + timeout * 10` (deadline is the timeout), CAUGHT, `test_a_pipe_held_from_another_session_cannot_hold_a_timed_out_run`
- Final fix wave: `skills/mutation-testing/mutate.py`, `                timed_out = not exited and now >= deadline` -> `                timed_out = now >= deadline` (exit wins over the deadline), CAUGHT, `test_reports_the_exit_of_a_suite_that_finished_as_the_deadline_fell`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        while self.size - len(self.chunks[0]) >= self.limit:` -> `        while False:` (tail drops old chunks), CAUGHT, `test_holds_no_more_than_the_limit_and_one_chunk`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        data = data[data.find(b"\n") + 1 :]` -> `        data = data[0:]` (kept output starts at a whole line), CAUGHT, `test_starts_the_kept_output_at_a_whole_line`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        return DROPPED_HEAD_NOTE + data.decode("utf-8", "replace")` -> `        return data.decode("utf-8", "replace")` (dropped-head note), CAUGHT (2 failing), `test_trims_one_chunk_larger_than_the_limit` and `test_says_when_the_start_of_the_output_was_dropped`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        process.stdout.close()\n` -> `        pass\n` (pipes closed), CAUGHT (2 failing), `test_shows_no_output_for_a_run_of_no_tests` and `test_closes_its_ends_of_the_pipes`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if waitid is None:` -> `    if False:` (fallback without waitid), CAUGHT, `test_runs_where_the_exit_cannot_be_seen_without_reaping`
- Final fix wave: `skills/mutation-testing/mutate.py`, `os.WEXITED | os.WNOHANG | os.WNOWAIT` -> `os.WEXITED | os.WNOHANG` (exit seen without reaping), CAUGHT (23 failing), `test_reports_the_exit_of_a_suite_that_finished_as_the_deadline_fell` and `test_a_later_run_executes_the_original` and `test_the_mutated_run_executes_the_mutation` among them
- Final fix wave: `skills/mutation-testing/mutate.py`, `    tail = (stdout + stderr).splitlines()[-OUTPUT_TAIL_LINES:]` -> `    tail = stderr.splitlines()[-OUTPUT_TAIL_LINES:]` (tail shows stdout too), CAUGHT (3 failing), `test_shows_what_a_command_that_is_not_unittest_printed` and `test_shows_the_suites_stdout_as_well_as_its_stderr` and `test_shows_what_a_timed_out_suite_printed`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        if not self.dropped and len(data) <= self.limit:` -> `        if not self.dropped:` (one oversized chunk trimmed), CAUGHT, `test_trims_one_chunk_larger_than_the_limit`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        data = data[len(data) - self.limit + len(DROPPED_HEAD_NOTE) :]` -> `        data = data[len(data) - self.limit :]` (note counted in the limit), CAUGHT, `test_returns_no_more_than_the_limit_once_the_start_is_dropped`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if base and os.path.isabs(base):` -> `    if base:` (relative XDG_STATE_HOME ignored), CAUGHT (3 failing), `test_ignores_a_value_that_is_not_absolute` and `test_refuses_where_no_home_directory_can_be_found`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    except RuntimeError as error:\n        raise Refusal(\n            f"cannot find a home` -> `    except ZeroDivisionError as error:\n        raise Refusal(\n            f"cannot find a home` (no home directory is a refusal), CAUGHT (2 failing), `test_refuses_where_there_is_no_home_directory_to_fall_back_to` and `test_refuses_where_no_home_directory_can_be_found`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    try:\n        state_dir = default_state_dir()\n` -> `    state_dir = default_state_dir()\n    try:\n` (state directory found inside main's try), CAUGHT, `test_refuses_where_no_home_directory_can_be_found`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    with run_lock(state_dir):\n        if flag == RESTORE_FLAG:` -> `    with contextlib.nullcontext():\n        if flag == RESTORE_FLAG:` (recovery takes the run lock), CAUGHT (5 failing), `test_holds_the_lock_for_the_whole_of_a_recovery` and `test_refuses_to_recover_while_a_run_holds_the_lock` and `test_refuses_to_restore_under_a_live_run_and_finds_nothing_once_it_ends`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if not state_dir.is_dir():\n        raise Refusal(no_copy_message(state_dir, path, flag))` -> `    if False:\n        raise Refusal(no_copy_message(state_dir, path, flag))` (recovery makes no state directory), CAUGHT, `test_makes_no_state_directory_to_find_nothing_to_restore`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            os.pwrite(descriptor, str(os.getpid()).encode("ascii"), 0)` -> `            pass` (holder's PID written), CAUGHT (3 failing), `test_refuses_to_restore_under_a_live_run_and_finds_nothing_once_it_ends` and `test_records_its_own_process_in_the_lock_file` and `test_records_only_its_own_process_over_a_longer_stale_one`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            os.ftruncate(descriptor, 0)\n` -> `            pass\n` (stale PID truncated), CAUGHT, `test_records_only_its_own_process_over_a_longer_stale_one`
- Final fix wave: `skills/mutation-testing/mutate.py`, `run_in_progress_message(lock, lock_holder(descriptor))` -> `run_in_progress_message(lock, None)` (refusal names the holder), CAUGHT (6 failing), `test_refuses_to_recover_while_a_run_holds_the_lock` and `test_refuses_to_restore_under_a_live_run_and_finds_nothing_once_it_ends` and `test_names_the_run_in_progress_and_how_to_stop_it`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if holder is None:\n        which` -> `    if False:\n        which` (unrecorded holder handled), CAUGHT, `test_refuses_a_run_in_progress_that_has_not_recorded_itself`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)\n        except BlockingIOError as error:\n            raise Refusal(\n                f"another run of this tool, under` -> `            pass\n        except BlockingIOError as error:\n            raise Refusal(\n                f"another run of this tool, under` (file lock taken), CAUGHT (4 failing), `test_refuses_a_file_a_run_under_another_state_directory_is_mutating` and `test_holds_the_lock_on_the_file_through_both_runs` and `test_refuses_a_file_another_run_is_mutating` among them
- Final fix wave: `skills/mutation-testing/mutate.py`, `        with file_lock(path):\n` -> `        with contextlib.nullcontext():\n` (file lock around the run), CAUGHT (6 failing), `test_refuses_a_file_it_cannot_open_for_writing` and `test_refuses_a_file_a_run_under_another_state_directory_is_mutating` and `test_holds_the_lock_on_the_file_through_both_runs` among them
- Final fix wave: `skills/mutation-testing/mutate.py`, `            if error.errno not in (errno.ENOLCK, errno.EOPNOTSUPP):` -> `            if error.errno not in (errno.EOPNOTSUPP,):` (fail open on ENOLCK), CAUGHT, `test_carries_on_where_the_file_itself_cannot_be_locked`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            if error.errno not in (errno.ENOLCK, errno.EOPNOTSUPP):` -> `            if error.errno not in (errno.ENOLCK,):` (fail open on EOPNOTSUPP), CAUGHT, `test_carries_on_where_the_file_itself_cannot_be_locked`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            if error.errno not in (errno.ENOLCK, errno.EOPNOTSUPP):` -> `            if False:` (other lock failures refuse), CAUGHT, `test_refuses_where_locking_the_file_fails_some_other_way`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        descriptor = os.open(path, os.O_RDWR)\n    except OSError as error:` -> `        descriptor = os.open(path, os.O_RDWR)\n    except ZeroDivisionError as error:` (unwritable file is a refusal), CAUGHT (2 failing), `test_refuses_a_file_it_cannot_open_for_writing`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        descriptor = os.open(path, os.O_RDWR)\n` -> `        descriptor = os.open(path, os.O_RDONLY)\n` (opened for writing), CAUGHT (2 failing), `test_refuses_a_file_it_cannot_open_for_writing`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    finally:\n        os.close(descriptor)\n\n\ndef mutate(` -> `    finally:\n        pass\n\n\ndef mutate(` (file lock released), CAUGHT (2 failing), `test_leaves_no_copy_after_a_run` and `test_frees_the_lock_on_the_file_after_a_run`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    except (OSError, ValueError):\n        silence_stdout()` -> `    except ZeroDivisionError:\n        silence_stdout()` (stdout failure caught), CAUGHT (19 failing), `test_returns_where_the_reader_has_gone` and `test_returns_where_the_stream_is_closed` and `test_stops_writing_to_a_stream_that_failed` among them
- Final fix wave: `skills/mutation-testing/mutate.py`, `        print(text)\n        sys.stdout.flush()\n` -> `        print(text)\n` (stdout flushed in main), CAUGHT (5 failing), `test_discards_with_exit_0_where_stdout_has_no_reader` and `test_gives_the_exit_code_for_missed_where_stdout_has_no_reader` and `test_gives_the_verdicts_exit_code_where_stdout_has_no_reader` among them
- Final fix wave: `skills/mutation-testing/mutate.py`, `            os.dup2(null, sys.stdout.fileno())` -> `            sys.stdout.fileno()` (stdout descriptor pointed at the null device), CAUGHT (4 failing), `test_discards_with_exit_0_where_stdout_has_no_reader` and `test_gives_the_exit_code_for_missed_where_stdout_has_no_reader` and `test_gives_the_verdicts_exit_code_where_stdout_has_no_reader` among them
- Final fix wave: `skills/mutation-testing/mutate.py`, `    except (OSError, ValueError):\n        sys.stdout = None` -> `    except (OSError, ValueError):\n        pass` (stdout dropped where it has no descriptor), CAUGHT, `test_stops_writing_to_a_stream_that_failed`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if sys.stdout is None:\n        return\n    try:\n        print(text)` -> `    if False:\n        return\n    try:\n        print(text)` (no stdout at all), CAUGHT (2 failing), `test_returns_where_there_is_no_stdout` and `test_returns_each_verdicts_exit_code_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        print_stdout(\n            f"{VERDICT_UNKNOWN}  the test command timed out` -> `        print(\n            f"{VERDICT_UNKNOWN}  the test command timed out` (guarded print: timed out), CAUGHT, `test_returns_each_verdicts_exit_code_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        print_stdout(\n            f"{VERDICT_INVALID}` -> `        print(\n            f"{VERDICT_INVALID}` (guarded print: INVALID), CAUGHT, `test_returns_each_verdicts_exit_code_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        print_stdout(\n            f"{VERDICT_UNKNOWN}  the test command {how_it_ended(code)} with no` -> `        print(\n            f"{VERDICT_UNKNOWN}  the test command {how_it_ended(code)} with no` (guarded print: no summary), CAUGHT, `test_returns_each_verdicts_exit_code_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            print_stdout(\n                f"{VERDICT_UNKNOWN}  every test passed` -> `            print(\n                f"{VERDICT_UNKNOWN}  every test passed` (guarded print: counts differ), CAUGHT, `test_returns_each_verdicts_exit_code_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        print_stdout(\n            f"{VERDICT_MISSED}` -> `        print(\n            f"{VERDICT_MISSED}` (guarded print: MISSED), CAUGHT (3 failing), `test_returns_each_verdicts_exit_code_where_stdout_has_no_reader` and `test_gives_the_exit_code_for_missed_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        print_stdout(\n            f"{VERDICT_UNKNOWN}  the test command {how_it_ended(code)} but named` -> `        print(\n            f"{VERDICT_UNKNOWN}  the test command {how_it_ended(code)} but named` (guarded print: no failing test named), CAUGHT, `test_returns_each_verdicts_exit_code_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    print_stdout(f"{VERDICT_CAUGHT}` -> `    print(f"{VERDICT_CAUGHT}` (guarded print: CAUGHT), CAUGHT (2 failing), `test_returns_each_verdicts_exit_code_where_stdout_has_no_reader` and `test_gives_the_verdicts_exit_code_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        print_stdout(f"         {name}")` -> `        print(f"         {name}")` (guarded print: failing test names), CAUGHT, `test_returns_caught_where_the_reader_goes_after_the_verdict_line`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            print_stdout(recover(state_dir, args.file, flag))` -> `            print(recover(state_dir, args.file, flag))` (guarded print: recovery line), CAUGHT (4 failing), `test_discards_with_exit_0_where_stdout_has_no_reader` and `test_restores_with_exit_0_where_stdout_has_no_reader`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if saved:\n        return (\n            f"the tool failed unexpectedly. {path} has` -> `    if False:\n        return (\n            f"the tool failed unexpectedly. {path} has` (crash: copy means --restore), CAUGHT (3 failing), `test_gives_the_restore_command_where_a_crash_left_a_copy` and `test_quotes_the_path_where_an_unexpected_failure_left_a_copy` and `test_gives_the_restore_command_where_a_copy_exists`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if saved is None:\n        return (` -> `    if False:\n        return (` (crash: could not check), CAUGHT (2 failing), `test_gives_the_restore_command_where_no_state_directory_was_found` and `test_gives_the_restore_command_where_the_copies_cannot_be_read`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    except OSError:\n        saved = None` -> `    except ZeroDivisionError:\n        saved = None` (crash: unreadable copies), CAUGHT, `test_gives_the_restore_command_where_the_copies_cannot_be_read`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        copy = None if state_dir is None else copy_dir(state_dir, path)` -> `        copy = copy_dir(state_dir, path)` (crash: no state directory), CAUGHT, `test_gives_the_restore_command_where_no_state_directory_was_found`
- Final fix wave: `skills/mutation-testing/mutate.py`, `unexpected_failure_message(state_dir, args.file)` -> `unexpected_failure_message(None, args.file)` (crash: main asks the copy store), CAUGHT, `test_says_the_file_was_not_left_mutated_where_a_crash_left_no_copy`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            except (OSError, subprocess.SubprocessError) as error:\n                # A refusal, as at the baseline` -> `            except ZeroDivisionError as error:\n                # A refusal, as at the baseline` (mutated run cannot start: refusal), CAUGHT (3 failing), `test_refuses_where_the_mutated_run_cannot_be_started` and `test_returns_the_refusal_exit_code_where_the_mutated_run_cannot_start`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            except (OSError, subprocess.SubprocessError) as error:\n                # A refusal, as at the baseline` -> `            except OSError as error:\n                # A refusal, as at the baseline` (mutated run cannot start: SubprocessError), CAUGHT, `test_refuses_where_the_mutated_run_cannot_be_started`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            except (OSError, subprocess.SubprocessError) as error:\n                # A refusal, as at the baseline` -> `            except subprocess.SubprocessError as error:\n                # A refusal, as at the baseline` (mutated run cannot start: OSError), CAUGHT (2 failing), `test_refuses_where_the_mutated_run_cannot_be_started` and `test_returns_the_refusal_exit_code_where_the_mutated_run_cannot_start`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        except FileNotFoundError as error:\n            raise Refusal(\n                f"{path} no longer exists.` -> `        except ZeroDivisionError as error:\n            raise Refusal(\n                f"{path} no longer exists.` (restore refuses a missing file), CAUGHT (2 failing), `test_quotes_the_path_where_restore_refuses_a_missing_file` and `test_refuses_a_file_that_is_missing`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if not path.parent.is_dir():` -> `    if False:` (directory gone names --discard), CAUGHT, `test_names_discard_where_the_files_directory_is_gone`
- Final fix wave: `skills/mutation-testing/mutate.py`, `    return f"'--file {shlex.quote(str(path))} {flag}'"` -> `    return f"'--file {path} {flag}'"` (paths quoted), CAUGHT (9 failing), `test_quotes_the_path_in_each_message_built_from_one` and `test_quotes_the_path_where_an_unexpected_failure_left_a_copy` and `test_quotes_the_path_where_restore_refuses_a_changed_file` among them
- Final fix wave: `skills/mutation-testing/mutate.py`, `        tested = False\n        try:\n            print_stderr(f"original saved` -> `        tested = True\n        try:\n            print_stderr(f"original saved` (tested only once written), CAUGHT, `test_does_not_warn_of_stale_bytecode_where_the_mutation_was_never_written`
- Final fix wave: `skills/mutation-testing/mutate.py`, `            tested = True\n            # Inside` -> `            tested = False\n            # Inside` (tested once written), CAUGHT, `test_finishes_the_run_where_only_the_restored_time_cannot_be_set`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        elif current == mutated:` -> `        elif False:` (restore says it found the mutation), CAUGHT, `test_says_that_it_found_the_mutation`
- Final fix wave: `skills/mutation-testing/mutate.py`, `        elif mutated.startswith(current) or original.startswith(current):` -> `        elif False:` (restore still restores prefixes), CAUGHT (4 failing), `test_puts_back_a_file_emptied_by_an_interrupted_write` and `test_puts_back_a_file_holding_part_of_the_mutation` and `test_puts_back_a_file_holding_part_of_the_original` among them
- Final fix wave: `skills/mutation-testing/mutate.py`, `    if base and os.path.isabs(base):` -> `    if base:` (relative XDG_STATE_HOME ignored (after test fix)), CAUGHT (3 failing), `test_ignores_a_value_that_is_not_absolute` and `test_refuses_where_no_home_directory_can_be_found`
- Final fix wave: `skills/mutation-testing/mutate.py`, `DRAIN_GRACE_SECONDS) + 30) / 60` -> `DRAIN_GRACE_SECONDS) + 90) / 60` (invocation allowance pinned in SKILL.md), CAUGHT, `test_states_the_time_to_allow_for_one_invocation`
