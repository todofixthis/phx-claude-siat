# Mutation tool simplification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the raising signal handler and the chosen modification times in `skills/mutation-testing/mutate.py` with the two simpler mechanisms the spec describes.

**Architecture:** The handler stores the signal in a `Stop` object that the tool reads at fixed points. Bytecode is kept honest by making each of the tool's two writes carry a stamp in a new whole second. The lock on the source file, the snapshot, the ref, and every verdict stay as they are.

**Tech Stack:** Python 3.12+, standard library only, `unittest` tests run by pytest, Git.

**Spec:** `docs/superpowers/specs/2026-12-22-mutation-testing-simplify-design.md`

**Worktree:** `/home/user/phx-claude-siat` (branch: `claude/exciting-edison-mtyejm`)

## Global Constraints

- No verdict, exit code, recovery command, or refusal that the spec does not name changes.
- `file_lock`, `file_is_locked`, `take_snapshot`, `claim_ref`, `release_ref`, and `recovery_commands` are not edited, except that `git()` gains `start_new_session=True`.
- NZ English. Comments go on the line above the code. Every function annotates its return type and named parameters.
- Read `.agents/rules/testing.md` before writing or changing tests. Import a constant where the module defines one; no repeated literals.
- A comment citing an ADR gives `ADR NNN` and what it forbids at that line, never the reasoning. The mutation ADRs are now 038 (the edit) and 039 (the caps).
- After each task, from the repo root: `uv run --directory skills/mutation-testing pytest -q`, `uv run --directory skills/mutation-testing ruff check .`, `uv run --directory skills/mutation-testing black --check .` all pass; `git status` is clean; `git for-each-ref refs/mutation-testing` prints nothing.
- Mutate each new or changed check with the tool itself, and the suite must report `CAUGHT`:
  `python3 skills/mutation-testing/mutate.py --file skills/mutation-testing/mutate.py --anchor '<text>' --with '<text>' -- uv run --directory skills/mutation-testing python -m unittest <narrow test id>`
  Run it in the background with a timeout of 660 seconds, and check its exit code.

## Review Focus

1. A signal that arrives during the put-back or the release: the exit is `128` plus the number, with the file back and the ref gone, never a verdict.
2. A signal sent to the tool's whole process group while Git runs: Git is not killed, and the ref is released.
3. A reported modification time that never advances: the tool stops within `STAMP_WAIT_SECONDS`, never hangs with the file mutated.
4. A same-length mutation written in the second of the file's last edit: `CAUGHT`, not a false `MISSED`.
5. The put-back where the mutating write never began: the file is not written at all.

---

### Task 1: Store the signal; read it at fixed points

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`, `skills/mutation-testing/tests/test_end_to_end.py`

**Interfaces:**
- Produces:
  - `class Stop` (dataclass): `number: int | None = None`.
  - `record_signal(stop: Stop, number: int, _frame: FrameType | None) -> None`: stores `number`; installed with `functools.partial(record_signal, stop)`.
  - `raise_if_stopped(stop: Stop | None) -> None`: raises `Interrupted(stop.number)` where a number is stored.
  - `class Interrupted(Exception)` with `number`. No longer a `BaseException`.
  - `read_until_exit(process, timeout, stop: Stop | None = None)`: a stored signal ends the loop as a timeout does, group stopped first; after the loop, `raise_if_stopped(stop)`.
  - `run_tests(..., stop: Stop | None = None)` and `check_baseline(..., stop: Stop | None = None)` pass it through.
  - `start_child(memory: bool)`: the mask parameter goes, and so does every `pthread_sigmask` call in the module.
  - `run_claimed(..., stop: Stop)` with the shape in the spec. Two local flags replace `Progress`: `written` (the mutating write began) and `tested` (the mutated run was started; Task 2 uses it).
  - `mutate` creates the `Stop`, installs the handlers before the claim, and reinstates them in a `finally`.
- Removed: `Progress`, `put_back_and_release`, `raise_interrupted`, `ignore_caught_signals`, the `claiming` flag, the second pass.

- [ ] **Step 1: Write failing tests.** Each uses the real tool on a scratch repository, as the existing signal tests do.
  - `test_stored_signal_before_the_write_stops_with_nothing_written`: `raise_if_stopped` fires after the baseline; assert exit `128 + number`, file byte-identical, the mutating write never called, ref gone.
  - `test_signal_during_the_put_back_exits_by_signal`: store a signal from inside a patched `write_durably`; assert exit `128 + number`, file back, ref gone, no verdict on stdout.
  - `test_signal_to_the_process_group_during_a_slow_release_still_deletes_the_ref` (end to end): a `reference-transaction` hook sleeps on the delete; send `SIGINT` to the tool's process group; assert exit `130` and no ref.
  - `test_git_commands_run_in_their_own_session`: `git()` passes `start_new_session=True`.
  - `test_put_back_is_skipped_where_nothing_was_written`: a baseline refusal; assert `write_durably` not called.
  - `test_not_restored_wins_over_a_stored_signal`: put-back fails with a signal stored; exit `3`.
- [ ] **Step 2: Run them; each fails for the stated reason.**
- [ ] **Step 3: Implement the interfaces above.** Poll points in `run_claimed`: first step inside the `try`, after the baseline, before the mutating write, and after the `finally` has released the ref.
- [ ] **Step 4: Delete the tests of the removed code**, and keep every remaining signal test asserting what it asserts today: for each caught signal, at the baseline and at the mutated run, the file is byte-identical, the ref is gone, no test process is left, and the exit code is `128` plus the number.
- [ ] **Step 5: Run the Global Constraints checks and the mutation checks for each new check.**
- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill, and `git push`.

### Task 2: Stamp each write in a new whole second

**Files:**
- Modify: `skills/mutation-testing/mutate.py`, `skills/mutation-testing/SKILL.md`
- Test: `skills/mutation-testing/tests/test_mutate.py`, `tests/test_end_to_end.py`, `tests/test_skill_drift.py`

**Interfaces:**
- Consumes: `run_claimed`'s `written` and `tested` flags from Task 1.
- Produces:
  - `STAMP_WAIT_SECONDS = 5.0`, `STAMP_POLL_SECONDS = 0.05`.
  - `stamp_apart(path: Path, earlier_ns: int) -> bool`: while the whole second of `path`'s modification time equals that of `earlier_ns`, sleep `STAMP_POLL_SECONDS` and call `os.utime(path)`. Returns `False` once `STAMP_WAIT_SECONDS` have passed without the stamps differing. An `OSError` propagates.
  - `refuse_unwritable_directory(path: Path) -> None`: a `Refusal` ending in `NOTHING_DONE` where `os.access(path.parent, os.W_OK)` is false. Called in `mutate` where `refuse_unowned` is called today.
  - `plan_mutation` returns `tuple[bytes, bytes]`.
  - `put_back(path: Path, original: bytes) -> None`.
- Behaviour in `run_claimed`:
  - Before the mutating write, read the file's modification time. After the write, `stamp_apart(path, that time)`. On `False` or `OSError`, raise a `Refusal` that says the file was put back and nothing was tested; `tested` stays false.
  - In the `finally`, after `put_back` and only where `tested`, `stamp_apart(path, the mutated file's stamp)`. On `False` or `OSError`, print the existing warning that names the `__pycache__` entry, then release the ref as usual.
- Removed: `MUTATED_MTIME_OFFSET_NS`, `set_mtime`, `set_mtime_or_warn`, `refuse_unowned`, the `warn` parameter, the `mtime_ns` parameters.
- `SKILL.md`: remove the ownership prerequisite; add write access to the file's directory; remove the bytecode clean-up paragraph and its command from the recovery section, keeping "run the refused mutation again"; under "Limits", say a recovery by `git restore` leaves a file someone else owned owned by the user.

- [ ] **Step 1: Write failing tests.**
  - `test_stamp_apart_returns_at_once_where_the_seconds_differ` and `test_stamp_apart_waits_into_a_new_second` (real file, earlier stamp set to now).
  - `test_stamp_apart_gives_up_within_the_bound`: patch `os.stat` results so the second never changes and `STAMP_WAIT_SECONDS` to `0.2`; assert `False`.
  - `test_a_stamp_that_never_advances_after_the_write_refuses_and_puts_back`: exit `2`, file byte-identical, the test command run once only.
  - `test_a_stamp_that_never_advances_after_the_put_back_warns_and_reports`: verdict printed, warning on stderr, ref gone.
  - `test_same_length_mutation_in_the_originals_second_is_caught` (end to end): a covered check, a same-length replacement, the file's time set to now before the run, and a test that runs the code in a subprocess with an empty environment; assert `CAUGHT`.
  - `test_later_run_executes_the_original_after_a_fast_mutated_run` (end to end): after the tool exits, a subprocess with an empty environment imports the module and gets the original behaviour.
  - `test_a_file_owned_by_another_user_is_mutated_where_writable`: skipped unless root; drop to another uid in a child.
  - `test_a_file_in_an_unwritable_directory_is_refused_before_the_baseline`.
  - Drift: `SKILL.md` names no ownership prerequisite and no `__pycache__` clean-up command, and names the directory prerequisite.
- [ ] **Step 2: Run them; each fails for the stated reason.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Delete the tests of the removed code.**
- [ ] **Step 5: Run the Global Constraints checks and the mutation checks.**
- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill, and `git push`.

### Task 3: Bring the documents into line, and remove the scaffolding

**Files:**
- Modify: `docs/adr/038-let-a-shipped-tool-write-what-it-owns-or-reverses.md`, `docs/backlog/generalise-the-mutation-tool.md`, `README.md`, `.agents/rules/testing.md`
- Delete: `docs/superpowers/specs/2026-12-22-mutation-testing-simplify-design.md`, this plan

- [ ] **Step 1: ADR 038.** Rewrite the Consequences bullet on the modification time: the tool no longer sets the original time back; each of its writes carries a stamp in a new whole second, so bytecode of the edit never matches the file that is put back. Correct any reference to a backlog item by number. Change no condition and nothing in Decision.
- [ ] **Step 2: Backlog.** Delete items 11 and 24 and their done-conditions; add to item 9 the `PYTHONPYCACHEPREFIX` candidate fix with the four costs the spec lists; renumber both lists and every cross-reference; update the note at the top that records renumberings.
- [ ] **Step 3: `README.md` and `.agents/rules/testing.md`.** Correct every statement the two changes make false: ownership, the modification time, the clean-up step, signals where described.
- [ ] **Step 4: Check.** `uv run python skills/writing-adrs/adr.py check` passes; `rg -n -i 'owned by|modification time|__pycache__' README.md .agents/rules/testing.md skills/mutation-testing/SKILL.md docs/adr/038-*.md` shows no statement the code contradicts.
- [ ] **Step 5: Delete the spec and this plan.**
- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill, and `git push`.

## Intentional Decisions

*(Populated during review — reviewers must not re-raise these)*

- `run_claimed` keeps two flags, `written` and `tested`, where the spec says one: the spec's rule that the put-back checks the stamp only where the mutated run was started needs the second.
- The plan gives signatures and test names, not bodies: the spec fixes the behaviour.
- The pull-request description is updated by the controller after Task 3, not by a task.

## Self-review checklist

- Does the plan header include a `**Worktree:**` field naming the existing worktree and branch? Yes.
- Does every commit step remind the agent to run `git status` first? Yes.
- Does the plan include an Intentional Decisions section? Yes.
- Does the final task delete the plan file? Yes.
