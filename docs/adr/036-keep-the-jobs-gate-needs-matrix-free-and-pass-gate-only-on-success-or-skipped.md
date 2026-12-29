---
status: Accepted
date: 2026-12-12
scope: [.github/workflows/pr.yml, AGENTS.md]
summary: In pr.yml, `gate` passes only when every `needs.*.result` is `success` or `skipped`, and no job that `gate` needs is a matrix, so the `python` job checks every skill in one job by looping over them; never a matrix, such as one leg per skill, unless `gate` also reads each job's own conclusion; AGENTS.md has an agent report a red run with a green `gate`, the sign this didn't close the gap.
revisit-when: A job gate needs has to run on more than one runner or configuration; GitHub documents needs.<job>.result as reporting a matrix leg cancelled before it got a runner; a run concludes failure or cancelled while gate passes; the python job takes more than 5 minutes.
---

# 036: Keep the jobs gate needs matrix-free, and pass gate only on success or skipped

## Context

`gate` in [`pr.yml`][] is the only check required by the trunk rulesets. It needs every
other job, and fails only when `needs.*.result` contains `failure` or `cancelled`. The
`python` job, which runs each tool-shipping skill's ruff, black and pytest, is a matrix with
one leg per skill, introduced by [ADR 017][].

On 2026-12-01, terraform-github-repository's CI had the same `gate` over a matrix. Its
`macos-latest` leg sat in the queue for about 15 minutes and was cancelled without getting a
runner, twice, and `gate` passed both times. The run itself concluded `failure`, but that
was not required. A probe there showed `needs` does report a leg cancelled after it started,
as `cancelled`. So the gap is a leg cancelled before it got a runner, which a probe cannot
trigger on demand, and which GitHub doesn't document. Nor can that case show whether the
matrix or the missing runner made `needs` miss it. That repository's
[ADR 010][module ADR 010] records the evidence, and closed the gap both ways: it dropped the
matrix and the macOS runner pool. Every leg here runs on `ubuntu-latest`, not the macOS pool
that queued out there.

On #124, each `python` leg took 10 to 14 seconds in all, and each repeated the checkout, uv
setup and workspace sync.

## Options

Options 2 to 4 all change `gate` to pass only on `success` or `skipped`, so a result GitHub
adds later fails rather than passes, and to print every job's result. That has no cost and
doesn't rank them.

### Option 1: Do nothing

**Pros:** No change.
**Cons:** A PR can merge on a run in which a skill was never checked.
**Risks:** A real failure in that skill, hidden behind a queue cancel, goes unnoticed.

### Option 2: One `python` job looping over the skills (Accepted)

The job syncs once, then runs each tool across every skill in turn. Each tool's step fails
if any skill failed, but the later steps run anyway.

**Pros:** One result for `needs` to report, and one sync instead of three.
**Cons:** The skills' checks run in sequence, and a failure shows as a red step that
identifies the skill in its log rather than as a red leg.
**Risks:** None beyond the slower job.

### Option 3: Keep the matrix, and have `gate` read each job's conclusion through the Actions API

**Pros:** Catches a cancelled leg whatever `needs` reports, and covers any matrix added
later.
**Cons:** `gate` gains an Actions API call, `actions: read`, a retry while the job list
catches up, and a rule skipping itself by name.
**Risks:** An API error or a slow job list fails `gate` on a good run.

### Option 4: Keep the matrix, with the stricter `needs` check alone

**Pros:** The smallest change.
**Cons:** On terraform-github-repository, `needs` reported the cancelled leg as `success`
or `skipped`, both of which still pass.
**Risks:** The same gap stays open.

## Decision

Option 2, as a cheap bet. Option 4 doesn't close the gap. Option 3 closes it whatever
`needs` reports, but adds a moving part that `gate` must keep working, for parallelism that
saves seconds. A job with no matrix has one result, which `needs` should pass on directly.
That is inferred, not measured: if `needs` reports a plain job cancelled before it got a
runner as `success` or `skipped`, the loop does not close the gap. So `gate` prints every
result, and AGENTS.md tells an agent to report a red run with a green `gate`. A recurrence
then shows what `needs` reported, and reopens this for Option 3.

## Consequences

- ADR 017's matrix over the skills becomes a loop over the same paths, in the job's
  `SKILLS` variable. Its decision is unchanged: CI still mirrors each skill's declared
  tooling.
- ~~A skill that gains tooling joins `SKILLS` and the `changes` job's path filter by hand,
  as it joined the matrix before. The manifest check can't tell when it is missing from
  `SKILLS`, since it looks for the skill's directory anywhere in the workflow and the path
  filter already names it. The matrix had the same gap.~~ No longer so, as of 2026-12-22:
  the job fills `SKILLS` from `skills/*/pyproject.toml`, the path filter matches `skills/*`,
  and the manifest check holds each skill found that way to the root `pyproject.toml`'s
  workspace members. The loop chosen by this decision is unchanged.
- A run that concludes `failure` or `cancelled` while `gate` passes reopens this decision.
  AGENTS.md's CI failures section tells an agent to report one, with `gate`'s printed
  results.
- Every check of every skill reports on a failure. Before, `fail-fast: false` gave each leg
  its own result, but a leg stopped at its first failing step.

[ADR 017]: 017-move-a-skills-deterministic-steps-into-shipped-code.md
[module ADR 010]: https://github.com/todofixthis/terraform-github-repository/blob/main/docs/adr/010-keep-ci-matrix-free-and-pass-gate-only-on-success-or-skipped.md
[`pr.yml`]: ../../.github/workflows/pr.yml
