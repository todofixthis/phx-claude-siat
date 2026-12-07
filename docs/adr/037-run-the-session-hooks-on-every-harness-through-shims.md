---
status: Accepted
date: 2026-12-07
scope: [hooks/, skills/writing-adrs/]
summary: Deliver the writing-adrs hooks on OpenCode and Pi through a thin per-harness shim that pipes each native event to the one hook.py, which translates it in Python — never a second implementation of the hook logic; on those two harnesses the environment lives in a per-user directory, not in the plugin's checkout.
revisit-when: A supported harness runs Claude Code hooks natively, or the ADR tool is ported to a runtime the harnesses embed, or the hooks' cost on a supported harness exceeds the turn budget ADR 034 sets.
---

# 037: Run the session hooks on every harness through shims

## Context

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
Every command but the session-start one, which builds the environment, also exits where
none is synced. The script reads one JSON event on stdin. Beyond the event's name, the
session and agent ids, the working directory, and the tool call, it reads the
session-start `source`, which tells a compaction or a clear from a startup, the
batch of calls after a tool batch, and whether a stop is already being handled. It keeps
its state under `CLAUDE_PLUGIN_DATA`, and writes JSON carrying context for the agent and a
message for the person.

[ADR 036][] adds OpenCode and Pi, and neither reads `hooks.json`. Both expose events
through a plugin API of their own. These were read from source, OpenCode at `053b2429` and
Pi at `33a7ca1`, and have not yet been run:

| Claude Code event | OpenCode V2 | Pi |
|---|---|---|
| `SessionStart`, startup | plugin `setup`, then the `prompt` session hook | `session_start`, then `before_agent_start` |
| `SessionStart`, compaction | `compaction` session hook | `session_compact` |
| `PreToolUse` | `execute.before` tool hook, which can change only the call | `tool_call` |
| `PostToolBatch` | `execute.after` tool hook, once per call, whose result is editable when the call completed | `tool_result` per call, or `turn_end` per batch |
| `Stop` | `experimental.idle` session hook | `agent_before_settle` |
| `SubagentStart`, `SubagentStop` | none; a subagent is a child session with its own id, and `experimental.idle` runs for it too | none; Pi has no built-in subagents |

Three properties of those events shape any design:

- Neither harness can add context before a tool runs, so a decision can arrive only on
  the call's result. OpenCode's result is editable only for a call that completed. Pi
  runs no result event for a call that was blocked or aborted.
- OpenCode documents `experimental.idle` as a hook whose name and shape may change. It
  does not run after an interruption or a failure, and a hook that throws fails the
  session's execution.
- Pi removes untracked files from a package's checkout when it updates the package.
  [`sync.sh`][] builds the environment inside the plugin's root wherever that root is not
  Claude Code's plugin cache.

[`SKILL.md`][] tells the agent that the hooks do the four things above. On a harness where
they do not run, the agent assumes a guard that is absent.

## Options

### Option 1: Do nothing

The hooks stay in Claude Code, and the skill's text stays as written.

**Pros:** No code for each harness, and nothing a harness release can break.
**Cons:** On OpenCode and Pi nothing regenerates the index, delivers a binding decision,
or reports a finding.
**Risks:** The agent trusts the skill's description of hooks that never run, so a stale
index or a breached decision passes as checked.

### Option 2: A thin shim for each harness around the one `hook.py` (Accepted)

Each adapter module carries a shim. The shim applies the same gate, passes the harness's
native event to `hook.py` with the harness's name, and puts the output where the harness
allows. The translation from each harness's event names, tool names, and input keys to
the ones `hook.py` handles is Python beside `hook.py`.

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
**Cons:** Nothing delivers a decision at first touch, so ADR 025's delivery is lost.
Nothing reports a finding during the session.
**Risks:** Each consumer has to set up the line, the hook, and the job.

## Decision

Take Option 2. `hook.py` is already driven by one JSON event and one data directory, so a
shim has little to do, and every harness gets the same verdicts from the same code.

Option 3's single port is the better end state if the tool ever leaves Python, and a
[backlog item][port] already holds that question. It is a rewrite of a tool whose cost
ADR 034 measured and accepted, so it does not belong in the change that first reaches two
harnesses. `revisit-when` carries it.

Three rules follow from the properties in Context:

- **A shim never throws into its harness.** It catches every failure, and reports it to
  the person where the harness offers a way.
- **A decision counts as delivered only once a shim has appended it to a result.** Rows
  that found no result to join are offered again at the next touch.
- **On OpenCode and Pi the environment and the state live outside the plugin's
  checkout**, in a per-user directory. The environment is keyed by the version in
  `plugin.json` and by `uv.lock`, so an installed copy and a working tree are handled
  alike, and a working tree whose lock changes gets a new environment. The shim works the
  key out once a session, never for each event, and a sync removes an environment whose
  key no longer matches. The shim names the directory to `sync.sh` and sets it as
  `CLAUDE_PLUGIN_DATA` for `hook.py`. In Claude
  Code, `sync.sh` keeps telling the cache from a checkout by path, as ADR 034 decided.

On OpenCode a subagent's session is mapped to its root session, with its own id as the
agent id, so the state `hook.py` keys by session and agent keeps one baseline.

`SKILL.md` states what the agent does where no hook runs: `for` before changing a file,
`index` after editing an ADR, and `check` before finishing. The test it gives is the
session-start note, so it catches a shim that never started and not one that fails later.
Those commands run on OpenCode and Pi only once the skill's text stops depending on what
Claude Code substitutes, so that [backlog item][neutral] lands before either adapter.

## Consequences

- The shims live in the adapter modules ADR 036 adds. The [backlog item][landing] that
  ADR 036 opens also holds adding those paths to `scope` here.
- On OpenCode and Pi a decision arrives appended to a tool's result, where Claude Code
  delivers it as additional context. The text is the same.
- OpenCode and Pi users need `uv`, as Claude Code users do. ADR 034 reopens if a consumer
  is found without it; the maintainer confirms the Pi users this serves have it.
- ADRs 025 and 034 each carry a note of what this decision amends: when a decision
  arrives, and where the environment lives, outside Claude Code.
- [`time_hooks.py`][] times the commands in `hooks.json`. Timing a shim's path needs a
  JavaScript runtime and a stub of each harness's API in CI. Each shim is measured
  against ADR 034's budget when it lands, since a harness with no batch event raises the
  events a turn incurs.
- [`validate_manifests.py`][] checks the hook invocation in `hooks.json` alone. Each shim
  needs a test of its own for what it runs.
- Nothing in this decision reaches a session that never loads the skill and whose shim
  failed. ADR 025's delivery has no fallback there.
- `SKILL.md` stops stating the hooks' effects unconditionally. How its commands, and
  every other skill's, read on a harness that substitutes neither `${CLAUDE_SKILL_DIR}`
  nor `${CLAUDE_PLUGIN_DATA}` is a decision of its own, held in that backlog item.
- How the read-the-index line reaches a consumer's `AGENTS.md` is not decided here. A
  [backlog item][init] holds it.
- If OpenCode renames `experimental.idle`, its shim stops repeating findings at stop, and
  nothing else changes.

[ADR 022]: 022-ship-the-adr-tooling-and-hooks-with-the-skill.md
[ADR 025]: 025-deliver-binding-decisions-by-hook-at-first-touch.md
[ADR 026]: 026-report-findings-by-delta-from-a-session-baseline.md
[ADR 034]: 034-run-the-adr-tool-from-a-uv-synced-plugin-environment.md
[ADR 036]: 036-hand-write-the-harness-adapters-and-validate-them.md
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
