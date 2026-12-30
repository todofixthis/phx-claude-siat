---
status: Superseded
date: 2026-12-08
scope: [README.md, hooks/, skills/]
summary: Skill text has one spelling on every harness — `${CLAUDE_SKILL_DIR}` for the skill's own directory, beside a fixed sentence telling an agent that still sees the name to use the directory its harness reported; `plugin:skill` for another skill, beside a fixed sentence for harnesses with bare names; and no data directory in any command or text, because one resolver in the writing-adrs launcher works it out and any skill's code needing per-user state uses that resolver — never a neutral placeholder, a per-harness copy of a skill, or text an adapter rewrites.
revisit-when: A supported harness stops telling the agent a loaded skill's directory, or Claude Code moves a plugin's data directory away from the path its cache path implies, or OpenCode or Pi stops setting the variable the resolver knows it by.
superseded-by: 49
---

# 044: Spell skill text one way for every harness

## Context

Claude Code rewrites three things in a skill's text before the agent reads it, or
resolves them when the agent acts. [ADR 042][] left all three to this decision, and holds
every new use of per-user state until it is made.

- **`${CLAUDE_SKILL_DIR}`** becomes the skill's directory. `writing-adrs` and
  `nz-english` build every command from it ([ADR 022][]), and the README's pre-commit
  recipe for `nz-english` uses it. `creative-commits` predates it and asks the agent to
  substitute "the base directory reported when this skill loaded" ([ADR 003][]).
- **`${CLAUDE_PLUGIN_DATA}`** becomes the plugin's data directory. Every `writing-adrs`
  command passes it to the launcher, [`adr.sh`][], so that the skill's commands and the
  hooks run the one environment ([ADR 034][]). Claude Code does not export it to the
  commands an agent runs, so the substituted text is the launcher's only source for it.
- **`plugin:skill` names**, such as `phx:nz-english`, name a skill to the Skill tool.
  Five `SKILL.md` files and the note [`hook.py`][] injects use them.

OpenCode and Pi ([ADR 041][]) do none of this. A shell there expands either variable to
nothing, so `sh "${CLAUDE_SKILL_DIR}/adr.sh"` runs `/adr.sh` and fails, and a skill is
loaded by its bare name. Both do tell the agent where a loaded skill lives, read from
source at OpenCode `053b2429` and Pi `33a7ca1`: OpenCode's skill tool returns "Base
directory for this skill:", the phrase Claude Code uses, and Pi lists each skill's
`SKILL.md` path with the instruction to resolve relative paths against its parent.

An adapter could rewrite the text, but not by one route. OpenCode registers a skill's
content through its plugin API. Pi reads `SKILL.md` from the package itself: a shim would
patch the result of the read for a skill the agent loads, and transform the input for a
skill invoked as `/skill:name`, which Pi expands with no tool call.

The data directory has a second reader. On OpenCode and Pi, ADR 042 has the shim keep the
environment in a per-user directory keyed by the plugin's version and `uv.lock`, and
names no path. A command the agent runs passes through no shim, so the launcher has to
arrive at the same directory with nothing handed to it. Both harnesses mark the commands
an agent runs: OpenCode sets `OPENCODE`, and Pi sets `PI_SESSION_ID`.

## Options

The three questions are independent, so each has its own options. Option 1 answers all
three.

### Option 1: Do nothing

**Pros:** No change to text that works in Claude Code.
**Cons:** No `writing-adrs` or `nz-english` command runs on OpenCode or Pi, so ADR 042's
steps for a session without hooks cannot be followed.
**Risks:** An agent guesses a path, and copies of a skill sit at several guessable ones.

### Option 2: Keep `${CLAUDE_SKILL_DIR}`, and say what it stands for (Accepted)

Every skill that locates its own files writes `${CLAUDE_SKILL_DIR}`, and carries one
fixed sentence: the directory is `${CLAUDE_SKILL_DIR}`, and an agent that sees a variable
name there uses the base directory its harness reported for the skill.

**Pros:** Claude Code keeps exact substitution, the stronger guarantee ADR 003 wanted.
One spelling, which a test can require.
**Cons:** On OpenCode and Pi the agent substitutes a path it was told, ADR 003's weaker
guarantee. The name of a Claude Code variable stays in text other harnesses read.
**Risks:** An agent runs a command without substituting. The shell then expands the name
to nothing and the command fails on a path under `/`, loudly.

### Option 3: A neutral placeholder the agent always fills

Every skill writes a placeholder, as `creative-commits` does with
`<this skill's directory>`, on every harness.

**Pros:** No harness's name in the text.
**Cons:** Claude Code loses exact substitution for the two skills that have it.
**Risks:** ADR 003's risk returns on the harness most sessions use: a small-model
subagent substitutes a wrong but real directory.

### Option 4: Each adapter rewrites the text

**Pros:** Exact substitution everywhere.
**Cons:** Three routes to keep working, two of them on Pi, each a patch to text in
flight that ADR 042's shims otherwise never make.
**Risks:** A skill reads correctly by one route and not by another on the same harness,
and nothing in the text says which the agent got.

### Option 5: Keep passing `${CLAUDE_PLUGIN_DATA}`, and treat an empty value as "work it out"

**Pros:** Claude Code is untouched.
**Cons:** A second Claude Code variable in text other harnesses read, and a command
whose meaning rests on a variable being unset. Under `set -u`, or a shell with another
syntax, it fails.
**Risks:** An agent on another harness fills the variable in with a guess.

### Option 6: No command names the data directory; one resolver works it out (Accepted)

[`sync.sh`][], which `adr.sh` and the hooks both run, decides both things from where it
is and what runs it. The environment is:

1. under Claude Code's plugin cache, `venvs/<version>` in the data directory, as today;
2. with `OPENCODE` or `PI_SESSION_ID` set, `venvs/<version>-<checksum>` in the data
   directory, which is ADR 042's per-user environment: the version is `plugin.json`'s,
   and the checksum is the first field `cksum` prints for `uv.lock`;
3. otherwise the checkout's own, as ADR 034 decided.

The data directory is the first of these that applies:

1. `CLAUDE_PLUGIN_DATA` from the environment, which Claude Code exports to hooks and a
   shim sets;
2. under Claude Code's plugin cache, the directory the cache path implies:
   `…/plugins/cache/<marketplace>/<plugin>/<version>` gives
   `…/plugins/data/<plugin>-<marketplace>`, with every character other than a letter, a
   digit, `_` or `-` replaced by `-`, as Claude Code documents;
3. with `OPENCODE` or `PI_SESSION_ID` set, the per-user directory
   `${XDG_DATA_HOME:-$HOME/.local/share}/phx`;
4. otherwise none.

A shim sets its harness's variable, and `CLAUDE_PLUGIN_DATA` to the per-user directory,
in the environment of each process it starts itself, and never in the harness's own, so
nothing the agent runs inherits either from the shim. A hook and a command on one
harness then agree: the hook by data rule 1, the command by rule 3. The shim runs
`sync.sh` once when a session starts and keeps the python path that prints, so no event
pays for the checksum.

OpenCode and Pi share the per-user directory, so a sync never removes an environment
for having another key. Every run of `sync.sh` under environment rule 2, a reuse
included, sets the modification time of that environment's marker file, and a run that
builds or rebuilds one removes each other directory in `venvs/` whose marker is more
than 30 days old. A directory with no marker is left alone, since another session may
be building it, and a rebuild removes its own marker first, as a checkout's does.
Environment rule 1 keeps the pruning `sync.sh` has. `sync.sh` prints the data directory
on request, which is how a shim learns it.

**Pros:** No variable in the text. Claude Code's environments stay where they are, and
the hook gate in `hooks.json` is unchanged.
**Cons:** The implied directory rests on two layouts Claude Code documents but does not
promise. Pi documents `PI_SESSION_ID`; OpenCode sets `OPENCODE` without documenting it.
A command run on Pi or OpenCode with neither set, from a git hook say, builds the
environment inside the installed copy, where Pi removes it on the next update.
**Risks:** Claude Code moves the data directory, and the commands build a second
environment beside the hooks'. The session-start hook has the real directory from the
environment, so `hook.py` asks `sync.sh` for the implied one at session start and tells
the person of a difference, as it reports its own failures. A harness started from inside
another's shell inherits its marker: a Claude Code checkout session started from Pi's
shell then looks for the environment in two places, and its hooks stay off.

### Option 7: One per-user directory on every harness, Claude Code included

**Pros:** One rule, and nothing derived from Claude Code's layout.
**Cons:** Claude Code's environments move for no gain there, and it no longer removes
them on uninstall. A checkout's key needs the lock, which the hook gate would hash on
every event; [ADR 034][] chose not to.
**Risks:** A regression on the harness most sessions use, to simplify the two newest.

### Option 8: Keep `plugin:skill` names, and say how they read elsewhere (Accepted)

A skill that names another writes `plugin:skill`, and carries one fixed sentence: where
skills carry no plugin prefix, load the skill by the name after the colon.

**Pros:** Claude Code's Skill tool needs the prefix, and the name still says which plugin
a skill comes from. One spelling.
**Cons:** One more sentence in each skill that names another.
**Risks:** A bare name matches another plugin's skill. [ADR 043][]'s suffix removes the
two collisions known today.

### Option 9: Bare skill names everywhere

**Pros:** Nothing to explain on OpenCode or Pi.
**Cons:** In Claude Code a bare name does not say which plugin's skill is meant.
**Risks:** The wrong plugin's skill loads in Claude Code, with no warning.

## Decision

Take Options 2, 6 and 8. Each keeps Claude Code exactly as it is and adds only what the
other harnesses lack, which is the order of risk the plugin's users are in.

Option 3 would trade a guarantee Claude Code gives today for uniform text. Option 4 buys
exact substitution with three patches to text in flight, where a sentence does the job
visibly. Option 5 leaves a command that works by accident. Option 7 is the tidier design,
and moves what works in Claude Code to get it. Option 9 loses the plugin from
the name where the name is resolved by it.

The two fixed sentences, word for word, since a test matches them:

> This skill's directory is `${CLAUDE_SKILL_DIR}`. If that shows a variable's name and
> not a path, your harness has not filled it in: wherever the name appears below, use
> the directory your harness reported for this skill, the one holding this `SKILL.md`.

> A skill named `plugin:skill` here is loaded by that name where skills carry a plugin
> prefix, and by the part after the colon where they do not.

The first reads correctly once Claude Code has substituted the path into it.

`creative-commits` moves to `${CLAUDE_SKILL_DIR}`, so one spelling holds across the
plugin and its small-model subagent gets a substituted path.

Per-user state, which ADR 042 held, follows Option 6. A skill's code that needs it
resolves the data directory by those four rules and keeps its state beneath it, in a
directory named for the skill; `hook.py`'s state stays where it is. Where they give
none, it uses the system's temporary directory, as `hook.py` does. In a Claude Code
checkout a hook is given a data directory and a command is not, so state that a hook
and a command must share is not supported in a checkout. The rules live in `sync.sh` alone until
a second skill needs them, which moves them to a file both use and never copies them. No
skill text names a state directory.

The note `hook.py` injects names `phx:writing-adrs`. It is not skill text and carries
neither sentence: a shim tells `hook.py` its harness, and the note uses the bare name
there.

## Consequences

- `adr.sh` and `sync.sh` lose their `DATA_DIR` argument. The session-start hook reads the
  directory from its environment, where it is also the check on the implied one. Every `writing-adrs`
  command in `SKILL.md` shortens to `sh "${CLAUDE_SKILL_DIR}/adr.sh" <command>`.
- ADR 034 carries a note: the skill no longer passes the data directory to its launcher.
  ADR 042 carries one too: its hold is discharged here, its per-user directory is the
  one named here, and `sync.sh` works out the key and prunes by age.
- A test fails on a `SKILL.md` that uses `${CLAUDE_SKILL_DIR}` without the first
  sentence, names a `plugin:skill` without the second, or contains any other
  `${CLAUDE_…}` name.
- The README's pre-commit recipe keeps `${CLAUDE_SKILL_DIR}`, and its instruction to have
  the skill loaded covers every harness: the agent writes the path it was told.
- **Note, 2026-12-30:** OpenCode reports the directory after the skill's text, and versions
  before 2.6.4 cut that line off `writing-adrs`, which was too long. [ADR 046][] limits a
  published `SKILL.md` so the line arrives. That closes one way the first revisit condition
  could come about; the condition itself is still live.
- ADR 003 stands. Its mechanism, the base directory the harness reports, is what the
  first sentence falls back to.
- The same pass gives the skills that dispatch a subagent or name a built-in tool the
  steps ADR 042's first condition asks for, and renames the two skills ADR 043 names.
  The [backlog item][neutral] holding this work is deleted on the branch that finishes
  it.

[ADR 003]: 003-locate-skill-assets-relative-to-skill-directory.md
[ADR 022]: 022-ship-the-adr-tooling-and-hooks-with-the-skill.md
[ADR 034]: 034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md
[ADR 041]: 041-hand-write-the-harness-adapters-and-validate-them.md
[ADR 042]: 042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 043]: 043-extend-another-plugin-s-skill-without-requiring-it.md
[ADR 046]: 046-keep-a-published-skill-md-short-enough-to-arrive-whole.md
[`adr.sh`]: ../../skills/writing-adrs/adr.sh
[`hook.py`]: ../../skills/writing-adrs/hook.py
[neutral]: ../backlog/write-skill-text-that-reads-the-same-on-every-harness.md
[`sync.sh`]: ../../skills/writing-adrs/sync.sh
