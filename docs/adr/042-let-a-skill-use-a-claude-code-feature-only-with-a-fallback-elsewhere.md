---
status: Accepted
date: 2026-12-07
scope: [hooks/, skills/]
summary: A skill that uses a feature provided only by Claude Code must say in its text how the agent tells the feature is absent and what to do then, never stating an effect unconditionally. If the feature is code run by the harness, such as a hook, its logic also exists once and OpenCode and Pi reach it through a thin shim in the adapter, never a second implementation; an instruction such as dispatching a subagent needs the fallback alone. How text reads where `${CLAUDE_…}` variables are not substituted or plugin-prefixed skill names are not resolved is not decided here; until it is, skills do not add a use of per-user state. The `writing-adrs` hooks are the first use, with each shim piping its native event to the one `hook.py`.
revisit-when: A skill needs a Claude Code feature for which no fallback an agent can follow exists on a supported harness, or a supported harness runs Claude Code hooks natively, or the ADR tool is ported to a runtime the harnesses embed, or the hooks' cost on a supported harness exceeds the turn budget ADR 034 sets.
---

# 042: Let a skill use a Claude Code feature only with a fallback elsewhere

## Context

The skills were written for Claude Code, and depend on things provided only by Claude
Code:

- code run by the harness: the session hooks needed by `writing-adrs`;
- instructions only Claude Code can carry out as written: `writing-adrs`, `writing-plans`
  and `writing-release-notes` dispatch subagents, and `reflection` refers to the
  `AskUserQuestion` tool;
- text Claude Code rewrites before the agent reads it: `${CLAUDE_SKILL_DIR}`, by which
  [ADR 003][] has a skill locate its files, `${CLAUDE_PLUGIN_DATA}` in `writing-adrs`,
  and skill names prefixed with a plugin, such as `phx:nz-english`.

[ADR 041][] adds OpenCode and Pi. Each offers some of these in another form and lacks
others: Pi, for one, has no built-in subagents. Nothing so far says what a skill
owes a harness that lacks what it uses, and each new skill would otherwise answer that
question for itself. The hooks are the hardest case and the one in hand, so the rest of
this Context is about the hooks.

The `writing-adrs` skill depends on session hooks for four things:

- building the tool's environment and telling the agent to read the index, at session
  start ([ADR 034][]);
- injecting the decisions binding a path the first time a session touches it
  ([ADR 025][]);
- regenerating the index after an ADR is edited;
- reporting a corpus finding when it appears and again when the agent stops
  ([ADR 026][]).

[`hooks.json`][] declares those hooks in Claude Code's format, on six events. Each command
is a shell gate followed by one script, [`hook.py`][]. The gate exits unless the
repository has a managed `docs/adr/INDEX.md`, so a session elsewhere never starts Python.
Every command but the session-start one, which builds the environment, also exits if an
environment is not synced. The script reads one JSON event on stdin. Beyond the event's
name, the session and agent ids, the working directory, and the tool call, it reads the
session-start `source`, which tells a compaction or a clear from a startup, the batch of
calls after a tool batch, and whether a stop is already being handled. It keeps its state
under `CLAUDE_PLUGIN_DATA`, and writes JSON carrying context for the agent and a message
for the person.

OpenCode and Pi do not read `hooks.json`. Both expose events through a plugin API of their
own. These were read from source, OpenCode at `053b2429` and Pi at `33a7ca1`, and have not
yet been run:

| Claude Code event | OpenCode V2 | Pi |
|---|---|---|
| `SessionStart`, startup | plugin `setup`, then the `prompt` session hook | `session_start`, then `before_agent_start` |
| `SessionStart`, compaction | `compaction` session hook | `session_compact` |
| `PreToolUse` | `execute.before` tool hook, which can change only the call | `tool_call` |
| `PostToolBatch` | `execute.after` tool hook, once per call, whose result is editable when the call completed | `tool_result` per call, or `turn_end` per batch |
| `Stop` | `experimental.idle` session hook | `agent_before_settle` |
| `SubagentStart`, `SubagentStop` | none; a subagent is a child session with its own id, and `experimental.idle` runs for it too | none; Pi has no built-in subagents |

Three properties of those events shape any design:

- OpenCode and Pi cannot add context before a tool runs, so a decision can arrive only on
  the call's result. OpenCode's result is editable only for a call that completed. Pi does
  not run a result event for a call that was blocked or aborted.
- OpenCode documents `experimental.idle` as a hook whose name and shape may change. It
  does not run after an interruption or a failure, and a hook that throws fails the
  session's execution.
- Pi removes untracked files from a package's checkout when it updates the package.
  [`sync.sh`][] builds the environment inside the plugin's root wherever that root is not
  Claude Code's plugin cache.

[`SKILL.md`][] tells the agent that the hooks do the four things above. On a harness where
they do not run, the agent assumes a guard that is absent.

## Options

The options are weighed on the hooks, where the choice is widest. A feature that is an
instruction has no code to share, so only Options 1, 4 and 5 exist for it.

### Option 1: Do nothing

The hooks stay in Claude Code, and the skill's text stays as written.

**Pros:** No code for each harness, and a harness release cannot break anything.
**Cons:** On OpenCode and Pi the index is not regenerated, a binding decision is not
delivered, and a finding is not reported.
**Risks:** The agent trusts the skill's description of hooks that never run, so a stale
index or a breached decision passes as checked.

### Option 2: A thin shim for each harness around the one `hook.py` (Accepted)

Each adapter module carries a shim. The shim applies the same gate, passes the harness's
native event to `hook.py` with the harness's name, and puts the output where the harness
allows. Python code beside `hook.py` translates each harness's event names, tool names,
and input keys to the ones handled by `hook.py`.

**Pros:** The hook logic exists once, and each harness's mapping is covered by the
existing test suite.
**Cons:** The mapping follows each harness's releases. Every event spawns a process, and
a harness with no batch event spawns one for each call.
**Risks:** A shim that fails without a message looks the same as a clean corpus.

### Option 3: Reimplement the hook logic in JavaScript

Either each adapter carries its own implementation, or one JavaScript port serves all
three harnesses, with Claude Code running it as a command hook.

**Pros:** No process spawn on OpenCode and Pi, and with a single port, no `uv`.
**Cons:** The per-adapter form is three implementations of the hook and the frontmatter
parser. The single port rewrites the tool, and has to reproduce the parsing rules ADR 034
settled on PyYAML's loader.
**Risks:** In the per-adapter form, the same corpus gets a different verdict in each
harness.

### Option 4: Rely on instructions alone outside Claude Code

A line in the consumer's `AGENTS.md` tells the agent to read the index. A pre-commit hook
and a CI job keep the index current. This is how the system worked before [ADR 022][].

**Pros:** No code for each harness. Both harnesses read `AGENTS.md`.
**Cons:** A decision is not delivered at first touch, so ADR 025's delivery is lost.
A finding is not reported during the session.
**Risks:** Each consumer has to set up the line, the hook, and the job.

### Option 5: Keep the feature, and the skill that needs it, to Claude Code

A skill that depends on a Claude Code feature is not offered on the other harnesses, or
is rewritten to avoid the feature everywhere.

**Pros:** No shim, and no text for a harness the skill never meets.
**Cons:** The other harnesses are wanted for `writing-adrs`. Avoiding subagents everywhere
gives up the independent review on the harnesses that have them.
**Risks:** Each adapter then lists the skills its harness gets, a second list to keep in
step with `skills/`.

## Decision

One rule applies to every skill, and it asks more if the feature is code. A skill may use
a feature provided only by Claude Code if, on every supported harness:

1. **The skill says what the agent does without it.** `SKILL.md` never states a
   feature's effect unconditionally. It gives a test the agent can apply for whether the
   feature is present, the steps to take if it is not, and what those steps lose: a
   review the agent runs itself, if it has no subagent, is not independent.
2. **If the feature is code run by the harness, the code exists once.** This is
   Option 2. The logic is in code that does not belong to any harness and takes a
   harness-neutral input. On each other harness that has a counterpart to the feature,
   the adapter module ([ADR 041][]) carries a thin shim: it decides whether to run, finds
   the environment, passes the harness's native event in, and puts the output where the
   harness allows. It does not hold anything decided by the feature. The translation
   between event shapes is beside the implementation, in its language and under its
   tests. A shim never throws into its harness: it catches every failure, and reports it
   to the person if the harness offers a way. If a harness has no counterpart, condition
   1 alone applies there.

A feature that is an instruction, such as dispatching a subagent or calling a built-in
tool, has no code to share, so it takes condition 1 alone. An adapter does not supply a
tool absent from its harness; one that should is a decision of its own.

Text that Claude Code rewrites must read correctly where it is not rewritten. An adapter
cannot rewrite a `SKILL.md`, so the two conditions do not say how. The
[backlog item][neutral] on skill text decides the form for the substitutions and for
prefixed skill names. Until that item is done, the uses that exist stay as they are, and a
skill, new or existing, adds only what skills already do: `${CLAUDE_SKILL_DIR}` as ADR 003
has it, and another skill's name in the prefixed form. Skills do not add a use of per-user
state, whether through `${CLAUDE_PLUGIN_DATA}` or a hook of their own, until that item's
ADR says where state is kept on each harness. The per-user directory that a shim specifies
for the `writing-adrs` hooks belongs to those hooks alone, and is not a pattern to copy.

Option 5 is rejected: a feature with no equivalent on a harness is no reason to withhold
the skill there, since it ships with condition 1's steps.

The rule binds a new skill, and any change that adds a use of such a feature to an
existing one. The uses that exist today are brought under it by the same
[backlog item][neutral].

The hooks are the first use. `hook.py` is already driven by one JSON event and one data
directory, so a shim has little to do, and every harness gets the same verdicts from the
same code.

Option 3's single port is the better end state if the tool ever leaves Python, and a
[backlog item][port] already records that question. It is a rewrite of a tool whose cost
ADR 034 measured and accepted, so it does not belong in the change that first reaches two
harnesses. `revisit-when` includes it.

Two further rules for the hooks follow from the properties in Context:

- **A decision counts as delivered only once a shim has appended it to a result.** Rows
  that did not find a result to join are offered again at the next touch.
- **On OpenCode and Pi the environment and the state are outside the plugin's checkout**,
  in a per-user directory. The environment is keyed by the version in `plugin.json` and by
  `uv.lock`, so an installed copy and a working tree are handled alike, and a working tree
  whose lock changes gets a new environment. The shim works the key out once a session,
  never for each event, and a sync removes an environment whose key no longer matches. The
  shim passes the directory to `sync.sh` and sets it as `CLAUDE_PLUGIN_DATA` for
  `hook.py`. In Claude Code, `sync.sh` keeps telling the cache from a checkout by path, as
  ADR 034 decided.

On OpenCode a subagent's session is mapped to its root session, with its own id as the
agent id, so the state `hook.py` keys by session and agent keeps one baseline.

`SKILL.md` states what the agent does if no hook runs: `for` before changing a file,
`index` after editing an ADR, and `check` before finishing. The test it gives is the
session-start note, so it catches a shim that never started but not one that fails later.
Those commands run on OpenCode and Pi only once the skill's text stops depending on what
Claude Code substitutes, so that [backlog item][neutral] is done before either adapter is
merged.

## Consequences

> **Amended by [ADR 044][]:** the hold on substituted variables, prefixed skill names
> and per-user state is discharged there. It also identifies the per-user directory, has
> `sync.sh`, not the shim, work out the environment's key within it, and has a sync
> remove an environment for its age. A sync does not remove an environment for having
> another key.

- A new use of a Claude Code feature in a skill is reviewed against the two conditions.
  The conditions are not checked mechanically: the test planned by the neutral-text
  [backlog item][neutral] fails on a `SKILL.md` command that works only where a variable
  is substituted, but does not cover anything else.
- The skills that dispatch subagents or refer to a built-in tool state condition 1's steps
  in the same pass as the neutral text. On Pi, `writing-adrs`' first review pass is then
  the agent's own, and no longer independent.
- The shims are in the adapter modules added by ADR 041. The [backlog item][landing] that
  ADR 041 opens also covers adding those paths to `scope` here.
- On OpenCode and Pi a decision arrives appended to a tool's result, where Claude Code
  delivers it as additional context. The text is the same.
- OpenCode and Pi users need `uv`, as Claude Code users do. ADR 034 reopens if a consumer
  is found without it; the maintainer confirms the Pi users this serves have it.
- ADRs 025 and 034 each carry a note of what this decision amends: when a decision
  arrives, and where the environment is, outside Claude Code.
- [`time_hooks.py`][] times the commands in `hooks.json`. Timing a shim's path needs a
  JavaScript runtime and a stub of each harness's API in CI. Each shim is measured against
  ADR 034's budget when it is merged, since a harness with no batch event raises the
  number of events incurred by a turn.
- [`validate_manifests.py`][] checks the hook invocation in `hooks.json` alone. Each shim
  needs a test of its own for what it runs.
- This decision does not reach a session that never loads the skill and whose shim failed.
  ADR 025's delivery has no fallback there.
- `SKILL.md` stops stating the hooks' effects unconditionally. How its commands, and every
  other skill's, read on a harness that does not substitute `${CLAUDE_SKILL_DIR}` or
  `${CLAUDE_PLUGIN_DATA}` is a decision of its own, recorded in the neutral-text
  [backlog item][neutral].
- How the read-the-index line reaches a consumer's `AGENTS.md` is not decided here. A
  [backlog item][init] covers it.
- If OpenCode renames `experimental.idle`, the only change is that its shim stops
  repeating findings at stop.

[ADR 003]: 003-locate-skill-assets-relative-to-skill-directory.md
[ADR 022]: 022-ship-the-adr-tooling-and-hooks-with-the-skill.md
[ADR 025]: 025-deliver-binding-decisions-by-hook-at-first-touch.md
[ADR 026]: 026-report-findings-by-delta-from-a-session-baseline.md
[ADR 034]: 034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md
[ADR 041]: 041-hand-write-the-harness-adapters-and-validate-them.md
[ADR 044]: 044-spell-skill-text-one-way-for-every-harness.md
[`hook.py`]: ../../skills/writing-adrs/hook.py
[`hooks.json`]: ../../hooks/hooks.json
[init]: ../backlog/give-the-plugin-an-init-command.md
[landing]: ../backlog/land-the-harness-adapters-under-the-decisions-that-bind-them.md
[neutral]: ../backlog/write-skill-text-that-reads-the-same-on-every-harness.md
[port]: ../backlog/port-the-adr-tool-to-a-faster-runtime.md
[`SKILL.md`]: ../../skills/writing-adrs/SKILL.md
[`sync.sh`]: ../../skills/writing-adrs/sync.sh
[`time_hooks.py`]: ../../scripts/ci/time_hooks.py
[`validate_manifests.py`]: ../../scripts/ci/validate_manifests.py
