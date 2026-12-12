---
status: Accepted
date: 2026-12-12
scope: [.github/workflows/pr.yml]
summary: gate passes only when every needs.*.result is success or skipped, and no job gate needs is a matrix, so the python job checks every skill in one job by looping over them; never a matrix, such as one leg per skill, unless gate also reads each job's own conclusion.
revisit-when: A job gate needs has to run on more than one runner or configuration; GitHub documents needs.<job>.result as reporting a matrix leg cancelled before it got a runner; a run concludes failure or cancelled while gate passes; the python job's run time grows enough that parallel skills would matter.
---

# 041: Keep the jobs gate needs matrix-free, and pass gate only on success or skipped

## Context

`gate` in [`pr.yml`][] is the only check the trunk rulesets require. It needs every other
job, and fails only when `needs.*.result` contains `failure` or `cancelled`. The `python`
job, which runs each tool-shipping skill's ruff, black and pytest, is a matrix with one
leg per skill, introduced by [ADR 017][].

On 2026-12-01, terraform-github-repository's CI had the same shape. A matrix leg there sat
in the queue for about 15 minutes and was cancelled without getting a runner, twice, and
`gate` passed both times. The run itself concluded `failure`, but nothing required that.
A probe there showed `needs` does report a leg cancelled after it started, as `cancelled`.
So the gap is a leg cancelled before it got a runner, which no probe can trigger on demand,
and which GitHub doesn't document. That repository's [ADR 010][module ADR 010] records the
evidence.

On #124, each `python` leg took 10 to 14 seconds in all, and each repeated the checkout, uv
setup and workspace sync.

## Options

Options 2 to 4 all change `gate` to pass only on `success` or `skipped`, so a result GitHub
adds later fails rather than passes, and to print every job's result. That costs nothing
and doesn't rank them.

### Option 1: Do nothing

**Pros:** No change.
**Cons:** A PR can merge on a run in which a skill was never checked.
**Risks:** A real failure in that skill, hidden behind a queue cancel, goes unnoticed.

### Option 2: One `python` job looping over the skills (Accepted)

The job syncs once, then runs each tool across every skill in turn. Each tool's step fails
if any skill failed, and the later steps run anyway.

**Pros:** One result for `needs` to report, and one sync instead of three.
**Cons:** The skills' checks run in sequence, and a failure shows as a red step naming the
skill in its log rather than as a red leg.
**Risks:** None beyond the slower job.

### Option 3: Keep the matrix, and have `gate` read each job's conclusion through the Actions API

**Pros:** Catches a cancelled leg whatever `needs` reports, and covers any matrix added
later.
**Cons:** About 25 more lines: `actions: read`, a retry while the job list catches up, and
`gate` skipping itself by name.
**Risks:** An API error or a slow job list fails `gate` on a good run.

### Option 4: Keep the matrix, with the stricter `needs` check alone

**Pros:** The smallest change.
**Cons:** On terraform-github-repository, `needs` reported the cancelled leg as `success`
or `skipped`, both of which still pass.
**Risks:** The same gap stays open.

## Decision

Option 2. Option 4 doesn't close the gap. Option 3 closes it, but adds a moving part that
`gate` must keep working, for parallelism worth seconds. A job with no matrix has one
result, which `needs` should pass on directly. That is inferred, not measured on a job
cancelled before it got a runner, so `gate` prints every result: a recurrence then shows
what `needs` reported.

## Consequences

- ADR 017's matrix over the skills becomes a loop over the same paths, in the job's
  `SKILLS` variable. Its decision stands: CI still mirrors each skill's declared tooling.
- A skill that gains tooling joins `SKILLS` and the `changes` job's path filter by hand, as
  it joined the matrix before. The manifest check can't tell when it is missing from
  `SKILLS`, since it looks for the skill's directory anywhere in the workflow and the path
  filter already names it. The matrix had the same gap.
- A run that concludes `failure` or `cancelled` while `gate` passes reopens this decision.
  `gate`'s printed results show what `needs` reported.
- Every check of every skill reports on a failure. Before, `fail-fast: false` gave each leg
  its own result, but a leg stopped at its first failing step.

[ADR 017]: 017-move-a-skills-deterministic-steps-into-shipped-code.md
[module ADR 010]: https://github.com/todofixthis/terraform-github-repository/blob/main/docs/adr/010-keep-ci-matrix-free-and-pass-gate-only-on-success-or-skipped.md
[`pr.yml`]: ../../.github/workflows/pr.yml
