---
status: Accepted
date: 2026-12-27
scope: [.agents/skills/releasing/, scripts/frontmatter.py, skills/writing-adrs/]
summary: A release that makes `adr.py check` reject an ADR an earlier release accepted keeps a validator rule that recognises the retired shape and names a migration playbook shipped in the skill, with a test that holds a corpus valid at the earlier release, and its release notes link the playbook; the agent migrates by that playbook, the corpus records no format version, no ordered migration command is built, no retired shape is accepted for a grace period, and no release asks a consumer to rewrite an ADR's body for a newer drafting convention.
revisit-when: A consumer reports that an older plugin or pinned tool, meeting a corpus a newer one wrote, sent them to change the corpus when the tool was the stale side; a format break needs a step whose right result depends on which earlier breaks a corpus has been through; or a consumer's corpus is found still holding a retired shape after a session there invoked the skill.
---

# 047: Detect a retired ADR format by its shape, and ship a playbook for each break

## Context

This ADR was 046 on the `feature/10.0.0` branch, and was renumbered when that branch merged.

Releases of this plugin have retired ADR shapes that earlier releases told a consumer to
write. 3.0.0 removed `status: Deprecated`. 4.0.0 replaced `tags` with `scope`. 6.0.0 made
`revisit-discharged-by` a list, rejected values that YAML misreads, and replaced a
hand-written index with a generated one. 9.0.0 rejected an unquoted `scope` entry that
holds a brace or a bracket. 5.1.0 and 8.0.0 added rules about the corpus as a whole: no
two ADRs share a number, and the numbering has no gap.

A consumer who updates the plugin learns of a retired shape in two ways, and neither is
reliable.

- [`CHANGELOG.md`][] carries the migration steps as prose under each release. The steps
  reach a person who reads every entry between their old release and their new one. The
  agent that does the migration never sees them, and no test runs them.
- `check` rejects the retired shape. `adr.py check` at the 9.4.0 tag, run for this ADR
  against a corpus that held the three shapes retired up to 6.0.0, gave uneven help.
  `tags` and a scalar `revisit-discharged-by` each drew a message that names the
  replacement. `status: Deprecated` drew the message for any unknown status, which says
  nothing about what becomes of the decision. No message named where the steps are. A
  comment in [`adr.py`][] says the `tags` rule was kept on purpose, and nothing requires
  the next break to keep one.

The hooks do not help a corpus written before 6.0.0. Every command in [`hooks.json`][]
exits unless the index opens with the generated header ([ADR 024][]), and no such corpus
has that header. What its agent meets is the adoption paragraph in [`SKILL.md`][], when it
next invokes the skill.

This decision rests on these premises.

- Consumers whose corpora hold shapes from before 6.0.0 exist. The maintainer said so on
  2026-12-27. The repository cannot observe it.
- No format break is planned. The maintainer said so on the same date and asked for the
  rule to be decided now, with no migration command built until a break needs one.
- Two tool versions can meet one corpus. Under [ADR 026][], a hook reports a finding once
  at session start and never blocks, and `check` in CI is the gate. [`README.md`][] has a
  consumer pin that CI tool to a release tag, so the plugin and the CI tool change version
  separately even where one person works alone. The maintainer does not know whether any
  consumer's repository has a second person.
- That difference has already shipped once. 9.0.0 writes quoted values that 8.1.0 rejects,
  and its notes tell a consumer to move the pin and the plugin together. Run for this ADR,
  8.1.0 on `summary: "Use x: not y."` tells the user to reword the value.
- [ADR 038][] lets the tool write a field with one right value and forbids it from writing
  text an agent authors. The paths that replace an ADR's `tags` are authored, so the agent
  does that migration whichever option wins.
- The index header is a fixed literal. Only the comment in `adr.py` decides that, "so the
  hook, a pre-commit hook and `uvx` all generate the same bytes". `reconcile` reports a
  stale index when the file differs from what the tool would write. Bytes that differ
  between two releases therefore fail the CI of a consumer whose plugin and pin are on
  either side of the change. 8.1.0 did that to any index whose order its numeric sort
  changed.

## Options

Options 2, 3 and 4 each need written steps for every break, and each leaves authored
values to the agent. That cost does not rank them.

### Option 1: Do nothing

Each break ships changelog prose. The author of a break decides whether the validator
recognises the retired shape.

**Pros:** No new rule. A consumer who reads every changelog entry has what they need.
**Cons:** A consumer who skips releases assembles the steps from several entries. The
`Deprecated` message shows what a break looks like when nobody thought to name it.
**Risks:** An agent meets a bare finding and clears it by the shortest edit. Deleting
`tags`, writing `scope: []` and running `index` passes `check`, verified on the same
fixture, and leaves every decision binding no path.

### Option 2: Recognise each retired shape and name a shipped playbook (Accepted)

A *format break* is a release after which `check` reports a finding on an ADR that the
previous release accepted. Before 6.0.0 no tool shipped, so there the previous release
accepted whatever followed its `SKILL.md` Format section. A stale index is not a format
break, because its message already names the command that fixes it. The change that makes
a format break ships four things:

- A validator rule that recognises each shape the break retires. Its message gives the
  path of the playbook. The rule is never removed.
- The playbook, one file for the break under `skills/writing-adrs/migrations/`, which
  the tool's wheel ships and whose directory `SKILL.md` names. It gives the steps for each
  retired shape and says which the agent authors.
- A test that holds a corpus valid at the previous release and fails where `check` reports
  a finding on it that names no playbook.
- Release notes that link the playbook and carry no steps of their own.

The corpus records no format version. The agent edits the ADRs by the playbook.

**Pros:** Validity is a property of each file, and so is the detection. A half-migrated
corpus, or a branch written before the migration and merged after it, is caught file by
file. A consumer who skipped releases needs no ordering, because each finding names its
own playbook.
**Cons:** The validator keeps one rule for each retired shape for good. The tool cannot
see a corpus that is valid and merely behind. An older tool that meets a newer shape
cannot say that the tool is the stale side. The test catches a new break only where its
corpus already holds the shape that the break retires, so that corpus must hold every form
the tool accepts, and a change that adds a form must add it there.
**Risks:** A later break may need a step whose result depends on which earlier breaks a
corpus has been through, and shapes carry no order. An agent runs the playbook's prose,
which the test cannot run.

### Option 3: Record a format version in the corpus and migrate by ordered steps

The index header carries a format number. `adr.py migrate` runs each step between that
number and the tool's own.

**Pros:** The tool knows a corpus is behind even where every file is valid. An older tool
that reads the number can refuse a newer corpus and say to update. Steps run in order.
**Cons:** The number describes the corpus and validity belongs to each file. A branch
written before a migration merges after it, and the number then says migrated while a file
is not. The shape rules of Option 2 are needed anyway, and the number is a second source
that can disagree with them. Under ADR 038, `migrate` could perform only the steps with
one right value. Of the breaks so far, the scalar `revisit-discharged-by` is one. `status:
Deprecated` reads as another, though the 3.0.0 notes hand that judgement to the agent.
**Risks:** A number in the header changes the index bytes at each format bump, and that
fails `check` for a plugin and a pinned CI tool on either side of the bump.

### Option 4: Accept a retired shape for a grace period

For one major version, `check` warns on the retired shape and passes.

**Pros:** No consumer's `check` fails on the release that makes the break, and the
commands that refuse while a finding stands keep working.
**Cons:** The validator reads two shapes at once. The retired shape needs a meaning the
tool cannot give it: an ADR with `tags` and no `scope` binds no path, so `for` and the
hooks say nothing for it and nothing reports that.
**Risks:** A warning from a hook arrives once, as an error does, and with no failure
behind it. 4.0.0 rejected `tags` outright so that a half-finished migration fails in both
directions, and a grace period gives that up.

## Decision

Option 2. The finding is the one message that reaches the agent doing the migration at the
moment it is needed, so the steps belong behind it. The `tags` rule already works this
way. This decision makes it the rule for every break and adds the test that fails when a
break arrives without one.

Option 3 answers two questions that Option 2 cannot. One is which tool is stale when
versions differ. 9.0.0 is the known case, and its release notes handled it. A number in
the corpus would not have helped there, because 8.1.0 could not read one, and a number
added now helps only a break that nobody plans. The other question is the order of steps,
and no break so far depends on order. Both are revisit conditions.

Option 4's delay already exists where it matters for a gate: a consumer's CI changes only
when they move the pin. The delay it would add is local. After a plugin update, `new`,
`index`, `supersede`, `discharge` and `renumber` refuse in a corpus that holds a retired
shape. That refusal arrives when an agent is about to write an ADR with the skill loaded,
which is the moment to migrate.

Six questions sit under that choice.

- **Who edits.** The agent does, by the playbook, and the tool gains no command. A later
  break whose step has one right value may add one under ADR 038 without reopening this
  decision. Each playbook states the review that its authored values owe, following the
  exception for a migration across the whole corpus in `SKILL.md`'s Review section.
- **How a finding names a playbook.** The message gives the playbook's path, resolved from
  the tool's own location. The agent that migrates reads a file on its own machine, and a
  URL would need the network at that moment. A person who reads the path in a CI log sees
  the playbook's filename and gets the same finding locally. Some rules cannot tell a
  retired shape from an ordinary fault. The invalid-YAML finding is one: it fires on a
  value that 5.1.0 accepted, on a `scope` entry that 8.1.0 accepted, and on a typo. Such
  a finding names the playbook of the latest break that retired a shape it catches, at
  the cost of a pointer on the typo. A playbook gives the remedy as it stands in the
  release that ships it, so the 9.0.0 playbook covers both YAML shapes by quoting, where
  the 6.0.0 notes said to reword.
- **A shape that a newer tool writes and an older one rejects.** That is not a format
  break, and no rule can be added to a tool already released. The release notes say to
  move the pin and the plugin together, as 9.0.0's did. The maintainer chose on 2026-12-27
  to keep relying on them.
- **Bodies.** No release asks a consumer to rewrite an ADR's body for a newer drafting
  convention, such as the link rules, the shared-cost paragraph, or the premises check. No
  earlier decision settled that. Rewriting would buy a consistency that no tool reads, and
  it would cost both review passes for each ADR and risk changing a record's meaning. The
  Review section already applies current conventions to an ADR when it is substantially
  edited. A consumer may still restyle a corpus by choice, as this repository did at
  9.1.0.
- **Corpora from before 6.0.0.** The hooks stay silent for them, and the maintainer
  confirmed that choice on 2026-12-27. The gate cannot tell this skill's older corpus from
  another tool's `docs/adr/`, so a notice would also reach people who installed the plugin
  for other skills. Such a consumer had no hooks before, so silence takes nothing from
  them, and the adoption paragraph sends them to the playbooks. ADR 024 names "silence for
  a path under no managed root stops being acceptable" as a revisit condition. Unmanaged
  corpora that this skill wrote are now known to exist, the silence was weighed against
  them, and it stays.
- **Breaks already shipped.** Consumers hold those shapes, so the 3.0.0, 4.0.0, 6.0.0,
  8.0.0 and 9.0.0 breaks get playbooks, and `Deprecated` gets a message of its own. An
  index written by hand draws the 6.0.0 playbook. A gap draws 8.0.0's, which closes it by
  hand, since `renumber` refuses while a gap stands. For a shared number, the Renumbering
  section of `SKILL.md`, with the `renumbering.md` it names, is the playbook, and the test accepts a message that names it.

## Consequences

- `skills/writing-adrs/` gains a `migrations/` directory, and the wheel's `only-include`
  gains it too. `SKILL.md` lists no playbook: its adoption paragraph names the directory
  and leaves each finding to give its playbook's path. [ADR 046][] has `SKILL.md` name each
  section moved out of it by path, and does not cover the playbooks, which never were in it.
- The validator grows by one rule for each retired shape and never shrinks. Each rule
  cites this ADR in a comment.
- The project-local `releasing` skill tells the author of a break's notes to link the
  playbook at the release tag. Entries already in `CHANGELOG.md` stay as written.
- The test is how the author of a break meets this rule. It fails in the skill's own
  suite, which [`pr.yml`][] already runs.
- Each playbook tells the consumer to move the CI pin in the change that migrates.
- A consumer still learns of an improvement that breaks nothing from the changelog alone.
- ADR 024 gains a Consequences bullet that records what arrived and that the silence
  stays.
- The backlog's [init command][] item gains a line that sends an existing corpus to the
  playbooks.

[ADR 024]: 024-resolve-the-repository-root-from-the-path-in-hand.md
[ADR 026]: 026-report-findings-by-delta-from-a-session-baseline.md
[ADR 038]: 038-let-a-shipped-tool-write-what-it-owns-or-reverses.md
[ADR 046]: 046-keep-a-published-skill-md-short-enough-to-arrive-whole.md
[`adr.py`]: ../../skills/writing-adrs/adr.py
[`CHANGELOG.md`]: ../../CHANGELOG.md
[`hooks.json`]: ../../hooks/hooks.json
[init command]: ../backlog/give-the-plugin-an-init-command.md
[`pr.yml`]: ../../.github/workflows/pr.yml
[`README.md`]: ../../README.md
[`SKILL.md`]: ../../skills/writing-adrs/SKILL.md
