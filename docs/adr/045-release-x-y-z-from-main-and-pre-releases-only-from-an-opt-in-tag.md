---
status: Accepted
date: 2026-12-27
scope: [.agents/skills/releasing/, .claude-plugin/, CHANGELOG.md, scripts/ci/release_notes.py, scripts/ci/validate_manifests.py, scripts/ci/versions.py]
summary: Publish `X.Y.Z` versions alone from `main`, with every check refusing any other shape there, and publish a pre-release only as an `X.Y.Z-LABELN` tag, `LABEL` being `alpha`, `beta` or `rc`, on a commit that is not on any branch, whose marketplace entry pins that same tag and whose GitHub Release is marked a pre-release, so it reaches only someone who names the tag; never a pre-release version on `develop` or `main`, a second catalogue entry, or a standing pre-release branch.
revisit-when: A tester needs updates without naming each new pre-release, or a pre-release has to carry work that has not merged to develop, or a supported harness can no longer install from a tag, or Claude Code gains a pre-release channel of its own.
---

# 045: Release X.Y.Z from main, and pre-releases only from an opt-in tag

## Context

[ADR 008][] allows only `X.Y.Z` versions, because the marketplace serves whatever `main`
holds and a pre-release had nowhere to sit where only the people who asked for it could
reach it. Its `revisit-when` includes "a release must reach a subset of users by some
mechanism other than a second catalogue entry". That condition has been met: on 2026-12-27
the maintainer asked for a beta of the OpenCode and Pi groundwork ([ADR 044][]), to check
how it behaves in real use before general release. The pull request that built it lists
what the tests did not reach: a real OpenCode or Pi session, and Claude Code running it
from the plugin cache.

ADR 008 depends on the premise that no such mechanism exists. Each harness was tried on
2026-12-27, and each has one:

- **Claude Code** (2.1.358). `claude plugin marketplace add todofixthis/phx-claude-siat#<tag>` reads the catalogue from that tag. The plugin still
  comes from wherever the catalogue's entry points: added at `#9.3.0`, it installed
  9.4.0, because the entry in that tag pins `main` ([ADR 010][]). With the entry in the
  tagged commit pinning the tag instead, a trial `9.5.0-beta.1` installed into the
  plugin cache under that version.
- **Pi** (1.12.0). `pi install git:github.com/todofixthis/phx-claude-siat@<tag>` installs
  the tag and finds every skill, with no `package.json`.
- **OpenCode** (V2, `0.0.0-beta-19271`). A clone checked out at any ref and named in
  `opencode.json`'s `skills` list loads every skill.

So a tag reaches only the people who name it, and `main` and `develop` need no change.

## Options

A tester who names a tag or a commit stays on it under Options 2 and 4: the tester does
not receive the next pre-release or the final release automatically. Pi and OpenCode
behave the same way under every option, so this ranks only Option 3, below.

### Option 1: Do nothing

**Pros:** One version shape, and no second release route to maintain.
**Cons:** The first real use of a change is its release to everyone.
**Risks:** A fault that appears only in the plugin cache or on another harness reaches
every user at their next update, and the fix is another release.

### Option 2: Publish a pre-release as a tag no branch holds (Accepted)

Commit the pre-release version and the entry's new pin on top of `develop`'s tip in a
detached worktree, tag that commit, push only the tag, and publish a GitHub Release
marked as a pre-release.

**Pros:** `main`, `develop` and the checks that guard them are untouched.
**Cons:** Claude Code allows one marketplace per name, so a tester removes the
marketplace before adding the pre-release, and again to go back. Removing it uninstalls
the plugin and deletes its data directory, which today holds the environment and
per-session state, both rebuilt.
**Risks:** No workflow runs on a tag, so only the releaser's own checks run before a
pre-release. A published tag cannot be moved or deleted.

### Option 3: Keep a pre-release branch whose entry pins itself

**Pros:** A tester adds the marketplace once, and later pre-releases arrive as ordinary
updates.
**Cons:** A third long-lived branch that differs from `develop` permanently in two lines,
one of which conflicts at each release's version bump.
**Risks:** The branch has to be moved to each release, or its testers fall behind it.

### Option 4: Test an unreleased commit

Name a commit to Pi and OpenCode. On Claude Code, add a local catalogue whose entry pins
that commit, which also installs into the plugin cache.

**Pros:** Nothing to publish, and nothing permanent.
**Cons:** Each tester writes a catalogue file by hand, and there are no notes to test
against.
**Risks:** The commit still carries the last release's version. Claude Code keys its cache
by version and skips an update whose version is unchanged, so a tester already on 9.4.0
can be running either copy, and a report of a fault in "9.4.0" doesn't say which.

## Decision

Take Option 2. The maintainer asked for a beta release, and what publishing gains over
Option 4 is a version of its own: every install and every report identifies the code it
ran. Occasional pre-releases are too few to justify Option 3's branch. If pre-releases
become frequent enough that re-adding the marketplace is a burden, that is the first
condition in `revisit-when`.

This is an exception to ADR 010, which rejected pinning the entry to a tag because each
release would then edit two places that can disagree. A pre-release's two edits are made
by one script, on a commit that is not on any branch. On every branch the entry still pins
`main`.

The rest of ADR 008 carries forward, restated here. Anything on `main` is the current release
for everyone, so `main` takes `X.Y.Z` alone, and a changelog heading or `plugin.json`
version of any other shape fails on the pull request. Build metadata stays out of every
version, including a pre-release's, because it never identifies a distinct release.

A pre-release is numbered `X.Y.Z-LABELN`, where `LABEL` is `alpha`, `beta` or `rc`,
`X.Y.Z` is the version its changes would be released as and `N` counts from 1 and follows
the label with no separator, as in `9.5.0-beta1`. Semver then compares the label and
number as one piece of text, so `beta10` sorts before `beta2`. Nothing here sorts
pre-releases: each is reached by name, and the releaser reads `N` as a number. A
pre-release is cut only from the tip of `origin/develop`, where work arrives through
`gate`, bar the direct pushes allowed by [ADR 009][].

## Consequences

- The [`releasing`][] skill gains the pre-release procedure, including the checks that
  `gate` would otherwise run, and the maintainer confirms the version and the notes
  before the tag is pushed.
- A pre-release's notes are in its GitHub Release alone. `CHANGELOG.md` records released
  versions ([ADR 002][]), and the final release's notes still cover the whole range since
  `main`.
- The pre-release commit fails [`validate_manifests.py`][] on both its version and its
  pin. The failure is correct: the commit must never reach a branch, and the check refuses
  the commit if someone opens a pull request from it.
- The GitHub Release is marked a pre-release, so GitHub keeps showing the last `X.Y.Z` as
  latest.
- If later work on `develop` turns out to be breaking, the release that follows takes a
  higher number than its pre-release did, and that pre-release's `X.Y.Z` is never released.
- Two checks and their tests spell the version rule out. They cite this ADR, and
  [`versions.py`][] still contains the pattern shared by both checks.

[ADR 002]: 002-generate-changelog-at-release.md
[ADR 008]: 008-release-only-x-y-z-versions.md
[ADR 009]: 009-keep-a-standing-develop-bypass.md
[ADR 010]: 010-pin-the-marketplace-entry-to-main.md
[ADR 044]: 044-spell-skill-text-one-way-for-every-harness.md
[`releasing`]: ../../.agents/skills/releasing/SKILL.md
[`validate_manifests.py`]: ../../scripts/ci/validate_manifests.py
[`versions.py`]: ../../scripts/ci/versions.py
