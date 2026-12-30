# The hook's injected note names its skill as only Claude Code loads it

> Recorded 2026-12-07, from [ADR 042][] and [ADR 043][]. Narrowed 2026-12-08, once
> [ADR 044][] decided the spelling and it was applied, and again 2026-12-27, once each
> skill said what the agent does without a subagent, a built-in tool or the hooks.

## What

[`skills/writing-adrs/hook.py`][] names `phx:writing-adrs` in the note it injects at session
start. [ADR 049][] has it use the bare name on a harness a shim reports. No shim exists
yet, so the note has no harness to ask about.

## Why it is still worth doing

Pi and OpenCode load the skill as `writing-adrs`. An agent there told to use
`phx:writing-adrs` has to guess that the prefix is not part of the name.

## Acceptance

- `hook.py`'s note names the skill as the harness a shim reports would load it, and
  keeps `phx:writing-adrs` in Claude Code.

[ADR 042]: ../adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 043]: ../adr/043-extend-another-plugin-s-skill-without-requiring-it.md
[ADR 044]: ../adr/044-spell-skill-text-one-way-for-every-harness.md
[ADR 049]: ../adr/049-spell-skill-text-one-way-for-every-harness-and-keep-user-data-apart-from-plugin-state.md
[`skills/writing-adrs/hook.py`]: ../../skills/writing-adrs/hook.py
