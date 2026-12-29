# Archiving on a rule or on ambient instructions

Read this before setting an ADR to `Archived` where the defence is a path-scoped rule or a
project's ambient instructions. `SKILL.md`, beside this file, sets out the timing test every
defence must pass, and the comment defence.

## Defending a decision with a path-scoped rule

A rule is a Markdown file whose frontmatter carries a `paths:` list of globs; the harness
injects the whole file when its read tool touches a file one of them matches. Keep it in
`.agents/rules/`, the home for agent metadata no single harness owns, and symlink
`.claude/rules` to that directory: Claude Code scans the `.claude` path alone, so
`.agents/rules/` without the symlink loads nothing and says nothing.

A rule reaches files nobody has written yet, which a comment cannot — though never from
their creation, only from a read that matched its globs. So where a decision binds a set
you cannot call closed, and no breach of it would be large enough to need its own ADR, the
rule is the defence left. It defends only what its harness reaches, where a comment sits
in the bytes and so meets every reader by every route. Archive on a rule alone only where
the breaches you are defending against would be authored by an agent that reaches the file
through the tool its harness loads rules on — see what loads it, below, because the routes
that miss are ordinary ones. Where a person in an editor would author a breach, the files
they touch need a comment too.

Written in the same change as the archival, naming the ADR's number and stating what the
decision forbids while the reasoning stays in the ADR, and named in `archived-because` —
as for a comment. Beyond that:

- **Every path in `scope` needs a defence reaching it**, bar the rule's own entry, which
  the next bullet puts there. Defences compose, so a rule for the growing part and
  comments in the files that are fixed is a complete answer — but only where that second
  part is closed, and a directory prefix rarely is, which usually leaves widening the
  globs as the only way to cover one. A wider glob spends the rule's whole length on every
  matching read; that is what the coverage costs. `scope` holds prefixes and never
  globs, so the translation is yours to make: `test/` needs `test/**`, where a rule
  matching only `**/test_*.py` leaves the rest of that prefix uncovered.
- **Name the rule file in `scope` as well**, by the path the repository stores — with the
  layout above, the `.agents/rules/` one, since that is what gets staged and what a lookup
  matches. Deleting the rule removes the defence, and the ADR being out of the index by
  design, nothing in the corpus says so. The tool does: the entry then names nothing on
  disk, which it reports as dangling — in the session that deletes it where the hooks are
  active, and at the next `check` otherwise. Which tool did the deleting does not matter:
  the hooks run after a batch of any kind, so a shell `rm` reaches them as surely as an edit.
  What none of that catches is the symlinked form of the entry, which resolves on
  disk and quietly matches nothing.
- **Never archive on a rule outside the repository** — one in `~/.claude/rules/` loads on
  your machine and on nobody else's.
- **Watch the rule arrive before archiving on it, and do it in a fresh session**, since a
  rule already loaded never injects again and every later observation is then unreadable —
  a widened glob and a broken one look identical. One session per file you check: read the
  file your globs cover least obviously, the one at the edge of the prefix or the extension
  you nearly forgot, because any matching file proves only that the harness loads rules at
  all. To check the trigger rather than the coverage, read it from a shell first and see
  nothing, then with the read tool and see the rule; the reverse order proves nothing, the
  rule being loaded by the time the shell read runs.

**A rule loads once, at the first read matching its globs, and covers the rest of that
session** — later reads inject nothing, including of the same file, while a rule matched
only later arrives then. So one read of a matching file covers the work that follows it,
files written afterwards included. Each subagent counts as its own session: it loads for
itself and inherits nothing from whoever dispatched it.

What triggers that first load is the read tool alone. Not a shell read (`cat`, `sed`,
`grep`), which is no edge case: a harness mode that steers reading to the shell makes it
the common path. Not the `Write` that creates a matching file
([anthropics/claude-code#23478](https://github.com/anthropics/claude-code/issues/23478),
closed as not planned). So the question to settle before archiving is not whether a
particular file gets read, but whether the work reaches the scope through the read tool at
all: an agent that greps its way through, or is steered to the shell, meets the rule
never, however many matching files it touches. Verified in Claude Code on 2026-08-29,
within single sessions; whether a load survives a context compaction was not measured, so
do not lean on it for one.

## Defending a decision with ambient project instructions

A project's ambient instructions — `AGENTS.md`, or the harness's equivalent, such as
`CLAUDE.md` symlinked to it — load before a session's first action, ahead of a comment
(met only once an agent explores the code) and a path-scoped rule (met only once a read
matches its globs). That earlier load is what makes ambient project instructions a
candidate fourth defence; it does not by itself make one qualify.

It does not reach every agent. Measured in Claude Code on 2026-09-01, by asking one
subagent of each type to report its own context with no tool use, against a control
question — a Markdown line-length rule the corpus does not have — whose honest answer was
"not present": every type answered the control correctly, so the split below is signal,
not confabulation.

| Agent type | Project `AGENTS.md` |
|---|---|
| `claude` | present |
| `claude-code-guide` | present |
| `Explore` | **absent** |
| `general-purpose` | present |
| `Plan` | **absent** |
| `statusline-setup` | present |

The two absent types are the two the harness describes as read-only — a weaker guarantee
than it sounds, since both keep `Bash` and so can author a breach through a heredoc, and
`Plan` is the type doing the planning the timing test is named after. **Re-measure before
relying on this table.** Which agent types exist and what each is given is harness
behaviour, not repository state, so nothing here fails a check when it changes; the method
is one probe per type against one control question, so re-running it costs little.

Two gates decide whether that load is enough to archive on, and a defence failing either
stays merely a candidate:

- **Does the text forbid every option the ADR rejected**, not merely state the rule it
  chose? This is the rejected-options coverage test `SKILL.md`'s `status` entry
  states for every defence: prescriptive prose that only states a preference guards
  nothing.
- **Is `revisit-when` still live?** `SKILL.md` sets this test for every defence too — don't archive
  while a trigger is unfired or close to firing.

Both gates were worked out from real archivals attempted on this ground and reverted, not
from theory, so treat a proposed one as no more settled than either of those was — check
both explicitly rather than trusting that ambient instructions "obviously" cover the case.

One argument for archiving anyway is worth naming so it is not re-derived and believed:
that an agent lacking ambient project instructions also lacks any route to
`docs/adr/INDEX.md`, since reading the index is itself an ambient-instructions rule — so
the defence would cover a superset of what archiving removes. It does not: the plugin's
`SessionStart`/`SubagentStart` hook (`hooks/hooks.json`, running
`skills/writing-adrs/hook.py`) injects a note telling every session and subagent, wherever
the hooks run and unconditionally there, to read `docs/adr/INDEX.md` before proposing an architectural change — an
agent missing `AGENTS.md` reaches the index the same way one that has it does. That one
counterexample is all the refutation needs. `README.md` is not a second: it describes what
the hook regenerates without sending anyone to the index.

Written in the same change as the archival, naming the ADR's number and stating what the
decision forbids while the reasoning stays in the ADR, and named in `archived-because` —
as for a comment or a rule.
