# Reflection could read what compaction removed and what nobody reflected on

> Recorded 2026-12-30, while designing the ledger that [ADR 048][] records. The
> maintainer named three limits of the `reflection` skill, and the ledger fixes one.

## What

Three pieces of work, each of which writes observations to the ledger through the tool in
[`skills/reflection/`][], never by a second writer.

- **Read the transcript after compaction.** A tool beside the skill extracts candidate
  signals from the session's transcript file: a user turn that follows an edit, a denied
  tool call, a hook that blocked, a repeated command. A reflection late in a long session
  then still sees its early corrections. Pi gives a command the transcript's path in
  `PI_SESSION_FILE`. Where each other harness keeps a transcript, and for how long, is
  not yet checked.
- **Report sessions that were never reflected on.** A hook under [`hooks/`][] records at
  session end that a session was not reflected on, and the next session start reports the
  count. It needs a shim on OpenCode and Pi, as [ADR 042][] requires.
- **Reflect on a schedule.** A scheduled task reflects on the sessions that hook listed,
  with no prompt from the user. It depends on the two pieces above.

## Why it is still worth doing

The ledger counts only what a reflection recorded. A user who forgets to reflect, or
reflects after compaction, still loses the evidence.

## Acceptance

- A reflection run after compaction reports a correction that only the transcript holds.
- A session that ends without a reflection is counted at the next session start.
- Each piece records through the ledger tool, and ADR 048's `scope` names any new path
  where a write to the ledger could be authored.

[ADR 042]: ../adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 048]: ../adr/048-keep-reflection-s-cross-session-evidence-in-a-ledger-the-user-owns.md
[`hooks/`]: ../../hooks/
[`skills/reflection/`]: ../../skills/reflection/
