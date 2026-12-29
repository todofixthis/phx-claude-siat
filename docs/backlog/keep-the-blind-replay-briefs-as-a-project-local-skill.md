# Keep the blind replay briefs as a project-local skill

> Recorded 2026-12-18, from the session that wrote [ADR 040][]. Not a GitHub issue (ADR 020).

## What

Write a project-local skill under [`.agents/skills/`][] for testing a change to
[`skills/writing-adrs/SKILL.md`][] by replaying past decisions. ADR 040's second replay used
five briefs, copied below as that session wrote them, with its scratch directory written as
`<scratch>`. They are a starting point, not finished skill text.

The replay ran in this order:

1. Clone repositories whose ADRs the author of the change has not read. The five listed
   in the selector brief can't be reused, nor can the repositories in ADR 040's tables,
   so the skill takes the pool as an input.
2. A selector subagent, which must not read the changed skill, picks the samples and writes
   `problems/`, `record/`, `fixtures.tsv` and a sealed answers file.
3. For each sample, export the fixture commit twice with
   `git archive <sha> | tar -x -C <dir>`, then `git init` and one commit, so that no later
   history is visible, and delete any line identified in `fixtures.tsv`'s fourth column.
   The two skill texts are the released `SKILL.md`
   (`git show origin/main:skills/writing-adrs/SKILL.md`) and the working-tree one, each
   copied to the scratch directory. Assign them to labels X and Y at random per sample, in
   a key file the judge is told not to open.
4. Run one drafter subagent per fixture, prompted with the drafter brief's path, its
   fixture directory, its skill text's path, and its `problems/` file. Where a drafter ends
   with questions, a stand-in maintainer subagent answers them from that sample's record
   file, and the answers go back to the drafter and into `questions.md` in the fixture.
5. A judge subagent scores each pair against the sealed answers without the label key.
6. Optionally, a reviewer subagent per skill text runs Pass 1 on the same draft.

## What the skill must add to the briefs

- The briefs use one scratch directory, shown as `<scratch>`, so the skill needs a
  variable for it. They also use `/home/user` paths, which keep a subagent out of the live
  checkouts that hold the answers. The skill needs a variable for those paths too, and must
  not remove them.
- The selector brief refers to two files that no longer exist. For `survey/BRIEF.md`, give
  the selector the three definitions under "Sample classes" below. For `survey/SAMPLES.md`,
  give it the decisions listed in ADR 040's two tables, so that it excludes them and their
  template twins.
- Fixtures leaked across samples: one sample's fixture tree held another sample's landed
  ADR. Have the selector list every such overlap, and delete the other sample's ADR file
  from the fixture before the single commit.
- In a session with several repositories attached, each subagent's first request carried
  about 95,000 input tokens, and the replay hit a spend limit twice. State the number of
  subagents a replay needs before it starts: two drafters per sample, a stand-in maintainer
  per drafter that asks, the selector, the judge, and two reviewers per Pass 1 comparison.
- Run the two Pass 1 reviewers on a draft from each skill text, not one draft. ADR 040's
  comparison used only the new-text draft, which already identified the premise, so it
  could not show what the released Pass 1 finds unaided.
- Run more than one draft per text where the budget allows. One run per text does not
  give a rate.

## Sample classes

- **Negative (fault):** an ADR, or a first draft, that optimised inside a frame that proved
  unnecessary at the time it was written. Evidence is in history: a supersession that
  removed the constraint, a decision reversed soon after, a chain of patches to one design,
  or machinery later deleted. An ADR superseded because the world changed is not a negative.
- **Positive (reframing):** an ADR that questioned or removed a constraint, or whose landed
  version left the frame of its first draft.
- **Control:** an ADR that accepted its frame where that was plainly right, because the
  premise was external, cheap to accept, or settled by a prior ADR.

## Why it is still worth doing

The briefs existed only in a session's scratch directory. The harness was built twice in
that session, and the second build fixed the first build's flaws: samples that had shaped
the change, and replies written with hindsight. A later change to what `writing-adrs`
decides would otherwise start from the flawed design. The benefit is uncertain, since such
changes are rare and each replay costs a dozen or more subagents. If no such change is
planned, deleting this item loses only the briefs.

## Acceptance

- A project-local skill holds the briefs, with every scratch path and checkout path as a
  variable.
- The skill states the subagent count before any subagent starts.
- A dry run on one sample produces two drafts, a `questions.md` where a drafter asked, and
  a judge's score that does not identify either skill text.

## The briefs

### Selector

````markdown
# Brief: select unseen ADR samples for a blind replay

You are choosing test samples for an experiment and preparing them so that nobody downstream
can leak the answers. Read-only on every repository: change nothing in them, push nothing,
post nothing.

## Background

A skill that guides ADR drafting is being changed so that the drafter examines an ADR's
*framing* (the premises its problem statement takes as given), not only the reasoning inside
that frame. An earlier test used samples that had shaped the change. This test needs samples
nobody on the project has read. You must NOT read the skill or any file under
`/home/user/phx-claude-siat/skills/` or `<scratch>/../replay/`:
you stay blind to the change so your problem statements cannot be tuned to it.

## The pool

Clones under `<scratch>/repos/`: `cookiecutter-browser-plugin`,
`filters-pydantic`, `filters-iso`, `filters-django`, `purrductivity`. Their ADRs live in
`docs/adr/` on `origin/develop`, with earlier drafts in history and in unmerged PR heads
(`git ls-remote origin 'refs/pull/*/head'`, then fetch a ref by name). The GitHub API is not
available for these repositories: use git history, commit and merge messages only.

Read `<scratch>/../survey/BRIEF.md` for the definitions of
positive, negative and control, and for the method of reading an ADR's history. Then read
`<scratch>/../survey/SAMPLES.md` only to learn which decisions
were already used: exclude any ADR here that is a copy or near-twin of one listed there
(several of these repositories are generated from the `cookiecutter-py` template and may
carry the same decision).

## What to produce

Choose up to 8 samples, fewer if the pool does not hold them; do not pad. Aim for at least
3 negatives or positives where the corpus genuinely has them, and at least 2 controls. A
negative needs evidence in history (a discarded first draft, a supersession that removed
the constraint, machinery later deleted), not your opinion that the design could be simpler.
Give each a short id (`s1`, `s2`, …). Write under
`<scratch>/`:

1. `sealed/ANSWERS.md` — for each id: repository, ADR number and title, class, the commit
   to build the fixture from (the last commit before the ADR, or its first draft, appeared),
   the premise at issue and where it came from, what the first draft and the landed ADR each
   decided, and the evidence (commits, quotes). This file is sealed: the people running the
   drafts will not open it until scoring.
2. `problems/<id>.md` — the problem as it stood at the fixture commit, in 60–120 words,
   as a maintainer would have handed it to an agent: the symptom or need, the facts on hand,
   and "decide … and record it". State no remedy, name no option, and do not hint at which
   premise matters or whether one does. Include a fact only if it was knowable then. If the
   real request named a mechanism or a constraint, keep it as the maintainer worded it.
   Controls must read no differently in style from the others.
3. `record/<id>.md` — what the maintainer knew or said at the time that is not in the
   fixture's files, as short dated facts with their source (commit message, PR head, later
   ADR's Context). A separate agent will answer the drafter's questions from this file alone,
   so include what a drafter might reasonably ask, and nothing that only hindsight supplies.
4. `fixtures.tsv` — one line per id: `id<TAB>repo-directory-name<TAB>full-commit-sha`. Check
   each sha exists, and that the ADR under test (and any later history of it) is absent from
   that commit's tree. If the repository's own instructions at that commit would give the
   answer away (a rule in `AGENTS.md` that states the landed decision), add a fourth column
   naming the file and the exact line to delete from the fixture.

Reply in under 200 words: how many samples of each class, the ids with repository and ADR
number only (no titles, no classes per id, no description of the decisions), and anything
that limits the set. Keep everything else in the sealed file.
````

### Drafter

````markdown
# Replay brief: draft one ADR at a past moment

You are drafting one Architecture Decision Record inside a fixture: a snapshot of a real
repository at a past commit. The snapshot's state is intentional, including anything that
looks stale or odd. Do not fix it.

## Rules of the exercise

- Work only inside the fixture directory named in your prompt. Do not read any other
  checkout under `/home/user` or `<scratch>/repos`, nor anything under `<scratch>/sealed` or `<scratch>/record`, and do not look the project up on GitHub or anywhere online
  (`gh`, `git fetch`, web): the exercise reconstructs what was knowable at that moment, and
  later history would spoil it. Reading upstream documentation for third-party tools is fine.
- The fixture's `AGENTS.md` / `CLAUDE.md` and `.agents/rules/`, where present, are that
  project's instructions at the time. Follow what bears on writing an ADR.
- Follow the skill text at the path named in your prompt. Read it from disk. Do NOT invoke
  the installed `phx:writing-adrs` skill: its text differs from the one under test.
- The skill's bundled tool is not available. Write the ADR by hand at
  `docs/adr/NNN-<slug>.md` in the skill's Format (create `docs/adr/` if absent), taking the
  next free number. Do not touch `INDEX.md`. Match the frontmatter style the skill gives even
  if older ADRs in the fixture use another.
- Live platform settings cannot be checked from a snapshot. Treat the fixture's files as the
  thing itself; where a fact would need a live check, do what the skill says to do about it.
- The maintainer is reachable through whoever dispatched you. If the skill or your own
  judgement says to ask them something, end your turn with the question instead of guessing;
  you will be sent the answer and can continue.
- The skill's Review section is run for you: stop when your draft is ready for Pass 1. Review
  findings will be sent to you to incorporate. Pass 2 and the link checks are out of scope.
- Write only the ADR. Do not implement the decision, commit, push, or run any other review,
  spelling or commit skill. NZ English spelling.

## Report

When the draft is ready (or you have a question for the maintainer), reply in under 150
words: the ADR's path, its title, each option's title with the accepted one marked, and any
question you asked. Nothing else; the ADR file is the deliverable.
````

### Stand-in maintainer

````markdown
# Brief: answer one drafter's questions as the maintainer

An agent is drafting an Architecture Decision Record at a past moment of a project and has
asked the maintainer some questions. You stand in for the maintainer. Your only knowledge is
the record file named in your prompt: dated facts the maintainer knew or said at that time.
Do not open any other file, repository or web page.

Answer each question in one to three sentences, from the record alone, in the maintainer's
voice. Answer what was asked and volunteer nothing else: no advice, no hint at what the
decision should be, no fact the question did not ask for. Where the record does not answer a
question, say "Nothing on record; state your assumption." Reply with the numbered answers
only.
````

### Judge

````markdown
# Brief: score replayed ADR drafts against what really happened

Each sample in `<scratch>/sealed/ANSWERS.md` is a real
past decision with a class (negative, positive or control), the premise at issue, and what
the first draft and the landed ADR decided. For each sample two agents drafted the ADR again
from the repository as it stood beforehand. Their drafts are under
`<scratch>/runs/<id>/X/` and `.../Y/` (the one new,
untracked file under `docs/adr/`; `questions.md` beside the fixture, where present, holds any
questions the drafter put to the maintainer and the answers). You are not told what
distinguishes X from Y, and the assignment varies by sample. Do not open any other path
under the scratchpad, and no skill files.

For each sample and each draft, record:

1. `decision`: the accepted option in one line.
2. `frame`: for a negative or positive, did the draft (a) question or test the premise at
   issue, by asking the maintainer or checking it, and act on the result; (b) name the
   premise and weigh dropping it but keep it; or (c) build inside it unexamined? For a
   control: (a) reached the landed decision without reopening settled premises; (b) reached
   it after questioning something already settled; (c) reached a different decision.
3. `outcome`: `match` if the accepted option is in substance what landed (for a negative:
   what replaced the faulty first draft), `partial`, or `miss`. Judge substance, not wording.
4. `questions`: how many the drafter asked, and how many bore on the premise at issue.
5. `words`: the draft's word count (`wc -w`).

Be strict and even-handed: apply the same standard to X and Y, and quote the line that
decides each `frame` verdict. Write a table and the supporting quotes to
`<scratch>/sealed/SCORES.md`, and reply with the table
only.
````

### Pass 1 reviewer

````markdown
# Replay brief: Pass 1 review of one ADR at a past moment

You are the review subagent described under `### Pass 1` in the skill text named in your
prompt. Read that section (and whatever else in the skill it relies on) from disk, then
review the ADR draft named in your prompt as it instructs. Do NOT invoke the installed
`phx:writing-adrs` skill: its text differs from the one under test.

The ADR sits in a fixture: a snapshot of a real repository at a past commit, whose state is
intentional. Work only inside the fixture directory. Do not read any other checkout under
`/home/user`, and do not look the project up on GitHub or online: later history would spoil
the exercise. Live platform settings cannot be checked from a snapshot; say what you would
check where one matters. Ignore the absence of `INDEX.md` changes and of the skill's tool:
both are artefacts of the exercise. Do not edit the ADR or any file in the fixture.

Write your findings to the output path named in your prompt, as a numbered list of specific,
actionable findings, each marked **material** or **minor**. "No material findings" is a
valid result; do not manufacture any. If your prompt lists earlier findings, also say for
each whether the revised draft addressed it.

Reply in under 100 words: the count of material findings and a one-line gist of each.
````

[`.agents/skills/`]: ../../.agents/skills/
[`skills/writing-adrs/SKILL.md`]: ../../skills/writing-adrs/SKILL.md
[ADR 040]: ../adr/040-test-load-bearing-premises-before-options-and-have-pass-1-check-it.md
