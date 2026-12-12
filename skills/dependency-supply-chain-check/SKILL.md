---
name: dependency-supply-chain-check
description: Use when reviewing a dependency update for tampering before it merges — a GitHub Action pinned to a new digest, or an npm package moving to a new version — and when a weekly dependency review reaches the supply-chain step
---

# Dependency supply-chain check

A version bump can carry a hijacked release: a tag moved to another commit, a package
published from a stranger's machine, or an install script added between versions. A
bundled tool runs three checks for these and reports; it changes nothing. You decide what
each finding means and say so in the review.

This skill's directory is `${CLAUDE_SKILL_DIR}`. If that shows a variable's name and
not a path, your harness has not filled it in: wherever the name appears below, use
the directory your harness reported for this skill, the one holding this `SKILL.md`.

The tool needs `python3` (3.10 or newer) and `git` on `PATH`, and network access to
`registry.npmjs.org` and `github.com`.

## Before you run it

- **Check out the update's branch** (`gh pr checkout N`). `digests` reads the files in
  the working directory, so on the base branch it checks the old pins.
- **Pass only the files the update changed:** `git diff --name-only BASE...HEAD -- '*.yml'
  '*.yaml'`, which takes in `action.yml` too. A finding on a line the update didn't
  touch was there before it; report it separately.
- **OLD and NEW are exact versions,** as the lockfile resolves them, not the range in
  `package.json`. For a lockfile update that moves many packages, check the direct
  dependencies first.
- **`--repo` comes from a source you already trust:** the previous release's provenance,
  which `--previous` reads for you, or a repository you know. Never take it from the new
  release's `package.json`, which whoever published the release controls.

## Checks

| Check | Run | Finds |
|---|---|---|
| `digests` | `python3 ${CLAUDE_SKILL_DIR}/check.py digests FILE...` | An action whose digest is not the commit its version comment's tag points at upstream, a tag that no longer exists, a pin with no version comment, an action not pinned to a digest |
| `provenance` | `python3 ${CLAUDE_SKILL_DIR}/check.py provenance NAME@NEW --previous OLD` | A release with no provenance, provenance for another tarball, a repository or workflow other than the previous release's, and a release that dropped trusted publishing; add `--repo OWNER/REPO` and `--workflow PATH` to compare with a source you know as well |
| `diff` | `python3 ${CLAUDE_SKILL_DIR}/check.py diff NAME OLD NEW` | A download that does not match the registry's sha512, an install script that is new or changed, and every file added, removed or changed apart from the version number |

Here a digest is the commit SHA an action is pinned to. `digests` skips local (`./`) and
`docker://` actions.

An install script is any of `preinstall`, `install`, `postinstall` and `prepare`, and the
`node-gyp rebuild` npm runs for a package that ships `binding.gyp`.

`diff` prints up to 400 diff lines in all, then counts the rest; raise the limit with
`--max-lines`. Each list of files stops at 50 entries, and a changed binary file is listed
with no diff. It refuses a tarball over 100 MiB; raise that with `--max-bytes`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Every check passed |
| 1 | Findings to review |
| 2 | The check could not run |
| 3 | Bad arguments |

A 2 is not a pass, and doesn't merge. Read the stderr line: `no such URL` with a
version in it usually means a mistyped version. Say which check couldn't run.

## Reading the output

Each ❌ line is a finding. A ⚠️ line is worth reading but doesn't change the exit code.
`diff` also exits 1 when files changed beyond the version number, which most real
releases do; read the listed files and the diff.

A finding is a reason to look, not a verdict. Before you call one malicious, look for an
ordinary cause and name it in the review:

- **A pass on a bot's digest bump:** Renovate or Dependabot copies the commit the tag
  pointed at when it opened the PR, so `digests` passing shows only that it copied it.
  Compare OLD..NEW on GitHub and check the new commit is on the action's default branch
  or in a release.
- **A digest that doesn't match its tag:** the maintainer may have moved the tag for a
  patch release. A moved tag whose new commit you can't account for is the attack this
  check exists for.
- **A changed repository or workflow:** projects rename and move their release workflows.
  Look for the change in the project's own release notes or history.
- **No provenance, or trusted publishing dropped:** it matters when the previous release
  had it, because a stolen token publishes without the project's workflow. When neither
  release has provenance, the tool says so with a ⚠️ and exits 0.
- **A new install script:** read it in the `diff` output. One that downloads or runs
  anything outside the package is the strongest signal of the three.
- **Changes beyond the version number:** expected for a feature release. Read the
  changed files against the release notes, and call out code the notes don't explain.

Report what you found and what you checked; don't edit the update to make a finding go
away.

## Limits

- The tool reads provenance but doesn't verify its Sigstore signature, which needs a
  library it would have to install. `npm audit signatures`, run in a project with the
  package installed, does that.
- `diff` reads the files npm publishes. It doesn't show what a build or a binary does.
- `digests` trusts github.com's answer for a tag. It catches a pin that disagrees with
  the tag, not a tag an attacker moved before the pin was written.
