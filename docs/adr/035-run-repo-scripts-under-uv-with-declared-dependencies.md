---
status: Accepted
date: 2026-10-08
scope: [.agents/skills/releasing/, .githooks/pre-commit, .github/workflows/pr.yml, .github/workflows/release.yml, AGENTS.md, scripts/]
summary: Let scripts/ import anything declared in scripts/pyproject.toml under the root uv workspace, and run every script as `uv run python -m scripts.<area>.<name>` from the repo root — never per-script PEP 723 metadata, never bare python3, and never an import missing from the declaration.
revisit-when: A site under scripts/ hand-parses a grammar a declarable library parses, or the substring match validate_manifests.py runs against pr.yml causes a miss in practice.
---

# 035: Run repo scripts under uv with declared dependencies

## Context

[ADR 007][] keeps every import under `scripts/` in the standard library, so the scripts
run unaided in any clone, CI job, and git hook, with nothing to install. [ADR 011][] made
`scripts/` a package, run as `python3 -m scripts.<area>.<name>`, so one frontmatter parser
serves every caller. [ADR 031][] then made `scripts/` a uv workspace member with no
dependencies.

[ADR 034][] has that parser import PyYAML, and `scripts/frontmatter.py` is a symlink to it
([ADR 023][]). `validate_manifests.py`, `backlog.py`, and their tests import the parser,
either through that symlink or through `adr.py`, which reaches it the same way. So they
import PyYAML. ADR 007 forbids that, and bare `python3` cannot resolve it.

This ADR restates ADR 007 and ADR 011 with those claims replaced, and supersedes both.

## Options

### Option 1: Do nothing

Keep ADR 007 and ADR 011 as written.

**Pros:** Scripts keep running under bare `python3` from any clone.
**Cons:** `scripts/` can no longer share the parser. Either `validate_manifests.py` needs
its own copy, which brings back the duplication removed by ADR 011, or ADR 034 cannot be
implemented as decided.
**Risks:** The copy keeps parsing skill frontmatter by hand, and skill frontmatter is as
much YAML as ADR frontmatter is.

### Option 2: Declare dependencies, run every script under `uv run` (Accepted)

`scripts/pyproject.toml` declares PyYAML. Every caller runs
`uv run python -m scripts.<area>.<name>`: `pr.yml`, `release.yml`, the pre-commit hook,
and the `releasing` skill.

**Pros:** One invocation for every script, and imports resolve the same way in CI, in the
hook, and in a shell.
**Cons:** Every caller changes. The pre-commit hook needs `uv`, and syncs the workspace on
its first run in a clone.
**Risks:** A cold resolve on a slow or absent network stalls a commit. ADR 007 identified
this risk.

### Option 3: Run under `uv` only the scripts that import the parser

`validate_manifests.py`, `backlog.py`, and their tests move to `uv run`. The other scripts
stay on bare `python3`.

**Pros:** Scripts that need no dependency keep running unaided.
**Cons:** Two invocations, and which one a script needs depends on an import chain
invisible to the caller.
**Risks:** If a script gains an import through `scripts.frontmatter`, it fails under
`python3` wherever its callers were not updated.

## Decision

Option 2. ADR 034 makes `uv` a requirement wherever the tool runs. The scripts that import
the parser are the scripts run most by CI and the hook. So the property protected by
ADR 007, running unaided under `python3`, is already gone where it mattered. Option 3
keeps that property for the other scripts, at the cost of a second invocation chosen by an
import chain invisible to the caller. Option 1 brings back the duplication removed by
ADR 011.

The rest of ADR 007 and ADR 011 carries forward, including the reasoning. A dependency goes
in `scripts/pyproject.toml`, the root project that ADR 031 built, and never in per-script
PEP 723 metadata. A script does not import anything undeclared in that file. An import
that resolves only because another workspace member installed it passes under `uv run`,
but breaks the day that member drops the dependency. Scripts run as modules from the
repository root, as ADR 011 decided. The suite runs as
`uv run python -m unittest discover -s scripts -t . -p 'test_*.py'`. Shared code goes in
the narrowest package that contains every module importing it.

ADR 007's standing question carries over too, as the first half of the trigger above. It
is asked at every change under `scripts/`: does anything there approximate a grammar, such
as a glob, a semver range, or a TOML subset, instead of parsing it? Now that a dependency
is only a declaration away, a hand-written grammar is a choice to justify, not a
constraint to accept. The answers so far:

- 2026-08-10 (ADR 007): `scope` matching compares string prefixes, and recognises glob
  characters only to reject them. That is not parsing.
- 2026-09-03 (ADR 007): `scripts/frontmatter.py` approximated YAML. ADR 034 answered it.

## Consequences

- The change that implements ADR 034 corrects `pr.yml`, `release.yml`,
  `.githooks/pre-commit`, the `releasing` skill, `AGENTS.md`, the README, and the module
  docstrings that give the invocation or cite ADR 007's stdlib-only rule. `release.yml`
  does not set up `uv` today. It gains that step before its `scripts/` call, or the
  release fails on `main`.
- [ADR 006][] accepted a substring match against `pr.yml` because the repository had no
  YAML dependency. It has one now, so that blind spot is a choice rather than a
  constraint. This ADR does not revisit it.

[ADR 006]: 006-validate-the-declaration-to-catch-mirror-drift.md
[ADR 007]: 007-keep-repo-scripts-stdlib-only.md
[ADR 011]: 011-make-scripts-a-package.md
[ADR 023]: 023-let-a-shipped-tool-write-what-it-wholly-owns.md
[ADR 031]: 031-adopt-a-uv-workspace-at-the-repository-root.md
[ADR 034]: 034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md
