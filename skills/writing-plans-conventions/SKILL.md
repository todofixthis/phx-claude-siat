---
name: writing-plans-conventions
description: Use when about to write an implementation plan for a multi-step task, before writing the plan file - sets up the branch first, then adds plan conventions and a review loop to whichever planning method you use
---

# Writing Plans: Conventions

These conventions apply to an implementation plan however you build it. If `superpowers:writing-plans` is among your skills, load it and build the plan with it, applying the conventions below before finalising. If it is not, build the plan by your own method — a header, a map of the files each task touches, tasks in steps small enough to verify one at a time, and a self-review checklist at the end — and apply the same conventions.

A skill named `plugin:skill` here is loaded by that name where skills carry a plugin prefix, and by the part after the colon where they do not.

## Before Writing the Plan File

The main agent performs these two steps **first**, before writing any of the plan, and in this order. They put the branch and any agent-facing guidance in place so that whoever executes the plan, a subagent included, inherits a correct workspace from their very first task.

### Step 1: Create the worktree and branch now

Create the isolated workspace **before** writing the plan — do not defer it. Create (or detect) an isolated worktree on a new feature branch: with `superpowers:using-git-worktrees` if it is among your skills, otherwise by whatever means the repository's own instructions give, and failing those `git worktree add <path> -b <branch>`.

This overrides any note in your planning method that the worktree is created at execution time, as `superpowers:writing-plans` has: the main agent creates it now, so by the time the plan is written the worktree already exists. The branch is needed immediately for the documentation commit in Step 2. (If the user has declined a worktree, still create a feature branch so that commit — and later implementation — never lands on `main`.)

### Step 2: Commit coding-agent documentation first

If the planned work would change documentation that coding agents read as guidance — `AGENTS.md`, `CLAUDE.md`, ADRs, skills, or similar — make those changes and commit them on the branch **now**, before writing the plan. Use the `creative-commits` skill for the commit.

An agent that executes the plan reads this guidance at the start of its work. Committing it first means it is already in place for every task; fold it into the plan instead and the earlier tasks run without it.

Do **not** add these documentation changes as tasks in the plan — they are already done. Record them as completed pre-work in the plan's Architecture section, or in its header where your method has no such section, so that a check of the plan against the spec accounts for them.

## Additional Convention: Worktree Name in Plan Header

The worktree exists by now (from Step 1 above), so populate a `**Worktree:**` field in the plan header directly so executing agents know where to work:

```markdown
**Worktree:** `path/to/worktree` (branch: `feature/branch-name`)
```

Add this to every task in the self-review checklist too: "Does the plan header include a `**Worktree:**` field naming the existing worktree and branch?"

## Additional Convention: The Plan Is Branch-Scoped

The plan file is scaffolding for one branch, not a deliverable. Save it where your planning method or the repository's instructions say, and under `docs/plans/` where neither does. Commit it so a fresh session can resume mid-branch, then **delete it on the same branch before the PR is created** — nothing that ships should reference it. Once the work lands, the code carries the *what* and an ADR the *why*; a retained plan only supplies a third, stale answer.

Make the deletion the final task's last step, so it cannot be forgotten between execution and the PR. Creating the PR hands control back to the human, so it is the last point at which an agent is still running to do this. Anything in the plan still worth keeping earns an ADR, not a reprieve.

Add to the self-review checklist: "Does the final task delete the plan file?"

## Additional Convention: Commit Step

Every implementation commit step must remind the agent to check for stragglers before committing:

```markdown
- [ ] **Step N: Commit**

Run `git status` to catch any related unstaged or untracked files (e.g. lock files after dependency changes), then use the `creative-commits` skill.
```

Add this to every task in the self-review checklist too: "Does every commit step remind the agent to run `git status` first?"

## Additional Convention: Intentional Decisions Section

Add this section to every plan, immediately before the self-review checklist:

```markdown
## Intentional Decisions

*(Populated during review — reviewers must not re-raise these)*
```

During the review loop (below), append entries here for any reviewer-raised issues that are accepted as intentional rather than fixed. This prevents subsequent reviewers relitigating settled choices.

Add to the self-review checklist: "Does the plan include an Intentional Decisions section?"

## Additional Convention: Review Loop

After saving the plan, run a review loop (max 3 iterations) before executing it or offering execution options:

**Each iteration:**

1. Dispatch a review subagent, if you have a tool that starts one. The brief must include:
   - The plan file path (the reviewer reads the plan directly — this covers the Intentional Decisions section and any prior fixes)
   - A concise spec summary (valid/invalid configurations — this is external to the plan and needed for coverage checks)
   - Instruction to read the files named in the plan's File Map for codebase context
   - Where a task names a runnable command (build, lint, type-check, test, a CI step, a bake-and-validate step, ...): instruction to run it in the worktree named in the plan header, not just read it
   - Output format: categorise as **blocker** / **minor** / **suggestion** with quoted plan text and specific fix

   A command that fails only because the task's own code doesn't exist yet isn't a blocker — that's expected before implementation. One that fails to run at all (a bad path, an unknown flag, missing config) is: reading a plan can't catch a broken verification step, only running it does.

   With no such tool, run the review yourself: re-read the plan from disk against the same brief, and run each command it names. That review is not independent — you wrote the plan, so you share its blind spots — so tell the person the plan was self-reviewed when you hand it over.

2. Fix all **blocker**-severity findings in the plan.

3. Append to the plan's Intentional Decisions section any findings accepted as intentional rather than fixed.

4. If any blockers were fixed, run another iteration (up to the 3-iteration cap).

**Stop** when the reviewer finds no blockers, or after 3 iterations — whichever comes first. Only then hand the plan over: offer your planning method's execution handoff if it has one, and otherwise ask the person before executing (both skipped in the case below).

## Additional Convention: Execution Mode for Fully-Detailed Plans

Where your planning method ends by asking how to execute the plan, as `superpowers:writing-plans`' Execution Handoff does, skip that question when every task is fully mechanical: file contents are written out in full, and every remaining step is a literal instruction (apply this diff, run this command) with no discovery, interpretation, or decision left to the executor. Default to executing inline, in this session, instead of asking. A fresh subagent per task adds overhead without adding judgement when there's nothing left for it to work out; reserve a subagent per task (`superpowers:subagent-driven-development`, where you have it) for a plan where some task still leaves the executor a real decision, even one whose file contents are otherwise complete.
