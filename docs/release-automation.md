# Set up release automation

[`.github/workflows/release.yml`](../.github/workflows/release.yml) finishes each
release as a GitHub App: it tags, publishes the GitHub Release, and back-merges to
`develop`. Running as the App stops the branch protection that the back-merge push must
satisfy from blocking that push. The App, its secrets, and its bypass must be in place
first. When either this file or the workflow changes, update the other to match.

## Setup

1. Create a GitHub App with the repository permission **Contents: write** and no others.
   Install it on `todofixthis/phx-claude-siat`. Note its **Client ID**, which step 2
   needs, and its numeric **App ID**, which step 3 needs: the action's `client-id` input
   takes the Client ID, not the App ID its deprecated `app-id` input wanted. Generate a
   private key.
2. Add the repository Actions secrets `RELEASE_APP_CLIENT_ID` and
   `RELEASE_APP_PRIVATE_KEY`, from the values in step 1.
3. In [`infra/github/main.tf`](../infra/github/main.tf), set `develop_bypass_app_ids` to
   the App's numeric **App ID**, replacing any ID already there. The rulesets come from
   the todofixthis Terraform module, so never edit them in the GitHub UI or with `gh`
   ([ADR 040](adr/040-manage-this-repository-s-github-settings-with-the-terraform-module.md)).
   The change is an infra change like any other:
   1. Open a PR into `develop`.
   2. Plan it on the machine that holds `infra/github/terraform.tfstate`:

      ```bash
      gh pr checkout <n>
      terraform -chdir=infra/github init -input=false
      terraform -chdir=infra/github plan -input=false
      ```

      With state, the plan should change only the bypass actors on `trunk-develop`. If
      that machine has no state file, re-adopt the repository first, following the module README's
      [Adopting an existing repo](https://github.com/todofixthis/terraform-github-repository#adopting-an-existing-repo).
   3. Merge the PR, then apply from an up-to-date `develop`:

      ```bash
      git checkout develop && git pull --ff-only
      terraform -chdir=infra/github apply
      ```

   The apply leaves three rulesets:
   - **trunk-develop** on `develop`, which the App and the Admin role bypass, mode
     `always` ([ADR 009](adr/009-keep-a-standing-develop-bypass.md)).
   - **trunk-main** on `main`, with no bypass actor.
   - **tags-release** on every tag, blocking deletion, force-pushes and moves. It doesn't
     require signatures, because release tags are unsigned.

   Both trunk rulesets require a pull request merged by merge commit, with resolved
   threads and a passing `gate` check. The check is strict, so a branch must be current
   with its base before it can merge.

## Add both secrets before the workflow reaches `main`

The workflow first runs on the merge that lands it on `main`, so both secrets must exist
before that release merges.

## Port this to a project that can't keep a bypass

The Admin bypass on `develop` is the only part of this setup that assumes a solo
maintainer. The releasing skill commits the CHANGELOG entry and the version bump straight
to `develop`, and mid-release corrections go the same way. Everything else ports
unchanged, apart from step 3: the project needs its own Terraform root calling the module,
from the module README's
[Usage](https://github.com/todofixthis/terraform-github-repository#usage) section, or
its adoption procedure for a repository that already exists.

If a standing bypass isn't acceptable, cut a `release/X.Y.Z` branch from `develop`, commit
the preparation there, and merge it back by pull request. Then nothing writes to `develop`
directly, and the App's bypass is the only one left. The cost is three gated pull requests
per release instead of one, and a second merge order to get right. ADR 009 records why
that trade is wrong here and would be right with more than one committer.
