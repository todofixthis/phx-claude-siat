---
name: dependency-supply-chain-check
description: Use when reviewing a dependency update for tampering before it merges — a GitHub Action pinned to a new digest, or an npm or PyPI package moving to a new version — and when a weekly dependency review reaches the supply-chain step
---

# Dependency supply-chain check

A version bump can carry a hijacked release: a tag moved to another commit, a package
published from a stranger's machine, or an install script added between versions. A
bundled tool runs five checks for these and reports; it changes nothing. You decide what
each finding means and say so in the review.

This skill's directory is `${CLAUDE_SKILL_DIR}`. If that shows a variable's name and
not a path, your harness has not filled it in: wherever the name appears below, use
the directory your harness reported for this skill, the one holding this `SKILL.md`.

The tool needs `python3` (3.10 or newer) and `git` on `PATH`, and network access to
`registry.npmjs.org`, `pypi.org` and `github.com`.

## What it covers

| Ecosystem | Packages from | Checks |
|---|---|---|
| GitHub Actions | `uses:` lines in workflow and action files | digests |
| npm | `registry.npmjs.org`, whichever client installs them: npm, pnpm, Yarn or Bun | provenance, tarball diff |
| PyPI | `pypi.org`, whichever client installs them: pip, uv or Poetry | provenance, file diff for one platform |

Each command is named for its ecosystem, and nothing else has one. Cargo, Go modules,
Maven, RubyGems, NuGet, container images, Terraform providers, git or URL dependencies,
private registries and mirrors all go unchecked. A clean run
covers only the packages you name in it, never the rest of the lockfile. When an update
reaches anything outside this table, say in the review that the tool doesn't cover it and
what you checked by hand instead.

## Before you run it

- **Check out the update's branch** (`gh pr checkout N`). `actions-digests` reads the
  files in the working directory, so on the base branch it checks the old pins.
- **Pass only the files the update changed:** `git diff --name-only BASE...HEAD -- '*.yml'
  '*.yaml'`, which takes in `action.yml` too. A finding on a line the update didn't
  touch was there before it; report it separately.
- **OLD and NEW are exact versions,** as the lockfile resolves them, not the range in
  `package.json` or `pyproject.toml`. For a lockfile update that moves many packages,
  check the direct dependencies first.
- **`--repo` comes from a source you already trust:** the previous release's provenance,
  which `--previous` reads for you, or a repository you know. Never take it from the new
  release's `package.json` or project URLs, which whoever published the release controls.
- **`--workflow` takes what the ecosystem records:** the workflow's path for npm
  (`.github/workflows/release.yml`), its file name alone for PyPI (`release.yml`).

## Checks

| Check | Run | Finds |
|---|---|---|
| `actions-digests` | `python3 ${CLAUDE_SKILL_DIR}/check.py actions-digests FILE...` | An action whose digest is not the commit its version comment's tag points at upstream, a tag that no longer exists, a pin with no version comment, an action not pinned to a digest |
| `npm-provenance` | `python3 ${CLAUDE_SKILL_DIR}/check.py npm-provenance NAME@NEW --previous OLD` | A release with no provenance, provenance for another tarball, a repository or workflow other than the previous release's, and a release that dropped trusted publishing; add `--repo OWNER/REPO` and `--workflow PATH` to compare with a source you know as well |
| `npm-diff` | `python3 ${CLAUDE_SKILL_DIR}/check.py npm-diff NAME OLD NEW` | A download that does not match the registry's sha512, an install script that is new or changed, and every file added, removed or changed apart from the version number |
| `pypi-provenance` | `python3 ${CLAUDE_SKILL_DIR}/check.py pypi-provenance NAME==NEW --previous OLD` | A release with no attestations, an attestation for another file, files attested beside files that aren't, files from more than one publisher, and a repository or workflow other than the previous release's; `--repo` and `--workflow FILE` work as for npm |
| `pypi-diff` | `python3 ${CLAUDE_SKILL_DIR}/check.py pypi-diff NAME OLD NEW --python X.Y --platform TAG` | A file that does not match PyPI's sha256, install-time code that is new or changed, a wheel one release has for the platform and the other lacks, and every file added, removed or changed apart from the version number, for the sdist and the wheel pip would install |

Here a digest is the commit SHA an action is pinned to. `actions-digests` skips local
(`./`) and `docker://` actions.

For npm, an install script is any of `preinstall`, `install`, `postinstall` and
`prepare`, and the `node-gyp rebuild` npm runs for a package that ships `binding.gyp`.

For PyPI, install-time code is what an sdist runs when pip builds it (`setup.py` and the
`[build-system]` table in `pyproject.toml`), and what a wheel runs at every Python start
once installed (a `.pth` file, `sitecustomize.py` or `usercustomize.py` at its root or in
`.data/purelib` or `.data/platlib`).

`pypi-diff` compares the sdist and the one wheel pip would install for a CPython version
and a wheel platform tag, such as `manylinux_2_28_x86_64`, `musllinux_1_2_aarch64`,
`macosx_14_0_arm64` or `win_amd64`. Left out, `--python` is the Python running the tool
and `--platform` is the machine it runs on; on Linux without glibc, such as Alpine, give
`--platform`. Give the environment the dependency is deployed to, not the machine you
review on, and run once for each when there are several. A wheel with no counterpart is
compared against nothing, so its install-time code still shows.

Each diff prints up to 400 diff lines in all, then counts the rest; raise the limit with
`--max-lines`. Each list of files stops at 50 entries, and a changed binary file is listed
with no diff. Each refuses a download over 100 MiB; raise that with `--max-bytes`.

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
Both diffs also exit 1 when files changed beyond the version number, which most real
releases do; read the listed files and the diff.

A finding is a reason to look, not a verdict. Before you call one malicious, look for an
ordinary cause and name it in the review:

- **A pass on a bot's digest bump:** Renovate or Dependabot copies the commit the tag
  pointed at when it opened the PR, so `actions-digests` passing shows only that it
  copied it.
  Compare OLD..NEW on GitHub and check the new commit is on the action's default branch
  or in a release.
- **A digest that doesn't match its tag:** the maintainer may have moved the tag for a
  patch release. A moved tag whose new commit you can't account for is the attack this
  check exists for.
- **A changed repository or workflow:** projects rename and move their release workflows.
  Look for the change in the project's own release notes or history.
- **No provenance, or trusted publishing dropped:** it matters when the previous release
  had it, because a stolen token publishes without the project's workflow. When neither
  release has provenance, the tool says so with a ⚠️ and exits 0. PyPI accepts
  attestations only from trusted publishing, so there losing one is losing the other.
- **Unattested PyPI files beside attested ones, or more than one publisher:** someone
  uploaded a file outside the release workflow, by hand or with a token. A maintainer
  sometimes adds a wheel built elsewhere; ask which file and why before you accept it.
- **A new or changed build backend or `setup.py`:** projects switch backends, say from
  setuptools to hatchling, and say so in their release notes. Read the new `setup.py` in
  full, and treat a backend you don't recognise, or one loaded from the sdist itself
  (`backend-path`), as you would a new install script.
- **A new or changed `.pth` or `sitecustomize`:** some packages ship a `.pth` on purpose,
  to add a path or a coverage hook. A line in one that starts with `import` runs code at
  every Python start, which is the strongest PyPI signal.
- **No wheel fits:** the ⚠️ means pip builds this platform's install from the sdist, so
  the sdist's install-time code is what runs. If you expected a wheel, check `--python`
  and `--platform`.
- **A new install script:** read it in the `npm-diff` output. One that downloads or runs
  anything outside the package is the strongest signal of the three.
- **Changes beyond the version number:** expected for a feature release. Read the
  changed files against the release notes, and call out code the notes don't explain.

Report what you found and what you checked; don't edit the update to make a finding go
away.

## Limits

- The tool reads provenance but doesn't verify its Sigstore signature, which needs a
  library it would have to install. For npm, `npm audit signatures`, run in a project
  with the package installed, does that; for PyPI, the `pypi-attestations` tool does.
- A PyPI publisher is PyPI's record of the trusted publisher that uploaded the file, so
  the check trusts pypi.org's answer as `actions-digests` trusts github.com's.
- The diffs read the files the registry publishes. They don't show what a build or a
  binary does, and `pypi-diff` doesn't follow a build backend into other files it runs,
  which are listed with every other change.
- `pypi-diff` skips every wheel but the one it picks, so a tampered wheel for a platform
  you didn't give passes.
- `actions-digests` trusts github.com's answer for a tag. It catches a pin that disagrees with
  the tag, not a tag an attacker moved before the pin was written.
