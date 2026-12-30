---
status: Accepted
date: 2026-12-30
scope: [skills/reflection/]
summary: The reflection skill counts a pattern across sessions from a ledger of JSON files that only its standard-library tool writes and never rewrites, each file carrying a format version, kept in a directory the user names or else under the user-data home, counted by session and not by observation, and synced to a Git repository only through a clone the tool makes for that one sync and then deletes; never a record written in a cloud session that has no Git location, a Git command that changes a checkout the user works in, a clone kept between runs, a migration of ledger files, a pattern key the registry does not hold, or a change applied automatically after the user declined it.
revisit-when: A consumer needs ledger storage that is neither a directory nor a Git repository; a pattern registry passes 300 patterns, or more than one pattern in five has been merged into another; a ledger file has to change after it is created, as when a secret, a transcript quote or another person's name is found in a pushed ledger; the ledger's directory layout or the place of its version field has to change; a sync takes more than ten seconds, or a user reports reflections lost for want of a network; or another shipped tool needs to commit or push.
---

# 048: Keep reflection's cross-session evidence in a ledger the user owns

## Context

[`reflection`][] reads one source of evidence, the live context window. The maintainer's
request of 2026-12-29 named what that costs: the skill "overlooks problems that only occur
once or twice per session but reliably occur in most/every session". The skill's Stage 1
filter drops such a fault in every session as a one-off correction.

The maintainer set four conditions for a fix, on 2026-12-29 and 2026-12-30:

- It ships in the plugin, for every consumer.
- It works in a cloud session, where the container and everything in it are deleted
  afterwards. Most of the maintainer's personal sessions are cloud sessions.
- It is not committed to a team's repository by default. At the maintainer's work, a
  record of one person's corrections in a shared repository would be unwelcome.
- One user gets one count, across Claude Code and OpenCode on one machine and across
  machines.

Three earlier decisions bear on a store that outlives a session:

- [ADR 049][] puts user data in a directory named for its skill under one user-data home,
  and has the code that keeps it work that home out.
- [ADR 038][] lets a shipped tool write what it wholly owns, and lists the kinds. It
  covers neither a file the tool creates in a directory the user names nor a commit or a
  push. Its Decision records what state kept between runs cost the mutation tool: locks
  and recovery flags, where "most faults that reviews found were in that machinery".
- [ADR 047][] records no format version in the ADR corpus, detects a retired format by
  its shape, and migrates by a playbook. Its `revisit-when` names the case where an older
  tool meets a corpus that a newer one wrote.

Three observations from a cloud session on 2026-12-30 set what a Git store can rely on.
All were made against a private repository attached to the session beside the one it was
started for.

- A clone that a tool makes at a path of its own can fetch, and can push both to a new
  branch and to the default branch.
- A shallow clone of that repository took 0.7 seconds.
- A `.gitignore` that ignores everything by default refuses a plain `git add` of a new
  file.

Each supported harness gives a command the agent runs a session identifier in its
environment: `CLAUDE_CODE_SESSION_ID`, `OPENCODE_SESSION_ID` and `PI_SESSION_ID`. The
first was seen in that cloud session, and the other two were read in each harness's
source on 2026-12-30.

The OpenCode and Pi adapters are decided and not yet in the tree, so the fourth condition
cannot be exercised by the shipped plugin until they land.

[ADR 013][] measured what an uncoordinated vocabulary does: of 70 tags, 45 were used once.
A pattern key has the same weakness, with one difference. Most patterns should be seen
once, because a true one-off is the normal case, so a count of keys used once cannot show
that keys are being duplicated.

## Options

Options 2 to 5 each add a tool beside the skill, a store format, and changes to the
skill's filter. That cost is shared and ranks none of them. The options differ in where a
ledger may live.

### Option 1: Do nothing

The skill keeps reading the context window alone.

**Pros:** Nothing to build, store, or configure.
**Cons:** A fault seen once in each session is dropped in every session.
**Risks:** The user keeps making the same correction and concludes that the skill does
not learn.

### Option 2: Any directory the user names, a Git repository included, with a private default (Accepted)

The ledger is a directory of files. The user may name a plain directory, or a directory
on a branch of a Git repository. Where the user names nothing, the ledger sits under the
user-data home.

**Pros:** A consumer who configures nothing gets a private ledger that counts across
harnesses on one machine.
**Cons:** A cloud session has no ledger at the default, and reaches a Git ledger only
when that repository is attached to it. The tool must drive
Git.
**Risks:** A push fails in a cloud session and the session's records are deleted with
the container.

### Option 3: Only a directory committed in each project

**Pros:** Works on every harness and survives a cloud container, with no configuration.
**Cons:** Puts one person's corrections in a shared repository. A pattern that crosses
projects is counted once in each.
**Risks:** Records on a branch that never merges are lost.

### Option 4: Only the per-harness directory that holds plugin state

**Pros:** No Git handling, and no user-data home.
**Cons:** Two harnesses on one machine keep two ledgers. Nothing in it survives a cloud
session, and no setting makes it survive.
**Risks:** Claude Code removes the ledger when the plugin is uninstalled.

### Option 5: Only a repository that holds the ledger and nothing else

**Pros:** Counts across projects, machines, and cloud sessions.
**Cons:** A consumer must create a repository before the skill counts anything, and work
that must stay off a hosting service has no ledger.
**Risks:** Most consumers never set it up, and the skill behaves as in Option 1.

## Decision

Option 2. Option 3 fails the third condition. Option 4 fails the second and the fourth.
Option 5 meets all four only for a consumer who has created a repository, and the first
condition is every consumer. Option 2 gives a consumer who configures nothing a private
count, and gives one who names a repository what Option 5 would.

The maintainer chose the private default, and chose Git as the only remote store for now.

Option 2 does not make a cloud session work by default. A cloud consumer names a Git
location in an environment variable of the cloud environment and attaches that repository
to the session. Without both, the skill reflects on the current session alone and says
that nothing was recorded.

These questions sit under the choice.

- **How the tool finds the ledger.** It reads an environment variable first, then a
  configuration file under the user-data home, then falls back to a directory there. The
  variable comes first because a fresh container has no file. No program but the ledger
  tool reads or writes the configuration file. It carries a format version as a ledger
  file does, and a tool that meets a newer one stops and says that it is the older side.
- **What a cloud session with no Git location does.** The tool records nothing and says
  why. The default directory exists in a cloud container, and a record written there
  would look kept and be deleted with the container. The tool learns that a session is a
  cloud session from the harness's environment, which on Claude Code is
  `CLAUDE_CODE_REMOTE`.
- **What the tool may do with Git.** It works only in a clone it made itself. There it
  commits the ledger directory alone, with a fixed message, and pushes to the branch the
  user named, or to the repository's default branch where none is named. A Git location
  is always a repository the tool clones, never a checkout on disk. In the checkout the
  session runs in, the tool runs only commands that read, to learn the project's name. A push
  from the user's checkout would publish any unrelated commit the user had not pushed.
  Where `git add` refuses a ledger file because a `.gitignore` ignores it, the tool stops
  and names the rule, and never forces the add.
- **Whether the clone is kept between runs.** It is not. Each sync makes a shallow clone
  in a temporary directory and deletes it afterwards. A clone kept on each machine would
  let the tool read the ledger offline, and would need a lock against two sessions, a
  rebase of commits that were never pushed, and recovery from an interrupted run, which
  is the machinery ADR 038 removed from the mutation tool. A cloud session makes a new
  clone every time whatever is decided, so the tool must work from one, and the measured
  cost is under a second. The maintainer chose this on 2026-12-30.
- **What a failed sync leaves.** Where the clone cannot be made, the agent has no
  registry to choose a key from, so the tool records nothing and says so. A push that is
  rejected is retried from a new clone, three times at most. A reflection that
  registers no pattern therefore makes one clone to read and one to write its record, and
  up to two more. Each pattern it registers adds a sync, with the same retries. A record that still
  cannot be pushed is kept as a file under `reflection/` in the user-data home, and the next sync pushes
  it. In a cloud session there is no next sync, so the tool says the record is lost. Such
  a file is complete when written and never changes, so two sessions need no lock: a
  second push of the same file changes nothing. A count includes the files still held.
- **What happens when two machines register one key.** A pattern is registered by a sync
  of its own, before any record cites it, and a registration that cannot be pushed fails.
  So no held file ever cites a key the repository lacks. In a plain directory the tool
  creates the pattern's file only where none has that name. Where the key is already taken,
  the tool refuses, shows the definition that holds it, and the agent reuses that pattern
  or registers another key. Aliases that point at each other count as one pattern.
- **Which writes this admits.** ADR 049 lets the tool write under the user-data home.
  ADR 038's kinds do not include a ledger file anywhere else, and a directory the user
  names may be inside a consumer's work tree. This decision adds one kind for this tool:
  a file the tool creates and wholly owns, in a directory the user named. It also admits
  the commit and the push above, for this tool alone. Another tool that needs to write
  such files, to commit, or to push records that in its own ADR.
- **Whether a file carries a format version.** Every file does, and this differs from
  ADR 047 on purpose. Several plugin versions write one ledger at once: two machines, and
  a cloud session with a cached plugin. For the ADR corpus that is the exception ADR 047
  watches for. For the ledger it is the normal state. The tool writes every ledger file,
  so a version costs an author nothing, where ADR frontmatter is edited by hand. The
  version rises with any change that an older tool would misread. A field that an older
  tool can ignore does not raise it. Three things never change, because every reader
  depends on them before it knows a file's version: each file is JSON, the version is an
  integer under one fixed name at the top of the file, and each kind of file keeps its
  place in the ledger directory.
- **Whether a file is ever rewritten.** No file changes after the run that created it. A
  merge of two patterns is a new alias file. A migration would work against that, and an
  older plugin would keep adding old files afterwards. So the tool reads every version
  ever released, a pre-release included, and migrates nothing. A reader for an old
  version is never removed.
  The tool grows by one reader for each version, for good. A test holds a fixture ledger
  at each earlier version and fails when the current tool cannot read it.
- **What an older tool does with a newer file.** It counts the files it can read and
  says that it is the older side. A file it cannot read may hold a fix or a refusal, so
  the skill then puts every change to the user and applies none automatically. Where the
  unreadable file is a pattern or an alias, the tool still lists its key, which is the
  file's name, and registers no new pattern until it can read the whole registry. A
  definition it cannot read is one the agent cannot rule out.
- **What the count is of.** Sessions, never observations: a fault repeated ten times in
  one session counts once. Records that carry one harness session identifier are one
  session. Records without one are one session where they share a host and a project
  and each falls within six hours of the one before it. A change for a pattern seen in
  two sessions, the current one included, is put to the user, and one for a pattern seen
  in three is applied automatically.
- **Whether a key is chosen when an observation is written or when it is counted.** When
  it is written. Storing free text and clustering it at each count needs a model for
  every count and can give two answers for one ledger, where a key gives the tool a count
  it can derive alone. The maintainer chose a registry on 2026-12-30. The cost is that
  the count depends on a later agent choosing the key an earlier one registered, and no
  observation yet shows how reliably agents do. The build tests it: two fresh sessions,
  given one fault and a seeded registry, must choose the same key. A failure that
  rewording the skill does not cure reopens this question.
- **How one pattern keeps one key.** A registry holds a definition for each key, and the
  tool rejects an observation whose key the registry does not hold. The agent reads the
  whole registry before it records, and must say why no pattern fits before it registers
  one. The tool cannot check that the right key was chosen. The skill tells the agent to
  prefer reuse, because a wrong reuse shows when the user sees which observations were
  counted together, and a wrong new key never shows. Reading the whole registry stops
  being cheap as it grows, and 300 patterns is a guess at where.
- **What the tool is written in.** Python with the standard library alone, run by
  `python3` as [`scan.py`][] is. [ADR 034][]'s environment exists for a dependency that
  this tool does not have. Only the tool's entry point works out where the ledger is.
  Every other function takes the location as an argument it requires, so a test that
  leaves it out fails and cannot reach the developer's own ledger.

The ledger also fixes two things the skill must not do, which its text carries. A
refusal is recorded, and the skill never applies automatically a change the user
declined. A pattern seen again after its fix is reported as a rule that failed, and the
skill rewrites, moves or replaces that rule and never adds a second one beside it.

## Consequences

- `reflection` gains a tool, tests, and a workspace member, which [`pr.yml`][] checks as
  [ADR 005][] requires. A test fails when the skill's text and the tool drift apart, as
  [ADR 017][] requires. ADR 017 and [ADR 027][] each carry a finding under
  `## Revisit watch`, and ADR 038 carries one for the kinds this decision adds.
  [ADR 031][]'s `scope` and summary gain the skill on the branch that builds the tool.
- A ledger has no redaction path and no limit on its size. A secret that reaches a pushed
  ledger is removed by rewriting that repository's history by hand. The defence is
  the skill's text, which tells the agent to keep transcript quotes, secrets, and other
  people's names out of a record. The tool cannot check that. A ledger does hold the
  user's own host names and project names as they are.
- The tool reports when the registry passes 300 patterns, when more than one pattern in
  five is an alias, and when a sync takes more than ten seconds, since nobody would
  otherwise notice a revisit condition arrive.
- The skill's text never names the user-data home. The tool prints any path that the
  agent or the user needs.
- Where the tool cannot run or finds no location, the skill reflects on the current
  session alone and says that nothing was recorded.
- Reading a transcript after compaction, reporting sessions that were never reflected on,
  and reflecting on a schedule are separate work. [One backlog item][later] holds all
  three, and each writes to this ledger through the tool. The [init command's backlog item][init] gains
  the ledger's location as a user-level setting.

[ADR 005]: 005-mirror-declared-tooling-as-pr-checks.md
[ADR 013]: 013-scope-adrs-by-the-paths-they-bind.md
[ADR 017]: 017-move-a-skills-deterministic-steps-into-shipped-code.md
[ADR 027]: 027-anchor-a-script-to-the-tree-it-acts-on.md
[ADR 031]: 031-adopt-a-uv-workspace-at-the-repository-root.md
[ADR 034]: 034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md
[ADR 038]: 038-let-a-shipped-tool-write-what-it-owns-or-reverses.md
[ADR 047]: 047-detect-a-retired-adr-format-by-its-shape-and-ship-a-playbook-for-each-break.md
[ADR 049]: 049-spell-skill-text-one-way-for-every-harness-and-keep-user-data-apart-from-plugin-state.md
[init]: ../backlog/give-the-plugin-an-init-command.md
[later]: ../backlog/let-reflection-see-what-the-context-window-lost.md
[`pr.yml`]: ../../.github/workflows/pr.yml
[`reflection`]: ../../skills/reflection/SKILL.md
[`scan.py`]: ../../skills/nz-english/scan.py
