# Design: a ledger that lets `phx:reflection` count across sessions

> Brainstormed with Phoenix on 2026-12-29 and 2026-12-30. Delete this file on the
> implementing branch before the pull request is created (`AGENTS.md`, "Design specs and
> plans").

## Intent

`phx:reflection` reads one source of evidence, the live context window. Three limits follow
from that:

- Compaction removes evidence before the skill runs.
- Nothing runs the skill unless the user remembers to.
- A fault that happens once in every session is never seen twice, so the skill's Stage 1
  filter discards it every time as a "one-off correction".

This design fixes the third limit. It adds a ledger: a store of observations that outlives
a session, so that the skill can count a pattern across sessions. The other two limits are
later work, and both will write to the same ledger (see "Later work").

Phoenix uses the plugin in three settings, and the design has to work in each:

- Personal projects in cloud sessions, where the container and everything in it are
  deleted after the session.
- Personal projects on two local computers, mostly in Claude Code and sometimes in
  OpenCode.
- Work, always local, mostly in OpenCode, in repositories where a committed ledger would
  be unwelcome.

The solution ships in the `phx` plugin for every consumer.

## Goals

- A pattern seen in two or more reflected sessions is promoted, even where each session saw
  it once.
- The ledger works on every harness the plugin supports.
- The user chooses where the ledger is stored. The default is private to the user.
- One ledger can be shared by several machines and by cloud sessions.
- A fix that does not stop its pattern is reported as a failed rule.

## Non-goals

- Reading a transcript from disk after compaction.
- Reminding the user about sessions that were never reflected on.
- Storage other than a directory on the filesystem or a directory in a Git repository.
- A snapshot of every installed plugin and its version.
- Statistics by model, variant, or harness. The ledger records those tags, and a person
  reads them.
- Automatic pruning of rules. The ledger records what pruning needs.

## Anti-goals

The design has failed, even if it works as specified, where any of these happens:

- A transcript quote, a secret, or another person's name reaches a ledger that is pushed
  to GitHub. The user's own host name and project names are accepted there (see "A session
  record holds context tags and observations").
- The ledger tool runs a Git command that changes a checkout the user works in, or its
  remote: an add, a commit, a checkout, a rebase, or a push. A command that only reads,
  such as one that finds the repository root, is allowed. Writing ledger files into a
  plain directory that the user chose, inside a work tree or not, is also allowed. The
  user commits those files.
- A reflection applies a change that the user declined.
- A reflection adds a second rule beside a rule that already failed.
- An older plugin on one machine corrupts or hides records that a newer plugin wrote on
  another.

## Constraints

- **ADR 017.** A skill's deterministic steps live in a tool that ships beside the skill,
  with a test that fails when the skill's prose and the tool drift apart.
- **ADR 038.** A shipped tool may write what it wholly owns. The ledger is wholly owned by
  the tool. Committing and pushing to a repository that the user names is a new kind of
  write, and the new ADR must record it.
- **ADR 027.** Its `revisit-when` names "a default path into a tree that is neither the one
  it ships in nor the caller's". A ledger in the user's home is such a path, so the new ADR
  must answer it.
- **ADR 041.** The supported harnesses are Claude Code, OpenCode, and Pi. Omnigent is not
  a fourth. It starts one of the others, as "What each harness gives the tool" describes.
- **ADR 042.** The skill may rely on a feature only if its text says how the agent detects
  that the feature is absent and what to do then.
- **ADR 049**, which restates ADR 044. Plugin state sits under the data directory that
  `skills/writing-adrs/sync.sh` works out, which differs by harness. User data sits in a
  directory named for its skill under `${XDG_DATA_HOME:-$HOME/.local/share}/phx` on every
  harness, and the code that keeps it works that home out itself. No skill text names
  either directory.
- **ADR 046.** A published `SKILL.md` holds at most 48,000 bytes. Material that only some
  tasks need moves to a Markdown file beside it, which `SKILL.md` names by path.
- **The 10.0.0 release** reached `develop` on 2026-12-30, and this branch is rebased on
  it. ADR 047 is the format decision, ADR 048 records the ledger, and ADR 049 restates
  ADR 044.
- **ADRs 003, 005, 006, 031, and 036** bind the tool's files, its workspace member, the
  manifest check, and its `pr.yml` job. The plan must read them.
- **ADR 047** records no format version for the ADR corpus. This design differs, for reasons given
  under "Approaches".
- **Cloud sessions**, as tested on 2026-12-30 against `todofixthis/config-claude`:
  - A cloud session can push to a second repository that is attached to it, on any branch
    name and on `main`.
  - A clone that a tool makes at a path of its own choosing can fetch, and can push to
    `main`.
  - A cloud session cannot delete a remote branch.
  - GitHub offers no rulesets on a private repository on a free account, so nothing can
    protect a ledger branch from deletion there.
  - A `.gitignore` that ignores everything by default refuses a plain `git add` of a ledger
    file.

## Approaches

### Where the ledger is stored

| Approach | Trade-off |
|----------|-----------|
| A. A directory committed in each project | Works everywhere and survives cloud containers. It puts one person's corrections in a team's repository, and it under-counts a pattern that crosses projects. |
| B. The per-user data directory | Private, and counts across projects. Nothing in it survives a cloud session. |
| C. A dedicated ledger repository | Counts across projects in cloud sessions. Every consumer must create one. |
| D. A directory that the user configures, with optional Git sync | One code path covers A, B, and a directory in any existing repository. It costs a configuration rule. |

Phoenix chose D, with a private directory in the user's home as the default. Work stays on the default. Personal use points at a
directory in `todofixthis/config-claude`. The tool treats every location as a directory. A
Git location adds a pull before a read and a commit and push after a write.

### How one pattern keeps one key

| Approach | Trade-off |
|----------|-----------|
| Free-text keys | Nothing to maintain. ADR 013 measured the result for tags: with no point of coordination, most terms were used once. |
| A key list derived from past observations | Gives the agent something to reuse. A key has no definition, so the agent matches on a slug alone. |
| A registry that the tool enforces | A key has a definition, and the tool rejects a key that is not registered. It cannot check that the right key was chosen. |

Phoenix chose the registry. Pattern keys differ from tags in one respect that shapes the
design. Most patterns should be seen once, because a true one-off is the normal case. A
count of keys used once therefore cannot show that keys are being duplicated. Duplication
has to be prevented when the key is chosen.

### Whether a record carries a format version

| Approach | Trade-off |
|----------|-----------|
| No version, as ADR 047 decided for ADRs | A retired format is detected by its shape, and a playbook migrates the corpus. |
| A version on every record | The tool reads every version it knows and never migrates a record. |

Phoenix chose a version on every record. Three facts separate the ledger from the ADR
corpus:

- Several plugin versions write one ledger at the same time: two computers, and a cloud
  session with a cached plugin. ADR 047 names "which tool is stale" as a condition for
  revisiting it. For the ledger that condition is normal.
- A record is never rewritten after its session, so a migration of the whole ledger works
  against the design. An older plugin would also keep adding old records afterwards.
- The tool writes every record, so a version costs nothing. An author edits ADR
  frontmatter by hand.

## The design

### The ledger is a directory with two kinds of file

The tool writes every file, as JSON, and nobody edits a file by hand. The tool is Python
that uses only the standard library, so that it runs without a virtual environment.

- **A session record**, one for each reflection run. The file is named by the UTC date and
  an identifier that the tool generates, so two runs never write the same file. The record
  holds the UTC time of the run, to the second. A run may rewrite its own record until it
  ends. No run changes another run's record.
- **A pattern file**, one for each registered pattern, named by its key.
- **An alias file**, one for each merge, named by the key it retires.

The tool never rewrites a pattern file or an alias file after it creates the file.

A reflection that finds nothing still writes a session record with no observations.
Without it, the ledger could not tell a session with no friction from a session that was
never reflected on.

### A session record holds context tags and observations

The context tags are:

- the harness name and the harness version
- the provider and the model identifier, each exactly as the harness reports it
- the model variant or thinking level, where the harness shows it
- whether the session is cloud or local
- the project: the owner and name from the URL of the remote `origin`, or the name of the
  main work tree's directory where the repository has no such remote
- the host name, for a local session
- the harness's session identifier, where it has one
- the `phx` plugin version
- the format version

The tool never normalises a model identifier. One model has many spellings across
providers: Pi's source spells one model as `claude-sonnet-4-5`,
`anthropic/claude-sonnet-4.5`, and `us.anthropic.claude-sonnet-4-5-20250929-v1:0`, among
others. A mapping table would go stale with each model release. Grouping the spellings is
left for a later reader of the ledger.

The host name and the project name identify the user's own machines and work. They are
stored as they are, because the ledger is the user's own and the report groups by them.
A path is stored relative to the repository root or to the home directory, written as
`~`, so that no record holds a user name inside a path.

Where the agent cannot establish a tag, the record holds `unknown`. The agent never
guesses. The tool fills in what it can find without the agent: the date, the host name,
the project, the plugin version, the format version, and whatever the harness sets in the
environment: its name, the session identifier, and on Pi the provider, the model, and the
thinking level. Where the environment gives a tag and the agent supplies the same tag,
the tool keeps the environment's value.

### What each harness gives the tool

Each supported harness sets a session identifier in the environment of a command that the
agent runs, so the tool reads the harness name and the session identifier itself:

| Harness | Session identifier | Model, as the agent is told it | Harness version |
|---------|--------------------|--------------------------------|-----------------|
| Claude Code | `CLAUDE_CODE_SESSION_ID` | In the system prompt | `CLAUDE_CODE_VERSION`, seen in a cloud session only |
| OpenCode | `OPENCODE_SESSION_ID` | Provider ID and model ID, in the system prompt | Not in the environment |
| Pi | `PI_SESSION_ID` | `PI_PROVIDER`, `PI_MODEL`, and `PI_REASONING_LEVEL` in the environment, and in the system prompt without the thinking level | Not in the environment |

The OpenCode and Pi rows come from reading each project's source on 2026-12-30, in
`packages/core/src/tool/plugin/shell.ts` and `packages/core/src/plugin/identity.ts` for
OpenCode, and in `packages/coding-agent/src/core/tools/bash.ts` and
`packages/coding-agent/src/core/system-prompt.ts` for Pi. Neither was run. The plan must
confirm each row in a real session.

Pi gives the thinking level in the environment. OpenCode's system prompt was not found to
state the model variant, so that tag is usually `unknown` there. OpenCode leaves its model
section out of the system prompt when the provider is the Claude agent, because Claude
Code states the model itself. A Pi tool can be configured not to set its variables, and
then the fallbacks in this design apply. Where the environment gives no harness version, the agent supplies it if its harness states one, and otherwise the tag is
`unknown`.

Omnigent is not a harness in this sense. It starts the real `claude` program, or the
Claude Agent SDK, with the user's own Claude Code settings and plugins unless its agent
specification turns host skills off. A session that Omnigent starts is therefore a Claude
Code session to the skill and to the tool. Whether Omnigent passes Claude Code's
environment variables through unchanged was not tested.

Each observation holds:

- a registered pattern key
- the signal type, from the table in the skill's Phase 1
- a one-line summary of the pattern, in general terms
- the instruction that already covers the pattern, where one exists, as a file and a
  heading. An observation with this field is called covered: the rule exists and the
  session broke it.
- its outcome:
  - `recorded`: seen, and nothing was put to the user
  - `asked`: a change was put to the user and not made. Either the user gave no answer
    before the run ended, or the skill handed the change over as text (see "Promotion
    counts sessions")
  - `declined`: a change was put to the user, who refused it
  - `fixed`: a change was made that outlives the session
- for `fixed`, the file that the fix changed, one line that says what changed, and whether
  the fix is user-level or project-level
- the skill or plugin that the observation implicates, with its version where known

### The registry holds one definition for each pattern

A pattern file holds the key, a one-line definition, and one line that says what the
pattern is not. An alias file holds the key it retires and the key that replaces it.

The skill and the tool enforce reuse together:

1. Before the agent records anything, it asks the tool for the registry. The tool lists
   every pattern with its definition, its session count, and the date it was last seen.
2. The agent reuses a key wherever a definition fits. The skill tells it to prefer reuse
   when in doubt. A wrong reuse is visible later, because promotion shows the user the
   observations that were counted together. A wrong new key is never visible.
3. To register a new pattern, the agent gives the tool the key, the definition, the
   "is not" line, and one line that says why no existing pattern fits.
4. The tool rejects an observation whose key is not registered.
5. To merge two patterns, the agent asks the tool to make one an alias of the other. The
   tool writes an alias file and resolves aliases when it counts. No session record and no
   pattern file changes.

Two machines can register the same key, or write aliases that point at each other, before
either syncs:

- When a sync finds that the remote already holds a pattern file with the same key, the
  remote's file wins. The local observations keep the key. The tool reports the key and
  both definitions, so that the user can see whether the two machines meant one pattern.
- When aliases form a cycle, the tool counts every pattern in the cycle as one pattern and
  reports the cycle.

The tool lists the whole registry. Revisit that choice when a registry passes 300
patterns.

### Promotion counts sessions

The tool counts, for each pattern, the sessions that observed it. Two records with the
same harness session identifier count as one session. Where the environment
gives no session identifier, the tool groups records with the same host name and project: a record made
within six hours of the record before it joins that record's session. The grouping can
count two short sessions as one, which delays a promotion. It can count one session twice
only where the session reflects twice more than six hours apart.

The skill's three-stage filter changes in these ways:

- **Stage 1 records instead of dropping.** Every signal becomes an observation, including
  a one-off and a correction that existing instructions already cover.
- **Counts across sessions promote.** A pattern seen in two sessions, the current one
  included, goes to Stage 2. A pattern seen in three goes to Stage 3. The existing
  thresholds for repeats inside one session stay, and the higher stage wins.
- **A refusal quiets a pattern.** After a `declined` observation, the skill puts no
  change for that pattern to the user until three more sessions have seen it. That holds
  for every kind of proposal, a failed rule included. Until then the pattern's
  observations are `recorded`, and the report lists the pattern in one line with the
  refusal's date. When the skill does ask again, it asks: a declined pattern is never
  applied automatically, whatever its count.
- **A pattern that recurs after a fix is a failed rule.** The tool reports a pattern with
  an observation in a later session than a `fixed` one, where the fix applied to that
  later session. A project-level fix applies to later sessions in the same project. A
  user-level fix applies to later sessions with the same harness name and the same cloud
  or local tag, because each harness reads its own instruction files, and a cloud session
  reads different ones from a local session. A second observation inside the session that
  made the fix never counts.
- **A covered observation is a failed rule at once.** The rule exists and the session
  broke it, so no count is needed.
- **A recurrence that the fix did not apply to is reported as "fixed elsewhere".** The
  skill proposes to move or copy the rule to where the later session reads it.

Before the skill treats a pattern as a failed rule, it checks that the recorded file still
holds the fix. A fix made on a branch that has not merged is absent from the next
session's checkout. Where the fix is absent, the skill reports the pattern as "fixed
elsewhere".

For a failed rule, the skill proposes to rewrite the rule, move it, or replace it with a
hook or a tool. It never adds a second rule. A failed rule and a "fixed elsewhere"
pattern both outrank Stage 3: the pattern appears only in its own section of the report,
and the skill asks before it changes anything.

An outcome is `fixed` only where the change outlives the session. In a cloud session a
user-level instruction file is deleted with the container. There the skill gives the user
the text of the change to apply at its source, and the outcome is `asked`.

The report gains four things: the session count beside each item, each newly registered
pattern beside the existing patterns nearest to it, a section for failed rules, and a
section for patterns fixed elsewhere.

No time window limits the count in this version. The report shows the dates, and the user
judges.

### The ledger has one fixed home

The tool keeps its state in `${XDG_DATA_HOME:-$HOME/.local/share}/phx/reflection`, on every
harness. That directory holds the default ledger, the configuration file, and any record whose
push failed.

ADR 044's four rules give Claude Code and OpenCode different directories on one machine,
so a user of both would get two ledgers that never count together. A ledger is also the
user's data, and it should outlive a plugin version, a plugin uninstall, and a change of
harness. ADR 049 therefore restates ADR 044 and supersedes it: plugin state stays under
the four-rule directory, and user data goes under this home. The ledger tool works the
home out itself, in Python, and ignores a relative `XDG_DATA_HOME`. The same path is
spelled in `sync.sh` for OpenCode and Pi, and a test fails when the two differ.

On OpenCode and Pi this home is also the plugin's data directory, so `reflection/` sits
beside `venvs/` and `sessions/`. The maintainer chose that on 2026-12-30 over a separate
root, to have one directory to keep track of. No clean-up or uninstall step may remove a
name it did not create.

Only the tool's entry point works out the location. Every other function takes it as a
required argument, so a test cannot reach the developer's own ledger.

Where neither `XDG_DATA_HOME` nor `HOME` is set, the tool resolves no location.

The skill's text never names the fixed home, as ADR 049 requires of skill text. The tool
prints any path that the agent or the user needs.

### The user configures the location

The tool resolves the location in this order:

1. An environment variable. A cloud environment can set a variable once, and a fresh
   container has no configuration file.
2. The configuration file in the fixed home.
3. The default, a directory in the fixed home.

A location is either a directory, or a Git repository with a branch and a directory inside
it. The branch defaults to the repository's default branch. A consumer whose default
branch requires pull requests names another branch.

### A Git location syncs through a clone made for that sync

The tool never uses a checkout that the user works in. A push from the user's checkout
would also publish any unrelated commit the user had not pushed. It also keeps no clone
between runs, which the maintainer chose on 2026-12-30: a kept clone needs a lock, a
rebase of unpushed commits, and recovery from an interrupted run. A shallow clone of
`todofixthis/config-claude` took 0.7 seconds in a cloud session.

- Each sync makes a shallow clone of the configured branch in a temporary directory, and
  deletes it when the sync ends.
- A read syncs first, then reads the registry and the records from the clone.
- A write adds its files to the clone, commits only the ledger directory with a fixed
  commit message, and pushes.
- When the remote rejects a push, the tool makes a new clone and tries again, up to three
  times. Session records never conflict, because each run writes its own file.
- When `git add` refuses a ledger file because a `.gitignore` ignores it, the tool stops
  and names the ignore rule. It never forces the add.
- A record that still cannot be pushed is written as a file under `pending/` in the fixed
  home, and the tool tells the agent it is not pushed. The next sync on that machine
  pushes every pending file and removes each one the repository then holds. A pending
  file is complete when written and never changes, so two sessions need no lock. In a
  cloud session the skill tells the user that the record will be lost with the container.
- A read counts pending files with the records from the clone.

A cloud session can sync only when the ledger repository is attached to the session. In a
cloud session with no Git location configured, the tool records nothing and says why: the
default directory would be deleted with the container. An older tool that cannot read
some pattern or alias file lists it by key and registers no new pattern.

A pattern is registered by a sync of its own, before any record cites it. A registration
that cannot be pushed fails, so no pending record cites a key the repository lacks. Where
the key is already taken, the tool refuses and shows the definition that holds it. This
replaces "the remote's file wins" elsewhere in this document. The tool also reports when
a revisit condition of ADR 048 arrives: 300 patterns, one pattern in five an alias, or a
sync over ten seconds.
Where the tool cannot make the clone, it has no registry to read, so it records
nothing. The skill reflects as it does today and says why: in a cloud session, that the
repository is not attached, and otherwise that the repository could not be reached.

### An older tool reads what it can

Every file carries an integer format version. The tool reads every version it knows. When
it meets a newer version, it does four things:

- It counts the session records it can read, reports how many it skipped, and says that
  the plugin on this machine is the older side.
- It lists a pattern file it cannot read by its key alone, so that the agent does not
  register a duplicate.
- It still writes its own session record, and it still registers a pattern under a key
  that no file holds.
- It tells the skill to treat every proposal as Stage 2. The skipped records may hold a
  fix or a refusal that the older tool cannot see.

A test holds a fixture ledger at each earlier format version and fails when the current
tool cannot read it, as ADR 047's test does for the ADR corpus. No file is ever migrated,
because no file is rewritten after it is created.

### The skill says what the ledger must not hold

The skill tells the agent to write each summary and definition in general terms: no quote
from the transcript, no secret, no person's name, no client or employer name. The tool
cannot check meaning, so this rule lives in the skill's text only.

### The skill works without the tool

Where the tool cannot run, or no location can be resolved, the skill reflects on the
current session as it does today. It tells the user that nothing was recorded and why.

## Who decided what

Phoenix decided: the ledger comes first; the location is configurable with a private
default; the tool's state has one fixed home on every harness; the work starts after the
10.0.0 release reaches `develop`, which it has; a Git repository is the only remote storage in this version; the ledger for
`todofixthis/config-claude` goes on `main`; a registry nudges reuse; tags carry version
numbers, the `phx` version, and a format version.

Phoenix accepted these proposals in conversation: one tagged ledger instead of separate
cloud and local ledgers; raw model identifiers; an optional variant tag; no snapshot of
all plugins; a version on every record.

The rest is Claude's call and open to correction:

- JSON files and a standard-library tool
- a session record for an empty reflection
- the four outcomes, the covered field, and what a refusal and a covered observation do
  to promotion
- "fixed elsewhere", and the rule that a fix counts only where it outlives the session
- the project name taken from the remote `origin`
- the rule that decides whether a fix applied to a later session
- host name and project name stored as they are, and paths stored relative
- the six-hour rule that groups records into sessions where a harness gives no identifier
- the two-session and three-session thresholds, with no time window
- the 300-pattern revisit size
- the remote's file winning when two machines register one key
- an older tool holding every proposal at Stage 2
- three push attempts, and the behaviour when a push or a clone fails
- the configuration file carrying a format version, and the three things about a ledger
  file that never change: JSON, the version field's name and place, and the layout

## Left to the builder

- The tool's command names, arguments, and output format.
- The JSON field names and the file-name pattern.
- The names and syntax of the environment variable and the configuration file.
- How the tool learns that a session is a cloud session.
- How the report finds the existing patterns nearest to a new one.
- The wording of the skill's changes, tested as `superpowers:writing-skills` describes.
- The workspace member, the tests, and the `pr.yml` checks that ADR 005 and ADR 031
  require for a skill that gains tooling.

## Still to verify

- Each row of the table in "What each harness gives the tool", in a real session on that
  harness. A local Claude Code session was not checked for `CLAUDE_CODE_VERSION`.
- Whether a session that Omnigent starts has `CLAUDE_CODE_SESSION_ID` in the environment
  of a command.
- Whether a command an agent runs can write under `~/.local/share/phx` in a local Claude
  Code or OpenCode session without a sandbox refusal or a permission prompt.
- Whether two fresh sessions, given one fault and a seeded registry, choose the same
  pattern key. ADR 048 names this as the build's test of the registry.

## Records this work owes

- ADR 048 for the ledger and ADR 049 restating ADR 044. Both are written, with the entries
  they add to ADRs 017, 027, and 038.
- The citations of ADR 044 in `skills/writing-adrs/` and `scripts/ci/` move to ADR 049.
- The README says where the user-data home is and that an uninstall leaves it.
- A backlog item for the later work below. It is written, as
  `docs/backlog/let-reflection-see-what-the-context-window-lost.md`.
- A note in `docs/backlog/give-the-plugin-an-init-command.md`, which is written. At user level, the init
  command should offer to set the ledger's location, and it should write that choice
  through the ledger tool so that only one program knows the configuration file's format.
  In a cloud session the choice is an environment variable on the cloud environment, which
  the command cannot set, so there it tells the user what to set. The note links
  `skills/reflection/` so that the item is found from that path.

## Later work

- **Read the transcript after compaction.** A tool extracts candidate signals from the
  session's transcript file, so that a reflection late in a long session still sees its
  early corrections.
- **Report unreflected sessions.** A hook records at session end that a session was not
  reflected on, and the next session start reports the count.
- **Reflect on a schedule.** A scheduled task reflects on the unreflected sessions without
  a prompt from the user.

Each of these writes observations to the ledger this design defines.
