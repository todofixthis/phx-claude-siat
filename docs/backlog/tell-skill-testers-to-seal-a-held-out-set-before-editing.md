# Tell skill testers to seal a held-out set before they edit the skill

> Recorded 2026-12-18, from the session that wrote [ADR 040][]. Not a GitHub issue (ADR 020).

## What

Add a bullet to the "Testing skills" section of [`AGENTS.md`][], beside "Make sure RED can
fail", for a test that replays a skill on past cases and holds some cases out. It needs
three claims:

- Choose the held-out cases, and stop reading them, before editing the skill. A case that
  shapes the wording afterwards is no longer held out, whatever the list says.
- Do not write a test's inputs or answers yourself once you know the edit. Have a subagent
  that has not read the edit choose the cases and write their prompts, and have a second
  subagent answer each test subagent's questions from a dated record alone. The first
  subagent writes that record.
- Have a subagent score the outputs without knowing which skill text produced which. Assign
  the blind labels afresh for each case, so a label means a different text from case to
  case, and so compute any total by text after unblinding, never by label.

## Why it is still worth doing

The session that wrote ADR 040 picked a held-out set, then let four of its seven cases shape
the skill's wording, and wrote the maintainer's replies itself with hindsight. The two
faults were not flagged. Pass 1 on ADR 040 found both, so a second replay was needed. That
replay changed the result from "6 of 7 against 2 of 7" to one thin gain in six. The same
session then misreported draft lengths by summing by blind label.

## Acceptance

- "Testing skills" in `AGENTS.md` carries the three claims above.
- An agent-audience review of `AGENTS.md` has read the section and has not returned
  anything that changes what a reader does.

[`AGENTS.md`]: ../../AGENTS.md
[ADR 040]: ../adr/040-test-load-bearing-premises-before-options-and-have-pass-1-check-it.md
