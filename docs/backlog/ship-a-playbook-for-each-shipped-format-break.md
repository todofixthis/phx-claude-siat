# Each shipped format break needs its playbook, its messages and a test

> Recorded 2026-12-27, when [ADR 045][] decided the rule and the maintainer asked for no
> tool work until it was accepted.

## What

Build what ADR 045 requires for the format breaks that have already shipped. Read its
Decision first: it defines a format break and settles how a finding names a playbook.

- Write one playbook under `skills/writing-adrs/migrations/` for each of the 3.0.0, 4.0.0,
  6.0.0 and 9.0.0 breaks, covering every shape that the release retired. Start from those
  entries in [`CHANGELOG.md`][], and give each remedy as it stands today: the 9.0.0
  playbook covers both YAML shapes, the 6.0.0 misread values included, by quoting. Each
  playbook says which steps the agent
  authors, what review those values owe, and to move the CI pin in the change that
  migrates.
- Give `status: Deprecated` a validator rule of its own in [`skills/writing-adrs/`][]'s
  `adr.py`. Make each retired-shape message give its playbook's path, resolved from the
  tool's own location. That covers the `tags` message, the scalar `revisit-discharged-by`
  message and the invalid-YAML message, which names the 9.0.0 playbook although it also
  fires on a typo. Cite ADR 045 in a comment at each rule.
  The shared-number and gap messages name the Renumbering section of `SKILL.md`, which is
  their playbook.
- Add `migrations/` to `only-include` in `skills/writing-adrs/pyproject.toml`, so the
  wheel that a consumer's CI runs ships the playbooks.
- Link each playbook from `SKILL.md` with the `${CLAUDE_SKILL_DIR}` spelling that ADR 044
  fixes, and have the adoption paragraph point to the playbooks.
- Add a test under `skills/writing-adrs/tests/` that holds one corpus for each earlier
  format and fails where `check` reports a finding on it that names no playbook. Before
  6.0.0 no tool shipped, so build those corpora from the Format section of
  `git show <tag>:skills/writing-adrs/SKILL.md` at the tag before each break. The corpus
  for the current format must hold every form the tool accepts, or the test cannot catch
  the next break.
- Have [`.agents/skills/releasing/`][] tell the author of a break's notes to link the
  playbook at the release tag and to carry no steps in the notes.

## Why it is still worth doing

The maintainer confirmed on 2026-12-27 that consumers hold corpora in shapes from before
6.0.0. Until this work lands, ADR 045 describes a rule that only the `tags` message partly
follows.

## Acceptance

- `check` on a corpus that holds each retired shape names a playbook, or the Renumbering
  section, in every finding.
- Each named playbook exists, `SKILL.md` links it, and the path that a finding prints
  exists when the tool runs from the built wheel. A test fails when any of those is
  untrue.
- The corpus test fails when a retired-shape rule is deleted from `adr.py`.
- The corpus test fails when a throwaway rule in `adr.py` rejects a form that the
  current-format corpus holds.
- A corpus migrated by following each playbook passes `check`.

[`.agents/skills/releasing/`]: ../../.agents/skills/releasing/
[ADR 045]: ../adr/045-detect-a-retired-adr-format-by-its-shape-and-ship-a-playbook-for-each-break.md
[`CHANGELOG.md`]: ../../CHANGELOG.md
[`skills/writing-adrs/`]: ../../skills/writing-adrs/
