---
status: Accepted
date: 2026-12-30
scope: [README.md, hooks/, scripts/ci/validate_manifests.py, skills/]
summary: "Skill text has one spelling on every harness — `${CLAUDE_SKILL_DIR}` for the skill's own directory, beside a fixed sentence telling an agent that still sees the name to use the directory its harness reported; `plugin:skill` for another skill, beside a fixed sentence for harnesses with bare names; and no per-user directory in any command or text. Plugin state, which the plugin can lose at the cost of a rebuild or one session's memory, sits under the data directory that one resolver in the writing-adrs skill works out. User data, which must outlive the plugin and a change of harness, sits by default in a directory named for its skill under `$XDG_DATA_HOME/phx`, or under `$HOME/.local/share/phx` where that variable is unset or relative, on every harness, and elsewhere only where the user names a place and the ADR for that data admits it; the code that keeps it works that home out itself, and writes nothing where it has neither a home nor a place the user named — never a neutral placeholder, a per-harness copy of a skill, text an adapter rewrites, user data where a harness removes it with the plugin, a clean-up that removes a name it did not create, or code outside `sync.sh` that works out the data directory."
revisit-when: A supported harness stops telling the agent a loaded skill's directory, or Claude Code moves a plugin's data directory away from the path its cache path implies, or OpenCode or Pi stops setting the variable the resolver knows it by, or a second skill keeps user data, or an adapter gains an uninstall step that removes the plugin's data directory, or a user loses user data by clearing the data directory on OpenCode or Pi.
---

# 049: Spell skill text one way for every harness, and keep user data apart from plugin state

## Context

[ADR 044][] gave skill text one spelling on every harness, and settled where a skill's
code keeps per-user state: "A skill's code that needs it resolves the data directory by
those four rules and keeps its state beneath it, in a directory named for the skill."
The four rules give Claude Code its plugin data directory, and give OpenCode and Pi
`${XDG_DATA_HOME:-$HOME/.local/share}/phx`. ADR 044 weighed one directory for every
harness as its Option 7 and rejected it, because "Claude Code's environments move for no
gain there, and it no longer removes them on uninstall".

Every per-user file that ADR 044 had in view could be lost at little cost: a Python
environment, which [`sync.sh`][] rebuilds, and the per-session state that [`hook.py`][]
keeps, whose loss costs one session its memory of what it reported. [ADR 048][] adds a
file of another kind. The `reflection` skill's ledger is a record of the user's own
sessions, and nothing rebuilds it. The maintainer asked on 2026-12-30 that one user have
one ledger on every harness, and uses Claude Code and OpenCode on one machine. Under the
four rules that user would have two ledgers, and Claude Code would remove one of them
with the plugin: `claude plugin uninstall` deletes the data directory unless it is given
`--keep-data`.

The [`writing-adrs`][] skill's rule for this case is that an answer which contradicts a
claim of an older decision supersedes it. The maintainer chose on 2026-12-30 to restate
ADR 044 with the claim narrowed, over a note on ADR 044 that left two decisions in force
disagreeing.

The OpenCode and Pi adapters are decided and not yet in the tree, so on those harnesses
this decision binds code that is still to be written.

## Options

Options 2 and 3 both supersede ADR 044 and both move its code citations. That cost is
shared and does not rank them.

### Option 1: Do nothing

ADR 044 stays in force as written, beside ADR 048.

**Pros:** No further ADR.
**Cons:** One decision says every skill's per-user state sits under the four-rule
directory, and another keeps a ledger outside it.
**Risks:** The next skill with a per-user file follows whichever decision its author
read first.

### Option 2: Restate ADR 044, and tell user data from plugin state (Accepted)

Everything ADR 044 decided stands. One claim narrows. A per-user file is one of two
kinds, told apart by what its loss costs:

- **Plugin state** can be lost at the cost of a rebuild or of one session's memory, and
  should go when the plugin goes: an environment, a marker, per-session hook state, a
  cache. It sits under the data directory the four rules give.
- **User data** must outlive an uninstall, or must be the same file on every harness: a
  record of the user's work, and the setting that says where that record is kept. By
  default it sits under the user-data home, the directory of data rule 3 below, on every
  harness.

**Pros:** Each kind keeps the behaviour it needs. Claude Code's environments stay where
they are, which is what ADR 044 rejected Option 7 to protect.
**Cons:** A skill's author must decide which kind a file is. An uninstall leaves user
data behind. On OpenCode and Pi the user-data home is the data directory, so the two
kinds share one tree there.
**Risks:** A file is put in the wrong kind: a cache that outlives the plugin, or a
record that a harness deletes. Someone clears the shared tree on OpenCode or Pi to
repair an environment, and deletes a record with it.

### Option 3: Move every per-user file to one directory, superseding ADR 044

This is ADR 044's Option 7, taken now.

**Pros:** One rule, and nothing derived from Claude Code's layout.
**Cons:** Claude Code's environments move, and a checkout's key needs the lock that
[ADR 034][] chose not to hash on every event. ADR 044 weighed both.
**Risks:** A regression on the harness most sessions use, for a file kind that did not
need the move.

## Decision

Option 2. Option 1 leaves two decisions in force that disagree. Option 3 reopens a cost
that ADR 044 weighed and that the ledger does not require anyone to pay.

ADR 044's rules carry forward, so this ADR restates each one that binds, and ADR 044
keeps the options and the reasoning behind them.

### Skill text

Every skill that locates its own files writes `${CLAUDE_SKILL_DIR}`. A skill that names
another writes `plugin:skill`. Each carries the matching fixed sentence, word for word,
since a test matches them:

> This skill's directory is `${CLAUDE_SKILL_DIR}`. If that shows a variable's name and
> not a path, your harness has not filled it in: wherever the name appears below, use
> the directory your harness reported for this skill, the one holding this `SKILL.md`.

> A skill named `plugin:skill` here is loaded by that name where skills carry a plugin
> prefix, and by the part after the colon where they do not.

No skill text names the data directory, a state directory, or the user-data home. A test
fails on a `SKILL.md` that uses `${CLAUDE_SKILL_DIR}` without the first sentence, names
a `plugin:skill` without the second, or contains any other `${CLAUDE_…}` name. The
README's pre-commit recipe keeps `${CLAUDE_SKILL_DIR}`. [ADR 003][] stands: the directory
the harness reports is what the first sentence falls back to. The note
`hook.py` injects is not skill text and carries neither sentence: a shim tells `hook.py`
its harness, and the note uses the bare skill name there.

### Plugin state

`sync.sh`, which [`adr.sh`][] and the hooks both run, works out the environment and the
data directory from where it is and what runs it. The environment is:

1. under Claude Code's plugin cache, `venvs/<version>` in the data directory;
2. with `OPENCODE` or `PI_SESSION_ID` set, `venvs/<version>-<checksum>` in the data
   directory, where the version is `plugin.json`'s and the checksum is the first field
   `cksum` prints for `uv.lock`;
3. otherwise the checkout's own, as ADR 034 decided.

The data directory is the first of these that applies:

1. `CLAUDE_PLUGIN_DATA` from the environment, which Claude Code exports to hooks and a
   shim sets;
2. under Claude Code's plugin cache, the directory the cache path implies:
   `…/plugins/cache/<marketplace>/<plugin>/<version>` gives
   `…/plugins/data/<plugin>-<marketplace>`, with every character other than a letter, a
   digit, `_` or `-` replaced by `-`;
3. with `OPENCODE` or `PI_SESSION_ID` set, `$XDG_DATA_HOME/phx` where `XDG_DATA_HOME` is
   an absolute path, and otherwise `$HOME/.local/share/phx`;
4. otherwise none.

- A shim sets its harness's variable, and `CLAUDE_PLUGIN_DATA` to the directory of data
  rule 3, in the environment of each process it starts itself, and never in the
  harness's own, so nothing the agent runs inherits either from the shim. A hook and a
  command on one harness then agree: the hook by data rule 1, the command by rule 3. The
  shim runs `sync.sh` once when a session starts and keeps the python path that prints.
  `sync.sh` prints the data directory on request, which is how a shim learns it. No shim
  spells the path.
- The session-start hook has the real data directory from its environment. `hook.py` asks
  `sync.sh` for the implied one at session start and tells the person of a difference.
  That check is how the second revisit condition is noticed.
- A command run on OpenCode or Pi with neither variable set, from a Git hook say, builds
  the environment inside the installed copy. That limit is known and stands.
- A skill's code that needs plugin state resolves the data directory by the four rules
  and keeps the state beneath it, in a directory named for the skill. `hook.py`'s state
  stays in `sessions/`. Where the rules give none, the code uses the system's temporary
  directory.
- In a Claude Code checkout a hook is given a data directory and a command is not, so
  plugin state that a hook and a command must share is not supported in a checkout.
- The four rules live in `sync.sh` alone until a second skill needs plugin state, which
  moves them to a file both use and never copies them.
- Every run of `sync.sh` under environment rule 2 sets the modification time of that
  environment's marker file. A run that builds or rebuilds one removes each other
  directory in `venvs/` whose marker is more than 30 days old, and leaves a directory
  with no marker alone. Environment rule 1 keeps the pruning `sync.sh` has.

### User data

- **The home is `$XDG_DATA_HOME/phx` where `XDG_DATA_HOME` is an absolute path, and
  otherwise `$HOME/.local/share/phx`.** No harness rule changes it. It is the same for
  two harnesses only where both see the same `HOME` and `XDG_DATA_HOME`.
- **The home is where user data sits by default.** The ADR that decides a kind of user
  data may let the user name another place for it, as ADR 048 does for the ledger. The
  setting that names that place stays under the home.
- **Where neither variable gives a home and the user has named no place, code that keeps
  user data says so and writes nothing.** A record written to the temporary directory
  would look kept and be lost.
- **User data sits in a directory named for its skill, directly under the home.** That
  name is fixed when the skill first ships user data and does not follow a later rename
  of the skill, since nothing rebuilds what a rename would orphan.
- **The home is the data directory on OpenCode and Pi, so names under it are shared.**
  `venvs/` and `sessions/` are plugin state. A skill that keeps both kinds of file keeps
  them under different names inside its own directory. The maintainer chose this on
  2026-12-30 over a separate root for user data, to have one directory to keep track of,
  and accepted that moving the home later means moving records.
- **No clean-up, pruning or uninstall step removes a name it did not create.** That is
  what keeps a record safe in a tree it shares with plugin state.
- **A skill's code may create and change its own files in its directory under the
  home**, as it may under the data directory. [ADR 038][] governs text that a tool leaves
  in a consumer's files, and does not reach either directory.
- **The code that keeps user data works the home out itself.** One skill keeps user data
  today, so its tool holds the rule. A file shared with `sync.sh` was weighed and
  rejected on 2026-12-30: a Python tool would start a shell and reach into another
  skill's directory for a rule of three lines, and a skill installed without its
  neighbour would find no home. The same path is therefore spelled in `sync.sh`, for data
  rule 3, and in that tool. A test fails when the two differ, a relative `XDG_DATA_HOME`
  included. That tool never asks `sync.sh` for the data directory, which on Claude Code
  is not the home.

## Consequences

- ADR 044 is `Superseded` by this ADR and stays the record of the options weighed.
- Code and document citations of ADR 044 move to this ADR in one change, on the branch
  that builds the ledger. They sit in [`skills/writing-adrs/`][], in [`validate_manifests.py`][], in ADRs
  034, [042][ADR 042], [045][ADR 045] and 046, and in [one backlog item][neutral]. The
  changelog's entry stays as released. A citation left pointing at ADR 044 still resolves
  through its `superseded-by`.
- An uninstall leaves the user-data home in place. The README says where it is, that
  removing it is the user's to do, and that on OpenCode and Pi clearing the whole
  directory to repair an environment deletes user data: `venvs/` is the part to clear.
- The [backlog item that lands the adapters][adapters] adds each shim to this ADR's
  `scope`, since a shim is where a per-user path would be written by hand.
- **Note, 2026-12-30, carried from ADR 044:** OpenCode reports the directory after the
  skill's text, and versions before 2.6.4 cut that line off `writing-adrs`, which was too
  long. [ADR 046][] limits a published `SKILL.md` so the line arrives. That closes one way
  the first revisit condition could come about; the condition itself is still live.
- ADR 048 keeps the ledger's configuration file and any record it could not push, and
  the ledger itself unless the user names another place, under `reflection/` in the
  user-data home.

[adapters]: ../backlog/land-the-harness-adapters-under-the-decisions-that-bind-them.md
[ADR 003]: 003-locate-skill-assets-relative-to-skill-directory.md
[ADR 034]: 034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md
[ADR 038]: 038-let-a-shipped-tool-write-what-it-owns-or-reverses.md
[ADR 042]: 042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 044]: 044-spell-skill-text-one-way-for-every-harness.md
[ADR 045]: 045-release-x-y-z-from-main-and-pre-releases-only-from-an-opt-in-tag.md
[ADR 046]: 046-keep-a-published-skill-md-short-enough-to-arrive-whole.md
[ADR 048]: 048-keep-reflection-s-cross-session-evidence-in-a-ledger-the-user-owns.md
[`adr.sh`]: ../../skills/writing-adrs/adr.sh
[`hook.py`]: ../../skills/writing-adrs/hook.py
[neutral]: ../backlog/write-skill-text-that-reads-the-same-on-every-harness.md
[`skills/writing-adrs/`]: ../../skills/writing-adrs/
[`sync.sh`]: ../../skills/writing-adrs/sync.sh
[`validate_manifests.py`]: ../../scripts/ci/validate_manifests.py
[`writing-adrs`]: ../../skills/writing-adrs/SKILL.md
