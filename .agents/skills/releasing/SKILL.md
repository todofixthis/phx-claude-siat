---
name: releasing
description: Use when cutting a release of this plugin — taking the changes on `develop` to a new version on `main` — or a pre-release of one.
---

# Releasing

Drive Phase 1 of the gitflow release: open the `develop`→`main` PR. When a human merges
it, the `release` GitHub Actions workflow finishes the release — tag, GitHub Release,
back-merge — as the App. The release notes come from `phx:writing-release-notes`; this
skill owns the version number and every piece of version metadata that skill leaves to
its caller.

**Announce at start:** "I'm using the releasing skill to cut the release."

**The one hard rule: never skip the validation gate.** It runs before Phase 1 mutates
anything, and any failure stops the release. Skipping it because the tree "looks clean"
or the change is "small" is still skipping it — don't.

## Preconditions

`phx:writing-release-notes` and `phx:creative-commits` must resolve. Both are plugin
skills (`phx:` prefix); this skill is a project skill (unprefixed) and loads from the
working tree either way, so a cached plugin serves the release fine. The exception is a
release that changes one of those two. Check what will ship, not what the clone last
saw: `git fetch origin`, then
`git diff --stat origin/main..origin/develop -- skills/writing-release-notes skills/creative-commits`.
Where that is non-empty, the release must be cut by the skill it is about to ship rather
than the one already published, and the maintainer may already have launched with
`--plugin-dir ./`. Find out before asking: load each changed skill, read the base directory
it reports, and act on nothing it says until Phase 1 reaches it, where you invoke it as
normal.

- **Under this checkout's `skills/`:** the working tree is live, but skills register at
  session start, so a change pulled since then is not served. Where the diff touches the
  skill's `SKILL.md`, read it with `git diff origin/main..origin/develop -- skills/<name>/SKILL.md` and
  check the loaded text carries it. Its other files are read from disk when used and need
  no check. Where the loaded text is current, carry on. Where it isn't, the working tree
  needs the change before a reload can serve it. Run the validation gate's first two
  checks now, stopping where they stop: on `develop` with a clean working tree, then
  `git pull --ff-only` if local `develop` is behind `origin/develop`. Then ask the
  maintainer to run `/reload-plugins`, and load the skill again.
- **Anywhere else** — under `…/plugins/cache/…`, under another checkout, or
  `Unknown skill`: this tree is not what serves it. Stop and ask the maintainer to
  relaunch from this checkout with `--plugin-dir ./`.

## Inputs (both optional)

- **`version`** — an explicit new version that overrides the computed one (the semver
  level from `writing-release-notes` then becomes advisory only).
- **`model`** — passed through to `phx:writing-release-notes` for its gather subagents
  (cost control).

## Model of the flow

`main` is the stable branch the marketplace serves — the marketplace entry pins that ref
(ADR 010), so the repository's default branch does not decide what ships; `develop`
is integration. A release is the `develop`→`main` PR. The unreleased range is always
`base = origin/main`, `HEAD = develop` — tag-independent, so it works even with no tags
yet. Tags are a version→commit record, not the range source.

**Resolve `main` as `origin/main` after fetching — never the local `main` branch.** This
flow never checks out, builds from, or commits to `main`; it only reads it as a reference
point, so local `main` sits wherever an earlier release left it. A stale local `main`
fails silently in both directions: the divergence check passes when it should fail, and
the notes range widens back over released commits and re-reports them as new. Reading
`origin/main` also means no gate check ever checks out or updates a local branch, and it
works in fresh clones and worktrees, where a local `main` may not exist at all and the
check would error outright rather than pass. Leave local `main` alone — it is unused, not
broken.

## Phase 1 — prepare (on `develop`)

1. **Run the validation gate (below). Stop on any failure** — before anything mutates.
2. Run `phx:writing-release-notes` with `base = origin/main` and `prerelease = false`
   (pass `model` through) → the notes and an advisory semver level. `prerelease` is
   always false here: `main` takes only `X.Y.Z` versions, and a pre-release goes through **Cutting
   a pre-release** instead (ADR 045).
3. **Compute the new version and confirm.** Read the version in `.claude-plugin/plugin.json`
   and apply the
   level: patch bumps Z; minor bumps Y and resets Z to 0; major bumps X and resets Y and
   Z to 0. The `version` input overrides. (The `0.y.z` carve-out never applies — the
   plugin is past `1.0.0`.) If the level is absent or ambiguous, require an explicit
   `version` rather than guessing. Now evaluate the gate's version check (greater than
   `origin/main`'s, not already tagged) against this chosen number — still before any
   mutation.
   **Then check for an ADR format break (ADR 047).** Run
   `git diff --name-only --diff-filter=A origin/main...HEAD -- skills/writing-adrs/migrations skills/writing-adrs/tests/fixtures/corpora`.
   Take each `migrations/<v>.md` and each `corpora/before-<v>/` it lists, and run
   `git tag -l <v>`. A `<v>` that is already a tag is a playbook written after its
   release: ignore it. A `<v>` that is no tag means this release makes `adr.py check`
   reject an ADR the previous release accepted, and it must equal the version just
   computed. Such a release needs all three of
   `skills/writing-adrs/migrations/<version>.md`,
   `skills/writing-adrs/tests/fixtures/corpora/before-<version>/` and that corpus's entry
   in `EXPECTED` in `skills/writing-adrs/tests/test_migrations.py`. If one is missing, or
   `<v>` is another version, stop: the release is not ready. Otherwise make the notes'
   breaking-change entry link the playbook at the release tag and carry no migration
   steps of its own. Where the diff lists no untagged `<v>`, the release is no format
   break and this check asks nothing.
   Confirm with the maintainer **both** the version **and** that the notes contain
   nothing embargoed or security-sensitive that `writing-release-notes` flagged — before
   anything is placed or published.
4. **Prepend the entry to `CHANGELOG.md`** (Keep-a-Changelog; create the file if absent,
   matching the `writing-release-notes` template including its Breaking-changes block):
   the generated notes go under a heading of the new version + today's date. There is no
   `[Unreleased]` section — the changelog records released versions only (ADR 002).
5. **Bump `plugin.json`** to the new version — and **only** there; the marketplace entry
   carries no version (ADR 001). Replace the version string in place rather than
   re-serialising the file — `json.dumps` and `jq .` both reformat it, expanding the
   `keywords` array across several lines and burying the one line that changed.
6. **Commit** the prep (`CHANGELOG.md` + `plugin.json`) via `phx:creative-commits` on
   `develop`; push, and verify the push succeeded before continuing.
7. **Open the PR** `develop`→`main` with the notes as the body
   (`gh pr create --base main --head develop`). If an open `develop`→`main` PR already
   exists (a prior aborted run), update its body rather than creating a duplicate. Tell
   the maintainer the PR is ready, report its URL, and stop. Both rulesets set
   `allowed_merge_methods: ["merge"]`, so GitHub refuses squash and rebase — which matters
   because a merge commit keeps `develop`'s tip a parent of `main`, leaving the CI
   back-merge no content to carry, where a replay under new SHAs would conflict.
   Both also require review threads resolved, so comments left on the release pull
   request block its own merge. Read `gh pr view <N> --json mergeable,mergeStateStatus`
   before reporting: green checks with `BLOCKED` is usually an unresolved thread, though a
   changes-requested review or a branch behind its base does the same. Say which it is,
   rather than leaving the maintainer at a greyed-out button.

## After merge — CI publishes

Merging the release PR triggers `.github/workflows/release.yml`, which as the App tags
the merge commit `X.Y.Z` (unsigned annotated), publishes the GitHub Release from the
CHANGELOG top entry, and back-merges `main`→`develop`. The skill's work ends at Phase 1;
read the run's outcome yourself rather than asking the maintainer:
`gh run list --workflow=Release --branch main --limit 1` reports the conclusion, and is
the whole check once the run has finished.

While one is still going, bound the wait rather than watching it open-endedly — the job
usually takes under a minute, but a queued runner can stall indefinitely and the default
watch prints every step of every poll:

```bash
timeout 300 gh run watch <id> --compact --exit-status
```

`--compact` drops all but the relevant and failed steps, `--exit-status` makes a failed
run a non-zero exit, and `timeout` caps the wait. Read the exit code rather than the
output: `0` succeeded, `124` means it is still running at the cap (report that and stop
— don't re-watch), anything else is a failed run to triage below.

### After a successful run

Three steps a green conclusion does not cover:

- **Fast-forward local `develop`.** CI pushed the back-merge, so the local branch is
  behind by at least that commit. `git pull --ff-only` — the session that cut the
  release is usually the one that keeps working in the repo, and the next gate reads
  `origin/main` against a `develop` that must be current.
- **Read the run's annotations.** They carry deprecation notices and step warnings that
  do not fail the run and never appear in the conclusion, so nothing else surfaces them
  until the deprecated input is removed and a release breaks:

  ```bash
  gh api /repos/{owner}/{repo}/commits/<merge-sha>/check-runs \
    --jq '.check_runs[] | "\(.name)\t\(.output.annotations_count)\t\(.output.annotations_url)"'
  ```

  Fetch the `annotations_url` of any run with a non-zero count. Report what they say;
  don't fix them mid-release.
- **References to close?** Rarer since ADR 020: deferred work is a file under
  `docs/backlog/`, so a `#NNN` the notes cite is usually a pull request. `gh issue view`
  and `gh issue close` resolve a pull-request number through the same endpoint rather than
  refusing it, so closing one by number closes the wrong object and reports success.
  Resolve every reference before acting on any:

  ```bash
  gh api /repos/{owner}/{repo}/issues/<NNN> --jq 'has("pull_request")'
  ```

  Read the exit code first: non-zero means the lookup did not answer — a stale reference or
  a failed call — so check that number by hand and never close it. A zero exit answers for
  **this** repository and nothing else: issues and pull requests share one number sequence
  per repository, so a bare `#NNN` that means another repo's issue resolves here to
  whatever local object holds that number, and answers confidently about the wrong one.
  Confirm the reference is ours before acting on it. Then `true` is a pull request, so
  leave it alone, and `false` is an issue to close with a link to the Release:
  `gh issue close <NNN> --comment "Released in X.Y.Z: <release-url>"`.

### If the run fails

**Triage before touching anything.** Read the failing step —
`gh run view <id> --log-failed` — and classify it:

- **Transient** (network, a GitHub API blip, a token that failed to mint): re-run with
  `gh run rerun <id> --failed`. Every step self-guards, so the re-run redoes only what
  is missing.
- **Anything else** — a version mismatch, a back-merge conflict, a rejected push —
  report the failing step to the maintainer and stop. The pushes below need the App or a
  `develop` bypass you do not have, so doing them by hand mostly fails again, more
  confusingly.

Once the cause is fixed, re-running the workflow is the way back. The by-hand path is
for when it cannot run at all:

- **Tag missing?** `git tag -a X.Y.Z -m "Release X.Y.Z" <merge-commit-oid>` then
  `git push origin X.Y.Z`. Read the merge commit from
  `gh pr view <N> --json mergeCommit`. A hand-cut tag is signed (local `tag.gpgsign`);
  a mix of signed and unsigned release tags is fine, since signing is unenforced.
- **Release missing?** `gh release create X.Y.Z --notes-file notes.md`, notes from
  `uv run python -m scripts.ci.release_notes --out notes.md`.
- **Back-merge missing?** From `develop`: `git fetch origin && git merge --no-edit origin/main && git push`.
  Verify on the remote:
  `git fetch origin && git merge-base --is-ancestor origin/main origin/develop`.
- **Steps still owed.** Nothing on this path passes through **After a successful run**, so
  a release finished by hand has done none of them. Go back and work that section.

## Validation gate

Run before Phase 1 mutates anything; **any** failure stops the release. Start with
`git fetch origin --tags` — every check below reads `origin/main`, and the fetch is the
only way it is current:

- on `develop`, with a clean working tree;
- local `develop` matches `origin/develop`. Fast-forward it if it is merely behind —
  someone pushed from elsewhere — and stop if the two have diverged. Left unchecked, a
  stale local `develop` silently narrows the notes range, so the CHANGELOG entry is
  written missing those commits and the step 6 push then fails *after* the entry is
  committed;
- `origin/main` is an ancestor of `develop`
  (`git merge-base --is-ancestor origin/main develop`) **and** `develop` has commits
  beyond `origin/main`. The usual cause of failure is a failed CI back-merge; the
  other is a hotfix committed to `main` that never came back. Either way, stop and tell
  the maintainer to merge `origin/main` into `develop` first. If `develop` has no new
  commits, there is nothing to release;
- `gh auth status` succeeds and a GitHub remote exists;
- the GitHub settings match `infra/github/` (ADR 037). The release's last step is the
  App's back-merge push to `develop`, which only `develop_bypass_app_ids` lets through; a
  bypass removed outside Terraform shows only in a plan, and otherwise first shows as that
  push refused after the release has merged. Only the maintainer's main checkout holds
  `infra/github/terraform.tfstate`. Invoking this skill is the maintainer asking for this
  plan, so AGENTS.md's GitHub settings section doesn't need a separate request. Where
  `infra/github/terraform.tfstate` exists in your own working tree (never another
  checkout's, even one you can reach by path), run
  `terraform -chdir=infra/github init -input=false && terraform -chdir=infra/github plan -input=false -detailed-exitcode`
  from it, on the up-to-date `develop` the checks above require, and read the exit code:
  0 passes; 2 means the live settings differ from `develop`, so stop and report the plan,
  never applying it yourself. That is either a change made outside Terraform or a merged
  infra PR nobody has applied; either way the maintainer applies from an up-to-date
  `develop` (or fixes `infra/github/` by PR first) and reruns the release. 1 is an error,
  so stop and report it. Where the state file is missing (a worktree, another clone, a
  cloud session) or terraform isn't installed, give the maintainer
  `git fetch origin && git switch --detach origin/develop`, those commands, and
  `git switch -` to return, all to run in their main checkout; detaching works even while
  a worktree has `develop` checked out. Continue only once they confirm the plan showed
  no changes;
- the manifests and skill frontmatter validate —
  `uv run python -m scripts.ci.validate_manifests`, checking the exit code explicitly. This is
  the same script CI runs on every PR, so the rules — valid JSON, the ADR 001 no-`version`
  invariant, skill frontmatter, declared tooling gated — live in one place and cannot
  drift from what CI enforces (ADR 005). Running it here fails *before* step 4 mutates
  anything, rather than on the release PR after the CHANGELOG is already committed;
- the chosen version is greater than `origin/main`'s current version and not already
  tagged. (The number isn't known until step 3, so this check is evaluated there — still
  before the first mutation in step 4.)
- every skill package's tests pass. Run this **from the repo root**, and read its exit
  status rather than its output:

  ```bash
  failed=""
  for skill in skills/*/; do
    [ -f "${skill}pyproject.toml" ] || continue
    if (cd "$skill" && timeout 300 uv run pytest); then echo "✅ $skill"
    else echo "❌ $skill"; failed="$failed $skill"
    fi
  done
  [ -z "$failed" ] || echo "❌ failed:$failed"
  [ -z "$failed" ]
  ```

  The `cd` is what makes this work: `--project` selects the environment, but pytest still
  collects from the working directory, so one run from the repo root pulls every skill's
  tests in under one skill's configuration and dies on collection. The directory list is
  derived, so a skill that starts shipping a `pyproject.toml` is picked up without
  editing this file. `pr.yml` derives its list the same way. The one entry still added by
  hand is the skill's line in the root `pyproject.toml`'s workspace members, and the
  `manifests` job fails where it is missing.

  A failing skill is not always a failing test: `uv run pytest` installs the whole dev
  group first, so a corrupt cache entry or an unpackable wheel fails that skill over a tool
  the tests never call. One concrete shape: a globally `uv tool install`-ed `pytest`
  shadows the workspace's own `.venv/bin/pytest` if `uv sync --locked` hasn't run at the
  repo root yet this session — the symptom is `ModuleNotFoundError` for a skill's own
  declared dependency (e.g. `emoji` for `creative-commits`; any skill's own dependency
  shows the same symptom) on a skill with nothing wrong, while a stdlib-only skill passes
  right alongside it, by accident, since it needed no workspace interpreter to begin
  with. Confirm with `which pytest`: a hit outside the repo's `.venv` is the shadow.
  **Run `uv sync --locked` at the repo root and re-run the loop before concluding
  anything else.** If the same error survives that, the dependency really is missing or
  misdeclared — fix that skill's `pyproject.toml` rather than re-running the sync again.
  Read the output before stopping the release — a test failure stops it, a toolchain
  failure is yours to clear and re-run.

  This covers tests only, and CI is no substitute for them: its `python` job is
  path-filtered, so a release touching nothing under a skill skips that job and `gate`
  passes the skip, where this run is unconditional. CI's `uv lock --check`, `ruff` and
  `black` steps are skipped the same way and are deliberately not reproduced — a lint
  slipping through costs a follow-up, where a failing test ships broken. Nor does CI
  check the version bump above: `validate_manifests.py` has no git access and checks
  semver *shape* only, so an unbumped or already-tagged release PR goes green. Both
  bullets look redundant with CI and are not.

  A skill shipping a `package.json` ships tooling too, and this loop will not see it.
  Give it its own command when the first one appears.

## Cutting a pre-release

Where the maintainer asks for a pre-release, such as an alpha, a beta or a release
candidate, follow this section instead of Phase 1. A pre-release is a tag on a commit no
branch holds, reached only by someone who names the tag (ADR 045). Never put a
pre-release version on `develop` or `main`, and never open a pull request for one.
Preconditions apply for `phx:writing-release-notes` alone. The Edge cases below are
Phase 1's, except that a dirty tree stops a pre-release too.

1. With a clean tree, run `git fetch origin --tags && git switch --detach origin/develop`, and `git switch -` once the pre-release is done. Run only these
   checks from the validation gate: **the manifests and skill frontmatter validate**,
   and **every skill package's tests pass**. Then check that `gh api repos/todofixthis/phx-claude-siat --jq .permissions.push` prints `true`. The rest of
   the gate protects `main` and `develop`, which a pre-release doesn't touch. Any
   failure stops the pre-release.
2. Run `phx:writing-release-notes` with `base = origin/main` and `prerelease = true`.
   Below the pre-release alert, add an **Install this pre-release** section from the
   template below.
3. Number it `X.Y.Z-LABELN`:
   - `X.Y.Z` is `origin/main`'s version with the notes' level applied, unless the maintainer
     names it. Where the version they name and the level disagree, say so when you confirm.
   - `LABEL` is `alpha`, `beta` or `rc`, as the maintainer asks. Otherwise it is the label of
     the newest pre-release tagged for that `X.Y.Z`, or `beta` where there is none.
   - `N` follows `LABEL` with no separator, as in `9.5.0-beta1`. It is one more than the
     highest already tagged for that `X.Y.Z-LABEL`, compared as a number, or 1.

   Read the tags from `git ls-remote --tags origin`: a local clone can still hold a tag
   that was withdrawn.

   Put that number in place of every `X.Y.Z-LABELN` in the notes. Confirm the version and
   the notes with the maintainer, as in Phase 1's step 3. The tag can't be moved or deleted
   once pushed.
4. Build the commit in a throwaway worktree, then push the tag alone. Run it as one Bash
   call from the repo root, with `version` set and the notes at the absolute path `notes`.
   Keep the `bash -eu` wrapper: a harness can run a command where `set -e` is ignored, and
   a `bash` of its own stops at the first failure wherever it is called from:

   ```bash
   version=X.Y.Z-LABELN notes=/absolute/path/notes.md bash -eu <<'END_OF_BLOCK'
     test -s "$notes"
     test -z "$(grep -E 'X\.Y\.Z-|LABEL' "$notes")"
     base=$(git rev-parse HEAD)
     t=$(mktemp -d)
     trap 'git worktree remove --force "$t"' EXIT
     git worktree add --quiet --detach "$t" "$base"
     sed -i.bak -E "s/(\"version\": \")[^\"]+/\1$version/" "$t/.claude-plugin/plugin.json"
     sed -i.bak "s/\"ref\": \"main\"/\"ref\": \"$version\"/" "$t/.claude-plugin/marketplace.json"
     rm "$t"/.claude-plugin/*.bak
     test "$(git -C "$t" diff --numstat | cut -f1,2 | sort -u)" = "$(printf '1\t1')"
     test "$(git -C "$t" diff --name-only | wc -l)" -eq 2
     git -C "$t" commit --quiet --all -m "Prepare the $version pre-release"
     git -C "$t" tag -a "$version" -m "Pre-release $version"
     git push origin "refs/tags/$version"
     gh api repos/todofixthis/phx-claude-siat/releases --jq .html_url -f tag_name="$version" -f name="$version" -F prerelease=true -f make_latest=false -F body=@"$notes"
     # Stops here even where the next line was pasted indented, and so closed nothing
     exit 0
   END_OF_BLOCK
   ```

   The first two `test` lines stop it on notes that are missing or still hold `X.Y.Z-` or
   `LABEL`, and the last two unless exactly one line changed in each manifest. If it
   fails anywhere, run `git ls-remote --exit-code --tags origin "refs/tags/<version>"`:
   - **Exit 2:** the tag never arrived. Delete the local tag, if there is one, with
     `git tag -d`. If the push got an HTTP 403, this session isn't allowed to push tags, as in
     a cloud session, so don't look for another route: hand the maintainer a script that does
     what the block does, from a fresh clone at the commit you checked, with the notes inside
     it, and do step 5 once they have run it. For any other failure, fix the cause and rerun
     the block under the same number.
   - **Exit 0:** the tag is published. Run
     `gh api repos/todofixthis/phx-claude-siat/releases/tags/<version> --jq .html_url`. Where
     it prints a URL, the pre-release is complete: create nothing more. Only where it fails
     with a 404 is the GitHub Release owed: rerun the block's last `gh api` line, the one
     that creates the Release, by itself, with `version=… notes=…` on a line of their own in
     front of it. Any other failure says nothing about the Release, so fix it and check
     again.
5. Install it from the tag as a tester would, with the Claude Code `add` and `install`
   commands from the notes and `CLAUDE_CONFIG_DIR` set to a new temporary directory.
   `claude plugin list` must show the pre-release's version. If it doesn't, tell the
   maintainer and fix it in the next `LABELN`.

A fix found in a pre-release goes to `develop` by pull request like any other, and then
to the next `LABELN` or the release. The release itself is Phase 1, with its base still
`origin/main`, so its notes cover everything the pre-releases held. It ships `develop`'s
tip, which may have moved since the pre-release: list `git log --oneline <last pre-release tag>..origin/develop` when you confirm the version with the maintainer, and
say which changes no pre-release held.

Template, with `X.Y.Z-LABELN` replaced throughout:

````markdown
### Install this pre-release

**Claude Code.** Skip the first command if you don't have the plugin yet. It uninstalls the
released one:

```bash
claude plugin marketplace remove todofixthis
claude plugin marketplace add todofixthis/phx-claude-siat#X.Y.Z-LABELN
claude plugin install phx@todofixthis
```

Then restart Claude Code. `claude plugin list` should show `X.Y.Z-LABELN`.

**Pi:**

```bash
pi install git:github.com/todofixthis/phx-claude-siat@X.Y.Z-LABELN
```

**OpenCode** (V2, 2.5.1 or later). First take out any copy of phx you have, or OpenCode keeps
using it. Look in `~/.config/opencode/opencode.json` (or `opencode.jsonc`). For each phx entry
in `plugins`, run `opencode plugin remove <entry>`. Delete the path of any phx clone from
`skills`. Then install:

```bash
opencode plugin add github:todofixthis/phx-claude-siat#X.Y.Z-LABELN
```

To check, start OpenCode outside any copy of this repository. Ask your agent to load
`nz-english`, then to read `.claude-plugin/plugin.json` two directories above the skill's base
directory. Its `version` should be `X.Y.Z-LABELN`. If it isn't, an older copy is still
installed.

You stay on this pre-release until you change it: later versions don't arrive by
themselves. For the released version on Claude Code, run the same three commands without
`#X.Y.Z-LABELN`, then restart. To remove the pre-release from Pi, run `pi remove git:github.com/todofixthis/phx-claude-siat`. To remove it from OpenCode, run `opencode plugin remove github:todofixthis/phx-claude-siat#X.Y.Z-LABELN`, then for the released version follow the README's OpenCode steps. Neither deletes `~/.local/share/phx`, which holds
only the plugin's Python environments.
````

## Defaults

- **Tag format:** `X.Y.Z`, or `X.Y.Z-LABELN` for a pre-release, no `v` prefix — matches
  the `plugin.json` version string. CI creates an **unsigned** annotated tag (`git tag -a X.Y.Z -m "Release X.Y.Z"`); the `tags-release` ruleset from `infra/github/` makes
  release tags immutable (no deletion, force-push or move) rather than signed. A
  hand-cut recovery tag is signed by local `tag.gpgsign`, which is harmless since
  signing is unenforced.
- **CHANGELOG.md:** repo root; released versions only; each entry generated fresh at
  release; no `[Unreleased]` section (ADR 002).

## Edge cases

- **No new commits on `develop`:** nothing to release; stop.
- **`origin/main` diverged from `develop`:** stop; the maintainer merges `origin/main`
  into `develop` first (keeps `base = origin/main` an ancestor of `develop` for the notes
  range). Usually a failed CI back-merge, not a hotfix.
- **Chosen version already tagged / not greater than `origin/main`'s:** stop with an
  error.
- **Open `develop`→`main` PR already exists:** reuse it (update the body), don't duplicate.
- **Not on `develop` / dirty tree / `gh` unavailable:** stop before any commit.
- **Plan shows changes or errors:** stop; the maintainer applies or fixes `infra/github/`,
  then the release reruns from the validation gate.
