---
status: Accepted
date: 2026-12-07
scope: [skills/]
summary: A phx skill that extends another plugin's skill takes that skill's name plus a `-conventions` suffix, works without the other plugin, and uses it only when it is installed — never the same name, never a required dependency, and not a second plugin holding the extensions.
revisit-when: Every supported harness namespaces skills by plugin, or a conventions skill cannot do its job without the skill it extends.
---

# 043: Extend another plugin's skill without requiring it

## Context

Two skills here extend skills from the [superpowers][] plugin. [`writing-plans`][] and
[`receiving-code-review`][] each open by requiring the superpowers skill of the same name,
and `writing-plans` also requires `superpowers:using-git-worktrees`. The README tells a
user who has both plugins to add a line telling the agent to prefer the `phx:` skill of
each pair.

That arrangement has two costs:

- **It makes superpowers a dependency.** A user who does not want superpowers cannot use
  either skill. `receiving-code-review` is mostly pull-request mechanics, which need
  nothing from superpowers.
- **The shared names collide outside Claude Code.** Claude Code namespaces a skill by its
  plugin, so `phx:writing-plans` and `superpowers:writing-plans` coexist. [ADR 041][] adds
  OpenCode and Pi, which do not. Pi keeps the first skill it discovers under a name and
  warns about the rest ([Pi's skills documentation][]). OpenCode lets a later source
  replace an earlier one that has the same id, with no warning. With both plugins
  installed, load order decides which skill of each pair exists.

## Options

### Option 1: Do nothing

**Pros:** Nothing changes for a Claude Code user who has both plugins.
**Cons:** Both costs remain.
**Risks:** On Pi and OpenCode, one skill of each pair disappears.

### Option 2: Suffix the name, and make the other plugin optional (Accepted)

Each extending skill takes the name of the skill it extends plus `-conventions`:
`writing-plans-conventions` and `receiving-code-review-conventions`. Its text uses a
superpowers skill if that skill is installed and carries on if it is not. Its description
states a trigger of its own. A user who wants each pair chained opts in to an `AGENTS.md`
line saying so.

**Pros:** No name is shared, and the two skills do not need superpowers.
**Cons:** Both skills are renamed, which breaks anyone invoking them by name. Without the
required sub-skill, a pair is not forced to run together.
**Risks:** An extending skill fires alone where its author expected the pair, and reads
as incomplete. If superpowers renames a skill, the name here goes stale.

### Option 3: Move the extending skills to a second plugin

A `phx-superpowers` plugin holds the two skills and depends on superpowers. `phx` does not
depend on anything.

**Pros:** The dependency is declared where it applies.
**Cons:** A second plugin reopens [ADR 012][], and doubles the release flow and the
harness adapters, for two skills. The names still collide unless they change as well.
**Risks:** `receiving-code-review`'s mechanics, which stand alone, end up behind a
dependency they do not need.

### Option 4: Vendor the superpowers skills

Copy the superpowers skills into this plugin, as `technical-writing` was vendored.

**Pros:** Each skill is complete in itself.
**Cons:** The copies diverge from skills the maintainer uses from upstream every day.
**Risks:** With both plugins installed, two skills answer the same trigger.

### Option 5: Keep the extensions out of the published plugin

Move both skills to the maintainer's personal configuration.

**Pros:** The published plugin does not carry any trace of superpowers.
**Cons:** Teammates who use superpowers lose the conventions, and each harness the
maintainer uses needs its own way to load them.
**Risks:** The skills fall out of this repository's review and release checks.

## Decision

Take Option 2. A published skill has to be useful to someone who installed only this
plugin, and has to keep its name on every supported harness.

The suffix keeps the extended skill's name first, so a directory listing shows which
skill each one extends and sorts the two together. A `phx-` prefix would read
`phx:phx-writing-plans` in Claude Code. The name is the same on every harness, because Pi
reads `SKILL.md` straight from the package and does not offer anywhere to rename a skill
for one harness.

The rule is general: any skill here that extends another plugin's skill follows it. It
covers a name shared on purpose. A name such as `reflection` can still meet another
package's by accident on Pi, and nothing here prevents that.

## Consequences

- `skills/writing-plans/` becomes `skills/writing-plans-conventions/`, and
  `skills/receiving-code-review/` becomes `skills/receiving-code-review-conventions/`.
  [`AGENTS.md`][] cites the first by name and follows it, as does the README's table.
- Each skill replaces every required superpowers sub-skill with a conditional one, and
  `writing-plans-conventions` is reworded to follow any planning method and any way of
  making a worktree.
- The release notes describe the rename as a breaking change, and say that the line
  users were told to add, preferring the `phx:` skill of a pair, no longer does anything.
- The README section on wrapper skills says superpowers is optional, and drops that line.
- The `AGENTS.md` line that chains each pair is offered by the init command recorded in a
  [backlog item][init].
- A second plugin was weighed here as Option 3 and rejected, so ADR 012's trigger has not
  fired. ADR 012's Revisit watch records that.
- The skills still refer to each other as `phx:x` and `superpowers:x`, a form resolved
  only by Claude Code. That form is a decision of its own, recorded in a
  [backlog item][neutral].
- This rule is not checked. This ADR's `scope` delivers it to a session that touches
  `skills/`.

[ADR 012]: 012-advertise-one-plugin-per-catalogue.md
[ADR 041]: 041-hand-write-the-harness-adapters-and-validate-them.md
[`AGENTS.md`]: ../../AGENTS.md
[init]: ../backlog/give-the-plugin-an-init-command.md
[neutral]: ../backlog/write-skill-text-that-reads-the-same-on-every-harness.md
[Pi's skills documentation]: https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md
[`receiving-code-review`]: ../../skills/receiving-code-review-conventions/SKILL.md
[superpowers]: https://github.com/obra/superpowers-marketplace
[`writing-plans`]: ../../skills/writing-plans-conventions/SKILL.md
