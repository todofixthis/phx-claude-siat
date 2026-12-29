---
name: writing-adrs
description: Use when making significant architectural, tooling, or design decisions that would benefit from documented rationale, before implementing the decision.
---

# Writing Architecture Decision Records

ADRs record _why_ things are the way they are, so future contributors don't relitigate settled decisions. Use one when choosing between libraries, patterns, or conventions, or any time "why didn't we just use X?" is a likely future question.

## The tool

A bundled tool does the mechanics — scaffolding, the index, the frontmatter rules, scope
checks, the reverse lookup — and never rewrites a sentence you wrote. You do the reasoning.
Every command below resolves the repository from the path in hand, so run it from anywhere
inside the repository. Every command runs through `adr.sh`, the launcher: it builds the
tool's environment on first use, then runs `adr.py`, the tool itself.

This skill's directory is `${CLAUDE_SKILL_DIR}`. If that shows a variable's name and
not a path, your harness has not filled it in: wherever the name appears below, use
the directory your harness reported for this skill, the one holding this `SKILL.md`.

A skill named `plugin:skill` here is loaded by that name where skills carry a plugin
prefix, and by the part after the colon where they do not.

| To | Run |
|---|---|
| Scaffold the next ADR, creating `docs/adr/` and the index on first use | `sh "${CLAUDE_SKILL_DIR}/adr.sh" new "Title in imperative mood" --summary "What was decided." --scope path/ --scope file.py` — or `--no-scope` for a decision that binds no path; add `--revisit-when "Condition."` where one would reopen it |
| See which decisions bind a path before changing it | `sh "${CLAUDE_SKILL_DIR}/adr.sh" for path/to/file` |
| Regenerate the index by hand (where the hooks run, they do it after an Edit or Write to an ADR; an edit through the shell, or a session with no hooks, leaves it for you) | `sh "${CLAUDE_SKILL_DIR}/adr.sh" index` |
| Validate without writing; exits 1 on any finding — what a CI job would run | `sh "${CLAUDE_SKILL_DIR}/adr.sh" check` |
| Mark an ADR superseded | `sh "${CLAUDE_SKILL_DIR}/adr.sh" supersede OLD --by NEW` |
| Record a discharged revisit trigger | `sh "${CLAUDE_SKILL_DIR}/adr.sh" discharge OLD --by NEW --leaving "Conditions still live."` — `--leaving` is for a trigger NEW spent only part of; omit it where NEW spent the whole |
| Renumber an ADR to resolve a real collision | `sh "${CLAUDE_SKILL_DIR}/adr.sh" renumber OLD [NEW]` — omit `NEW` to let the tool pick |

`new` writes the frontmatter complete and the body as the Format template below, for you
to fill. The tool refuses a `scope` entry naming nothing on disk, so name paths that exist.
Never write the index or the fields the tool sets (`status`, `superseded-by`,
`revisit-discharged-by`) by hand, even where the tool cannot run; `scope`, `summary` and
`revisit-when` stay yours to edit.

Every quoted argument in these commands sits in double quotes, where the shell still
expands a backtick and a `$`, and a double quote ends the argument. In any argument to
`adr.sh`, put a backslash before each backtick, `$`, double quote, and backslash:
`--summary "Run \`adr.py check\` from \$HOME, not \"ty\"."`. Unescaped, the
shell runs the backticked text as a command, so a summary that contains `git push`
would push, and it replaces a `$` name with a value or with nothing. The file shows no
error either way.

The launcher's exit code says what went wrong:

- **1, with `Error:` on stderr** — a refusal. It names what is wrong, an ADR or the arguments
  you passed (a title that yields an empty slug, a `--scope` path naming nothing, an ADR number
  that does not exist). Fix that and rerun.
- **2** — a bad command or flag, or the launcher's own usage error. Fix the invocation.
- **3** — the launcher could not build the tool's environment. Stop and report its stderr text.
- **A traceback** — the tool broke. Stop and report it.

`new`, `index`, `supersede`, `discharge` and `renumber` each refuse while any fault stands and
write nothing, so an unrelated ADR's dangling `scope` entry blocks `new` and `renumber` alike
— `renumber` alone tolerates the one fault it exists to fix: a collision on the number it is
moving away from (ADR 033). `for` is the exception: an ADR it cannot read draws a warning
naming it, and the lookup still exits 0.

Adopting a corpus somebody wrote by hand takes one pass. Those commands refuse while any ADR
under `docs/adr/` fails its rules — a lowercase `status: accepted`, a `tags` field where
`scope` belongs, no `scope` at all — and the hooks stay silent until `docs/adr/INDEX.md` opens
with the tool's generated header line. Bring each ADR's frontmatter to the Format below —
title-case `status`, and `tags` replaced by `scope`, or `scope: []` where the decision binds no
path — then run `sh "${CLAUDE_SKILL_DIR}/adr.sh" index` once: it writes that header and
switches the hooks on.

The phx plugin's hooks do part of this work, where they run. They are running if a note
arrived when your session started saying this repository records architectural decisions in
`docs/adr/`. If none did, no hook is running — the harness has none, or they failed to start —
so do their work yourself: read `docs/adr/INDEX.md` before proposing an architectural or tooling change, run `for` on a file before you change it, `index` after you edit an
ADR, and `check` before you finish. That loses what makes the hooks a defence: nothing prompts
you, and a session that never loads this skill gets no decision at all.

With the hooks active, the decisions binding a file arrive in your context the
first time you touch it, the index is regenerated after you edit an ADR, and a `scope` entry
left dangling by a move or delete is reported to you once, and once more before you finish.
That report means: update `scope` if the code moved; if it is gone, ask whether the decision
still binds anything, and revisit it here.

A decision arrives once per session, not once per file, so a second file the same decision
binds arrives with nothing — the row you already hold still binds it. Each row ends with the
ADR's path in brackets: the row is the summary, and that file holds the reasoning.

## Format

File: `docs/adr/NNN-<slug>.md` (zero-padded to at least three digits, kebab-case; the thousandth is `1000-<slug>.md`). The heading's `NNN` takes the same padding, and the tool lists ADRs by number, so `1000` follows `101`.

```markdown
---
status: Accepted
date: YYYY-MM-DD
scope: [path/to/directory/, path/to/file.py]
summary: One sentence describing what was decided (not why).
# plus revisit-when where a condition would reopen this, and archived-because or
# superseded-by where the status calls for one
---

# NNN: Title (Imperative Mood)

## Context

Why is this a problem? Why now? What forces are at play?

<!-- Then each load-bearing premise: where it was decided, or what you checked (see
     Conventions). Omit where there is none. -->

## Options

<!-- Optional: one paragraph naming any cost two or more options share, and setting it
     aside. Omit where they share none. -->

### Option 1: Do nothing

**Pros:** ...
**Cons:** ...
**Risks:** ...

### Option 2: [Chosen option] (Accepted)

**Pros:** ...
**Cons:** ...
**Risks:** ...

### Option 3: [Rejected alternative]

**Pros:** ...
**Cons:** ...
**Risks:** ...

## Decision

State the decision and summarise the key reasons.

## Consequences

What follows — positive and negative.

<!-- Reference-style link definitions, alphabetised by label, go here -->
```

The `(Accepted)` marker goes on whichever option won — Option 1 where the decision keeps the
status quo (see Conventions).

## Frontmatter Fields

Every value sits on one line — no wrapping, no `>` or `|` block scalars. The parsers read
line by line and fail on anything else.

Values are YAML, as GitHub reads them, and each `scope` entry is a value too. Put a value in
double quotes where YAML would misread it: one opening with a YAML indicator (`` ` `` `"` `'`
`[` `]` `{` `}` `&` `*` `!` `|` `>` `%` `@` `#` `,`, or `- ` or `? `), holding `: ` or ` #`, or
ending in `:`. A `scope` entry holding any of `,` `[` `]` `{` `}` anywhere needs them too,
since inside the inline list those characters split or break the entry. Inside double quotes,
write `\` as `\\` and `"` as `\"`. The tool's own commands quote what they write, `new --scope`
included, and `check` reports a value YAML cannot read. Where `check` reports a comment on a
value already in quotes, the comment sits outside them: delete it or move it inside the quotes.

- **`status`** — `Accepted`, `Archived`, or `Superseded`. All three stay in the repo; the last two are excluded from `docs/adr/INDEX.md`, which is what an agent loads by default.
  - `Accepted` — in force, and worth carrying in context.
  - `Archived` — in force, but defended by something other than being read, so it need not be carried in context. Archive only when you can **name a defence the breach path passes through while the work is still being planned**. Only four qualify, unless another meets that same timing test: a comment wherever a breach would be authored, met as an agent explores the code; a path-scoped rule reaching what the decision binds, met when an agent reads one of those files and qualifying only on the terms set out below; a project's ambient instructions (`AGENTS.md`, or the harness's equivalent) that forbid every option the ADR rejected, met before the session's first action and qualifying only on the terms set out in Defending a decision with ambient project instructions, below; and a breach so large it needs its own ADR, met when the archived-decisions check below runs. An automated check is not enough on its own — a failing hook or pull request arrives after the wrong work is built, protecting the branch rather than the effort. Judge a defence by whether a breacher meets it in time; how tempting the rejected option is decides nothing. Five ways one fails: a comment covers only the sites it sits in, so treat a set of files as growing unless you can call it closed; a comment in the files that *keep* a decision does not guard the new file that would break it; a rule reaches only the reader whose tools load it, so a breacher reading from a shell meets nothing at all, and one creating a file meets nothing unless something matching the rule's globs was read earlier in the same session; an ambient-instructions defence reaches only the agent types the harness loads it into, whatever tool a breacher reads with — see Defending a decision with ambient project instructions, below, for which types miss it; and where an ADR rejects several options, a defence covering one covers none. **Name the defence in `archived-because`**; archiving without one is a bet nobody recorded. Set the status whenever a defence that passes the timing test exists, including long after writing — unless the ADR's `revisit-when` is still live: archiving drops the decision from `docs/adr/INDEX.md`, taking its trigger out of the Revisit column too, the column this skill already sends a reader to for what is still worth watching. A trigger that is unfired, or close to firing, is a reason to stay `Accepted` even once a qualifying defence exists.
  - `Superseded` — replaced by a later ADR; set `superseded-by`.

  Status tracks only whether a decision is in force and how it is defended. A provisional decision, or one near its revisit trigger, stays `Accepted` — nearly reopenable makes it more worth carrying, not less.
- **`date`** — ISO date the ADR was written.
- **`scope`** — **the paths where a breach of this decision would be authored**, as an inline list of exact files and directory prefixes ending in `/` (e.g. `[src/db/, alembic.ini]`). That is the test, not "what the decision is about": it is what lets the field be read backwards, from a file someone is editing to the decisions governing it, which reaches a reader who never thought to search. Required, because an absence would say no more than a missing keyword list did — unfilled and deliberate look alike.
  - **Paths resolve from the repo root**, unlike the reference links below, which resolve from the ADR. `src/db/` in `scope`; `../../src/db/` in a link.
  - **Not globs.** Matching one means parsing a grammar most repos do not define, and a prefix survives a rename that a pattern naming files would not.
  - **Name the shallowest set that is true.** A wide entry is right where the decision is wide. Where a decision covers three of six sibling directories, name the three: the parent would be shallower and false, and a false entry is worse than a long list. Every entry is a path a later refactor can break, so depth you did not need is maintenance you did.
  - **A repo-wide convention has no root shorthand** — name the top-level directories it genuinely reaches. Being made to list them is the point: most "repo-wide" decisions turn out not to be.
  - **An `Archived` ADR defended by a rule names that rule file too** — the files a comment defends are in `scope` already; the rule defending them is not. See Defending a decision with a path-scoped rule, below.
  - **`scope: []`** is a real answer, for a decision whose subject is not a file at all — a platform setting, a habit at review time. Say in Decision why there is no file home.
  - **The tool rejects** an entry naming nothing on disk, a glob, and a directory written without its trailing `/`. A `[` counts as a glob, so a directory such as `app/[id]/` cannot be scoped by name: scope its parent.
- **`summary`** — one sentence: what was decided, not why. This appears verbatim in the index. Phrase it so a reader who sees _only_ the frontmatter won't breach the decision: name the binding choice, including the notable rejected alternative where one exists (e.g. "Use mypy, not ty"). Leave the revisit trigger to `revisit-when`: the index carries that in a column of its own, so naming it here spends the reader's sentence twice.
- **`revisit-when`** — one sentence naming the condition that would change the choice; omit where none would. A condition the decision accommodates is a premise, not a trigger; one that would replace the decision outright is still a trigger, since it says when to look and what the answering ADR does is settled then, not now. State the condition alone and not the option it argues for — Decision has already weighed that. Where several conditions each reopen the ADR, put them on the one line and phrase each so it can be cut without the rest — the discharge workflow spends them one at a time. Write a recurring condition for any instance ("another skill ships tooling"), not the next ("a second skill ships tooling"): an ordinal reads as spent by the first arrival, where the question returns with each.
- **`revisit-discharged-by`** — an inline list of the ADRs that spent a condition, as bare integers (`[11]`, then `[11, 14]`; never `011`); omit until one has. `discharge` appends to it and, unless told what is still live, removes `revisit-when`, which empties the ADR's Revisit cell in the index: a spent condition stops costing every reader context.
- **`archived-because`** — one sentence naming the defence and where a breacher meets it, so whether and why an ADR left the index reads at a glance. Required when status is `Archived`; omit otherwise. One line, whichever defence applies:
  - `archived-because: A comment at the top of every workflow file names the pin, met while the workflow is being edited.`
  - `archived-because: Nothing breaches this without its own ADR, met at the archived-decisions check.`
  - `archived-because: The testing-conventions rule states the convention for every test file, met when an agent reads one.`
  - `archived-because: AGENTS.md's ## Dependency freeze section forbids every option this ADR rejected, met before the session's first action; revisit-when is unset.`
- **`superseded-by`** — the superseding ADR's number, as a bare integer; omit unless status is `Superseded`.

`Archived` and `Superseded` each require the field above bearing their name and refuse the other's; `Accepted` refuses both. The tool reports a breach of that pairing. `check` constrains neither revisit field by status — `discharge` itself refuses a Superseded ADR, below — and reports a `revisit-discharged-by` written as a scalar, empty, or holding anything but ADR numbers.

## Conventions

- **Option 1 is always "Do nothing"** — sets the stakes. Describe the status quo and let its Pros/Cons/Risks show what deciding nothing costs; don't explain the option's purpose in the ADR — that's guidance to you, not content.
- **Option 2 is the accepted option** — except where the decision is to keep the status quo, when Option 1 is, and the ADR is `Accepted` like any other. Recording an existing constraint is not a different approach from keeping it, so don't split the two into rival options to satisfy the numbering. Rejected alternatives appear as Options 2, 3, etc. Trivial mitigations (e.g. adding a comment) are implementation details of the "do nothing" choice and do not warrant their own option — unless the ADR archives itself on one, which makes it load-bearing, and the Decision must name it as the defence. Numbering and the `(Accepted)` marker are fixed when the ADR is written; `status` changes later, so never derive one from the other — a superseded ADR keeps the marker on the option that won.
- **Options must be mutually exclusive** — each must represent a fundamentally different approach. Test: could any two options be combined without contradiction? If yes, they aren't mutually exclusive. Two failure modes:
  - _Implementation details as options_ — if two options share the same core approach but differ in implementation, the variant belongs as a sub-heading within the parent option, not a top-level option
  - _Multi-dimensional problems_ — if what looks like a list of options is actually two separate decisions, structure around the primary; handle the secondary as a sub-question in the Decision section or write a follow-up ADR
- **Compare options on what differs, not on what they share** — where two or more options carry the same cost, name it once and set it aside, then rank on the residual. **Put it in a short paragraph directly under `## Options`, before Option 1**, naming which options share the cost and stating that it does not rank them; the per-option Pros/Cons/Risks have no slot for it, so without that paragraph the cost gets restated under each option and the section ranks by total weight rather than by substance — and the heavier-looking option loses without ever being compared. Worked example: two options both move every caller from `python3 x.py` to `uv run x.py`, so say that once; what remains — one of them lets each script pin a shared library independently, the other has a single lockfile — is the whole decision, and it reverses the ranking the migration cost implied.
- **Number sequentially** — never reuse a number: giving a retired one to a new decision leaves every citation of it resolving to the wrong decision, and resolving quietly is what makes that unfindable. Renumbering is a different act: see **Renumbering an ADR** below.
- **Check archived decisions before recording a new one** — `rg -l 'status: Archived' docs/adr/` and read any whose subject touches yours. They are out of the index by design, so writing an ADR is the one moment they resurface — which is what makes archiving on that defence safe, and unsafe for any breach too small to warrant one. A new decision contradicting an archived one supersedes it rather than sitting alongside it.
- **Read the live revisit triggers before recording a new decision** — the index carries them in a column of its own, which is how a trigger reaches someone who never opens the ADR holding it. Meeting a condition is not by itself discharging it: a decision that *answers* the condition discharges the trigger, one that only makes it fail loudly arms it, one that closes a mechanism by which the condition could arrive narrows it, one that meets it and settles nothing beyond this instance renews it, and one that reverses the older decision supersedes it. Each has its own workflow below; each is a step of the work, not a note in passing.
- **Never edit INDEX.md** — the tool generates it, and its first line says so
- **Supersede, don't edit** — new ADR for changed decisions; mark the old one superseded
- **Keep it concise** — enough to reconstruct the reasoning, not a thesis
- **Test the premises Options would rest on, before writing Options.** A premise is *load-bearing* if dropping it would let a cheaper option win, or leave nothing to decide; anything else is background, accepted without comment. Look in what the problem statement takes as given: what must be kept, supported or stay compatible, where a check has to live, the order work happens in, a budget or a count. For each load-bearing premise, find where it was decided — an in-force ADR, the maintainer's own words in the request, a spec — in this repository or one it names.
  - _Decided there, with its cost weighed_ — cite it in Context in a clause and build on it. Most premises end here; do not reopen one unless something below makes it the maintainer's to say.
  - _Decided nowhere, or stated without its cost_ — a comment or docstring, config that outlived its reason, a plan's phase order, the mechanism the request happened to name, your own reading of a word such as "compatible". Check what it buys before relying on it: what consumes it today, what it last caught, whether something else already does its job, where the number came from. The check is an observation — the consumer found, the failure it caught, the result with it removed — never the premise's own stated reason: a comment saying what a constraint is for shows what was meant, not that it does anything today. Where you cannot make the observation, ask the maintainer for it, as below. Record the check and its result in Context. Whatever the check found, weigh dropping or relaxing the premise where the reader can see it weighed: as an option of its own where it replaces the others, as a sub-question in Decision where it combines with them. Dismissed in Consequences, nothing weighs it. A premise that survives has earned its place: holding complexity down is a good reason to keep a constraint.
  - _The maintainer's to say_ — ask, and wait for the answer, before writing Options, rather than dropping the premise or building around it. Three more things in your own draft raise the question: the accepted option adds machinery only to live within a constraint the maintainer or an in-force ADR set, and that decision did not weigh this machinery; the reason you give for a rule covers more, or less, than the rule as it was asked for; a reviewer challenges a premise and all you have to answer with is the premise's own reason. Where you have an observation, or the decision that weighed the cost, put that in Context instead, where the next reviewer reads it. Ask one question per premise, naming the premise and the option its answer would open. A question whose every answer leaves the same option winning is not asked: its subject is a fact the decision does not rest on, which the next bullet deals with. Do not search other projects for a convention nobody wrote down.

  Where the decision is an interim step towards a known goal, say so in Context — the state aimed for, and what stops reaching it in one step — and build on it: that frame is sound, and not a premise to test. Before review, read the accepted option for what it brings with it — a new invariant, a special case, a guard or retry for its own workaround, a rule for its own false failures. Each is the cost of some premise: name that premise and test it as above.
- **Check every factual premise against the thing itself** before writing it — the tool's config, the workflow file, the live setting via its API. Documentation is not a source, including this repo's own: a doc asserting the same thing is as likely to be where the error came from. Premises outlive the session that wrote them and are read as settled. Where one can't be checked — a setting behind access you don't have — ask the maintainer rather than writing the gap into the ADR: a premise the decision rests on is worth waiting for, and one that isn't should come out.
- **Each section has a distinct job — don't let them overlap:**
  - _Context_ — the problem and forces, and each load-bearing premise with where it was decided or its check; stop before proposing any remedy
  - _Options_ — approaches and trade-offs; don't restate what Context already said
  - _Decision_ — why this option over others; don't re-describe the chosen option (Options already did that)
  - _Consequences_ — what changes or must be managed downstream; not a restatement of the accepted option's pros/cons

## Citing an ADR from code

A comment naming an ADR reaches a reader the index cannot: someone editing the file, who never thought to search. A comment defence under `archived-because` *is* such a citation, which makes these load-bearing rather than decorative — so the rules below are yours to apply while archiving, not only the code author's.

- **Archiving on a comment defence means writing the comments in the same change.** Archive first and cite later and the decision spends the gap out of the index and undefended. Name in `archived-because` where the comments went, and treat a set of files you cannot call closed as a reason not to archive at all. This is also the moment to ask whether anything verifies those comments still exist — the first archival is what makes such a check specifiable, so decide then and record the answer either way, rather than leaving it to a trigger nobody is reading.
- **A citation names the ADR number and what the decision forbids at that line — never the reasoning.** The reasoning has a home; a comment repeating it becomes a second source of truth, and the two drift. An error message is the exception, since its reader is already blocked and a clause of *why* is what makes it actionable. Fix one citation form per repo and record it where code authors meet it: two forms in one tree is what leaves a later check with nothing to match.
- **A citation covers the file it sits in and nothing else.** Citing three of five call sites reads as a defended decision and is not one.
- **Deletion is the failure to plan for, not staleness** — numbers are never reused, so an ageing citation still points into a chain. The one exception is a both-merged renumber (see **Renumbering an ADR**): the vacated number stays with the decision that kept it, so a citation missed there resolves to that other decision instead of dangling where you would notice — which is the silent failure the numbering rule exists to prevent. But refactor the code and the comment goes with it, and where it was an `Archived` ADR's defence, nothing reports the loss, because the ADR is invisible by design.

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
  chose? This is the rejected-options coverage test the `status` field entry already
  states for every defence: prescriptive prose that only states a preference guards
  nothing.
- **Is `revisit-when` still live?** Same test as above for every defence — don't archive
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

## Linking references

Link every reference to something outside the ADR's own prose — GitHub issues/PRs, web
pages, and code symbols (files, skills, functions, classes). If you name it as a source
of context, link it.

- **Mechanism** — reference-style Markdown links using the named/shortcut form, so the
  label *is* the anchor (`[#100]`, `` [`ClassRegistry`] ``). Collect definitions in one
  block at the very bottom of the file, after Consequences.
- **First mention only** — link the first occurrence of a given reference; later
  mentions stay plain (a code span for symbols, plain text for issues), so a repeated
  code symbol doesn't pepper the document with links. This tracks the reference itself,
  not its position, so it applies across sections too — a repeat in Decision stays
  plain even if the first mention was back in Context.
- **Symbols link to the file, not the line** — no line numbers or commit SHAs; both go
  stale and are not worth keeping in sync. That holds because an ADR describes a decision
  still in force, so following a moved path keeps the ADR true. The rule inverts wherever
  an entry describes a moment instead: a changelog entry is about one released version,
  so healing its links would make it describe a version that never existed — which is why
  `phx:writing-release-notes` requires a pinned ref there.
- **Paths resolve from the ADR, not the repo root** — the ADR lives in `docs/adr/`, so a
  path from the repo root needs the `../../` prefix (e.g.
  `../../skills/writing-adrs/SKILL.md`), and a peer ADR is bare (`001-some-decision.md`).
  A repo-root-relative path renders as a broken link.
- **Targets by type** — GitHub issue/PR → the full issue/PR URL; web page → its
  canonical URL; code symbol → the path to the defining file; peer ADR → its filename.
- **A code symbol from a dependency not vendored in this repo** links to that
  dependency's own upstream source (e.g. its GitHub repo, on its default branch) —
  never to a local install path (`.venv`, `node_modules`, etc.). That path is
  typically gitignored, so the link renders fine in your own checkout and is broken
  for everyone else's. Verify the branch and path resolve before citing them, the
  same as any other factual premise.
- **Order definitions alphabetically by label**, ignoring surrounding markup (so
  `` [`ClassRegistry`] `` sorts under C) — consistent with the repo-wide convention to
  alphabetise unordered collections.

### Worked example

```markdown
Following [#100][], we adopted the registry pattern from [`ClassRegistry`][].
See the [PEP 8 naming guidance][] for the convention.

We decided to implement `ClassRegistry` as proposed in #100, this time scoped
to a single module.

[#100]: https://github.com/todofixthis/class-registry/issues/100
[`ClassRegistry`]: ../../src/class_registry/registry.py
[PEP 8 naming guidance]: https://peps.python.org/pep-0008/#naming-conventions
```

### Common mistake

**Don't** re-link a reference just because it resurfaces in a later section —
the first link already spent it, no matter how far away or how many sections
apart the repeat is:

```markdown
## Context

Following [#100][], we adopted the registry pattern from [`ClassRegistry`][].

## Decision

<!-- Wrong: #100 was already linked above, in Context -->
We chose this approach because [#100][] specifically called out the need for
lazy registration.
```

The corrected form keeps `#100` plain text in Decision, since Context already
linked it:

```markdown
## Decision

We chose this approach because #100 specifically called out the need for
lazy registration.
```

## Review

After drafting an ADR — and before committing it — run two review passes, in order. Both apply to new ADRs and to any ADR you substantially edit.

**Exception — a frontmatter migration across the whole corpus.** Renaming or rekeying a field in every ADR is one change, not N substantial edits, so the ADR recording the migration carries both passes on the corpus's behalf. Where the migration *authors* a value per ADR rather than rewriting one mechanically, that judgement is still worth checking somewhere: have Pass 1 on the migration ADR review the authored values as a set, and say in the prompt that it is doing so.

### Pass 1: Principal-engineer review (subagent)

This pass needs a tool that starts a subagent. If you have none, run it yourself, as set out
after the list below.

Dispatch a subagent to review the draft as a senior engineer would. Give it the ADR file path; the codebase and prior ADRs (`docs/adr/`) are available to it. Prompt it to assess:

- **Soundness** — does the accepted option make sense for _this_ project, given prior ADRs and the constraints that survive Framing, below? Would a principal engineer choose differently?
- **Framing** — give it the load-bearing test from Conventions, and have it find the load-bearing premises itself rather than audit those the ADR lists: which statement in Context, or which thing every option keeps, would let a cheaper option win, or leave nothing to decide, if dropped? For each: is the place it was decided cited, and was its cost weighed there? Have it open that place, and look — prior ADRs, the request, a repository the project names — before calling an uncited premise undecided; quote in the brief whatever the request said of a premise, since the reviewer cannot see the conversation. Where its cost was weighed nowhere: did the draft check what the premise buys, by observation and not by repeating the premise's stated reason, and does an option or a Decision sub-question vary it? Material findings, each reported with the check to run or the question for the maintainer, never a redesign: a load-bearing premise whose cost was weighed nowhere and that no observation checks, whether or not an option varies it; one whose cost was weighed nowhere that neither an option nor a Decision sub-question varies; an alternative dismissed only in Consequences; an accepted option whose new invariants, special cases or guards for its own workaround go unpriced. Nothing is reported on a frame Context declares interim, with the state aimed for and what stops reaching it; on a premise decided with its cost weighed, or whose removal would not change the ranking — judged without the grounds the draft has left unverified, since a cheaper option rejected only on those is still open: "have you considered not doing this?" with no premise named is not a finding.
- **Unsurfaced trade-offs** — are there notable costs, risks, or downsides of the accepted option the ADR does not mention?
- **Implicit assumptions** — what does the decision take for granted that a reader would not know? Each should be stated explicitly.
- **Archival** — if the ADR is `Archived`, does `archived-because` name a defence that exists and lands early enough to change the plan rather than only reject the result? Push back hard: a decision that merely feels settled is the tempting one to archive, and a wrongly archived one stays invisible until someone re-litigates it. Where the defence is a path-scoped rule, have it open the rule file: does it exist, does it live in the repository, did it go in with the archival, is every path in `scope` bar the rule's own entry reached by the rule's globs or by another named defence, does it state the constraint itself rather than only pointing at the ADR, and did the archiver watch it load in a session that had read nothing matching beforehand? Then the gate the rule stands or falls on: would the breaches it defends against be authored by an agent reading through the tool the rule loads on, and do comments cover the files a person editing by hand would author in? Where the defence is ambient project instructions, have it open the file: does the text forbid every option the ADR rejected rather than merely state the one it chose? Whatever the defence, does a live or near-fired `revisit-when` argue for staying `Accepted` regardless? If it is `Accepted`, ask whether a *qualifying* defence could be named — not whether anything defends it, since a real defence can still fail the timing test.
- **Revisit trigger** — does `revisit-when` state a condition whose arrival would change the choice, rather than one the decision already accommodates? Where it is unset, ask what would reopen the decision: nothing reopening it is a real answer, an unstated condition is one nobody will act on.
- **Factual accuracy** — is every claim about tooling, workflow, or platform behaviour true of the actual configuration? Have it check config, workflow files, and live settings itself rather than review your notes, and report what each claim was verified against. A premise the ADR itself hedges — "unverified", "presumably", "should" — is a finding: verify it, or show the decision does not rest on it.
- **Frontmatter sufficiency** — would an agent that reads _only_ the frontmatter (`summary`, `scope`, `status`, `revisit-when`) avoid breaching this decision? If the decision constrains future work, the `summary` must make that constraint discoverable and `scope` must name the paths where a breach would be authored — an ADR scoped narrower than it binds is unreachable from the files it governs. This holds for `Archived` ADRs too, even though nothing reads their frontmatter by default: archiving is reversible, and one restored later — perhaps because it was archived in error — carries whatever it was written with.

Ask for specific, actionable findings — not a rewrite. Incorporate the feedback, then **re-dispatch a fresh subagent** with the revised draft to verify each finding was addressed and no new issue was introduced. Repeat until the review returns no material findings.

**With no tool that starts a subagent**, review the draft yourself: re-read the ADR from disk
against each point above, opening the config, workflow and files each claim rests on, and
repeat after each revision until a pass finds nothing material. This review is not
independent. You framed the decision, so Framing and Soundness are the points you are least
able to check. Say the ADR was self-reviewed when you hand it over, and ask the person to
read it for those two.

### Pass 2: Conciseness pass

Edit the ADR yourself for redundancy and consolidation. The rule: each point lives in exactly one section — the one whose job it is (see Conventions). When the same point appears in two sections, keep it where it belongs and cut the duplicate. Common cases:

- **A Pro/Con/Risk that restates a downstream effect** belongs in Consequences; cut it from Options.
- **A Pro that the Decision already gives as a reason** — the Decision explains why the option won, so the matching Pro is redundant. Cut it, keeping only a distinct detail it adds (if any). The accepted option's Pros are the usual offender, because the Decision elaborates exactly those points.
- **A Context sentence that argues _for_ the chosen approach**, rather than stating the problem and forces, belongs in Decision; move it.

When you cut or relocate a point, remove it cleanly — do not leave a note explaining the edit (e.g. "(see Decision)", "moved from Context", "covered above"). Such pointers re-add the words you just saved and read as edit history the reader does not need.

Target the shortest version that preserves all reasoning and flow — don't strip the Options comparison so far that the accepted option loses its profile. Stop when no sentence can be cut or moved without losing reasoning.

Reference-style links are easy to get subtly wrong: a missing or mismatched definition
renders as literal text rather than erroring, and over-linking is easy to miss. Verify:

- Every reference label used has a matching definition, and every definition is used —
  no orphans. A conciseness pass can remove a reference's last usage but leave its
  definition behind; watch for that specifically.
- Each target resolves — the issue/PR exists, the path exists, the URL is valid.
- Scan the whole draft for any reference whose link syntax (`[label][]`) appears more
  than once — keep the first occurrence linked and convert every later occurrence of
  the same reference to plain text (or a code span, for symbols).

## Supersession Workflow

When a new ADR overrides an existing one:

1. Write the new ADR referencing the old one in the Context section
2. Run `sh "${CLAUDE_SKILL_DIR}/adr.sh" supersede OLD --by NEW`; it sets the status and the field and regenerates the index
3. Commit both ADRs and `docs/adr/INDEX.md` together

Superseded ADRs are excluded from the index automatically. Marking the old one is not a substantial edit — see the note at the foot of the next section.

## Discharging a Revisit Trigger

When a new ADR meets an older one's `revisit-when` and answers it, wholly or one condition of it:

1. Write the new ADR, quoting in its Context the trigger it met
2. Run `sh "${CLAUDE_SKILL_DIR}/adr.sh" discharge OLD --by NEW`, then strike the condition through everywhere the old ADR's body sets it out, naming the ADR that spent it. Where `revisit-when` names several conditions and the new ADR spends only some, pass the rest as `--leaving "…"`, with each backtick and `$` escaped as the paragraph under the command table says, which replaces the field verbatim, so it keeps a live trigger and the index keeps carrying it. The tool cannot tell conditions apart: without `--leaving` the field goes, live conditions included, and a rewording that spends nothing is a renewal (below), not a discharge
3. Commit both ADRs and `docs/adr/INDEX.md` together

Step 2 edits the body because that is where the condition reads as an instruction, and it is what someone who opened the file is reading. Leave it standing and the ADR tells them to revisit while its frontmatter says the question is answered. Search the whole body rather than the section you expect: where an ADR carries several conditions, one may be argued in Decision and another only named in Consequences, each worded to its paragraph rather than to the field.

A new ADR that reverses the older decision supersedes it instead — follow the supersession workflow above and set no discharge field. A `Superseded` ADR is already out of the index, so a discharge recorded on one empties a cell nobody reads.

The test between the two is the older ADR's own words, not the trigger's. An answer that
contradicts a claim the older decision makes — "every script", "no exception", "never" — has
reversed that claim for the case it introduces, however narrow, and the two ADRs would then
sit in force disagreeing. That is a partial supersession: write the new ADR as a restatement
of the older decision with the claim narrowed to the cases it still covers and the new case
named alongside, supersede the older ADR with it, and set no discharge field. A discharge
fits only where the older decision survives the answer intact.

A new ADR that closes one *mechanism* by which an older condition could arrive has not discharged it either: the condition survives, narrower. Cut the closed mechanism from `revisit-when` and name the closing ADR where the older body sets the condition out. This is the easiest of the five to miss, because the new ADR is not about the old one at all — and a narrowing left untraced reads as the two ADRs simply disagreeing.

An ADR that *arms* an older trigger has not discharged it either. Arming makes the condition fail loudly — a check that rejects the breach and names the ADR to reopen — where discharging answers the question the condition was waiting on. The condition is still the one to revisit on, so leave both fields as they are and record the arming as a Consequences bullet in the older ADR.

A new ADR that meets a condition and finds the older decision still right has not discharged it either: the condition *renews*, since the next instance asks the same question. The test against discharging is whether the answer settled the question for every later instance — a matrix over every skill answers "a second skill ships tooling" for the third and fourth too — or for this one alone. Set no discharge field; where the condition was written as an ordinal, reword `revisit-when` for any instance; and record the finding — what arrived, what it showed, and the ADR — as a Consequences bullet in the older ADR.

None of the edits these five workflows make to an older ADR — marking it superseded, cutting a spent condition and striking it through, cutting a closed mechanism, rewording an ordinal, recording an arming or a renewal — changes the decision, so none owes the review passes. The decision is untouched, and the new ADR carries both passes for the pair.

## Renumbering an ADR

Expect to need this. Numbers are allocated by reading the directory, so two branches open at
once often take the same one. Nothing surfaces that while the branches are apart; the tool
reports a collision once both land in one tree — after a rebase or a merge from the trunk
brings a sibling's now-merged ADR in beside yours.

**Do not renumber ahead of that moment to dodge a collision you have only heard about** — from
a sibling PR's diff, a teammate, wherever. Skipping to a number nothing claims yet leaves the
one you vacated unclaimed too, and `check` now refuses that (ADR 033) the same way it refuses
two files sharing a number. Keep your own number until a real collision exists in your own
tree; two branches landing on the same number is resolved once, by whichever merges second,
not by one guessing ahead of the other.

Once a real collision exists — your rebase brought a sibling's ADR in under the same number as
your own — run `sh "${CLAUDE_SKILL_DIR}/adr.sh" renumber OLD` on your own file, `OLD` being
the number you now share; leave `NEW` for the tool to pick (one past everything now in the
tree). It picks whichever of the two `OLD`-numbered files sorts first by filename — check
that this is the one you meant to move before trusting the result, since the tool has no
other way to tell your file from the sibling's, and refuses outright rather than guess if a
third file also claims `OLD`. It moves the file, the heading, and the index outright, and a
peer's link target naming the moved file's own slug follows too, since that slug belongs to
no other file. Everything else a peer says about `OLD` — a bare `ADR OLD` citation,
`superseded-by: OLD`, `revisit-discharged-by: [OLD]` — is safe to rewrite the same way only
while `OLD` names one file; the moment it names two, nothing left in that text says which one
was meant, so every one of those is left naming `OLD` and reported for you to move by hand —
alongside every citation outside `docs/adr/` (a code comment, `AGENTS.md`, a plan, a skill),
which this never edits either. The search covers the `ADR NNN` and `NNN-<slug>` forms alone: a
path form such as `docs/adr/NNN` matches neither, and the renumbered ADR's own `summary`,
`revisit-when` or body naming its number is yours too. Searching by hand, anchor the number at both ends and allow any padding (`rg '\bADR 0*100\b'`): a bare `ADR 100` also matches `ADR 1000`. Miss one and it still resolves — to
whichever decision kept the number — which is the silent failure the numbering rule exists to
prevent. Say in its Context that it was renumbered and from what, so a citation you could not
reach — a review comment, a link from outside the repository — still leads somewhere.

Give `NEW` yourself only to land on a specific, already-gap-free number for a reason unrelated
to the collision — grouping related decisions adjacently, say. The tool refuses either way, an
omitted or a given `NEW` alike, if the move would leave a hole behind.

A renumber is a mechanical edit, like the five workflow edits above, so it does not re-owe the
Review passes: the decision itself is untouched.
