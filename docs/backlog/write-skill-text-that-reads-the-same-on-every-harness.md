# Skill text has to read the same on a harness that substitutes nothing

> Recorded 2026-12-07, from [ADR 042][] and [ADR 043][]. Narrowed 2026-12-08, once
> [ADR 044][] decided the spelling and it was applied.

## What

[ADR 044][] decided how skill text is spelt, and the skills, `adr.sh`, and `sync.sh` follow
it. ADR 044 and [ADR 042][] ask for two things that are still to do:

- **Subagents and built-in tools.** `skills/writing-adrs/SKILL.md`,
  `skills/writing-plans/SKILL.md` and `skills/writing-release-notes/SKILL.md` dispatch
  subagents, which Pi lacks, and `skills/reflection/SKILL.md` mentions `AskUserQuestion`.
  Each states the effect unconditionally, against ADR 042's first condition.
- **The injected note.** `skills/writing-adrs/hook.py` writes `phx:writing-adrs` in the
  note it injects. ADR 044 has it use the bare name on a harness reported by a shim. That
  change waits on the first shim.

## Acceptance

- Each skill that dispatches a subagent or mentions a built-in tool says how the agent
  tells whether it has one, what it does where it has none, and what that loses.
- `hook.py`'s note gives the skill the name under which the harness reported by a shim
  would load it.

[ADR 042]: ../adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 043]: ../adr/043-extend-another-plugin-s-skill-without-requiring-it.md
[ADR 044]: ../adr/044-spell-skill-text-one-way-for-every-harness.md
