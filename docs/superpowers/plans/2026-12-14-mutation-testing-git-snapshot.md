# Git-held mutation snapshot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the mutation tool's per-user copy store with a one-file snapshot held in Git, and apply each resource cap only where the system accepts it.

**Architecture:** `mutate.py` stays one file. New Git helpers build a one-file commit from plumbing, check that Git can restore the file exactly, and claim `refs/mutation-testing/<id>` as both the lock for a work tree and the handle for recovery. The tool restores from memory on every exit it can catch and releases the ref; after any other exit the caller runs three printed Git commands. The copy store, state directory, run lock, `--restore` and `--discard` are deleted.

**Tech Stack:** Python 3.12+ standard library, `git` CLI (2.43 tested), `unittest` run through `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-14-mutation-testing-git-snapshot-design.md`

**Worktree:** `/home/user/phx-claude-siat` (branch: `claude/exciting-edison-mtyejm`). No separate worktree: the session is pinned to this branch and checkout.

**Completed pre-work (not tasks):** ADR 042 is rewritten for this design and the spec carries both of the maintainer's decisions. Both are committed on the branch.

## Global Constraints

- Work only under `skills/mutation-testing/`, `README.md`, `.agents/rules/testing.md`, `docs/backlog/`, `docs/adr/` and `docs/superpowers/`.
- Standard library only in `mutate.py`. Python floor stays 3.12 (`MINIMUM_PYTHON`).
- Exit codes are unchanged: 0 CAUGHT, 1 other verdict, 2 refusal, 3 could not finish putting things back. A caught signal exits `128 + number`.
- The ref prefix is exactly `refs/mutation-testing/`. The ref name is the prefix plus the first 16 hex digits of the SHA-256 of the resolved top directory of the work tree, as `str`, UTF-8.
- Every Git command the tool runs is `git -C <directory>`; none reads or writes the repository's own index. No Git identity from the user is needed.
- The three recovery commands, in this order, with `<top>` and `<path>` quoted by `shlex.quote`:
  `git -C <top> diff <ref> -- <path>`, `git -C <top> restore --source=<ref> --worktree -- <path>`, `git -C <top> update-ref -d <ref>`.
- Every function annotates parameters and return type. Comments sit on the line above the code. NZ English. A literal that a module constant names is imported, tests included (`AGENTS.md`, Python section).
- Read `.agents/rules/testing.md` before writing tests. Each new check is mutation-tested; while `mutate.py` itself is mid-rework, mutate by hand as that file's exception describes, and say so in the task report.
- Run the suite with `PYTHONUNBUFFERED` unset: `env -u PYTHONUNBUFFERED uv run --directory skills/mutation-testing pytest -q`. Lint: `uv run --directory skills/mutation-testing ruff check .` and `black --check .`.
- Test fixtures that need Git make a real repository in a temporary directory, with `user.name`/`user.email` **unset** and `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_SYSTEM=/dev/null` in the environment, so a test proves the tool needs no identity.
- Commits: use the `phx:creative-commits` skill, then `git push`.

## Review Focus

1. **A file whose executable bit differs from the index.** Recovery must leave the mode as it was in the work tree. Test in Task 2.
2. **A path with spaces, quotes or non-ASCII characters.** The printed recovery commands must run when pasted into `sh`. Test in Task 3.
3. **A run started from a subdirectory, or with `--file` given through a symbolic link.** The ref and the commands must name the real file from the top. Test in Task 1 and Task 4.
4. **A second run while the first is live, and one after a kill.** The first refusal says wait and prints no commands; the second prints the commands. Test in Task 3 and Task 4.
5. **A user who ran the recovery commands and then deleted nothing else.** The next run must start cleanly: no ref, no leftover state. Test in Task 4.

## File Map

- `skills/mutation-testing/mutate.py` — the tool. Gains the Git helpers; loses the copy store.
- `skills/mutation-testing/tests/test_mutate.py` — unit tests. Gains `GitRepoTestCase`; loses the copy-store classes.
- `skills/mutation-testing/tests/test_end_to_end.py` — whole-tool tests on a real project. `ProjectTestCase` becomes a Git repository.
- `skills/mutation-testing/tests/test_skill_drift.py` — keeps `SKILL.md` and `mutate.py` in agreement.
- `skills/mutation-testing/SKILL.md`, `README.md`, `.agents/rules/testing.md` — what agents and users read.
- `docs/backlog/generalise-the-mutation-tool.md`, `docs/backlog/investigate-not-editing-the-file-in-place.md` — deferred work.
- `docs/adr/` — a new ADR for the caps decision (Task 5).

---

### Task 1: Git helpers and the step 1 refusals

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`

**Interfaces:**
- Produces:
  - `REF_PREFIX = "refs/mutation-testing/"`
  - `REF_ID_LENGTH = 16`
  - `GIT_IDENTITY: Mapping[str, str]` — `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL`, set to `mutation-testing` and `mutation-testing@localhost`.
  - `git(directory: Path, *arguments: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[bytes]` — runs `git -C directory …` with `stdin` at end-of-file, captures both streams as bytes, never raises on a non-zero exit, adds `env` to `os.environ`, and first removes from the environment every name `git rev-parse --local-env-vars` prints (fetched once and cached), so a `GIT_DIR` set by a hook cannot point `-C` at another repository. Raises `Refusal("git is not installed …")` on `FileNotFoundError`.
  - `class Tracked(NamedTuple)`: `path: Path` (resolved file), `top: Path` (resolved top of the work tree), `relative: str` (POSIX path from `top`), `ref: str`.
  - `ref_name(top: Path) -> str`
  - `locate(path: Path) -> Tracked` — resolves symbolic links; refuses a path that is not a file with the "is not a file" text `plan_mutation` uses today (it now runs first, and a missing file must not be reported as outside a work tree); then refuses (exit 2 via `Refusal`) unless: the file is inside a work tree (`rev-parse --show-toplevel`), the repository has a commit (`rev-parse --verify --quiet HEAD`), Git tracks the file (`ls-files --error-unmatch`), and `ls-files -v` shows neither the assume-unchanged bit (a lower-case tag) nor the skip-worktree bit (tag `S` or `s`). Each refusal ends "nothing was mutated and the test command was not run". The untracked refusal says to `git add` the file.
  - In `tests/test_mutate.py`: `class GitRepoTestCase(unittest.TestCase)` with `self.repo: Path`, `self.path: Path` (a committed `module.py` holding `SOURCE`), `self.git(*arguments: str) -> str`, built as Global Constraints say. The fixture's own commits pass `-c user.name=fixture -c user.email=fixture@localhost`, because no identity is configured; nothing else does. Later tasks subclass it.

- [ ] **Step 1: Write failing tests** in a new `LocateTests(GitRepoTestCase)` and `RefNameTests`:
  - `test_returns_the_top_and_the_path_from_it` — file in `pkg/sub/`; `relative == "pkg/sub/module.py"`, `top == self.repo.resolve()`.
  - `test_resolves_a_symbolic_link_to_the_file`; `test_refuses_a_missing_file_as_not_a_file`
  - `test_refuses_a_file_outside_a_work_tree`, `test_refuses_a_repository_with_no_commit`, `test_refuses_an_untracked_file` (message contains `git add`), `test_accepts_a_file_added_with_intent_only` (a `git add -N` file is tracked and has no bit, and Git restores it exactly).
  - `test_refuses_the_skip_worktree_bit`, `test_refuses_the_assume_unchanged_bit` (set with `git update-index --skip-worktree` / `--assume-unchanged`).
  - `test_uses_the_submodule_for_a_file_in_one` — `top` is the submodule's directory. Add the submodule with `git -c protocol.file.allow=always submodule add`.
  - `RefNameTests`: `test_starts_with_the_prefix_and_has_sixteen_hex_digits`, `test_differs_between_two_tops`, `test_is_the_same_through_a_symbolic_link_to_the_top`.
  - `GitTests`: `test_refuses_where_git_is_not_installed` (empty `PATH`); `test_ignores_a_git_dir_from_the_environment` (`GIT_DIR` pointing at another repository: `locate` still returns this one).
- [ ] **Step 2: Run them and see them fail** — `env -u PYTHONUNBUFFERED uv run --directory skills/mutation-testing pytest -q tests/test_mutate.py -k "Locate or RefName or GitTests"`. Expected: errors naming the missing attributes.
- [ ] **Step 3: Implement** the constants and functions above. Nothing calls `locate` yet.
- [ ] **Step 4: Run the whole suite and lint.** Expected: all pass, ruff and black clean.
- [ ] **Step 5: Mutation-check by hand** each refusal in `locate` (replace its condition with `False`, run the new tests, see one fail, undo). Record what caught each.
- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

### Task 2: The one-file snapshot and the restorability check

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`

**Interfaces:**
- Consumes: `git`, `Tracked`, `GIT_IDENTITY`, `GitRepoTestCase`.
- Produces:
  - `file_mode(tracked: Tracked) -> str` — `"100755"` or `"100644"`. Where `git config --type=bool core.fileMode` is `false`, the mode the index holds (`ls-files -s`); otherwise from `os.stat`: any execute bit gives `100755`.
  - `take_snapshot(tracked: Tracked) -> str` — returns the commit's full hash. `hash-object -w --path=<relative> -- <path>`; then `update-index --add --cacheinfo <mode>,<blob>,<relative>` and `write-tree` with `GIT_INDEX_FILE` set to a file in a `tempfile.TemporaryDirectory()` (outside the repository); then `commit-tree <tree> -p HEAD -m <relative>` with `GIT_IDENTITY`. The commit message is exactly `relative`. A failing Git command raises `Refusal` carrying Git's stderr.
  - `snapshot_path(top: Path, ref: str) -> str | None` — the commit message of `ref` (`log -1 --format=%B`) with `rstrip("\n")`; `None` where the ref does not resolve.
  - `refuse_unrestorable(tracked: Tracked, snapshot: str, original: bytes) -> None` — compares `cat-file --filters <snapshot>:<relative>` with `original`; raises `Refusal` saying Git cannot restore this file byte for byte, naming line endings and filters as the usual causes.

- [ ] **Step 1: Write failing tests** in `TakeSnapshotTests`, `FileModeTests`, `RefuseUnrestorableTests` (all `GitRepoTestCase`):
  - `test_the_commit_holds_only_the_file` — `ls-tree -r --name-only` is `[relative]`, with a second tracked file present.
  - `test_the_commit_holds_the_working_bytes_not_the_staged_ones` — stage one edit, make another unstaged; `git show <commit>:<relative>` equals the file.
  - `test_does_not_change_the_index` — bytes of `.git/index` equal before and after.
  - `test_works_while_the_index_is_locked` — create `.git/index.lock` first.
  - `test_works_with_an_intent_to_add_entry_elsewhere` — `git add -N other.py`.
  - `test_names_the_file_in_the_commit_message` — `snapshot_path` after `update-ref` returns `relative`; a path with a space and `é`.
  - `test_snapshot_path_is_none_for_a_missing_ref`.
  - `FileModeTests`: `test_takes_an_executable_bit_from_the_file`, `test_takes_a_removed_bit_from_the_file` (index says 755, file is 644, unstaged → `100644`), `test_takes_the_index_mode_where_file_mode_is_off`.
  - `test_restore_from_the_snapshot_keeps_the_mode` — chmod 755 unstaged, snapshot, overwrite file and chmod 644, `git restore --source=<commit> --worktree -- <relative>`; bytes and `stat().st_mode & 0o111` are back. (Review Focus 1.)
  - `RefuseUnrestorableTests`: `test_accepts_a_plain_file`, `test_accepts_crlf_under_autocrlf`, `test_refuses_mixed_line_endings_under_autocrlf` (`core.autocrlf=true`, file `b"a\r\nb\n"`), `test_refuses_a_clean_filter_that_does_not_round_trip` (`.gitattributes` `*.py filter=upper`, `filter.upper.clean "tr a-z A-Z"`, `filter.upper.smudge cat`), `test_refuses_unexpanded_ident` (`*.py ident`, file holding `$Id$`).
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Whole suite and lint pass.**
- [ ] **Step 5: Mutation-check by hand**: the mode taken from the file (swap to a fixed `"100644"`), the `--filters` comparison (make it always equal), the temporary index (drop `GIT_INDEX_FILE` — `test_does_not_change_the_index` must fail).
- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

### Task 3: Claiming and releasing the ref, and telling a live run from a dead one

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`, `tests/test_skill_drift.py`

**Interfaces:**
- Consumes: `git`, `Tracked`, `snapshot_path`, the existing `file_lock`, `Refusal`, `NotRestored`.
- Produces:
  - `recovery_commands(tracked_top: Path, ref: str, relative: str) -> str` — the three commands of Global Constraints, one per line, each indented four spaces.
  - `recovery_text(top: Path, ref: str, relative: str) -> str` — a sentence saying the first command shows what the restore will undo, then the commands, then: "If the second command reports that the index is locked, wait for the other Git command and run it again."
  - `file_is_locked(path: Path) -> bool` — tries a non-blocking exclusive `flock` on a fresh descriptor and releases it; `True` only on `BlockingIOError`; `False` where the file is missing.
  - `refuse_existing_ref(tracked: Tracked) -> None` — where the ref resolves, raises `Refusal(existing_ref_message(tracked, holds_lock=False))`. Task 4 calls it straight after `locate`, before the file is read or locked: after a kill the file holds the mutation, so the anchor lookup would otherwise refuse for the wrong reason.
  - `claim_ref(tracked: Tracked, snapshot: str) -> None` — `update-ref <ref> <snapshot> ""` (the empty old value makes Git refuse an existing ref). It is the guard against a race lost after `refuse_existing_ref`. On failure, where the ref resolves, raises `Refusal(existing_ref_message(tracked, holds_lock=True))`; otherwise raises `Refusal` with Git's stderr.
  - `existing_ref_message(tracked: Tracked, *, holds_lock: bool) -> str` — reads `snapshot_path`. `flock` conflicts between two descriptors in one process, so where `holds_lock` and the ref's path is `tracked.relative`, the lock seen would be this run's own: skip the probe and treat the earlier run as dead. Otherwise, where `file_is_locked(top / that path)`: "another run of this tool is mutating <file> in this work tree; nothing was changed. That run puts the file back itself: wait for it to exit, then run this one again", **with no commands**. Otherwise: "an earlier run on <file> did not finish, so that file may still hold its mutation; nothing was changed", then `recovery_text`. Where the ref has no readable path, the dead-run text with the commands for `tracked.relative` and a note that the ref names no file.
  - `release_ref(tracked: Tracked, snapshot: str) -> None` — returns where the ref does not resolve (a signal can arrive before the claim lands); otherwise `update-ref -d <ref> <snapshot>`; on failure raises `NotRestored` saying the file was put back but the ref was not deleted, with the third command.
  - `file_lock` changes: on `ENOLCK`/`EOPNOTSUPP` it now raises `Refusal` ("this file system cannot lock <file>, and the tool needs the lock to tell a live run from one that did not finish"); its "another run … under another state directory" text loses the state-directory clause.

- [ ] **Step 1: Write failing tests**:
  - `RecoveryCommandsTests`: `test_lists_diff_restore_and_delete_in_order`; `test_the_commands_run_from_another_directory_for_an_awkward_path` — path `pkg dir/it's é.py`; after a snapshot, a claimed ref and an overwrite, run each line with `sh -c` from `/` and assert the file's bytes are back and the ref is gone (Review Focus 2).
  - `ClaimRefTests(GitRepoTestCase)`: `test_points_the_ref_at_the_snapshot`; `test_refuses_and_prints_the_commands_where_a_dead_run_left_the_ref` (message contains each line of `recovery_commands`); `test_refuses_and_says_wait_where_the_file_is_locked` — hold the lock with the existing `hold_file_lock` helper; message contains "wait" and does **not** contain `restore --source`; `test_names_the_file_the_earlier_run_mutated_not_this_one` — ref left for `a.py`, new run on `b.py`: commands name `a.py`; `test_treats_its_own_lock_as_no_sign_of_a_live_run` — inside `file_lock(self.path)`, with a ref left for the same file, `claim_ref` refuses with the commands and without "wait". `RefuseExistingRefTests`: `test_passes_where_there_is_no_ref`, `test_prints_the_commands_for_a_dead_run`, `test_says_wait_for_a_live_run`.
  - `ReleaseRefTests`: `test_deletes_the_ref`; `test_returns_where_the_ref_was_never_made`; `test_leaves_a_ref_that_points_elsewhere_and_raises_not_restored` — move the ref to `HEAD` first.
  - `FileIsLockedTests`: `test_is_true_while_held`, `test_is_false_once_released`, `test_is_false_for_a_missing_file`.
  - `FileLockTests`: replace the existing "carries on without a lock" test with `test_refuses_where_the_file_system_cannot_lock` (patch `fcntl.flock` to raise `OSError(errno.ENOLCK)`).
  - `ToolSourceTests.test_never_prescribes_git_restore` (in `tests/test_skill_drift.py`) asserts today that `mutate.py` lacks the text `git restore`. Change it in this task to: every line of `mutate.py` holding `restore --` also holds `--source=`, and no line holds `git restore` followed by anything but a backtick or a full stop. Keep `mutate.py` free of the bare phrase where the new texts allow.
- [ ] **Step 2: Run and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Whole suite and lint pass.**
- [ ] **Step 5: Mutation-check by hand**: the empty old value in `claim_ref` (drop it: the dead-run test must fail), the old value in `release_ref`, the live/dead branch, the `ENOLCK` refusal.
- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

### Task 4: Rewire the run onto the ref and delete the copy store

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Modify: `skills/mutation-testing/tests/test_mutate.py`, `tests/test_end_to_end.py`, `tests/test_skill_drift.py`

**Interfaces:**
- Consumes: everything Tasks 1–3 produce.
- Produces:
  - `mutate(path: Path, anchor: str, replacement: str, command: tuple[str, ...]) -> int` — no `state_dir`.
  - `class Interrupted(BaseException)` with `number: int`.
  - `main` returns `128 + number` for `Interrupted`.

**The new order inside `mutate`** (spec, "One run, step by step"):
1. `tracked = locate(path)`; `refuse_existing_ref(tracked)`; then `plan_mutation(tracked.path, …)`; `refuse_unowned`.
2. `with file_lock(tracked.path):` for everything below.
3. `snapshot = take_snapshot(tracked)`; `refuse_unrestorable(tracked, snapshot, original)`.
4. Install the handlers, then `claim_ref(tracked, snapshot)`; print `recovery_text` on stderr under the line "If this run is killed, check that no run of this tool is still going, then put the file back with:".
5. Baseline; byte comparison against `original`; write the mutation; set the moved modification time; run the tests with `PYTHONDONTWRITEBYTECODE`; `put_back` from memory — all as today.
6. `release_ref` in a `finally` that covers the claim and everything after it, after the file is back. Where `put_back` raised `OSError`, do **not** release: raise `NotRestored` with `recovery_text`.
7. The put-back and the release run with the three signals blocked (`signal.pthread_sigmask(signal.SIG_BLOCK, …)`, and the earlier mask set back afterwards), so no signal can land inside the write and leave the file truncated. A signal that arrives then is delivered once the file is back and the ref is gone. Keep the put-back and the release in that one section, so no outer `finally` releases over a mutated file. Two edges: a first signal can land in the few bytecodes between entering the `finally` and the block, so wrap the section in `except Interrupted:`, run it again (the handler has set `SIG_IGN`, so it cannot recur), then re-raise; and where the put-back failed, swallow an `Interrupted` raised by the unblocking call, so `NotRestored` stands and the exit is 3.

**Signals:** one handler for `SIGINT`, `SIGTERM` and `SIGHUP`, named by `CAUGHT_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)`, which replaces `RESTORE_SIGNALS` in `install_handlers`. `Interrupted` derives from `BaseException`, so no `except Exception` swallows it. The handler sets all three to `SIG_IGN`, then raises `Interrupted(number)`. The `finally` blocks stop the suite, put the file back and release the ref; `main` catches `Interrupted`, prints "stopped by signal <name>; the file was put back", and returns `128 + number`. Previous handlers are reinstated in `mutate`'s outer `finally`, as today. Check that `run_tests` stops the test command's group when an exception passes through it, and add that where it does not.

**Delete:** `RESTORE_FLAG`, `DISCARD_FLAG`, `RESTORE_SIGNALS`, `STATE_DIR_NAME`, `LOCK_FILE_NAME`, `LOCK_HOLDER_BYTES`, `COPY_*`, `STAGING_PREFIX`, `DELETING_PREFIX`; `default_state_dir`, `copy_dir`, `recovery_arguments`, `copy_exists_message`, `unnamed_copy_message`, `saved_copies`, `copy_owner`, `refuse_existing_copy`, `cannot_save_message`, `sync_directory`, `save_copy`, `delete_copy`, `not_restored_message`, `copy_not_removed_message`, `untrusted_copy_message`, `no_copy_message`, `read_copy`, `restore_from_copy`, `discard_copy`, `restore_and_delete_copy`, `lock_holder`, `run_in_progress_message`, `run_lock`, `recover`, `refuse_flags_beside_recovery`, `write_stderr` (switch `set_mtime_or_warn` to `print_stderr`), and `handler_or_default` if nothing uses it; the `--restore`/`--discard` arguments; imports left unused. `unexpected_failure_message(path: Path) -> str` calls `locate` itself inside a `try` that swallows `Refusal` and `OSError`. Where that gives a `Tracked` whose ref resolves, it says the file may still hold the mutation, with `recovery_text`; otherwise it says the file was not left mutated. `write_durably` stays for `put_back`. Rewrite the module docstring for the new behaviour (no state directory; the three commands; Git as a prerequisite).

**Tests to delete with the code:** `RecoveryFlagTests` in `tests/test_skill_drift.py` (it reads `RESTORE_FLAG` and `DISCARD_FLAG`), `RecoveryArgumentsTests`, `DefaultStateDirTests`, `CopyDirTests`, `SaveCopyTests`, `RestoreFromCopyTests`, `RestoreAndDeleteCopyTests`, `DiscardCopyTests`, the copy and run-lock helpers (`copies`, `hold_lock`, `lock_is_free`, `HOLDER_PID`), `StateDirTestCase` (its subclasses move to `GitRepoTestCase`), and every test in `MutateTests`, `SignalTests`, `MainTests`, `QuotedPathTests`, `UnexpectedFailureMessageTests` that asserts on a copy, the state directory, `--restore` or `--discard`. Keep and port every test of a behaviour that survives (verdicts, baseline refusals, the changed-during-baseline refusal, bytecode, ownership, dead `stderr`).

- [ ] **Step 1: Port the fixtures.** `SourceFileTestCase` users that call `mutate` move to `GitRepoTestCase`; `ProjectTestCase` in `test_end_to_end.py` runs `git init`, `git add -A`, `git commit` in `setUp`, with the Global Constraints environment. Do not weaken any ported assertion.
- [ ] **Step 2: Write failing tests** (`MutateTests`, `SignalTests`, `MainTests` in `test_mutate.py`; `RecoveryTests`, `WorkTreeTests` in `test_end_to_end.py`):
  - `test_leaves_no_ref_after_a_verdict` — for CAUGHT and MISSED, `git for-each-ref refs/mutation-testing` is empty.
  - `test_leaves_no_ref_after_each_refusal_past_the_claim` — subTests: baseline fails; file changed during the baseline; the test command cannot start on the mutated file.
  - `test_leaves_no_ref_after_an_unexpected_exception` — patch `report` to raise; exit 3; no ref; file back.
  - `test_prints_the_recovery_commands_once_it_holds_the_ref` — stderr holds each line of `recovery_commands` before the baseline's output.
  - `test_the_ref_exists_while_the_tests_run` — a test command that records `git for-each-ref`.
  - `test_refuses_a_second_run_while_the_first_is_live` — start the tool on a sleeping command, run it again: exit 2, "wait", no `restore --source` (Review Focus 4).
  - `test_changes_nothing_in_the_work_tree_or_the_index` — `git status --porcelain` and the bytes of `.git/index` equal before and after a CAUGHT run that started with a staged and an unstaged change.
  - `test_runs_from_a_subdirectory_through_a_symbolic_link` — `--file` is a link to the file, cwd is a subdirectory; CAUGHT; no ref (Review Focus 3).
  - `SignalTests`: for each of `TOOL_SIGNALS` — exit code is `128 + number`, the file is back, the ref is gone, the test command's group is stopped. Replace the tests that expected death by the signal.
  - `MainTests`: `test_rejects_restore_and_discard_as_unknown_flags` (argparse exit 2).
  - `test_refuses_on_the_ref_not_the_anchor_after_a_kill` — leave a ref and the mutated bytes in the file, run `mutate` with the original anchor: the refusal holds the recovery commands and does not say the anchor is missing.
  - `test_a_signal_during_the_put_back_cannot_truncate_the_file` — patch `write_durably` so that, on the put-back, it raises `SIGTERM` with `signal.raise_signal` (the mask is per thread) after opening the file for writing and before writing; the file ends with the original bytes, the ref is gone, and the exit is `128 + SIGTERM`.
  - `test_a_failed_put_back_exits_three_even_with_a_signal_pending` — the put-back raises `OSError` and a signal is raised while blocked: exit 3, the ref stays, the message holds the commands.
  - `test_a_signal_before_the_claim_lands_leaves_no_ref_and_exits_by_the_signal` — patch `claim_ref` to raise `Interrupted`.
  - `RecoveryTests.test_recovers_with_the_printed_commands_after_sigkill` — start the tool on a project file that has a staged change, an unstaged change and mode 755 unstaged; wait until the test command runs (pid file); `SIGKILL` the tool and stop the orphaned group; assert the file holds the mutation and the ref exists; parse the three commands from the tool's stderr and run each with `sh -c` from `/`; assert bytes, mode, `git status --porcelain` and `git diff --cached` equal their values before the run, and no ref is left; then run the tool again and assert a verdict (Review Focus 5).
  - `RecoveryTests.test_the_next_run_after_a_kill_refuses_with_the_same_commands` — after the kill, a second run exits 2 and its stderr holds the same three lines.
  - `WorkTreeTests.test_a_linked_work_tree_has_its_own_ref_and_survives_gc` — kill a run in a linked work tree (`git worktree add`); `git gc --prune=now` in the main work tree; a run in the main work tree gives a verdict; the linked tree's printed commands still restore its file.
- [ ] **Step 3: Run and see the new tests fail.**
- [ ] **Step 4: Implement** the rewire and the deletions.
- [ ] **Step 5: Whole suite and lint pass.** Then `rg -n 'XDG|state_dir|--restore|--discard|copy' skills/mutation-testing/mutate.py` — expected: no match that refers to the copy store (a match in `shutil`/unrelated prose is reported, not silently left).
- [ ] **Step 6: Mutation-check**: now that the tool works again, use it on itself where `.agents/rules/testing.md` allows, and by hand otherwise, for: the release in the `finally`, the "do not release where put-back failed" branch, the handler's `SIG_IGN`, the printing of the commands, `128 + number`.
- [ ] **Step 7: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

### Task 5: Apply each cap where the system accepts it

**Files:**
- Modify: `skills/mutation-testing/mutate.py`
- Test: `skills/mutation-testing/tests/test_mutate.py`
- Create: `docs/adr/043-<slug>.md` through `phx:writing-adrs`

**Interfaces:**
- Produces:
  - `memory_cap_applies() -> bool` — runs a throwaway child, `[sys.executable, "-c", "pass"]`, with `preexec_fn=functools.partial(bound_child, True)`: the same call the test command gets. `True` where it starts and exits 0; `False` on `subprocess.SubprocessError` or `OSError`. Called once per run, before the baseline. The tool's own limits are never touched.
  - `bound_child(memory: bool) -> None` — sets `RLIMIT_AS` only where `memory`; always sets `RLIMIT_CPU`. `run_tests` and `check_baseline` each gain a keyword `memory_cap: bool`; `run_tests` passes it through `functools.partial`.
  - Where the cap does not apply, the tool prints once on stderr: "this system does not accept a cap on address space, so the test command runs without one". The baseline refusal that names the `GiB` cap as the likely cause is given only where the cap applied.

- [ ] **Step 1: Record the decision.** Use `phx:writing-adrs` to write ADR 043: apply each resource cap where the system accepts it, and run without the one it rejects, rather than refuse on that platform or add a footprint watchdog. Scope `skills/mutation-testing/`. `revisit-when`: a mutation on a platform without the memory cap takes a machine down, or the tool gains a supported platform with neither cap. Run both review passes the skill requires.
- [ ] **Step 2: Write failing tests**: `MemoryCapAppliesTests` — `test_is_true_where_the_limit_can_be_set`; `test_is_false_where_the_system_rejects_it` (patch `resource.setrlimit` to raise `ValueError` for `RLIMIT_AS` only; the forked child inherits the patch). `RunTestsTests` — `test_runs_the_command_where_the_memory_cap_is_rejected` (same patch, through `mutate`: a verdict, and the notice on stderr once); In `CheckBaselineTests`: `test_does_not_blame_the_cap_it_did_not_set` (the baseline is `FAILS`, which exits 1 with a summary, and `memory_cap=False`: the refusal has no `GiB`) and its twin `test_names_the_memory_cap_where_it_was_set` (`memory_cap=True`: the refusal has `GiB`). `ChildHasExitedTests` — `test_reads_the_exit_without_waitid` and `test_a_run_without_waitid_still_reaches_a_verdict` (delete `os.waitid` with `mock.patch.object(os, "waitid", create=True, new=None)` or by patching `getattr`'s target; say which in the test).
- [ ] **Step 3: Run and see them fail.**
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Whole suite and lint pass.** Mutation-check `memory` in `bound_child` and the notice.
- [ ] **Step 6: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

### Task 6: Skill text, README, drift test, testing rule and backlog

**Files:**
- Modify: `skills/mutation-testing/SKILL.md`, `skills/mutation-testing/tests/test_skill_drift.py`, `README.md`, `.agents/rules/testing.md`, `docs/backlog/generalise-the-mutation-tool.md`, `docs/backlog/investigate-not-editing-the-file-in-place.md`
- Delete: `docs/superpowers/specs/2026-12-14-mutation-testing-git-snapshot-design.md`, this plan

**Interfaces:**
- Consumes: `REF_PREFIX`, `recovery_commands`, `HANDLED_CACHES`, `MEMORY_LIMIT_BYTES` from `mutate`.

- [ ] **Step 1: Drift tests first.** In `test_skill_drift.py`: `RecoveryFlagTests` went in Task 4, and `ToolSourceTests.test_never_prescribes_git_restore` was rewritten in Task 3 and stays. Add `test_names_the_ref_prefix` (`mutate.REF_PREFIX` appears in `SKILL.md`); `test_shows_the_three_recovery_commands` (each line of `mutate.recovery_commands(Path("<top>"), mutate.REF_PREFIX + "<id>", "<path>")`, with shell quoting removed, appears in `SKILL.md`); `test_never_prescribes_a_plain_git_restore` (every line of `SKILL.md` holding `restore --` also holds `--source=`); `test_names_no_state_directory` (`XDG_STATE_HOME`, `.local/state`, `--restore`, `--discard` do not appear); `test_says_where_the_memory_cap_does_not_apply` (`macOS` appears in the paragraph that states the cap). Run them and see them fail.
- [ ] **Step 2: Rewrite `SKILL.md`.** It is read by an agent: one term per concept, one default with an escape hatch, commands that run non-interactively. Keep the ADR 039 sentence on `${CLAUDE_SKILL_DIR}` and every section the copy store does not touch. Change: prerequisites (Git; the file must be tracked — `git add` it first — and the repository must have a commit; POSIX; tested on Linux; on macOS the test command runs without a memory cap); exit 3 and "After a run that did not finish" (the default is to run the tool again with the same arguments: its refusal says either to wait, because the run is still going, or prints the three commands, and only then does the agent run them, the `diff` first; a harness can move a long command to the background without a signal, so the commands printed at the start are never run without that check; a refusal that says wait means a run is live: wait, never recover under it; where the second command reports an index lock, wait and run it again); "never use a plain `git restore <file>`: it restores from the index and discards the check under test"; one run at a time **for each work tree**; limits: a mirror push during a run or after a kill sends the snapshot of that one file, and a work tree moved after a kill is not refused. Remove every mention of copies, `--restore`, `--discard`, `XDG_STATE_HOME`.
- [ ] **Step 3: Run the drift tests and the whole suite.** Expected: pass.
- [ ] **Step 4: Update `README.md`** (the `mutation-testing` note: Git prerequisite, no state directory, per-work-tree, macOS without a memory cap) **and `.agents/rules/testing.md`** (only what names the copy store or `--restore`; the by-hand exception stays).
- [ ] **Step 5: Update the backlog.** In `generalise-the-mutation-tool.md`: delete each item, and its acceptance line, that exists only because of the copy store, state directory, run lock, `--restore` or `--discard` (the spec's "What this does to the backlog" lists them; items 29 and 32 are among them); renumber the rest and fix every cross-reference; rewrite item 26 to what is left (the footprint watchdog and a macOS job in `pr.yml`), citing ADR 043; add items for: a work tree moved after a kill, a rename-style save moving the file off the locked inode, bytecode after a `git restore` that lands in the mutated file's second. Each names the paths it binds. In `investigate-not-editing-the-file-in-place.md`: rewrite the list of guards the in-place design needs to the ones that remain. Then `rg -ni 'items? \d+' docs/backlog docs/adr` and check every number still points at the item it means.
- [ ] **Step 6: Surrogate review of the agent-facing text.** Dispatching it is the controller's job, not the implementer's: report that `SKILL.md`, `README.md`, `testing.md` and the backlog files are ready for it.
- [ ] **Step 7: Delete the spec and this plan** with `git rm`, and check `rg -n 'superpowers/(specs|plans)/2026-12-14' .` finds nothing.
- [ ] **Step 8: Final checks.** `env -u PYTHONUNBUFFERED uv run --directory skills/mutation-testing pytest -q`; ruff and black for the skill; `uv run python -m unittest discover -s scripts -t . -p 'test_*.py'`; `uv run python skills/writing-adrs/adr.py check`.
- [ ] **Step 9: Commit.** Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

---

## Intentional Decisions

*(Populated during review — reviewers must not re-raise these)*

- No separate worktree: the session may push only to `claude/exciting-edison-mtyejm`, and the pull request is already open from it.
- `SKILL.md` changes in Task 6, not as pre-work: a drift test ties it to `mutate.py`, so it cannot change before the code.
- ADR 043 is written in Task 5, not as pre-work: the spec already carries the decision to every executor.
- The spec and plan are deleted in the last task although the pull request is already open; `AGENTS.md` wants them gone before the merge.
- macOS is not run in CI here. The probe and the `waitid` fallback are tested on Linux with the system call stubbed; a `pr.yml` macOS job stays in the backlog.
- Recovery after a kill does not set the original modification time back, and does not refuse where the file changed after the mutation. Both are accepted in the spec and ADR 042.
- A moved work tree and a mirror push are accepted costs, stated in the spec.
- `SKILL.md` and `README.md` still describe `--restore` between Task 4 and Task 6. Nothing ships from the branch in between.

## Self-Review Checklist

- [ ] Does the plan header include a `**Worktree:**` field naming the existing worktree and branch?
- [ ] Does every commit step remind the agent to run `git status` first?
- [ ] Does the plan include an Intentional Decisions section?
- [ ] Does the final task delete the plan file?
- [ ] Is every spec section covered by a task?
