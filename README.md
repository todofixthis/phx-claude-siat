# phx-claude-siat

> *PHX and Claude sittin' in a tree*  
> *tokenmaxxin' for all to see*  
> Welcome to my personal Claude Code skills plugin.

A [Claude Code plugin](https://docs.anthropic.com/en/docs/claude-code/plugins) of
reusable skills for coding agents. The skills are general enough to drop into any
project. They encode conventions for areas such as architecture decisions,
accessibility, and documentation.

## Skills

_An asterisk (\*) marks a skill that needs setup or has prerequisites.
See [notes on specific skills](#notes-on-specific-skills) below._

| Skill                                | Trigger                                                         |
|--------------------------------------|-----------------------------------------------------------------|
| `accessibility-review`               | Auditing a React codebase for WCAG AA issues                    |
| `creative-commits`*                  | Creating Git commits with distinctive emoji-adorned messages    |
| `dependency-supply-chain-check`*     | Checking a dependency update for a hijacked release             |
| `domain-breakdown`                   | Writing or updating a project's architecture or domain map      |
| `mutation-testing`*                  | Checking that a Python test fails without the check you added   |
| `nz-english`*                        | Scanning for and correcting US English spellings                |
| `receiving-code-review-conventions`* | Answering review comments on a GitHub pull request              |
| `reflection`                         | Reviewing a session for friction and improving ecosystem files  |
| `technical-writing`                  | Writing or reviewing prose a person reads                       |
| `writing-adrs`*                      | Documenting significant architectural or tooling decisions      |
| `writing-plans-conventions`*         | Writing implementation plans for multi-step tasks               |
| `writing-release-notes`              | Generating release notes or a changelog entry for a new version |

### Notes on specific skills

#### creative-commits

`creative-commits` writes narrative commit messages adorned with emoji. The style is
deliberate, and it costs extra tokens: the skill generates a seed emoji, stages files,
and reasons about human intent. In return, you get the entertainment of AI-generated
short stories playing out in your agent sessions.

It may not suit projects that expect terse, conventional commit messages, or teammates
who consider emoji in commit logs to be blasphemy. The skill also includes a small
Python package that generates a random emoji seed, which needs
[uv](https://docs.astral.sh/uv/) installed.

> [!IMPORTANT]
> Coding agents don't use this skill by default. To use creative commits, add the
> following to `~/.claude/CLAUDE.md`, or to a project's `AGENTS.md` to scope it to that
> project:
>
> ````markdown
> **Always** use `phx:creative-commits` to create Git commits.
> ````

#### dependency-supply-chain-check

`dependency-supply-chain-check` ships a tool that runs five checks on a dependency
update: that each pinned GitHub Action digest is the commit its tag points at, that an
npm or PyPI release's provenance names the expected repository and workflow, and what
changed between two published npm or PyPI releases, flagging install-time code that is
new or changed. It covers GitHub Actions, npm and PyPI and nothing else, and names each
command for its ecosystem, so a clean run never stands in for an ecosystem it doesn't
speak. The tool needs **`python3` (3.10 or newer) and
`git`** on your `PATH`, and network access to `registry.npmjs.org`, `pypi.org` and
`github.com`. It uses only the standard library, so you install nothing else.

The tool reads provenance but doesn't verify its signature. Run `npm audit signatures` in
the project for npm, or the `pypi-attestations` tool for PyPI.

#### mutation-testing

`mutation-testing` shows whether a test would fail if a check you added were removed. It
is for Python code tested with `python -m unittest`. The tool refuses a suite that runs
only under pytest.

The skill ships a tool, so it needs **`python3` (3.12 or newer) and `git`** on your
`PATH`, on Linux or macOS. You install nothing else, because the tool uses only the
standard library. The tool is tested on Linux, and on macOS with Python 3.13 to 3.15.
Python 3.12 on macOS is untested. The tool runs your test command twice, and stops each
run of the test command at 300 seconds. It caps each run of the test command at 600
seconds of CPU time on every platform, and at 2 GiB of address space where the system
accepts that cap. macOS was measured to reject the address-space cap. Where a system
rejects it, the tool runs the test command without it and says so on stderr. The file the
tool edits must be tracked by Git, in a repository with at least one commit, and owned by
the user who runs the tool, because the tool sets the file's modification time.

The tool edits the file in place and keeps the edit until it exits, so nothing else
should write to that file meanwhile. Before the edit, the tool commits a snapshot of the
file and points a ref under `refs/mutation-testing/` at it. The snapshot does not change
your work tree or your index, and the tool keeps no state outside the repository. The
tool puts the file back and deletes the ref when it exits. While the ref exists,
`git push --mirror` sends it, and with it the snapshot of that one file.

The tool runs one mutation at a time in each work tree. While one run of the tool is in
progress, it refuses a second run in the same work tree. If something kills the tool
before it puts the file back, the ref stays, and the tool refuses every run in that work
tree until you recover. Run the tool again with the same arguments. If the killed run is
in fact still going, the refusal says to wait for it. Otherwise the refusal prints three
Git commands that show the change, put the file back from the snapshot, and delete the
ref. Read the diff first: if it shows more than the mutation, restoring would lose your
later edits. Don't recover with a plain `git restore`. It restores the file from the
index, and the check under test is usually not staged, so it is lost with the edit.

#### nz-english

`nz-english` ships a tool that runs the sweep, so the skill needs **`python3`
(3.10 or newer) and `git`** on your `PATH`. You install nothing beyond those two. The
tool uses only the standard library and builds no virtualenv.

The tool needs `git` even for a tree that is not a repository, because it runs `git` to
find that out. Without `git`, the sweep stops before it reaches the non-repository path.
If either program is missing, the skill says so and stops.

> [!IMPORTANT]
> To run the sweep from a pre-commit hook instead of by hand, ask your agent to add the
> following to your project's `.githooks/pre-commit`. Have `phx:nz-english` loaded when you
> ask, so that `${CLAUDE_SKILL_DIR}` resolves to a real path. Redo this after you update
> the plugin, because that path can change:
>
> ````sh
> set --
> while IFS= read -r path; do
>     [ -n "$path" ] || continue
>     set -- "$@" "$path"
> done <<STAGED
> $(git diff --cached --name-only)
> STAGED
> python3 ${CLAUDE_SKILL_DIR}/scan.py --hook "$@"
> ````
>
> The `while read` loop matters. An unquoted `$(...)` word-splits, so it breaks on a path
> that contains whitespace. `--hook` treats an empty staged selection, and a staged
> deletion, as a skip (exit 4) rather than a failure. Read the exit code:
>
> - **0** and **1** mean what they always do: clean, or hits to triage.
> - **4** means nothing staged needed checking, because every staged path was excluded
>   (`*.lock`, `CHANGELOG.md`) or deleted. Let the commit through.
> - **2** and **3** keep their meanings: escalate a 2, fix a 3.

#### reflection

`reflection` keeps a ledger of what each reflection saw, so that a problem which turns up
once in a session, in most of your sessions, gets counted across them. The skill records
each observation as a general pattern, proposes a change once a pattern has been seen in
two sessions, and makes it without asking once it has been seen in three.

By default the ledger is private to you. It sits under
`${XDG_DATA_HOME:-$HOME/.local/share}/phx/reflection`, in the same place on every harness,
and nothing is committed to any project.

The ledger tool needs **`python3` (3.12 or newer) and `git`** on your `PATH`. It uses only
the standard library and builds no virtualenv.

> [!IMPORTANT]
> To keep the ledger somewhere else, ask your agent to run one of these. Have
> `phx:reflection` loaded when you ask, so that `${CLAUDE_SKILL_DIR}` resolves to a real
> path:
>
> ````sh
> python3 "${CLAUDE_SKILL_DIR}/ledger.py" configure --directory <absolute path>
> python3 "${CLAUDE_SKILL_DIR}/ledger.py" configure --repository <url> [--branch <branch>] [--path <directory>]
> python3 "${CLAUDE_SKILL_DIR}/ledger.py" configure --default
> ````
>
> A directory suits a folder that another program syncs for you. A repository shares one
> ledger between machines and with cloud sessions. The setting belongs to one machine, so
> run the command on each. Records already in another ledger stay there and are no longer
> counted.

Environment variables do the same job and win over that setting. A cloud session has no
settings file when it starts, so a cloud environment must use the variables:

| Variable | Meaning |
| --- | --- |
| `PHX_REFLECTION_LEDGER_BRANCH` | The branch to use. The repository's default branch where unset. |
| `PHX_REFLECTION_LEDGER_DIR` | An absolute directory to keep the ledger in. Set this or the repository, not both. |
| `PHX_REFLECTION_LEDGER_PATH` | The ledger's directory inside the repository. `reflection-ledger` where unset. |
| `PHX_REFLECTION_LEDGER_REPO` | The URL of a Git repository to keep the ledger in. |

A Git ledger works like this:

- The tool makes a shallow clone for each sync, commits only the ledger's own files,
  pushes to the branch you named, and deletes the clone. It never touches the checkout you
  are working in.
- The repository needs at least one commit, and a branch the tool may push to directly.
- If the repository's `.gitignore` covers the ledger's files, the tool stops and says
  which rule, and that reflection's record is not kept. It never forces a file past a rule.
  In a repository that ignores everything by default, allow both the directory and what is
  under it: `!reflection-ledger/` and `!reflection-ledger/**`.
- A cloud session reaches the repository only when it is attached to that session. A cloud
  session with no Git ledger records nothing, and the skill says so, because any directory
  in the container is deleted with it.
- If a push fails in a local session, the record waits under the directory above and goes
  up with the next sync. In a cloud session a record that cannot be pushed is lost with
  the container, and the skill says so.
- While the repository cannot be reached at all, that session is not recorded, and the
  skill reflects on the current session alone.

The ledger has no off switch: it is written only when the skill reflects. Uninstalling the
plugin leaves the ledger where it is, and removing it is yours to do. Delete
`${XDG_DATA_HOME:-$HOME/.local/share}/phx/reflection`, which holds the setting, the default
ledger and any record waiting for a push, and then the directory or the repository path
you configured, if you configured one.

On
OpenCode and Pi the same `phx` directory also holds the plugin's own environments under
`venvs/`. To repair an environment there, delete `venvs/` and not the whole directory.

A ledger holds the names of your machines and projects next to each observation. The skill
writes observations in general terms and keeps transcript quotes, secrets and other
people's names out of them, but the tool cannot check that. Read what a ledger holds
before you point it at a repository other people can read: a pushed file stays in that
repository's history.

#### technical-writing

This skill merges `technical-writing` and `unslop` from the `pstack` plugin by
[poteto](https://x.com/poteto), in
[`cursor/plugins`](https://github.com/cursor/plugins/tree/bf0c7cd80abdbf7fe47b634978a7d1b4071f71a7/pstack/skills)
at `bf0c7cd`, vendored under the MIT licence that the skill directory carries. We
maintain it here as our own, and it does not track upstream. It covers prose a person
reads. Text that only a model reads favours fewer tokens over the readability these
rules buy.

#### writing-adrs

`writing-adrs` ships a tool and session hooks, so the skill needs **`uv`** on your `PATH`.
You install nothing else, because uv fetches an interpreter that meets the tool's 3.12
floor.

At session start, the plugin syncs the tool's virtual environment (with PyYAML) for the
plugin version, under the plugin's data directory. It also drops the environments of
versions that are no longer installed. Syncing an environment that is already current does
nothing. The first session after an update therefore needs network access. If the sync
fails, the session says so, and the checks are off for that session. If uv is
missing, an environment that an earlier session synced still runs every hook. With no such
environment, the session says the checks are off until uv is installed.

The first ADR the agent records creates `docs/adr/` and a generated `INDEX.md`. From then
on, the plugin's hooks do three things:

- Regenerate the index after the agent edits an ADR. An edit made through the shell is
  reported, not fixed.
- Inject the decisions binding a file the first time a session touches it.
- Report a `scope` entry that a move or delete left dangling.

The hooks do nothing in a repository whose `docs/adr/INDEX.md` the tool did not generate.
[How the writing-adrs hooks shape a session](docs/writing-adrs-hooks.md) walks through each
hook and shows what the agent sees at every step.

To gate a consumer's CI on its ADR corpus, run the tool pinned to a release tag (`<tag>`):

```bash
uvx --from 'git+https://github.com/todofixthis/phx-claude-siat@<tag>#subdirectory=skills/writing-adrs' phx-adr check
```

#### Conventions skills

Each of these skills adds conventions to a skill from the
[superpowers marketplace](https://github.com/obra/superpowers-marketplace), the one its name
starts with: `receiving-code-review` and `writing-plans`. Superpowers is
optional: each skill uses the superpowers one where it is installed, and works without it.

- **`receiving-code-review-conventions`** handles a few edge cases when fetching feedback,
  replies to reviewer comments, adds a cleanup step, and requires an ADR for any major
  decision that comes up during the review itself.
- **`writing-plans-conventions`** creates the worktree and branch, and commits coding-agent
  documentation up front. It also makes plans more durable when execution spans several
  sessions, and strengthens the plan quality review loop.

Nothing forces a pair to run together. To have your coding agent load both, add the following
to `~/.claude/CLAUDE.md`, or to a project's `AGENTS.md` to scope it to that project:

````markdown
When you load `superpowers:writing-plans`, also load `phx:writing-plans-conventions`. When you
load `superpowers:receiving-code-review`, also load `phx:receiving-code-review-conventions`.
````

> [!IMPORTANT]
> These skills were once named `writing-plans` and `receiving-code-review`, and required
> superpowers. If you added the line "Where `phx` wraps a `superpowers` skill of
> the same name, always invoke the `phx:` one", remove it: no skill shares a name any more.

## Installation

### User-level (recommended)

Install once, and the skills are available in every project.

```
/plugin marketplace add todofixthis/phx-claude-siat
/plugin install phx@todofixthis
```

Then restart Claude Code.

> [!IMPORTANT]
> Some skills need an instruction before an agent reaches for them. Put those
> instructions in `~/.claude/CLAUDE.md`, so a user-level install behaves the same in every
> project. Other skills need a program on your `PATH`. The
> [notes on specific skills](#notes-on-specific-skills) above cover both.

### Project-level

To activate the plugin for one project only, add the following to the project's
`.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "todofixthis": {
      "source": {
        "source": "github",
        "repo": "todofixthis/phx-claude-siat"
      }
    }
  },
  "enabledPlugins": {
    "phx@todofixthis": true
  }
}
```

When someone opens the project in Claude Code and trusts the folder, they are prompted
to install the marketplace and the plugin automatically.

### Local development

To test working-tree changes, launch Claude Code with the plugin loaded live
from this directory:

```
claude --plugin-dir ./
```

This loads the skills and commands straight from the working tree, ahead of any installed
copy, for that session. Edits take effect after `/reload-plugins`, with no reinstall and no
cache clearing.

Under `--plugin-dir`, the `writing-adrs` hooks use the checkout's own virtual environment,
`${UV_PROJECT_ENVIRONMENT:-.venv}`. The sync removes nothing else in it. Leave
`UV_PROJECT_ENVIRONMENT` unset, or set it to a path inside the checkout that has no `..`
component and is not the checkout itself. The sync refuses any other path, and the hooks
stay off.

> [!WARNING]
> Installing from a local marketplace (`/plugin marketplace add`, then
> `/plugin install`) doesn't serve this directory at all. The marketplace entry pins
> `main` on GitHub, so it fetches the released branch and copies that into
> `~/.claude/plugins/cache/`.
>
> Use `--plugin-dir ./` for active development.

You can tell which copy a session uses from the **base directory** Claude reports whenever
a `phx:` skill loads. A path under this repo means the working tree is live. A
`.../plugins/cache/...` path means the published copy is active. The reported path is only
a liveness check. A skill reaches its own bundled tools through `${CLAUDE_SKILL_DIR}`, not
by reading the base directory.

> [!NOTE]
> When you run Claude Code inside a container, for example with
> [paddock](https://pypi.org/project/phx-paddock/), mount the plugin directory in the
> container at the same path as on the host.

### Git hooks

Hooks live in `.githooks/`, which is tracked, but git does not install hooks on clone.
Activate them once per clone:

```bash
git config core.hooksPath .githooks
```

The `pre-commit` hook does two things. Whenever an ADR is staged, it regenerates
`docs/adr/INDEX.md` from ADR frontmatter and **refuses the commit if that fails**, so a
malformed ADR stops you there. It then reports any decision whose `scope` covers a staged
path. That report is advisory and never blocks:

```
Decisions binding these paths:
007 (Accepted): Keep repo scripts stdlib-only — docs/adr/007-keep-repo-scripts-stdlib-only.md
```

The report comes from `adr.py for`, the same lookup the session hooks make. It is also
where `Archived` decisions appear, because they are still in force but kept out of
`INDEX.md`.

Skipping the hook moves the failure to CI. On every pull request, `pr.yml` runs the tool's
`check`, which fails the build on a stale index or on a `scope` entry that names a path
that no longer exists. It then runs the consumer recipe above against the checkout, so the
recipe can't break unnoticed. A missing hook shows up as a failing check rather than a
stale file.

The setting lives in the clone's shared config and the path is relative, so one activation
covers every worktree too. To regenerate the index by hand:

```bash
uv run python skills/writing-adrs/adr.py index
```

To check which decisions bind a file before you change it, run this from the repo root:

```bash
uv run python skills/writing-adrs/adr.py for scripts/ci/versions.py
```

Paths can be repo-relative or absolute. A path outside the repository binds nothing and
prints nothing.

### Contributing

Contributions go to `develop`. `main` carries releases only. Run the `scripts/` suite
with `uv run python -m unittest discover -s scripts -t . -p 'test_*.py'`.

The repository root is a uv workspace (`pyproject.toml` plus one shared `uv.lock`) that
spans `scripts/` and every skill that ships its own `pyproject.toml`. After
`uv sync --locked` at the repo root, CI gates each skill on three checks:
`uv run --directory skills/<name> pytest`, `ruff check .`, and `black --check .`.
`AGENTS.md` has the rest of the maintainer guidance.

## Licence

MIT
