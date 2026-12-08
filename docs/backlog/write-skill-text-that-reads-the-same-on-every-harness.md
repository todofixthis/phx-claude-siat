# Skill text has to read the same on a harness that substitutes nothing

> Recorded 2026-12-07, from [ADR 037][] and [ADR 038][]. Narrowed 2026-12-08, once
> [ADR 039][] decided the spelling and it was applied.

## What

[ADR 039][] decided how skill text is spelt, and the skills, `adr.sh` and `sync.sh` follow
it. Two things it and [ADR 037][] ask for are still to do:

- **Subagents and built-in tools.** `skills/writing-adrs/SKILL.md`,
  `skills/writing-plans/SKILL.md` and `skills/writing-release-notes/SKILL.md` dispatch
  subagents, which Pi lacks, and `skills/reflection/SKILL.md` names `AskUserQuestion`.
  Each states the effect unconditionally, against ADR 037's first condition.
- **The injected note.** `skills/writing-adrs/hook.py` names `phx:writing-adrs` in the
  note it injects. ADR 039 has it use the bare name on a harness a shim reports, which
  waits on the first shim.

## Acceptance

- Each skill that dispatches a subagent or names a built-in tool says how the agent
  tells whether it has one, what it does where it has none, and what that loses.
- `hook.py`'s note names the skill as the harness a shim reports would load it.

[ADR 037]: ../adr/037-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 038]: ../adr/038-extend-another-plugin-s-skill-without-requiring-it.md
[ADR 039]: ../adr/039-spell-skill-text-one-way-for-every-harness.md
