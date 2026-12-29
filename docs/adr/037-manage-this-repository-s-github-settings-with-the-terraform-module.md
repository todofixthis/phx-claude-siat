---
status: Accepted
date: 2026-12-12
scope: [.agents/skills/releasing/SKILL.md, .github/workflows/release.yml, .gitignore, AGENTS.md, docs/release-automation.md, infra/, renovate.json]
summary: Provision this repository's GitHub settings, its rulesets and the release App's develop bypass included, through the todofixthis Terraform module from `infra/github/`, planned and applied by hand from the maintainer's machine with local state, and never changed outside Terraform (the UI, `gh` or the API); CI neither plans nor validates `infra/`, rather than running a credentialed plan or a validate job.
revisit-when: A second person or machine needs to plan or apply; a change to infra/github/, a Renovate module or provider update included, merges without a plan; the module can no longer express a setting this repository's release automation needs.
---

# 037: Manage this repository's GitHub settings with the Terraform module

## Context

Until this decision, this repository's GitHub settings were hand-made. The maintainer built
its three rulesets from [`release-automation.md`][]: `trunk-develop` with a bypass for the
Admin role and the release App, `trunk-main` with no bypass, and a tag ruleset.
[ADR 009][] records that the develop bypass was not verified to be still in force, so the
runbook and the live ruleset could drift, and the symptom would be a push refused
mid-release.

The other todofixthis public repositories take their settings from the
[todofixthis Terraform module][module]. Until v1.3.0 the module could not express the
release App's bypass, so adopting the module would have removed that bypass. v1.3.0 added
`develop_bypass_app_ids` for this case ([module ADR 009][]).

On 2026-12-12, a plan of the module against the live repository differed in two places.
The tag ruleset blocked deletion and force-pushes but not a fast-forward move of a tag. And
Dependabot alerts were off. Every other setting already matched, both trunk rulesets
included.

## Options

Options 2 to 4 share the module, `infra/github/`, and a plan before each infra PR merges.
They differ in what CI does with it.

### Option 1: Do nothing

Keep configuring the repository by hand from `release-automation.md`.

**Pros:** No Terraform state to keep.
**Cons:** Drift is not detected, and a change made in the UI does not leave a record.
**Risks:** The develop bypass disappears unseen, so the next release's back-merge fails.

### Option 2: Plan and apply by hand, with no CI check (Accepted)

`infra/github/` calls the module by tag, with this repository's values inline and the
release App's ID in `develop_bypass_app_ids`. State lives on the maintainer's machine. The
maintainer plans an infra PR before it merges, and applies from `develop` after.

**Pros:** No credential or state outside the maintainer's machine.
**Cons:** An infra-only PR does not run an infra check, so `gate` passes it. This option
departs from [ADR 005][], which makes CI the enforcement layer, for one directory.
**Risks:** A plan skipped before a merge lets the next apply change more than its PR
showed.

### Option 3: Also validate `infra/github/` in CI

Add a `pr.yml` job, with a path arm for `infra/`, running `terraform fmt -check`,
`init -backend=false` and `validate`, and failing if `init` changes the lock.

**Pros:** Catches a broken root, such as a module bump that drops an input, with no
credential or state.
**Cons:** Another job and path arm to keep, and a Terraform toolchain in CI.
**Risks:** It reads as a check of the change when it checks only the syntax. A plan
skipped before merge still goes unseen.

### Option 4: Plan in CI

Keep state remotely and run the plan in CI on every infra PR.

**Pros:** CI enforces the plan, as ADR 005 prefers.
**Cons:** CI needs a remote state backend and a credential, kept as a secret, that can read
this repository's rulesets and their bypass actors.
**Risks:** That credential leaks from a workflow run. Once CI also applies, as it
eventually would, it can rewrite every ruleset.

## Decision

Option 2. The plan the maintainer runs before each merge already runs `init` and
`validate`, so Option 3 adds a check only where that plan was skipped, and then checks the
syntax and not the change. Option 4 enforces the plan, but at the cost of state and a
credential outside the maintainer's machine, to protect a repository with one maintainer.
The module repository's own CI-matched plan comment would enforce it without a credential,
but [module ADR 007][] keeps that script to the module repository. Every repository managed
by the module plans by hand.

This decision departs from ADR 005 further than ADR 009 did. ADR 009 kept a CI check
before release, where CI does not check `infra/`. The departure is acceptable because a
change under `infra/` does not alter anything installed by a user, and a person reviews
every plan. If plans start being skipped, Option 3 is the first remedy.

## Consequences

- The adoption's apply blocks fast-forward moves of tags and turns Dependabot alerts on.
  `release.yml` only creates tags, so the stricter tag ruleset doesn't affect it.
  Dependabot security updates stay off. With alerts on, Renovate raises security PRs from
  them, and its default `vulnerabilityAlerts` settings open those PRs at once, without the
  three-day wait `renovate.json` sets for other updates.
- A plan shows drift only when someone runs one: for each infra PR, and in the releasing
  skill's validation gate, which runs one before each release or has the maintainer
  confirm one. A develop bypass removed outside Terraform then stops the release before it
  merges, instead of showing as a back-merge refused after. The same check also stops a
  release while a merged infra PR is still unapplied.
- The ruleset steps of `release-automation.md`, now step 3, point at `infra/github/`
  instead of telling the maintainer to build the rulesets by hand. The release App's
  installation stays manual, because the module can't install an App. Its secrets stay
  manual too, because the module won't hold a secret ([module ADR 002][]).
- Renovate's Terraform manager now covers `infra/github/`, so module and provider updates
  arrive as PRs. Every one needs a plan before it merges. That includes the weekly
  lock-file maintenance PR whenever it touches `.terraform.lock.hcl`, since it can change
  the provider version. A rule disables provider majors, which arrive with a module release
  instead.
- `infra/github/imports.tf` exists only for the adoption, and a follow-up PR removes it.
  A machine without the state file needs the module README's adoption procedure, import
  blocks included, before it can plan.

[ADR 005]: 005-mirror-declared-tooling-as-pr-checks.md
[ADR 009]: 009-keep-a-standing-develop-bypass.md
[module]: https://github.com/todofixthis/terraform-github-repository
[module ADR 002]: https://github.com/todofixthis/terraform-github-repository/blob/main/docs/adr/002-keep-secrets-out-of-terraform-state.md
[module ADR 007]: https://github.com/todofixthis/terraform-github-repository/blob/main/docs/adr/007-gate-infra-prs-on-a-plan-comment-in-this-repo-alone.md
[module ADR 009]: https://github.com/todofixthis/terraform-github-repository/blob/main/docs/adr/009-let-github-apps-bypass-trunk-develop-by-app-id.md
[`release-automation.md`]: ../release-automation.md
