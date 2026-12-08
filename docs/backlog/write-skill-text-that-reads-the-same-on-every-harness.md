# Skill text has to read the same on a harness that substitutes nothing

> Recorded 2026-12-07, from [ADR 037][] and [ADR 038][], which both met this and decided
> neither half of it.

## What

Decide in an ADR, scoped to [`skills/`][], how a skill's text is written for every
harness [ADR 036][] supports, then apply it. [ADR 003][] already decides how a skill
locates its bundled files, so the new ADR restates or supersedes it. This lands before
either adapter: ADR 037's steps for a session with no hooks are commands that do not run
until it has. ADR 037 leaves the first two below to this item, and its first condition binds the third. Three things in the text work
only in Claude Code:

- **Substituted variables.** Claude Code replaces `${CLAUDE_SKILL_DIR}` and
  `${CLAUDE_PLUGIN_DATA}` before the agent reads a skill. OpenCode and Pi do not, so a
  shell expands them to nothing. `skills/writing-adrs/SKILL.md` and
  `skills/nz-english/SKILL.md` build every command from them (`nz-english` from the first alone), and the README's
  `nz-english` pre-commit recipe uses the first.
- **Namespaced skill references.** `phx:x` and `superpowers:x` resolve only where skills
  are namespaced by plugin. They appear in five `SKILL.md` files and in the note
  `skills/writing-adrs/hook.py` injects.

- **Subagents and built-in tools.** `skills/writing-adrs/SKILL.md`,
  `skills/writing-plans/SKILL.md` and `skills/writing-release-notes/SKILL.md` dispatch
  subagents, which Pi lacks, and `skills/reflection/SKILL.md` names `AskUserQuestion`.
  Each states the effect unconditionally.

The data directory is the hard part. In Claude Code the hooks and the skill's commands
must reach the same environment ([ADR 034][]), and only the substituted variable tells
`adr.sh` where that is. Elsewhere ADR 037's shim names a per-user directory, and
`adr.sh` has to arrive at the same one with no variable to read.

## Acceptance

- An ADR records the form for a command that locates a skill's own files, the form for
  naming another skill, and where any skill's per-user state lives on each harness, `adr.sh`'s data directory
  being the first case. ADR 037 holds every new use of such state until this is decided.
- Every command in every `SKILL.md` runs as written on Claude Code, OpenCode, and Pi.
- Each skill that dispatches a subagent or names a built-in tool says how the agent
  tells whether it has one, and what it does where it has none.
- A test fails on a `SKILL.md` command that works only where a variable is substituted.

[ADR 003]: ../adr/003-locate-skill-assets-relative-to-skill-directory.md
[ADR 034]: ../adr/034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md
[ADR 036]: ../adr/036-hand-write-the-harness-adapters-and-validate-them.md
[ADR 037]: ../adr/037-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 038]: ../adr/038-extend-another-plugin-s-skill-without-requiring-it.md
[`skills/`]: ../../skills/
