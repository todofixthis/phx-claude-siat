# Changelog

## 10.0.0 - 2026-12-31

### For phx plugin users

**If you installed a beta of 9.5.0 or 10.0.0,** you stay on it until you switch back. On Claude
Code, run these commands, then restart it:

```bash
claude plugin marketplace remove todofixthis
claude plugin marketplace add todofixthis/phx-claude-siat
claude plugin install phx@todofixthis
```

On Pi, run `pi remove git:github.com/todofixthis/phx-claude-siat`. On OpenCode, take the beta's
path out of the `skills` list and delete its clone. Then install as described under **Added**.

#### Breaking changes

- **Two skills have new names**, so that neither shares a name with the superpowers skill it
  adds to:

  | Was | Now |
  |---|---|
  | `phx:receiving-code-review` | `phx:receiving-code-review-conventions` |
  | `phx:writing-plans` | `phx:writing-plans-conventions` |

  On OpenCode and Pi, the names have no `phx:` prefix.

  - Use the new names wherever your own instructions, commands, prompts or permission rules
    name either skill. A rule such as `Skill(phx:writing-plans)` no longer matches, so a deny
    rule stops blocking.
  - If you use superpowers, [add the line the README
    gives](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/README.md#conventions-skills)
    to your `CLAUDE.md` or `AGENTS.md`. It has your agent load each pair together. Without it,
    your agent may load only the superpowers skill and skip these conventions. On OpenCode
    and Pi, take the `phx:` and `superpowers:` prefixes out of the line.
  - Remove the line it replaces, if you have it: "Where `phx` wraps a `superpowers` skill of
    the same name, always invoke the `phx:` one". It no longer does anything.
  - Check that each skill still loads when you expect. `receiving-code-review-conventions` is
    now for GitHub pull requests only, and `writing-plans-conventions` is for when your agent
    is about to write a plan, where the old skill needed only a spec or requirements.
- **`adr.sh` and `sync.sh`, the scripts behind `writing-adrs`, no longer take the plugin's
  data directory as their first argument.** Your agent uses the new form by itself, but a
  permission rule that includes the directory no longer matches. If a script or instruction of
  your own calls either one, remove that argument: `adr.sh <data directory> check` becomes
  `adr.sh check`. The old form fails. To choose the directory yourself, set
  `CLAUDE_PLUGIN_DATA`.

#### Added

- **The skills' instructions and commands now work on OpenCode and Pi.** Each skill that
  ships a tool tells your agent how to find it, and each skill that names another says how to
  load it where names carry no `phx:` prefix. On both, `writing-adrs` keeps its Python
  environment in `~/.local/share/phx`, or under `$XDG_DATA_HOME` where you set it. See [ADR
  044](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/044-spell-skill-text-one-way-for-every-harness.md).

  `creative-commits` and `writing-adrs` need `uv` on your `PATH`.

  To install on Pi, run this command. Pi doesn't tell you about new versions, so run
  `pi update --extensions` when you want to update:

  ```bash
  pi install git:github.com/todofixthis/phx-claude-siat@main
  ```

  To install on OpenCode V2, clone the repository, then add the clone's `skills` directory, as
  an absolute path, to the `skills` list in `~/.config/opencode/opencode.json` (or
  `opencode.jsonc`). To update later, run `git pull` in the clone:

  ```bash
  git clone --branch main https://github.com/todofixthis/phx-claude-siat.git ~/phx-claude-siat
  ```

  The `writing-adrs` hooks still run only on Claude Code. Elsewhere, the skill has your agent
  run the same checks by hand.

  OpenCode and Pi leave out part of any skill longer than about 50 KB, so `writing-adrs` now
  keeps some of its details on archiving and renumbering in two files beside it. Your agent
  opens each one when a task needs it. See [ADR
  046](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/046-keep-a-published-skill-md-short-enough-to-arrive-whole.md).
- **`writing-adrs` now shows your agent how to update ADRs written for an older release.**
  Where `check` rejects a shape that an earlier release accepted, such as `tags` or `status:
  Deprecated`, the message ends with the path of a playbook that has the steps. There is one
  for each of 3.0.0, 4.0.0, 6.0.0, 8.0.0 and 9.0.0. For two ADRs that share a number, the
  message names the skill's renumbering section instead. `check` accepts and rejects the same ADRs
  as in 9.4.0.

  To update an old set of ADRs, ask your agent to run the `writing-adrs` check and fix what it
  reports. It decides some values itself, such as the paths an ADR binds, and lists them for
  you to look over. If your CI runs `phx-adr` pinned to an older release, your agent also
  raises that pin. Anyone else who works on the repository must update the plugin before
  they write their next ADR. See [ADR
  047](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/047-detect-a-retired-adr-format-by-its-shape-and-ship-a-playbook-for-each-break.md).
- **Skills now say what to do where your coding agent lacks a feature they use.** Without
  subagents, as on Pi, your agent reviews its own ADR, plan or release notes and tells you
  that it did, since that review is not independent. See [ADR
  042](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md).

#### Changed

- **You no longer need the superpowers plugin.** The two renamed skills use the matching
  superpowers skill where you have it, and work without it where you don't.
- **On Claude Code, `writing-adrs` warns you if its commands and its hooks would use
  different data directories.** You should never see this. If you do, please report it.

#### Fixed

- **`creative-commits` now recognises every emoji that recent commits used**, so your agent
  can avoid it. It missed emoji built from several characters, such as flags and skin tones,
  and emoji that can be written in more than one way, such as `🗺️`. A text symbol that doubles
  as an emoji, such as `©`, now also counts as used.

### For contributors

#### Breaking changes

- **The manifest check now rejects skill text that only Claude Code can read.** A published
  skill's `SKILL.md` fails in two cases:
  - It names `${CLAUDE_SKILL_DIR}`, or a `phx:` or `superpowers:` skill, without the fixed
    sentence that explains it to other harnesses. The error quotes the sentence. Add it word
    for word.
  - It names any other `${CLAUDE_…}` variable. Remove the variable.

  An open pull request that adds or edits a skill can fail on its next push, even before you
  rebase it. To check first, rebase and run `uv run python -m scripts.ci.validate_manifests`.
  See [ADR
  044](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/044-spell-skill-text-one-way-for-every-harness.md).
- **Two new rules bind every published skill, and no check enforces them.** A skill that uses
  a Claude Code feature, such as a subagent, must say what to do without it ([ADR
  042](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md)).
  A skill that extends another plugin's skill takes a `-conventions` suffix and must work
  without that plugin ([ADR
  043](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/043-extend-another-plugin-s-skill-without-requiring-it.md)).
- **The manifest check now fails a published `SKILL.md` over 48,000 bytes**, because OpenCode
  and Pi would leave part of it out. Move a section that only some tasks need into a file
  beside it, and say in `SKILL.md` when to read that file. See [ADR
  046](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/046-keep-a-published-skill-md-short-enough-to-arrive-whole.md).
- **Three sections of `writing-adrs` moved out of its `SKILL.md`.** If your branch edits one,
  make the edit in its new file:
  - Renumbering an ADR is in `renumbering.md`. `SKILL.md` keeps a short form of the rule on
    when to renumber, so change both if you change that rule.
  - Defending a decision with a path-scoped rule, or with ambient project instructions, is in
    `archiving.md`. The rest of the archiving text is still in `SKILL.md`.

  In both new files, and in the playbooks under `migrations/`, name a command by its
  subcommand alone, such as `renumber OLD`. A test rejects `adr.sh` and any `CLAUDE_`
  variable there.
- **`skills/receiving-code-review/` and `skills/writing-plans/` moved** to the same names with
  `-conventions` on the end. About half of the `writing-plans` text changed too, so if your
  branch edits it, read the new text and make your edit again there.
- **A change that makes `adr.py check` reject an ADR it used to accept now has to ship a
  playbook.** It also needs a validator rule that names the playbook, and a test corpus from
  the release before. The tests catch a missing playbook only where the `current` test corpus
  already holds the form you retire. So if you make `check` accept a new form, add an example
  to that corpus in `skills/writing-adrs/tests/fixtures/corpora/current/`. See [ADR
  047](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/047-detect-a-retired-adr-format-by-its-shape-and-ship-a-playbook-for-each-break.md).
- **`sync.sh` and `adr.sh` no longer take a data directory**, and the old form exits 2.
  `sync.sh` works the directory out, or reads `CLAUDE_PLUGIN_DATA` where it is set. If your
  branch changes either script or its tests, update every call after you rebase, because a
  clean merge can still leave the old form behind.

#### Added

- **A pre-release can now go to testers who opt in.** It is a tag on a commit that no branch
  holds, such as `10.0.0-beta2`, and `main` still takes only `X.Y.Z`. The project's
  `releasing` skill has the steps, and [ADR
  045](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/045-release-x-y-z-from-main-and-pre-releases-only-from-an-opt-in-tag.md)
  supersedes ADR 008.
- **[ADR
  041](https://github.com/todofixthis/phx-claude-siat/blob/91260d01de24f93d3417796387d9e97f39708c59/docs/adr/041-hand-write-the-harness-adapters-and-validate-them.md)
  decides how OpenCode and Pi adapters will be written.** None is written yet.

## 9.4.0 - 2026-12-28

### For phx plugin users

#### Added

- **`phx:mutation-testing`** shows whether a test would fail if a check you added were
  removed. Your agent uses it after it adds or changes a check in Python code, before it
  commits. A bundled tool replaces the check with text your agent chooses, runs your test
  command on the file before and after that edit, puts the file back, and reports one
  verdict. `CAUGHT` means a test failed without the check, and is the only verdict that
  exits 0. `MISSED` means every test passed without it. `INVALID` and `UNKNOWN` mean the
  run proved nothing, and say why.

  It works with tests run by `python -m unittest`, and refuses a suite that runs only
  under pytest. It needs `python3` 3.12 or newer and `git` on your `PATH`, on Linux or
  macOS. It uses only the standard library, so you install nothing else. It is tested on
  Linux, and on macOS with Python 3.13 to 3.15. Python 3.12 on macOS is untested. The
  file must be tracked by Git, in a repository with at least one commit, and owned by the
  user who runs the tool.

  The tool runs your test command twice and stops each run at 300 seconds. It caps each
  run at 600 seconds of CPU time, and at 2 GiB of address space where the system accepts
  that cap. macOS rejects it, so there the tool runs without it and says so on stderr.

  The tool edits your file in place and keeps the edit until it exits, so nothing else
  should write to that file meanwhile. Before the edit, it commits a snapshot of the file
  and points a ref under `refs/mutation-testing/` at it. The snapshot changes neither
  your work tree nor your index. The tool deletes the ref when it exits. While the ref
  exists, `git push --mirror` sends it, and with it the snapshot of that one file. The
  tool runs one mutation at a time in each work tree, and refuses a second run there while
  one is in progress.

  If something kills the tool before it puts the file back, the ref stays, and the tool
  refuses every run in that work tree until you recover. Have your agent run the tool
  again with the same arguments. If the killed run is in fact still going, the refusal
  says to wait for it. Otherwise the refusal prints three Git commands that show the
  change, put the file back from the snapshot, and delete the ref. Read the diff first:
  if it shows more than the mutation, restoring loses your later edits. Don't recover
  with a plain `git restore`, which restores from the index and so loses a check you had
  not staged. Recovery has two more steps after those commands: stop any test command
  the killed run left going, and delete the file's cached bytecode. See [the
  skill](https://github.com/todofixthis/phx-claude-siat/blob/7094a057104fb32429cfcc5b930d47a718907b7a/skills/mutation-testing/SKILL.md)
  for each verdict and every recovery step, and [ADR
  038](https://github.com/todofixthis/phx-claude-siat/blob/7094a057104fb32429cfcc5b930d47a718907b7a/docs/adr/038-let-a-shipped-tool-write-what-it-owns-or-reverses.md)
  for why the tool may edit your file.

#### Changed

- **`phx:writing-adrs` now tests a decision's premises before it writes the options.** A
  premise counts where dropping it would let a cheaper option win, or leave nothing to
  decide. Where such a premise was already decided and its cost weighed, your agent cites
  that decision. Where it was decided nowhere, your agent checks what the premise buys,
  and weighs dropping it. Where the premise is yours to settle, your agent asks you and
  waits, so drafting an ADR can now begin with a question. The skill's first review pass
  gains a check named Framing, in which the reviewer finds those premises itself. `adr.py new` adds a comment to
  the template's Context section that prompts for them. ADRs you have already written
  need no change. See [ADR
  040](https://github.com/todofixthis/phx-claude-siat/blob/7094a057104fb32429cfcc5b930d47a718907b7a/docs/adr/040-test-load-bearing-premises-before-options-and-have-pass-1-check-it.md).

### For contributors

#### Breaking changes

- **The mutation tool moved from `scripts/dev/mutate.py` to
  `skills/mutation-testing/mutate.py`**, where it ships as `phx:mutation-testing`.
  `uv run python -m scripts.dev.mutate` no longer works. Run
  `uv run python skills/mutation-testing/mutate.py` with the same `--file`, `--anchor` and
  `--with` arguments. These things differ:
  - The test command after `--` is required. The old tool ran the `scripts/` suite when
    you gave none.
  - The file must be tracked by Git, so run `git add` on a new file first.
  - The tool first runs the test command on the unmutated file, and refuses where that
    run fails or reports no unittest result.
  - The tool allows one run at a time in a work tree, so run a list of mutations one
    after another.
  - A refusal now exits 2, not 1, and the tool exits 3 where it could not put the file
    back.
  - After a killed run, don't recover with `git restore <file>`. Run the tool again with
    the same arguments and follow the three Git commands it prints.

  A branch in flight that touches `scripts/dev/mutate.py` or its tests conflicts on
  rebase. `.agents/rules/testing.md` has the new commands, and the skill's `SKILL.md` has
  every refusal and recovery step. [ADR
  038](https://github.com/todofixthis/phx-claude-siat/blob/7094a057104fb32429cfcc5b930d47a718907b7a/docs/adr/038-let-a-shipped-tool-write-what-it-owns-or-reverses.md)
  supersedes ADR 023 to let the tool edit a consumer's file, and [ADR
  039](https://github.com/todofixthis/phx-claude-siat/blob/7094a057104fb32429cfcc5b930d47a718907b7a/docs/adr/039-apply-a-resource-cap-only-where-the-system-accepts-it.md)
  sets the rule for resource caps on a child process.

#### Changed

- **`pr.yml` finds the skills that ship tooling by itself.** The `python` job now checks
  every skill with a `pyproject.toml` under `skills/`, and the hand-kept `SKILLS` list and
  per-skill path filter are gone. A skill that gains a `pyproject.toml` needs one entry made by
  hand: its path in the workspace `members` of the root `pyproject.toml`, with `uv.lock`
  updated to match. The manifest check fails where that entry is missing. This replaces the two `pr.yml` entries that the 9.3.0
  notes asked for. A pull request that touches any skill now runs the `python` job,
  whether or not that skill ships tooling.
- **The `releasing` skill checks whether the working tree serves the plugin before it asks
  for a relaunch.** Where a release changes `phx:writing-release-notes` or
  `phx:creative-commits`, the agent loads the changed skill and reads its base directory.
  It asks for a relaunch with `--plugin-dir ./` only where the skill loads from somewhere
  other than the checkout. Where the skill loads from the checkout but its loaded text is
  out of date, the agent asks for `/reload-plugins`. It also fetches before it compares, and compares
  `origin/develop`, so a skill change pushed from elsewhere is seen.
- **An ADR written here now tests its premises before its options.** `phx:writing-adrs`
  has the drafter test each premise the options would rest on, and its first review pass
  checks that this was done. See [ADR
  040](https://github.com/todofixthis/phx-claude-siat/blob/7094a057104fb32429cfcc5b930d47a718907b7a/docs/adr/040-test-load-bearing-premises-before-options-and-have-pass-1-check-it.md).
- **Dependencies:** the release workflow now uses `actions/create-github-app-token`
  3.5.0.

## 9.3.0 - 2026-12-16

### For phx plugin users

#### Added

- **`phx:dependency-supply-chain-check`** checks a dependency update for a hijacked
  release before it merges: a GitHub Action pinned to a new digest, or an npm or PyPI
  package moving to a new version. Your agent runs a bundled tool with five checks. One
  confirms that each action is pinned to a digest, and that the digest is the commit its
  version comment's tag points at upstream. Two check an npm or PyPI release's provenance:
  that it has some, that it covers the files published, and that it names the same
  repository and workflow as the previous release. Two compare the files of the two
  releases and flag install-time code that is new or changed. For npm that is the whole
  package. For PyPI it is the sdist and the one wheel pip would install on the platform
  you name, so a tampered wheel for another platform passes. The tool reports and changes
  nothing, and your agent says in its review what each finding means. It covers GitHub
  Actions and the public npm and PyPI registries, whichever client installs from them,
  and nothing else: not a private registry or a mirror. It
  reads provenance without verifying its signature: for that, run `npm audit signatures`
  for npm, or the `pypi-attestations` tool for PyPI. It needs
  `python3` 3.10 or newer and `git` on your `PATH`, and network access to
  `registry.npmjs.org`, `pypi.org` and `github.com`. It uses only the standard library,
  so you install nothing else. See [the
  skill](https://github.com/todofixthis/phx-claude-siat/blob/c3360910476fd9bb8341824845174d5bf93dda0e/skills/dependency-supply-chain-check/SKILL.md)
  for each check and its limits.

#### Changed

- **Pre-release notes now say "Pre-release software", not "Alpha software".**
  `phx:writing-release-notes` puts a caution block above the notes for a `0.y.z` version
  or one with a pre-release segment, and its title called betas and release candidates
  alphas too. Notes you have already published keep the old title.
- **Dependencies:** the bundled tooling for `phx:creative-commits` now runs on `regex`
  2026.12.10. You have nothing to do. The tool rebuilds its environment with uv on its
  first run after the update, which needs network access once.

### For contributors

#### Breaking changes

- **GitHub settings now live in Terraform, under `infra/github/`.** The maintainer applies
  the rulesets, the release App's bypass on `develop` and the other repository settings
  through the todofixthis Terraform module. The next apply reverts a change made any other
  way: the UI, `gh repo edit` or `gh api`. Change a setting by pull request to
  `infra/github/`, then run `terraform fmt -check -recursive infra` and
  `terraform -chdir=infra/github init -input=false -backend=false && terraform -chdir=infra/github validate`.
  If you don't have `terraform`, say so on the pull request. Never run `apply` or `import`.
  CI checks nothing under `infra/`, so the maintainer plans each such pull request,
  Renovate's included, before it merges. See [ADR
  037](https://github.com/todofixthis/phx-claude-siat/blob/c3360910476fd9bb8341824845174d5bf93dda0e/docs/adr/037-manage-this-repository-s-github-settings-with-the-terraform-module.md).

#### Changed

- **CI checks every skill in one `python` job**, not one matrix leg per skill, so the
  `python (skills/…)` checks become a single `python` check. `gate` now passes only when
  every job it needs reports `success` or `skipped`, and prints each result. A skill that
  gains tooling needs an entry in both `SKILLS` and the `changes` job's python filter in
  `pr.yml`. The manifest check won't catch a missing `SKILLS` entry. A run that concludes
  `failure` or `cancelled` while `gate` passes reopens [ADR
  036](https://github.com/todofixthis/phx-claude-siat/blob/c3360910476fd9bb8341824845174d5bf93dda0e/docs/adr/036-keep-the-jobs-gate-needs-matrix-free-and-pass-gate-only-on-success-or-skipped.md),
  so report it to the maintainer. `AGENTS.md` says how.
- **Renovate waits three days after a release before offering an update**, so a hijacked
  release is likely caught first. Lock-file maintenance, updates with no single release
  such as pins and rollbacks, and todofixthis's own releases skip the wait. Renovate now
  also rebases a pull request that falls behind `develop`, and updates the Terraform
  module and provider in `infra/github/`. It never offers a new major of the GitHub
  provider, which arrives with a module release.
- **Cutting a release now plans `infra/github/` first.** The `releasing` skill stops if
  the live settings differ from `develop` or the plan errors. Where the state file or
  `terraform` is missing, it hands the plan commands to the maintainer and waits until
  they confirm a clean plan. The `tags-release` ruleset now also blocks a fast-forward
  move of any tag, so a hand-cut recovery tag can't be moved once pushed.
- **Dev tooling refreshed:** `black` 26.12.0, `ruff` 0.17.7 and `astral-sh/setup-uv`
  v10.4.2 in CI. Run `uv sync --locked` at the repo root to match.

## 9.2.0 - 2026-11-26

### For phx plugin users

#### Changed

- **`phx:technical-writing` now questions each number before it checks it.** When your
  agent drafts prose with this skill, it asks whether each count or measurement needs to
  be there, and only then checks that the number is true. The agent drops a number that
  the prose does not need. Where durable wording carries the point, such as "more than
  half", it uses that wording. It keeps a number that is itself the message, and says
  when the number was true. A commit message, a PR description, or a release-notes
  entry is dated by its commit or release, so a number kept there gets no such note. It
  leaves identifiers, limits, defaults, and the output that
  a tutorial tells the reader to expect alone. In prose that you or someone else wrote,
  the agent reports a number and whether it still holds, and does not cut it. Expect
  fewer counts in the docs, pull-request descriptions, and issue bodies that your agent
  writes. See [the new
  section](https://github.com/todofixthis/phx-claude-siat/blob/df0f014bf89fcbe827eeabcffcdfd156c1ef47ae/skills/technical-writing/SKILL.md#question-each-number-before-you-check-it)
  for the rule, and
  [#113](https://github.com/todofixthis/phx-claude-siat/pull/113) for the tests and the
  cases it does not settle.
- **Dependencies:** the bundled tooling now runs on PyYAML 6.0.4 for `phx:writing-adrs`
  and `regex` 2026.11.19 for `phx:creative-commits`. You have nothing to do. Each tool
  rebuilds its environment with uv on its first session or run after the update, which
  needs network access once.

### For contributors

#### Changed

- Dev tooling refreshed: `ruff` 0.17.6, and `astral-sh/setup-uv` v10.4.0 and
  `actions/create-github-app-token` v3.4.0 in CI. Run `uv sync --locked` at the repo root
  to match.

## 9.1.0 - 2026-11-17

### For phx plugin users

#### Added

- **`phx:technical-writing`**, a writing standard for prose a person reads: docs, ADRs,
  READMEs, pull-request descriptions, issue bodies, and long commit messages. It needs no
  setup: once you update the plugin, your agent loads it whenever it writes or reviews
  prose like that, in any of your projects. It layers Diátaxis structure, Google developer
  style, Simplified Technical English instruction rules, and Global English syntax, then
  lists AI tells to cut. Its rules guard against the failures a trial on phx's own ADRs
  turned up: a rewrite keeps the author's meaning, a template such as the ADR format keeps
  its form, and text that another document quotes stays word for word. The skill leaves
  conversational replies, and text only a model reads, such as a skill or prompt, alone.
  It merges `technical-writing` and `unslop` from the `pstack` plugin by
  [poteto](https://x.com/poteto), in
  [`cursor/plugins`](https://github.com/cursor/plugins/tree/bf0c7cd80abdbf7fe47b634978a7d1b4071f71a7/pstack/skills),
  under their MIT licence, and this plugin maintains it from here on without tracking
  upstream. See [the
  skill](https://github.com/todofixthis/phx-claude-siat/blob/9317a4c8839d408a1b78ac3617a99954ac4122c6/skills/technical-writing/SKILL.md)
  for the full rules.

#### Changed

- The README section on the Superpowers wrappers is now titled "Superpowers wrapper
  skills", so its anchor changed from `#superpowers-wrapper-scripts` to
  `#superpowers-wrapper-skills`. Update any link you keep to it.

### For contributors

#### Changed

- The ADRs, `README.md`, `docs/release-automation.md`, `docs/writing-adrs-hooks.md`, and
  the backlog items now follow the new `phx:technical-writing` skill. Every decision, ADR
  frontmatter, ADR headings, link definitions, and the paths each backlog item names are
  as they were, so `docs/adr/INDEX.md`, the hooks, and the pre-commit hook's backlog
  lookup behave the same. Expect a large diff, and a `git blame` that points at the
  rewrite, across those files.
  [#107](https://github.com/todofixthis/phx-claude-siat/pull/107) has the method and the
  checks.
- The README's contributor guidance, covering the branch policy, the `scripts/` test
  command, and the CI gates, moved out of "Git hooks" into its own "Contributing" section.
- Three headings in `docs/release-automation.md` now name tasks, so two section anchors
  changed. `#rollout-order` is now `#add-both-secrets-before-the-workflow-reaches-main`,
  and `#porting-this-to-a-project-that-cant-keep-a-bypass` is now
  `#port-this-to-a-project-that-cant-keep-a-bypass`. Nothing in this repository linked to
  them. Update any link you keep elsewhere.

## 9.0.1 - 2026-11-16

### For phx plugin users

#### Fixed

- `writing-adrs` reported a frontmatter field it could not read twice: once as unreadable,
  and again as missing. An unquoted brace in `scope` (the 9.0.0 break) drew "declares no
  `scope`; list the paths it binds, or `[]` where it binds none", and following that
  advice would have silently unbound the decision. An unreadable `status` likewise drew
  "has status None", and an unreadable `superseded-by` drew "declares no
  `superseded-by`". A block-scalar or quoted `scope` key cascaded the same way. Each now
  draws only the error saying the field could not be read, naming what to fix.
  ([#103](https://github.com/todofixthis/phx-claude-siat/commit/e99b71d0fabe2c7afd4d1f7856207f69eb24e3c4))

### For contributors

#### Added

- `parse_fields()` in `skills/writing-adrs/frontmatter.py` (and through its symlink,
  `scripts/frontmatter.py`) returns the keys whose value was rejected alongside the fields
  and problems. A caller that requires a key should skip its "absent" report for a key in
  that set, as `parse_adr()` now does, since the rejection already carries its own problem.
  `parse_frontmatter()` is unchanged.
  ([#103](https://github.com/todofixthis/phx-claude-siat/commit/e99b71d0fabe2c7afd4d1f7856207f69eb24e3c4))

## 9.0.0 - 2026-11-14

### For phx plugin users

#### Breaking changes

- **`writing-adrs` now needs [`uv`](https://docs.astral.sh/uv/) on your `PATH`, not
  `python3`.** The tool now parses frontmatter with PyYAML, so at session start the plugin
  syncs a virtual environment for each plugin version under its data directory and runs
  the hooks from it, which needs a Claude Code that sets `CLAUDE_PLUGIN_DATA`. To migrate,
  install uv. The first session after each plugin update pauses while it syncs, and needs
  network access to do so. Until uv is installed and a sync has succeeded, the session
  says the ADR checks are off, the hooks stay silent, and your agent's ADR commands fail
  with a note saying why.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b),
  [ADR 034](https://github.com/todofixthis/phx-claude-siat/blob/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b/docs/adr/034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md))
- **Upgrade your CI pin and your team's plugin together.** The tool now double-quotes any
  value YAML would misread, where 8.1.0 refused it, and 8.1.0 rejects any file holding
  one. Once anyone records a quoted value, a CI or teammate still on 8.1.0 fails `check`
  — loudly, never misreading. Bump `<tag>` in your
  `uvx --from '…@<tag>#subdirectory=skills/writing-adrs' phx-adr check` step and have
  teammates update the plugin at the same time.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))
- **Quote any `scope` entry holding `{`, `}`, `[` or `]` part-way through**, such as
  `templates/{{ cookiecutter.slug }}/`: inside an inline list YAML takes those characters
  as syntax, so `check` now rejects an unquoted entry that 8.1.0 accepted. Write it as
  `"templates/{{ cookiecutter.slug }}/"` in the same commit that bumps your CI's `<tag>`,
  since each form fails the other version's `check`.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))

#### Added

- `writing-release-notes` takes optional `prerelease` and `version` arguments. Notes for a
  pre-release — a `0.y.z` version, or one with a pre-release segment such as `2.0.0-rc.1` —
  open with an "Alpha software" caution block. Given neither argument, the skill asks
  whether the release is a pre-release.
  ([#86](https://github.com/todofixthis/phx-claude-siat/commit/5e3c81efcc7810ff71a1b8b2080ea8b204e86cbe),
  [#88](https://github.com/todofixthis/phx-claude-siat/commit/29abf28537a6e797ef7c7f0fa34dd9785401e130))

#### Fixed

- `writing-adrs` refused a quoted `scope` entry, such as a cookiecutter template's
  `"{{ cookiecutter.slug }}/"`: `index`, `check` and the writing commands all stopped on
  it, and `for` read the ADR as binding nothing. YAML requires the quotes there, so those
  decisions could not be recorded at all. Quoted values are now read as YAML reads them.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))

### For contributors

#### Breaking changes

- **Everything in the repository now runs through `uv`.** Run a script as
  `uv run python -m scripts.<area>.<name>` from the repo root, the ADR tool as
  `uv run python skills/writing-adrs/adr.py index` (or `for <path>`), and the `scripts/`
  suite as `uv run python -m unittest discover -s scripts -t . -p 'test_*.py'`. Most
  scripts fail to import when run by path, and a bare `python3` is not guaranteed to
  resolve the declared dependencies. Without uv, the pre-commit hook blocks a commit
  staging an ADR, and skips its binding-decision and backlog reports on every other. Run
  `uv sync --locked` at the repo root after pulling.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))
- **`scripts/` is no longer stdlib-only.** It may import what `scripts/pyproject.toml`
  declares, and only that; add a dependency with `uv add --package scripts <dep>`.
  [ADR 035](https://github.com/todofixthis/phx-claude-siat/blob/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b/docs/adr/035-run-repo-scripts-under-uv-with-declared-dependencies.md)
  supersedes ADRs 007 and 011, and
  [ADR 034](https://github.com/todofixthis/phx-claude-siat/blob/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b/docs/adr/034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md)
  supersedes ADR 022.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))
- **Two new CI gates can fail your pull request.** A change touching `scripts/`,
  `pyproject.toml` or `uv.lock` must pass `uv run --directory scripts ruff check .` and
  `uv run --directory scripts black --check .`; ruff now selects the `DTZ` rules
  explicitly, since ruff 0.17 dropped them from its defaults. Every pull request also
  times the `writing-adrs` hooks, failing where an event's p95 exceeds 1 s, a hook
  crashes or prints anything but hook JSON, or `SessionStart` or `PreToolUse` prints no
  context; run it locally with `uv run python -m scripts.ci.time_hooks`.
  ([#90](https://github.com/todofixthis/phx-claude-siat/commit/238d7a01a5e12ad6047cd0bb7935a5d2582ef95b),
  [#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))
- Under `--plugin-dir`, the `writing-adrs` hooks sync the checkout's own
  `${UV_PROJECT_ENVIRONMENT:-.venv}`, adding to it without removing anything. Leave
  `UV_PROJECT_ENVIRONMENT` unset, or point it inside the checkout with no `..` component;
  any other path is refused and the hooks stay off.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))

#### Changed

- The frontmatter parser's tests live only in `skills/writing-adrs/tests/`;
  `scripts/test_frontmatter.py` now only checks the symlink to it.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))
- Dev tooling refreshed: `ruff` 0.17.4, `black` 26.10.1, `pytest` 9.2.0,
  `astral-sh/setup-uv` v10.3.3 and `actions/create-github-app-token` v3.3.0 in CI. Run
  `uv sync --locked` at the repo root to match.

#### Fixed

- A `scripts.dev.mutate` timeout killed only `uv`, leaving the test suite under it
  running. It now kills the suite's whole process group.
  ([#92](https://github.com/todofixthis/phx-claude-siat/commit/6446dcfc3cd6fd4a17a8646590407e5cb98f6c9b))

## 8.1.0 - 2026-10-06

### For phx plugin users

#### Added

- `nz-english` now suggests the NZ spelling beside each hit (`colorize  → colourise`):
  the whole token, converted by every spelling rule that matched it, in the token's own
  case. A suggestion settles spelling only — whether to convert is still your agent's
  triage call. The tool prints no arrow where it won't guess: an inflection it doesn't
  list, a judgement hit, `analog` or `prolog`, a name inside a URL, or a name on a
  non-relative import line, which is defined wherever it's imported from. Exit codes are
  unchanged; a script parsing hit lines and expecting the token to end the line should
  re-check it.
  ([#80](https://github.com/todofixthis/phx-claude-siat/commit/1ada3c7545df36a429184e8451a95c2e9b7fcfa9),
  [#82](https://github.com/todofixthis/phx-claude-siat/commit/a980bc8aff6a21977d46f8de75799bb0fdc5438b))
- [How the writing-adrs hooks shape a session](https://github.com/todofixthis/phx-claude-siat/blob/b06306c25bd098881632ec2ce4819267f094c532/docs/writing-adrs-hooks.md)
  walks through each hook `writing-adrs` installs, with what the agent sees at every step.

#### Fixed

- `writing-adrs` listed ADRs in filename order, so past 999 decisions `1000-…` sorted
  between `100-…` and `101-…` in `INDEX.md` and in the decisions the hook injects. They
  now sort by number; an `INDEX.md` written by an earlier release then fails
  `adr.py check` as stale until you run `adr.py index` once. The skill also says how to
  search for citations by hand without `ADR 100` matching `ADR 1000`.
  ([#78](https://github.com/todofixthis/phx-claude-siat/commit/ffcb65f84ac0b40d5d57bfacabd366ffa126f0f0))
- When the decisions binding a file overflowed the hook's context cap, those named only
  by number on the "also binding" line were still recorded as delivered, so the agent
  never received their full rows on a later touch. Only rows shown in full are now
  recorded, and the rest arrive in full next time.
  ([#79](https://github.com/todofixthis/phx-claude-siat/commit/b06306c25bd098881632ec2ce4819267f094c532))

### For contributors

#### Changed

- The `releasing` skill's validation gate now names one cause of a skill's test leg
  failing with nothing wrong in the skill: `ModuleNotFoundError` for the skill's own
  dependency, because a globally installed `pytest` (check `which pytest`) shadows the
  workspace's own. Run `uv sync --locked` at the repo root and re-run; if the error
  survives that, the dependency really is missing from the skill's `pyproject.toml`.
  ([7f99f72](https://github.com/todofixthis/phx-claude-siat/commit/7f99f7267dbdda3dcc379e23995cb7d1771a26c3))
- Dev tooling refreshed: `black` 26.10.0, `ruff` 0.16.10, `autohooks` 26.9.0, and
  `astral-sh/setup-uv` v10.2.0 in CI, with no workflow change needed. Run
  `uv sync --locked` at the repo root to match.
  ([e014015](https://github.com/todofixthis/phx-claude-siat/commit/e01401597c60a9c6bfd267127213ff909d354713))

## 8.0.0 - 2026-09-09

### For phx plugin users

#### Breaking changes

- **`writing-adrs`'s `check` now fails on a numbering gap** — a number between two real
  ADRs that no file claims — the same way it already failed on two files sharing a
  number. If your `docs/adr/` already has such a gap, your next `check` (and anything
  gating on it) will fail until it's closed. **Migrate:** run `adr.py check` to see which
  number is missing, then either author the missing ADR or renumber an existing one to
  fill it — `renumber` refuses a target that wouldn't actually close the gap, so a wrong
  guess corrects itself rather than making things worse.
- **`renumber`'s target number is now optional, and some moves that used to succeed are
  now refused.** `renumber OLD NEW` still works, but any move — with or without an
  explicit `NEW` — that would leave a number unclaimed is refused before it writes
  anything. In practice this removes the old workaround for two branches independently
  claiming the same next number: skipping ahead to dodge the clash is no longer possible.
  Both branches now keep the number they picked, and whichever merges second can resolve
  the resulting collision with `renumber OLD` (`NEW` omitted) for the first time — this
  used to fail outright, since any existing finding blocked every command including the
  one meant to fix it. `renumber`'s printed output also changed: omitting `NEW` now prints
  the number it picked, and the "citations to move by hand" message no longer says
  "outside docs/adr" (it can now include an ambiguous citation inside the corpus too) — a
  script parsing either message should re-check it.
  Reasoning in [ADR 033](https://github.com/todofixthis/phx-claude-siat/blob/7fe0831a3ee56852aef3a5a06b48914a0c1de5e3/docs/adr/033-report-a-gap-in-adr-numbering-and-let-renumber-close-it.md).

#### Fixed

- `creative-commits`'s Emoji Selection step didn't say the `emoji-seed` command needs
  your shell's working directory inside the repo you're committing to — it shells out to
  `git log` there for the off-limits list. Running it from elsewhere failed with a bare
  `fatal: not a git repository` and no pointer back to this step.

## 7.0.0 - 2026-09-09

### For phx plugin users

#### Added

- `nz-english` can now run safely from a pre-commit hook: a new `--hook` flag treats a
  missing or empty path selection as nothing to check rather than an error, and a new
  exit code (4) tells a hook apart from a genuine failure (2) or a clean sweep with no
  hits (0). The README documents the exact hook script to add.
  ([#63](https://github.com/todofixthis/phx-claude-siat/commit/4261b4b7b53ae0f68f4456427f1ff933ebb24fb9))
- `writing-adrs`: a project's ambient instructions (its `AGENTS.md`, or an agent's own
  system prompt) can now defend an `Archived` ADR, alongside a code comment, a
  path-scoped rule, and a breach large enough to need its own ADR. The skill documents
  the two gates this defence must clear.
  ([#60](https://github.com/todofixthis/phx-claude-siat/commit/ab2b5da994b2773c6a86f03ab80b9b5f58da7e48))

#### Fixed

- `nz-english` no longer flags `triaging`, `engaging`, and other `-aging` words outside
  its old, fixed list of exceptions — a suffix rule now covers the whole class instead
  of one word at a time.
  ([#59](https://github.com/todofixthis/phx-claude-siat/commit/90da5bd2228745b31ae189329891e7780262bd53))
- `writing-adrs`'s `for` lookup (which reports the decisions binding a path) now also
  warns about a shared ADR number or a heading that disagrees with its filename — the
  same integrity checks `check` already ran, previously missing from this second path.
  ([#62](https://github.com/todofixthis/phx-claude-siat/commit/65f6ef4111cd29e8418c69534cfe9bdabe85132a))

### For contributors

#### Breaking changes

- **The repository is now a single [uv](https://docs.astral.sh/uv/) workspace**, rooted
  at a new top-level `pyproject.toml` and `uv.lock`. Each skill's own `pyproject.toml`
  lost its `dev` dependency group and its own lock file — those moved to the root,
  shared across `scripts/` and every skill that ships one.
  **Migrate:** run `uv sync --locked` once from the repository root. `uv`, `black`, and
  `ruff` all resolve their configuration by walking up to the workspace root, so the
  old per-skill invocation (`cd skills/<name> && uv run pytest`) still works — but the
  recommended form is `uv run --directory skills/<name> pytest`, `ruff check .`, and
  `black --check .` from the repository root, which is what CI now runs.
  ([#65](https://github.com/todofixthis/phx-claude-siat/commit/1b643b1db363de86e4de7a3e4590f7191bf44ac1))

#### Added

- CI now validates `hooks/hooks.json` against the shape the plugin's hooks require, so
  a malformed entry fails a pull request instead of reaching every consumer on their
  next update.
  ([#61](https://github.com/todofixthis/phx-claude-siat/commit/784ac9ed15905d9b3fd52e56dccc582cc4287f94))
- A deferred-work item under `docs/backlog/` now has the same backwards reach an ADR
  already had: the pre-commit hook reports which backlog items concern a staged path,
  derived from the item's own links rather than a second frontmatter convention.
  ([#64](https://github.com/todofixthis/phx-claude-siat/commit/8aa876919db34b5087c90d2a513324bffbd186ae))

#### Changed

- `.agents/rules/testing.md` now states explicitly, for the first time, that every
  skill's test suite must use `unittest.TestCase` classes rather than bare pytest
  functions — previously implicit. `creative-commits`'s own suite, the one that didn't
  yet follow it, was converted to match.
  ([#58](https://github.com/todofixthis/phx-claude-siat/commit/6c8040d2ca3a61c74e89141d06ee7119dfa104df))

## 6.0.1 - 2026-09-04

### For phx plugin users

#### Fixed

- **The `writing-adrs` session hook could crash mid-session on certain `Bash` commands.**
  A command wrapping a here-doc in a quoted command substitution, e.g.:

  ```
  git commit -m "$(cat <<'EOF'
  ...
  EOF
  )"
  ```

  produced a single token long enough that the hook's path check raised rather than
  answering "not a path", on Python 3.10–3.12 (silent on 3.13+, where `Path.exists()`
  already tolerates it). The hook's own crash guard caught it once per session, but no
  ADR bindings were injected for that call, and a *different* crash later in the same
  session would have gone unreported too.
  Full diagnosis in [PR #55](https://github.com/todofixthis/phx-claude-siat/pull/55).

## 6.0.0 - 2026-09-04

### For phx plugin users

#### Breaking changes

- **`writing-adrs` now needs `python3` (3.10+) on your `PATH`.** The skill ships a bundled
  tool and session hooks that do its mechanical work — nothing else to install.
- **The skill's workflow changed:** the agent runs the shipped tool's commands
  (`new`, `check`, `supersede`, `discharge`, `renumber`, …) rather than hand-editing your
  `docs/adr/` files or index. If your own tooling or docs assumed the old hand-edit
  workflow, update them. If you already have a hand-written `docs/adr/`, the hooks stay
  silent until you bring it into the new format with one `adr.py index` pass.
- **`revisit-discharged-by` is now a list**, one entry per ADR that spent a condition — a
  scalar value fails `check` until you rewrite it as a list.
- **A frontmatter value GitHub's YAML renderer would misread now fails `check`** — an
  opening indicator character, `: ` or ` #` inside a value, or a trailing colon. Reword the
  value.
- **A lookup against a path outside your repository now answers silently rather than
  erroring.** Anything scripting against `adr.py for` should check for empty output rather
  than a non-zero exit.

#### Added

- **`writing-adrs` is now self-contained.** Nothing to set up: your agent's first ADR
  creates `docs/adr/` and a generated `INDEX.md`, and from then on session hooks keep the
  index current, hand the agent the decisions binding a file it touches, and flag a `scope`
  entry a move or delete left dangling.
- **A documented recipe for using the ADR tool outside the plugin:**
  `uvx --from 'git+https://github.com/todofixthis/phx-claude-siat@<tag>#subdirectory=skills/writing-adrs' phx-adr check`.

  Reasoning in [ADR 022](https://github.com/todofixthis/phx-claude-siat/blob/3affcff/docs/adr/022-ship-the-adr-tooling-and-hooks-with-the-skill.md),
  [023](https://github.com/todofixthis/phx-claude-siat/blob/3affcff/docs/adr/023-let-a-shipped-tool-write-what-it-wholly-owns.md) and
  [025](https://github.com/todofixthis/phx-claude-siat/blob/3affcff/docs/adr/025-deliver-binding-decisions-by-hook-at-first-touch.md).

### For contributors

#### Breaking changes

- **`scripts/adr/` is gone.** Run `python3 skills/writing-adrs/adr.py check` (or `index`,
  `for`) in place of `python3 -m scripts.adr.generate_index` — the pre-commit hook and
  `pr.yml`'s `adr` job already do. `scripts/frontmatter.py` is now a symlink to
  `skills/writing-adrs/frontmatter.py`; edit the parser at that target.

#### Added

- **Six new ADRs (022–027)** record the shipped-tool architecture: bundling the tool and
  hooks with the skill, what a shipped tool may write, resolving its root from the path in
  hand, delivering bindings by hook at first touch, reporting findings by delta from a
  session baseline, and anchoring a script to the tree it acts on (superseding ADR 016).
  ADR 019 is superseded; 013, 017 and 021 gain consequences or renewed conditions.
- **`skills/writing-adrs` now carries its own `pyproject.toml`, `uv.lock` and pytest suite**
  (238 tests), gated in CI alongside `ruff`/`black` and picked up by the release gate's
  per-skill test loop — reproduce it locally with `uv run pytest`/`ruff check .`/`black
  --check .` from `skills/writing-adrs/`.
- **CI's `adr` job now runs `adr.py check` directly**, and a new step validates the `uvx`
  consumer recipe above.

  Reasoning in [ADR 024](https://github.com/todofixthis/phx-claude-siat/blob/3affcff/docs/adr/024-resolve-the-repository-root-from-the-path-in-hand.md),
  [026](https://github.com/todofixthis/phx-claude-siat/blob/3affcff/docs/adr/026-report-findings-by-delta-from-a-session-baseline.md) and
  [027](https://github.com/todofixthis/phx-claude-siat/blob/3affcff/docs/adr/027-anchor-a-script-to-the-tree-it-acts-on.md).

## 5.1.0 - 2026-09-02

### For phx plugin users

#### Breaking changes

- **Plan review now runs the commands a plan names.** Where a task names a build, lint,
  type-check, test or CI step, `phx:writing-plans` has its reviewer run it in the plan's
  worktree rather than read it. Those commands now execute on your machine, taking time and
  touching whatever they touch. Reading alone cannot catch a broken verification step: a
  command failing because the task's own code does not exist yet is expected, where one that
  cannot run at all — a bad path, an unknown flag, missing config — is a blocker.
- **Fully-mechanical plans now execute inline without asking first.** Where every task writes
  its file contents in full and leaves the executor no discovery or decision,
  `phx:writing-plans` skips the execution-handoff question and runs the plan inline rather than
  spawning a subagent per task. If you used that question as a checkpoint before anything was
  written, ask for subagent execution explicitly.

#### Added

- **A path-scoped rule now counts as a defence for an archived decision**, where
  `phx:writing-adrs` previously admitted only two: a comment wherever a breach would be
  authored, and a breach large enough to need its own ADR. Such a rule is a file whose glob
  list makes your harness inject it when a matching file is read. A new section covers what
  loads one, which routes miss it — a reader working from a shell meets nothing — and that an
  ADR archived on a rule must name the rule file in `scope`.
  Reasoning in [ADR 018](https://github.com/todofixthis/phx-claude-siat/blob/51ee504/docs/adr/018-admit-a-path-scoped-rule-as-an-archival-defence.md).
- **A rule for linking third-party dependencies**: cite the dependency's upstream source, not a
  gitignored local install path no one else can reach.
- A pointer to a reference implementation of the ADR index generator and its tests, for anyone
  porting the contract.

#### Changed

- **Renumbering an ADR is now permitted where nothing cites its number yet**, and a new
  `Renumbering an ADR` section sets out the procedure — when a collision appears and why
  nothing surfaces it, which of the two ADRs may move, the six places that name a number, and
  what to do when both are cited. Reuse always breaks citations, where renumbering breaks them
  only once the number has been cited; never-reuse stays absolute.
- **`phx:writing-adrs` no longer tells you when your index generator runs.** It previously
  asserted that the generator runs on every pull request touching `docs/adr/` and locally
  wherever the pre-commit hook is installed; it now tells you to find out what triggers your
  own. If you built a workflow on that claim, check it.
- **Dependencies:** the bundled tooling for `phx:creative-commits` and `phx:nz-english` moves
  to newer pinned versions. Both resolve from their own lockfiles at run time, so this changes
  what installs on invocation; no declared requirement changed.

### For contributors

#### Breaking changes

- **Deferred work is no longer filed as a GitHub issue** (ADR 020). It goes in
  `docs/backlog/<slug>.md`, one file per item; an item that is not there is recorded nowhere.
  The tracker stays enabled for Renovate and for people who installed the plugin, so nothing
  stops you filing one — but nothing routes an agent there, so an issue holding deferred work
  goes unread. Asked to file one, an agent now writes the backlog file instead and says so; it
  complies only if you repeat the request having heard that.
  **Three cases override the default:** a condition that would reopen a settled decision goes
  in that ADR's `revisit-when`; a finding about whether it has fired goes in a
  `## Revisit watch` section in that ADR's body; and a constraint a future editor must meet
  goes in a comment where they will meet it. **Two standing habits come with it:** read the
  backlog before starting on an area, not only when deferring from one, and name in an item's
  prose the paths it binds — `rg <area> docs/backlog/` is the whole routing mechanism, so an
  item naming no path cannot be found. **Migration:** convert any open issue holding deferred
  work. This repository's three — `#28`, `#38` and `#39` — are done; only two became backlog
  files, `#28` becoming the `## Revisit watch` in ADR 007.
- **The ADR index generator now rejects two states it used to accept**, so a branch carrying
  either fails the `adr` job, and the pre-commit hook too where your commit stages an ADR.
  **Two ADRs sharing a number:** numbers are allocated by reading the directory, so two
  branches open at once take the same one; every reference is by number, so both files resolve
  and the wrong one reads as correct. A rebase produced exactly this during the cycle.
  **A heading number disagreeing with its filename:** renumbering is two edits, and the index
  takes its number from the filename and its title from the heading, so a half-done renumber
  renders a self-consistent row naming a decision that does not exist. Numbers compare by
  value, so `001` and `1` are the same ADR.
  **Migration:** run `python3 -m scripts.adr.generate_index`. It names both files in a collision
  and both numbers in a mismatch, but not which file to move — the file it names first is first
  in filename order, not first authored, so decide that against the rule in `phx:writing-adrs`,
  and follow that skill's new `Renumbering an ADR` section, since a renumber has to move every
  citation of the number, not just the filename and heading.
- **ADR scope is now validated on every pull request** (ADR 021), where the `adr` job previously
  ran only for changes under `docs/adr/` or `scripts/`. The generator revalidates every ADR's
  `scope`, so **deleting or renaming a file named in an ADR's `scope` now means updating that
  ADR in the same pull request** — and a pull request touching neither directory can fail on
  scope rot that predates it.

#### Added

- **`docs/backlog/`**, with a README fixing the shape of an item and the work deferred during
  this cycle.
- **Four decisions recorded:** ADR 018 admits a path-scoped rule as an archival defence, ADR 019
  rejects generating those rules from ADR frontmatter, ADR 020 moves deferred work into the
  repository, and ADR 021 validates scope on every pull request. ADR 013 gains a note that ADR
  021 narrows one of its known tensions.
- **A standing question on ADR 007.** Its new `## Revisit watch` records the stdlib-only
  constraint as assessed and *not* fired, and asks that at the next change under `scripts/`,
  however small, you re-ask two questions: whether anything there approximates a grammar rather
  than parsing it, and whether the workflow substring-match in `validate_manifests.py` has
  caused a miss in practice.

#### Fixed

- **The release recovery step could close a pull request instead of an issue.** `gh issue view`
  and `gh issue close` resolve a pull-request number through the same endpoint rather than
  refusing it, so the old instruction, run against an unmerged pull request, would close it and
  report success. ADR 020 made that likelier: with deferred work now a file, a `#NNN` in the
  notes is usually a pull request.

  The step now resolves every reference before acting on any, reads the exit code rather than
  the printed value, and warns that a zero exit answers for this repository alone — a bare
  `#NNN` meaning another repository's issue resolves here to whatever local object holds that
  number. It also moved from the failed-run recovery list into the steps that follow a
  successful run; the recovery list gains a **Steps still owed** bullet in its place, because a
  release finished by hand passes through none of those steps.

## 5.0.0 - 2026-08-26

### For phx plugin users

#### Breaking changes

- **`phx:nz-english` now requires `python3` and `git`, and runs a tool that ships beside the skill.** The skill previously required the coding agent to execute nine `rg` commands by hand; it now runs one bundled command. There is nothing to *install* — the tool is standard-library only, with no virtualenv to build — but both programs must be on your `PATH`. It needs **Python 3.10 or newer**, checked at startup, and shells out to `git ls-files` to decide which files to sweep.

  **Migration:** none, where `python3` and `git` are both present. Where either is missing, or the run fails for any other reason, the skill now **stops and reports the problem** rather than falling back to the old commands. Those commands encoded a guard character and a sixty-word false-positive list that a retyped search does not reproduce, so improvising them back would cover less than the sweep it replaced.

#### Changed

- **One invocation replaces the nine searches.** The agent runs the bundled tool once and reads its report, which is grouped by substitution row and prints **every** row including those with nothing to show — so a search that found nothing is visible rather than absent, which is how a sweep that never ran used to pass for a clean one. Its exit code distinguishes a clean tree from hits to triage, a failed run, and a malformed invocation.
- **The report's header carries the diagnostics.** It names the path swept, how many files were read, and whether `git` or a directory walk supplied them. A file count far below what the repository holds is the one failure the tool cannot catch by itself — an ignored subtree is invisible to it, exactly as it was to `rg`.
- **Known false positives are collapsed rather than printed**, so the report is far shorter than the old commands' output, and a flag expands them again. Rows needing a decision — `license`, `program`, `practice`, `meter`, `judgment` — are marked read-don't-apply rather than left to the agent's memory.
- **Verifying a rename no longer needs a guard character worked out by hand.** Given the old spelling, the tool finds its row, computes the guard, and reports every surviving reference.
- **Proving the searches still work is a flag.** The tool runs its patterns over controls that ship with the skill, replacing the two control files the agent used to write by hand before every sweep.
- **A sweep that reads no files is an error rather than a clean result.** Aimed at a path it excludes, the tool says nothing was read instead of reporting a clean tree it never looked at.
- **Long reports stay bounded.** Hits are capped per row while the counts stay exact, so a tree with a great many of them still produces a report worth reading.
- **Sweeping a very large repository can take minutes**, where an ordinary one takes seconds. A single Python pass is slower than nine `rg` processes, though not obviously slower than the whole exchange it replaces, since generating nine commands cost tokens and a round trip of their own. Where it does matter, the tool accepts explicit paths rather than a whole tree — a pre-commit hook can hand it just the staged files.

- **`phx:writing-release-notes` now writes for a human reader explicitly.** Agents read release notes too, and disambiguate better than people do, so writing for the person is what makes the notes serve both. The rule names the trap it exists to catch: where a product is invoked *through* a coding agent, "you" slides onto whoever performs each step, and the reader ends up told they used to type commands an agent typed.

#### Fixed

- **The `-og` row now catches camel-cased names such as `dialogUrl`.** The hand-run search was case-insensitive, so its guard excluded a following `U` as well as a `u` and the name reached no search at all — a miss the skill documented and had the agent convert by hand. The cost is that a SCREAMING_CASE `DIALOGUE` is now reported; over-reporting is the direction this skill prefers.

### For contributors

#### Breaking changes

- **Editing `skills/nz-english` now needs `uv` and Python 3.12 or newer**, including for prose-only edits. The directory previously had no tooling at all; it now ships a `pyproject.toml` and a committed `uv.lock`, and CI runs `pytest`, `ruff`, `black` and `uv lock --check` against it. Change its `pyproject.toml` without re-locking and the build goes red.
- **`skills/nz-english/*` is newly in `pr.yml`'s path filter.** A prose-only edit to that skill now runs the whole Python job where it previously ran nothing.
- **The substitution table in `SKILL.md` is parsed by a test**, so its *structure* is now a contract. Cosmetic reformatting is safe; what breaks the suite is renaming or removing the `## Substitutions` heading, moving the table out of that section, converting it away from pipe-delimited rows, or inserting a column before the US column.
- **Adding or changing a row is a three-place edit**: the table in `SKILL.md`, `table.py`, and `tests/fixtures/us/prose.md` — every word inside an alternation must appear in the US fixture. Check `tests/fixtures/nz/prose.md` too where the new word has an already-correct form. The coupling tests in `tests/test_table.py` fail when these drift.

#### Added

- **`skills/nz-english` gains a uv dev project and 95 tests.** It is not an installable package — no `[build-system]`, no console script, no runtime dependencies — it exists to give the bundled tool a dev toolchain matching `skills/creative-commits`.
- **[ADR 017](https://github.com/todofixthis/phx-claude-siat/blob/d65cb1b/docs/adr/017-move-a-skills-deterministic-steps-into-shipped-code.md) records the general rule** this is the first instance of: a skill's deterministic steps move into code that ships with the skill, needs no install step, and reports rather than edits. It also records why Vale was assessed and rejected.

#### Changed

- **A second skill now ships tooling, and both gates widened to take it.** `pr.yml`'s `python` job is a matrix over the two skill directories, spelled as full paths because `validate_manifests.py` looks for each one as a plain substring of the workflow; a change to either skill runs both legs. The release gate runs each skill package's suite from inside its own directory, over a list derived from the skills that ship a `pyproject.toml`.

  A third tooling skill is half automatic: the release gate picks it up with no edit, the `pr.yml` matrix leg ADR 005 requires is still added by hand, and a skill shipping a `package.json` rather than a `pyproject.toml` needs its own command in both.
- **ADR 006's revisit trigger is narrower.** It named two conditions, either of which reopens the decision on its own. "A second skill ships tooling" fired here and has been cut; "a skill ships a `package.json` rather than a `pyproject.toml`" is untouched and still live.

## 4.1.0 - 2026-08-22

### For phx plugin users

> **Check the notes you have already published.** The two `phx:writing-release-notes`
> changes below correct output that 4.0.0 and earlier produced, and neither repairs an
> entry already written. Notes drafted before this release may carry a `Fixed` entry for a
> defect that never shipped, and any link in them pointing at a **branch** rather than a
> commit or tag — `…/blob/main/…` and its equivalent on whatever host and default branch
> you use — is not guaranteed to serve what it served when you published it.

#### Added

- **`phx:writing-release-notes` now requires every link in the notes to be pinned to a commit or a tag, and read rather than merely resolved.** A branch reference is wrong at both moments it is read: while the release is under review it still serves the pre-change file, and once the entry is frozen the branch moves on without it. Where a project squash- or rebase-merges, a commit on the release branch does not survive either, so pin an already-published tag or add the link after the release commit exists.

#### Changed

- **`phx:writing-adrs` marks its linking rule as out of reach of the one above.** Without this, an agent that has just read the pinning rule has every reason to start pinning an ADR's links too. The added clause explains why it should not: an ADR describes a decision still in force, so following a moved path keeps it true, where an entry about one released version would be falsified by the same repair.

#### Fixed

- **`phx:writing-release-notes` reported defects that never shipped as fixes.** It reads pull-request bodies to work out what changed, and a pull request describes the *work* rather than the released state — so a defect the same branch introduced and repaired arrived looking exactly like a fix. The notes then carried migration steps sending readers to audit work they never did, against tooling no released version ever had.

  4.0.0 left this to a reviewer's judgement at the review pass. It is now a gate at drafting, ahead of the two that judge length: a `Fixed` entry survives only where the defect is genuinely in the base's copy of the file, read rather than assumed. Its verdict is final — where 4.0.0 would publish anything a pull request called a breaking change, the gate can now suppress one, because a break introduced and repaired before release broke nobody.

## 4.0.0 - 2026-08-21

### For phx plugin users

#### Breaking changes

- **`phx:nz-english` now renames the identifiers a repo defines** — parameters, methods, classes, attributes, locals and filenames — where it previously refused to touch a public API identifier. A sweep that used to edit prose alone can now rename symbols across a tree.

  *Migration:* a project wanting US-spelled identifiers states that convention in its `AGENTS.md` or `CLAUDE.md`, in a line such as "This project follows US English spelling, identifiers included". The skill reads both at the root plus any nested file covering the subtree it is sweeping, and a nested file governs its own subtree. Doing nothing is the risk, and deliberately so: an already US-spelled tree is what the skill is invoked to change, so it cannot double as the opt-out signal. There is no dry-run — run it on a clean tree and read `git diff`, which will be larger than this change alone accounts for, because the substitution table grew too (below).

  Whole trees are excluded, which is also new: vendored and third-party directories, test fixtures that assert on US spelling, `CHANGELOG.md` and past release notes, and the skill's own directory. Names fixed outside the repo are still skipped, and a third category is new: names the repo defines that something outside holds a copy of — a serialised field name or database column, the repo's own CLI flags and environment variables, public API, a filename a branch-protection rule names. Those are skipped and listed in the agent's report, each needing its own migration.

- **`phx:writing-adrs` replaces the `tags` frontmatter field with `scope`**, which names the paths a decision binds, so a decision is found from the file you are editing rather than from a word you guess.

  *Migration:* replace each ADR's `tags` with the paths it binds — exact paths or directory prefixes, never globs, and give a directory its trailing `/`. Where you generate an index from that frontmatter, the field it reads has moved; [this repo's own generator](https://github.com/todofixthis/phx-claude-siat/blob/4575ec935b5cb0ddcb651c47eace7b7bafa6acd7/scripts/adr/generate_index.py) is a working example, and it rejects a stale `tags`, a glob, an entry naming nothing on disk, and a directory missing its slash. Without a generator none of that is checked — see the note under Added.

#### Added

- **`phx:nz-english` gained seven substitutions it never had**: `-yze`→`-yse`, `skeptic`→`sceptic`, `judgment`/`acknowledgment`→`judgement`/`acknowledgement`, `pretense`→`pretence`, `sizable`→`sizeable`, `-eler`→`-eller`, and the bare verbs `fulfill`/`enroll`→`fulfil`/`enrol`, whose inflections keep the double `l` and stay as they are. These are conversions the skill never previously made, so a sweep will change words earlier sweeps left alone. One caveat on the new `judgment` row: a court's `judgment` keeps that spelling in NZ legal usage.
- **`phx:receiving-code-review` gained the machinery it only ever described.** It now documents a helper for posting replies, each carrying a signed footer; a verification step that asks which threads you do not have the last word on, rather than whether you replied at all; a guard naming the repository before anything is read or posted, since `GH_REPO` silently outranks the checkout you are standing in; issue comments as a further feedback surface, and a command for the review bodies it previously only warned were easy to miss; and rules for skipping bot threads and your own. Every block is POSIX shell and behaves identically under `bash`, `zsh` and `dash`.
- **`phx:writing-adrs` records revisit triggers in frontmatter.** `revisit-when` names the condition that would reopen a decision and `revisit-discharged-by` names the ADR that spent it, with a workflow for discharging, narrowing, arming and superseding a trigger. It also gained a rule for citing decisions from code comments — including that the comments are written in the same change that archives a decision, or the decision is not archived — and requires any cost two or more options share to be stated once, above Option 1, rather than repeated in each.

  These are conventions, not checks. The skill says so plainly: without a generator reading the frontmatter, anything it describes as failing goes unnoticed instead.

- **`phx:writing-release-notes` makes its reviewers verify rather than read.** Each audience-surrogate reviewer now checks the block's claims against the thing described — the code at both ends of the range, the workflow file, the live setting — and is handed the pre-image, since a diff shows what a change became and never what it displaced. Where a reviewer's budget runs short, verification outranks clarity.

#### Fixed

- **`phx:nz-english`'s searches hung, and missed words its own table promised.** None of its five commands took a path, so ripgrep read standard input — a terminal for a human, an open pipe for an agent, where it blocks until killed rather than searching. Separately, the searches never covered much of the table: bare `catalog`, `dialog` and `analog` had no search at all, `-ize` reached only seven stems plus `ization`, and `cataloged`, `cataloging`, `tumor`, `rumor`, `savior` and `meager` escaped every command. Coverage is now a stated rule — a row and its search ship together — and two control files, one US-spelled and one NZ-spelled, prove the searches can fail before you believe a clean result.
- **`phx:receiving-code-review`'s documented `gh api` calls 404'd.** Both left `{pr}` as a placeholder, and `gh` substitutes only `{owner}`, `{repo}` and `{branch}`.

### For contributors

#### Breaking changes

- **Every function in `scripts/` that resolves a *default* path now requires a `repo_root` argument**, read from `__file__` at one place per module — the `__main__` line. A script whose path is a required argument, like `scripts/dev/mutate.py`, is outside the rule and threads no root. Expect rebase conflicts on an in-flight branch touching `scripts/`. The visible fix: `python3 -m scripts.ci.validate_manifests` run from another directory used to validate whichever tree the caller stood in, and now validates the one it ships in. Recorded as ADR 016, superseding ADR 015.

  One CLI contract moved with it: `release_notes.py` resolves a relative `--changelog` and `--plugin-manifest` against the repo root now, where they used to resolve against the working directory. `--out` still resolves against the working directory, deliberately, so a caller can write notes where it stands.

- **Test modules must pass a fixture root and never `chdir`**, reversing `.agents/rules/testing.md`, which previously *required* a `chdir` into a fixture repo for a module holding relative path constants. A path-resolving module now owes two anchor tests, and only the second — asserting the anchor reaches this repository — catches `parents[1]` written for `parents[2]`. An in-flight branch whose new tests `chdir` is written against a superseded rule, and ADR 015, where a contributor would go looking, is now `Superseded`.

- **ADR frontmatter must carry `scope`, and `tags` is now rejected outright** rather than ignored, so a half-finished migration fails in both directions. `scope` takes exact paths and directory prefixes ending in `/`, never globs, and every entry must exist on disk. `scope: []` is valid and means the decision binds no path. This is the enforcement side; the convention itself ships in `phx:writing-adrs`.

  **Those last three checks fire only on a full index run** — locally when you stage an ADR, in CI when the change touches `docs/adr/`, `scripts/` or `.github/workflows/` — and none apply to a `Superseded` ADR. So renaming or deleting a path some ADR scopes, and `AGENTS.md`, `.githooks/`, `.claude-plugin/marketplace.json` and `skills/creative-commits/` are all scoped today, passes your commit and your pull request, then fails for whoever next stages an ADR, in a file they did not touch.

#### Added

- **`python3 -m scripts.dev.mutate`** disables one check in place, runs the suite, and reports CAUGHT, MISSED, INVALID or UNKNOWN — only CAUGHT exits 0, so a sequence can be scripted rather than read by eye. It edits the working tree in place: the source is restored from a `finally` and from SIGTERM/SIGHUP, and after a hard kill the recovery is `git restore <file>`, the mutation being one anchor replaced once.
- **`python3 -m scripts.adr.generate_index --for <path>`** reports which decisions bind a path, `Archived` ones included — the only surface on which those appear at all.
- **`revisit-when` and `revisit-discharged-by` ADR frontmatter fields**, the first naming the condition that would reopen a decision and the second the ADR that spent it. Declaring a discharge with no trigger to spend is an error, and a discharged trigger blanks the row's Revisit cell rather than filling it.
- **ADRs 013–016**: keying decisions to paths, citing decisions from code comments, and the two path-anchoring decisions.

#### Changed

- **`.githooks/pre-commit` now reports binding decisions on every commit**, where it used to exit early unless an ADR was staged. The report is advisory and never blocks. It only runs in a clone that has had `git config core.hooksPath .githooks` set, which remains a per-clone step.
- `docs/adr/INDEX.md` trades its Tags column for Scope and gains a Revisit column.
- The project-local `releasing` skill no longer asks for `--plugin-dir ./` except where the release itself changes `phx:writing-release-notes` or `phx:creative-commits`; it requires the version bump to be an in-place string replace rather than a re-serialise, which would reformat the manifest around the one line that changed; and it gains a diagnosis step for a pull request whose checks are green but whose merge state is `BLOCKED`.
- `python3 -m scripts.adr.generate_index` now rejects an unrecognised argument rather than ignoring it.
- `.agents/rules/testing.md` makes the mutation step a scripted one and adds a subagent test-coverage audit where a change adds a module and its tests together.
- `astral-sh/setup-uv` moves from v9.0.0 to v10.0.1, digest-pinned as the repo pins every action. No workflow here is affected by v10's caching change, which applies to `pull_request_target`, `workflow_run` and `release` events; the only workflow using the action runs on `pull_request`.
- `ruff` moves from 0.15.21 to 0.16.4, whose nested-context-manager and non-raising-subprocess lints the `creative-commits` package now satisfies.

## 3.0.0 - 2026-08-05

### For phx plugin users

The plugin ships no validator, so nothing below fails a build of yours — these change
what `phx:writing-adrs` writes, and what it asks you.

#### Breaking changes

- **`status: Deprecated` is gone, and nothing replaces it.** It meant "the investigation
  concluded no change was warranted" — an ADR where Option 1, do nothing, won. That is
  now an ordinary `Accepted` ADR with its `(Accepted)` marker on Option 1. The
  option-numbering rule changed with it, and gained one it lacked: numbering and the
  marker are fixed when the ADR is written and never derived from `status`, so a
  superseded ADR keeps its marker on the option that won.

  **Migration:** an ADR carrying `status: Deprecated` becomes `Accepted`, marker left
  where it is. Do **not** rename it to `Archived` — that is a new and unrelated status,
  not this one under another name. Across a whole `docs/adr/`, hand the judgement to
  your agent rather than making it yourself:

  ````markdown
  Read the Frontmatter Fields and Conventions sections of the phx:writing-adrs skill,
  then find every ADR in docs/adr/ carrying `status: Deprecated`. For each, tell me
  which status it should now hold and why, before changing anything.
  ````

#### Added

- **A third status, `Archived`, for a decision worth keeping but not worth loading.** It
  still binds, but something other than someone reading the index stops people breaking
  it — typically a comment sitting where the breaking change would be written. Such a
  decision leaves `docs/adr/INDEX.md`, costing no context, and the skill has your agent
  search the archived ones before recording any new decision. The bar is deliberately
  hard: the defence must be met *while the work is still being planned*, so a check that
  fails afterwards does not qualify.

- **`archived-because`**, a frontmatter field required of an `Archived` ADR and refused
  of any other: one sentence naming that defence and where someone meets it, so whether
  and why a decision left the index reads at a glance.

#### Changed

- **The skill asks you rather than recording a premise it cannot check.** Where an ADR
  would rest on a claim about a tool, workflow, or live setting the agent cannot verify,
  it raises the question instead of writing the uncertainty in as a caveat. Its review
  pass now also checks archival timing, and that claims were checked against the thing
  itself rather than against documentation.

- **The README marks which skills need an instruction in your `CLAUDE.md` before an
  agent will reach for them** — `creative-commits`, `receiving-code-review` and
  `writing-plans` — with the lines to add beside each skill rather than in one distant
  section. Three skills were easy to install and never see used.

- **ADR frontmatter values must sit on one line** — no wrapping, no `>` or `|` block
  scalars, since a wrapped value truncates under a line-based parser. Advisory for you;
  nothing shipped enforces it.

#### Fixed

- **Installs now serve releases rather than integration.** The marketplace entry used a
  relative source, which resolves to the repository's default branch — `develop` — so
  every install since 1.0.0 has been served the integration branch. The entry now pins
  `ref: main` on GitHub, and CI asserts the pin. See ADR 010.

  **Mostly no action needed, with one hole.** The cache is keyed by version, so the new
  `source` reaches you with this release's bump. But the catalogue holding that `source`
  is itself read from the default branch: if your cached catalogue predates the pin,
  this version can be fetched through the old source and cached, and an update whose
  resolved version is unchanged is then skipped.

  For certainty you are on the released tree, refresh the catalogue and reinstall rather
  than relying on the update:

  ````shell
  /plugin uninstall phx@todofixthis
  /plugin marketplace update todofixthis
  /plugin install phx@todofixthis
  ````

### For phx-claude-siat contributors

#### Breaking changes

- **Run scripts as `python3 -m scripts.<area>.<name>` from the repo root** (ADR 011).
  A path invocation fails with an import error, and the scripts lost their shebang and
  executable bit, so `./scripts/...` fails too. The suite is
  `python3 -m unittest discover -s scripts -t . -p 'test_*.py'`. The hook and both
  workflows are converted; a shell alias of your own is not.

- **A wrapped `description:` in any `SKILL.md` now fails the build.** The manifest
  validator shares the ADR frontmatter parser, so every `SKILL.md` under both skill
  roots is held to one line per value — no wrapping, no block scalars, no duplicate
  keys, no key containing whitespace. The parser used to keep whatever fitted on the
  first line and say nothing. Descriptions are long, so this is the likeliest one to
  catch you: wrapping used to work.

  The limit exists because of ADR 007: the repo hand-parses frontmatter line by line
  rather than depending on PyYAML. Taking that dependency would lift it, and ADR 007's
  standing trigger is exactly a script having to parse a grammar this repo does not
  define — but we are not ready to take it yet.

- **Checks now reject, rather than pass or crash on, input they previously let by:**
  - an ADR with an unrecognised status, or a status missing the field it owns;
  - a file in `docs/adr` that is neither an ADR nor the index — a misfiled note, or an
    ADR named against the convention, which used to drop out of the index unseen;
  - a plugin manifest with no `name`;
  - a catalogue that is empty, lists more than one plugin (ADR 012), or names something
    other than what the plugin manifest declares;
  - a tooling declaration written as a bare string, a table, or with a trailing dot —
    the last matched any workflow, because it trims to the empty string;
  - a manifest holding valid JSON of the wrong shape, which used to end in an
    `AttributeError` rather than a message naming the file.

- **The release App's Actions secret is renamed** to `RELEASE_APP_CLIENT_ID`, because
  the token action takes the App's Client ID — a different value from the numeric App ID
  the deprecated input wanted. **Migration:** read the Client ID off the App's settings
  page and store it under the new name; the private key is unchanged. Full setup in
  `docs/release-automation.md`.

- **A pull request must be current with its base before it can merge.** The rulesets are
  renamed `trunk-develop` and `trunk-main`, the first targeting `refs/heads/develop`
  literally so it survives a default-branch change;
  `strict_required_status_checks_policy` is on and review threads must be resolved.

- **A fork cannot pass the `manifests` job unchanged.** The `source` check compares
  against `todofixthis/phx-claude-siat` at `main` exactly, with no escape hatch, so a
  fork fails on a file nobody touched. Repoint `EXPECTED_SOURCE` in
  `scripts/ci/validate_manifests.py`.

- **`/plugin marketplace add ./` no longer serves your clone** — it fetches the pinned
  `main` from GitHub. `--plugin-dir ./` remains the only way to run working-tree code.

- **Two conventions are enforced by review now, both written in `AGENTS.md`.** Every
  function annotates its return type and named parameters — `*args` and `**kwargs` stay
  bare, test functions are exempt, their helpers and fixtures are not. A literal
  duplicating a constant imports the constant instead, tests included.

#### Added

- **A test suite where there was almost none** — 90 new tests, 101 in total, over the
  frontmatter parser, the ADR index generator and the manifest validator. ADR 007 called
  `scripts/adr` having no tests "the largest cost here, larger than any duplicated
  parser". Every check is mutation-tested: disabled in turn, with a test confirmed to
  catch it.

- **`.agents/rules/testing.md`**, a path-scoped rule holding the testing conventions,
  loaded when you open a test file rather than every session. It also asks you to name
  in the pull request which checks you mutation-tested and what caught each — a new
  expectation, not a description of past work. The test-docstring rule moved here from
  `AGENTS.md` rather than being dropped; `.claude/rules` symlinks to it.

- **Four decision records.** ADR 009 keeps a standing bypass on the `develop` ruleset;
  ADR 010 pins the marketplace entry to `main`; ADR 011 makes `scripts/` a package;
  ADR 012 holds the catalogue to one plugin. ADRs 001 and 007 gain amendment notes, and
  ADR 008 a repointed citation.

- **A porting note in `docs/release-automation.md`** for a project that cannot keep a
  standing bypass on its integration branch — release branches instead, at three gated
  pull requests per release.

#### Fixed

- **One frontmatter parser instead of two adapted copies** (ADR 011). Both truncated a
  wrapped value silently, and the fix applied to input both of them read — the drift
  ADR 007's revisit trigger existed to catch, now fired and discharged.

- **ADR 006's drift check could not fire on the change it exists to catch.** The
  `manifests` path filter matched `skills/*/SKILL.md` but not `skills/*/pyproject.toml`,
  so adding a tool to `[tool.autohooks]` ran no manifest validation at all. It now
  covers whole skill directories under both roots.

## 2.0.0 - 2026-08-01

### For phx plugin users

#### Breaking changes

- **The skill-resolution instruction in your `CLAUDE.md` needs updating.** `phx` now
  wraps two `superpowers` skills rather than one, so an instruction naming only
  `writing-plans` leaves `phx:receiving-code-review` unused. Replace:

  ```markdown
  When asked to write an implementation plan, invoke `phx:writing-plans`, not `superpowers:writing-plans`.
  ```

  with:

  ```markdown
  Where `phx` wraps a `superpowers` skill of the same name, always invoke the `phx:` one.
  ```

  The replacement names no skills, so it keeps covering new wrappers as they arrive.

  **Without the superpowers plugin installed, both wrappers delegate to a skill you do
  not have.** It stays an optional install, so if you do not run it, adapt the rule to
  skip the wrappers or leave it out — better than pointing Claude at skills that cannot
  resolve. Splitting the wrappers into their own marketplace plugin is planned for a
  future version; it is too large a change to make mid-release.

- **`phx:writing-plans` now deletes the plan file.** The final task removes it before the
  pull request is created, so nothing that ships references it. Previously it stayed in
  the repo, readable during review.
  **Migration:** the plan is committed before it is deleted, so it survives in the
  branch's history. Anything worth keeping belongs in an architecture decision record,
  written during execution: by the time the deletion runs, the agent has finished.

#### Added

- **New skill: `phx:receiving-code-review`** — for answering pull-request review
  feedback. It wraps `superpowers:receiving-code-review` with the mechanics that skill
  leaves out: gather every inline thread before answering any, reply in each thread,
  sweep the repo *and the PR body* for references the response made stale, and record
  review-driven decisions as an architecture decision record rather than a reply.

  It needs the [superpowers marketplace](https://github.com/obra/superpowers-marketplace)
  plugin for the skill it delegates to, and an authenticated `gh` — it posts thread
  replies under your credentials.

### For phx-claude-siat contributors

#### Breaking changes

- **Releases are tagged and published by CI.** Merging the `develop`→`main` release PR
  triggers a workflow that tags the merge commit, publishes the GitHub Release from the
  CHANGELOG's top entry, and back-merges to `develop`. The releasing skill's own
  mutations end at opening that PR; after the merge it watches the run and triages
  failures.

  **This is a prerequisite of the next release merge, not an optional upgrade.** The
  workflow triggers on every push to `main` and mints a GitHub App token first, so until
  the App, its two Actions secrets, and the split branch and tag rulesets exist, a
  release merge fails red on `main` rather than doing nothing. Setup:
  `docs/release-automation.md`.

- **Release tags are no longer signed.** CI creates an unsigned annotated tag; a
  `refs/tags/*` ruleset forbidding deletion and non-fast-forward substitutes immutability
  for the signature. No signing key exists in CI, and adding one buys rotation and
  revocation work for a guarantee the ruleset already gives. Hand-cut recovery tags are
  still signed by the local `tag.gpgsign`, so tag history is deliberately mixed.
  **Migration:** stop verifying signatures on release tags.

- **Releases no longer close referenced issues.** The old Phase 2 closed every `#NNN` the
  notes cited, with a comment linking the release. This repo tracks its work outside
  GitHub, so that step never had an issue to close — and the App is `Contents: write`
  only, so it could not close one anyway. Should a release ever cite an issue here, close
  it by hand.

- **Pre-release versions can no longer be published.** The manifest validator used to
  accept suffixes and build metadata that the release flow would then refuse; both now
  share one pattern (`scripts/ci/versions.py`), so `X.Y.Z` is all that passes either —
  import `RE_VERSION` rather than writing a third. No migration: a marketplace serving
  whatever sits on the default branch cannot offer a release candidate only to whoever
  asked for one. See ADR 008.

#### Added

- A release-notes helper (`scripts/ci/release_notes.py`) extracts the CHANGELOG's top
  entry and asserts it matches the plugin manifest, so a release cannot be tagged with
  one version and described with another. Its unit tests run in CI.

#### Changed

- **The `manifests` job does more and runs on more pull requests.** It now also runs the
  `scripts/ci` unit tests and the release-notes helper against the real CHANGELOG; its
  path filter covers `CHANGELOG.md`, the plugin manifests, any `SKILL.md`, and
  `scripts/ci/*`, so an ordinary skill-text change meets these checks too. New tests need
  a `test_*.py` name under `scripts/ci` to be discovered.

- **Design specs and plans are deleted before the pull request is created**, on the
  branch that added them — new guidance. Once the work lands, the code carries the *what*
  and an ADR the *why*.

- **`scripts/` is standard-library only, with no Python project at the repo root**
  (ADR 007) — now recorded rather than merely practised, with the convention that every
  test docstring names its scenario. If a script ever needs a dependency, the ADR's
  answer is a root project, **not** per-script PEP 723 metadata; either way every caller
  moves from `python3` to `uv run`.

## 1.3.0 - 2026-07-22

### For phx plugin users

#### Changed

- **`phx:creative-commits` writes grounded commit titles.** Titles now name the concrete
  change — so the log stays scannable under `git bisect` — instead of leaning on the
  emoji or metaphor to carry it. No action needed; messages simply read more literally.

- **`phx:writing-release-notes` applies conciseness gates.** Each candidate entry must
  earn its place — it has to be changelog-worthy and not already explained elsewhere — so
  generated notes come out shorter. Entries you might have expected can be gated out;
  breaking changes and their migration steps never are.

- **`phx:writing-adrs` records a revisit trigger on provisional decisions.** When an ADR
  parks a decision pending future conditions, the skill now names what would reopen it in
  the summary, so the ADR index alone tells a reader the decision is reopenable and when.

### For phx-claude-siat contributors

#### Breaking changes

- **A skill that declares tooling must wire a matching PR check.** CI now fails if a skill
  that ships tooling (`package.json`/`pyproject.toml`, or a `[tool.autohooks]` entry) is
  not mirrored in `.github/workflows/pr.yml`: the check looks for the skill's directory
  path and each declared tool name as plain substrings of the workflow. In the same change
  that adds the tooling, add a job to `pr.yml` that runs it, and make sure the skill's path
  and tool names appear there. See
  [ADR 005](docs/adr/005-mirror-declared-tooling-as-pr-checks.md) and
  [ADR 006](docs/adr/006-validate-the-declaration-to-catch-mirror-drift.md).

- **Branch protection must require only the `gate` check.** PR jobs are path-filtered and
  report `skipped` (not `success`) when their paths are untouched, so a required individual
  job would leave every PR that skips it hanging on a check that never runs. Point branch
  protection at the aggregate `gate` job alone; contributors otherwise just see a PR stuck
  on an unresolved check. See
  [ADR 005](docs/adr/005-mirror-declared-tooling-as-pr-checks.md).

#### Added

- **PR CI workflow** (`.github/workflows/pr.yml`): path-filtered jobs for the ADR index,
  plugin/skill manifests, and the `creative-commits` Python package, converging on a single
  required `gate` job.

- **Manifest validation** (`scripts/ci/validate_manifests.py`): checks plugin and
  marketplace manifests and skill frontmatter, and enforces the tooling/PR-check mirror
  above. Runs on every PR and again in the `releasing` skill's validation gate.

#### Changed

- **CI actions pinned to commit digests.** Every GitHub Action is pinned to an immutable
  commit SHA, with Renovate keeping the pins current
  (`helpers:pinGitHubActionDigests`).

- **The `releasing` skill is hardened.** New gates make a release fail sooner and for
  clearer reasons: it resolves the real `origin/main` rather than a stale local branch,
  requires local `develop` to match `origin/develop`, and verifies the back-merge reached
  the remote before calling the release done.

## 1.2.0 - 2026-07-16

### For phx plugin users

#### Breaking changes

- **Commits are now signed with your session's model, not `Claude Haiku 4.5`.** Drafting
  no longer runs in a Haiku subagent, so the `Co-Authored-By` trailer names the model that
  wrote the code rather than the one that phrased the message. GitHub's attribution
  follows the new value automatically, but tooling pinned to the `Claude Haiku 4.5`
  literal stops matching silently rather than failing. See
  [ADR 004](docs/adr/004-run-creative-commits-inline.md).

#### Changed

- **`phx:creative-commits` runs in your session instead of dispatching to a Haiku
  subagent.** Committing is faster, but drafting and the emoji reasoning now cost your
  session's model rather than Haiku's, and stay in its context. See
  [ADR 004](docs/adr/004-run-creative-commits-inline.md).

- **The first commit after each upgrade installs the skill's Python dependencies** — a few
  seconds, once per version.

- **`phx:writing-adrs` no longer copies the "do nothing" option's purpose note into
  records.** The note is guidance to the drafter, not content for the ADR.

#### Fixed

- **Commit emoji no longer repeat ones recent commits used.** `emoji-seed` prints an
  off-limits list, but only the seed emoji was barred from the final pick and the list
  itself was ignored. It now binds the pick.

- **`phx:writing-adrs` no longer writes reference links that silently break.** Links
  resolve from `docs/adr/`: peer ADRs are bare filenames, and repo-root paths need a
  `../../` prefix.

- **`phx:creative-commits` can no longer pair one version's instructions with another
  version's script.** The mismatch was silent but never triggered — `seed.py` has been
  identical in every release — so no action is needed. See
  [ADR 003](docs/adr/003-locate-skill-assets-relative-to-skill-directory.md).

#### Removed

- **The plugin ships no hooks.** Its only hook wrote the plugin-root pointer that the fix
  above retires. `~/.claude/plugins/data/phx.root` is no longer written or read; copies
  left by earlier versions are inert and safe to delete.

### For phx-claude-siat contributors

#### Breaking changes

- **Skills must reference bundled files from the skill's own base directory.** The
  `phx.root` pointer is gone, so a skill that still locates a script through it runs the
  wrong version's code and exits 0 — it fails silently. Use
  `uv run --project <this skill's directory>`, substituted at run time, and let a
  dispatching skill's subagent load the skill itself, since loading is what reports the
  base directory. Nothing in-repo is affected; this binds new skills and any you maintain
  elsewhere. See [ADR 003](docs/adr/003-locate-skill-assets-relative-to-skill-directory.md).

#### Changed

- **Cost alone no longer earns a delegation.** Parallelism or independence must earn it;
  cost may then only choose which model serves it. See
  [ADR 004](docs/adr/004-run-creative-commits-inline.md).

- **Working-tree liveness is judged solely from the base directory reported at skill
  load.** A live base directory means the plugin is served from the working tree — not
  that the skill text is current, which needs `/reload-plugins` after every edit.

## 1.1.1 - 2026-07-15

### For phx plugin users

#### Fixed

- **`phx:creative-commits` no longer runs the commit title together with the body.**
  Messages came out with no blank line after the title, so git — which treats the first
  paragraph as the subject — absorbed the bullets into it, and `git log --oneline` showed
  a 250–350 character subject instead of a ~50 character title. The skill's worked example
  contradicted the rule it sat under, and agents followed the example.

  **Existing commits are not corrected retroactively**; list them with
  `git log --oneline | awk 'length > 72'`. Repairing them rewrites history and changes
  SHAs, so confine it to branches you have not shared.

### For phx-claude-siat contributors

#### Breaking changes

- **The release gate now reads the real `origin/main`, and hard-fails when `develop` is
  behind it.** The divergence check tested the *local* `main` — a branch the release flow
  never checks out — so a `main` left behind by an earlier release silently passed, and
  the same stale reference set the release-notes range. No published notes were affected.
  Every check now fetches and reads `origin/main`, so the gate touches no local branch and
  works in fresh clones and worktrees, where the old check errored outright.

  Merging a release PR leaves a merge commit on `main` that `develop` lacks, so
  `origin/main` stops being an ancestor of `develop` the moment any release lands. The
  `releasing` skill now back-merges as its final step, so this resolves itself from here
  on — but a release cut *before* this version left `develop` behind, and the gate refuses
  the next release until you repair it.

  **Migration.** Check whether this affects you:

  ```
  git fetch origin && git merge-base --is-ancestor origin/main develop && echo "up to date"
  ```

  If that prints nothing, back-merge by hand:

  ```
  git switch develop && git merge --no-edit origin/main && git push
  ```

  It carries no content, so expect an empty diff. A conflict means the release PR was
  squashed or rebased rather than merged: resolve in favour of `develop` and commit, since
  the gate only needs `origin/main` reachable from `develop`. This repo's `develop` was
  repaired as part of this release, so it needs nothing.

## 1.1.0 - 2026-07-05

### For phx plugin users

#### Added

- **`phx:writing-adrs` gained reference-linking guidance.** ADRs link GitHub issues/PRs,
  web references, and code symbols on first mention using reference-style Markdown links,
  with a worked example and checks for orphaned or duplicate links during the skill's own
  review pass.

#### Changed

- **`phx:creative-commits` drafting moved to an isolated, lightweight (Haiku) subagent**
  instead of the calling session, for lower cost and cleaner context — falling back to the
  calling session only where dispatch is unavailable. Message format and quality are
  unchanged; wording may vary slightly run-to-run, since a fresh model instance drafts
  each message.

### For phx-claude-siat contributors

#### Changed

- **Project-local skills relocated from `.claude/skills/` to `.agents/skills/`**, keeping
  the directory agent-agnostic. `.claude/skills` is kept as a **symlink**, so normal reads
  and edits still work — but tooling that doesn't follow symlinks (`tar`/`zip` archiving,
  Docker `COPY`, `find -type d`) sees an empty or literal-text result at the old path, as
  do Windows checkouts without `core.symlinks=true`.
- **`.gitignore` now excludes `.worktrees/`**, so git-worktree workspaces no longer show
  up in `git status`.

## 1.0.0 - 2026-07-03

### For phx plugin users

#### Breaking changes

- **`phx:writing-plans` now makes real commits to your repo** — creating the feature
  branch and worktree, and committing any coding-agent-facing documentation changes
  (`AGENTS.md`, ADRs, skills) — before the plan file itself is written or reviewed.
  Previously the worktree and branch appeared only once execution began, and doc updates
  arrived as a plan task you could review before it ran. Even if you decline the worktree,
  a feature branch is still created so those commits never land on `main`.
  **Migration:** don't expect to review a plan before anything touches your repo — the
  branch, worktree, and any documentation commits now precede it. Any tooling or reviewer
  assuming the plan file is the first commit on the branch needs updating too.

#### Added

- **New skill: `phx:writing-release-notes`** — drafts grouped, audience-reviewed release
  notes and an advisory semver level for a commit/PR/issue range. It is deliberately
  conservative about breaking changes and stays neutral about where notes get published,
  so it composes into any project's release process. See the skill for its `base`, `path`,
  and `model` arguments.

#### Changed

- **The marketplace catalogue entry no longer carries a `version` field**
  ([ADR 001](docs/adr/001-co-locate-marketplace-and-plugin.md)). Install and update
  behaviour is unchanged — `plugin.json` already took priority over it — but external
  tooling reading the version from `marketplace.json` should read `plugin.json` instead.

### For phx-claude-siat contributors

This is the first tagged release, so "breaking" below means *if you already have a
checkout and habits from before this release, here's what changes under you* — not that a
previously published contributor workflow is being broken.

#### Breaking changes

- **Local development now requires launching with `--plugin-dir ./`, not adding the repo
  as a marketplace.** **Migration:** launch with `--plugin-dir ./`, and run
  `/reload-plugins` after edits.
- **`CLAUDE.md` is now a symlink to `AGENTS.md`**, so Codex, Gemini, and Claude read one
  maintainer-guidance file rather than a copy each. **Migration:** edit `AGENTS.md` only.
  Where symlinks don't resolve (some Windows setups, zip downloads instead of
  `git clone`), read `AGENTS.md` directly.
- **A `pre-commit` hook now regenerates `docs/adr/INDEX.md` whenever an ADR is staged —
  but it isn't installed on clone.** Do nothing and the hook stays inactive while
  `INDEX.md` silently goes stale after your next ADR commit, with no error to flag it.
  **Migration:** activate it once per clone with `git config core.hooksPath .githooks` (it
  carries across worktrees), then re-commit if the index already went stale.
- **Working-tree liveness is no longer read from `~/.claude/plugins/data/phx.root`.** That
  pointer can report cached even when the tree is live, so anyone still checking it gets a
  wrong answer. **Migration:** judge liveness from the base directory the first-loaded
  `phx:` skill reports — a skill is non-live if it's unavailable or loads from a
  `…/plugins/cache/…` path. See `AGENTS.md`.

#### Added

- **Architecture Decision Records**, under `docs/adr/` and indexed in `docs/adr/INDEX.md`.
  The first records keeping the marketplace and plugin co-located, with the version owned
  solely by `plugin.json` ([ADR 001](docs/adr/001-co-locate-marketplace-and-plugin.md)).
- **`AGENTS.md` gained "Testing skills", "Branches", and "Language and Style" sections**,
  documenting the `main`/`develop`/feature-branch model, NZ English, comment placement,
  and the gotchas of RED/GREEN-testing skills with subagents.
