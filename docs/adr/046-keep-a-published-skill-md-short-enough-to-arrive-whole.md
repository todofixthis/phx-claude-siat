---
status: Accepted
date: 2026-12-30
scope: [.agents/skills/releasing/SKILL.md, README.md, scripts/ci/validate_manifests.py, skills/]
summary: A published skill's SKILL.md holds at most 48,000 bytes, checked by validate_manifests; a section only some tasks need moves to a Markdown file beside it that SKILL.md names by path and says when to read — never a longer SKILL.md, never install steps that raise a harness's output limit, and never a minimum harness version in place of the limit.
revisit-when: A supported harness shows an agent less than 51,200 bytes of a loaded skill, or every supported harness delivers a loaded skill whole whatever its length.
---

# 046: Keep a published SKILL.md short enough to arrive whole

## Context

OpenCode and Pi shorten a long tool result to 51,200 bytes or 2,000 lines, whichever comes
first. An agent on OpenCode loads a skill through a tool, and one on Pi reads `SKILL.md` with
the read tool, so the limit applies to a skill's text on both. `writing-adrs` passed it at
53,632 bytes in 9.4.0, and nothing noticed. What a skill over the limit loses depends on the
harness:

| Harness | What goes missing | How the agent can tell |
|---|---|---|
| OpenCode before 2.6.4 | The end of the text, and the line after it that names the skill's directory | A notice gives the path of the full output |
| OpenCode 2.6.4 and later | The middle of the text | The same notice |
| Pi | The end of the text. Pi lists the skill's path separately | A notice says how to read on |

The first row is the worst, because [ADR 049][] has an agent on OpenCode find the skill's
tools from the directory line. Tested on 2026-12-30 with OpenCode 2.5.1, on a machine that
also had Claude Code:

- Six of six sessions on Claude Haiku 5.5 never found the directory. They guessed, then ran a
  copy of the tool from Claude Code's plugin cache, once an older version, and reported a pass.
- One session on Claude Opus 5.6 opened the full output and found the line there.

Checked for this decision:

- **Which versions count:** the maintainer decided on 2026-12-30 that this plugin supports
  OpenCode before 2.6.4. Homebrew still installed 2.5.1 that day, and nothing older was checked.
- **The limits:** OpenCode documents `tool_output.max_bytes` as 51,200 by default, and 2.5.1
  cut the skill there. How each version cuts was read in [`tool-output.ts`][] at tags `v2.5.1`,
  `v2.6.3`, `v2.6.4` and `v2.7.0`. Pi's limit was read in [`truncate.ts`][]. Only 2.5.1 was run.
- **What a newer OpenCode would lose:** about 5,500 bytes of the 10.0.0-beta1 skill, depending
  on the install path, worked out from that source: most of the rules on citing an ADR from
  code, and most of those on defending one with a path-scoped rule.
- **What OpenCode adds:** a header, the directory line, and up to ten file paths. That was
  about 1,100 bytes for `writing-adrs`, and grows with the length of the install path.
- **Which other skills are close:** none. The next longest published skill is 18,958 bytes.

## Options

### Option 1: Do nothing

**Pros:** Every rule stays in one file.
**Cons:** On OpenCode before 2.6.4, an agent that doesn't recover can't find the tools. On
every version, and on Pi, some rules go missing.
**Risks:** A wrong copy of a tool reports a pass, as it did in the test.

### Option 2: Limit `SKILL.md`, and move conditional sections beside it (Accepted)

A published `SKILL.md` holds at most 48,000 bytes, and `validate_manifests` fails a longer
one. A section that only some tasks need moves to its own Markdown file in the skill's
directory. `SKILL.md` names that file by its path and says when to read it.

**Pros:** A task that doesn't need the moved section doesn't load it.
**Cons:** An agent can miss a rule that is one read away. No harness fills in
`${CLAUDE_SKILL_DIR}` in a file read from disk, so a moved file can't give a full command.
**Risks:** An author trims a rule to get under the limit where it should have moved.

### Option 3: Tell the agent to read the full output

The fixed sentence from ADR 044 gains a clause: where no directory was reported, or the text
was cut, read the full output the harness saved.

**Pros:** One sentence, and no skill is split.
**Cons:** Every load of a long skill costs further reads of most of the same text. On 2.6.4 and
later the clause itself has to sit outside the part that is cut.
**Risks:** The agent stops once it finds the directory, and never learns which rules it missed.
The wording was not tested: the Haiku sessions show only that a smaller model doesn't recover
unprompted.

### Option 4: Raise the harness's limit

The install steps, or later the adapter, set OpenCode's `tool_output.max_bytes` higher.

**Pros:** No skill changes.
**Cons:** The setting covers every tool, so a user's whole session pays for one skill. Pi's
limit is a constant.
**Risks:** Anyone who misses the step gets the fault, with no message from this plugin.

### Option 5: Require OpenCode 2.6.4 or later

**Pros:** The directory line survives, with no skill split and no check to maintain.
**Cons:** The middle of a long skill still goes missing. A Homebrew user can't meet the
requirement today.
**Risks:** Nothing enforces the version, so a user on an older one gets the fault with no
message.

## Decision

Option 2. It is the only option by which a skill arrives whole on every supported harness
without the user setting anything. Option 5 is the cheapest fix for the lost directory, and
fails on the maintainer's decision to support older versions. It would not be enough without
that decision either, because rules would still go missing.

The limit is 48,000 bytes and not 51,200 because the harness's own text counts too. That leaves
3,200 bytes, about three times what OpenCode added in the test. There is no limit on lines: the
longest published skill has fewer than 400.

What moves is decided by when a section is needed, never by its length. In `writing-adrs`, two
parts moved: the terms for archiving on a rule or on ambient instructions, now
[`archiving.md`][], and the steps for renumbering, now [`renumbering.md`][]. `SKILL.md` keeps
the rule that applies before the second file is read: not to renumber ahead of a real collision.

With the skill split, seven of seven Haiku sessions on 2.5.1 ran the right tool first time. Of
six more given a task that needed a moved file, all six opened it.

## Consequences

- Those sessions loaded the skill from a branch. The pre-release that carries this change
  repeats them from an install on OpenCode 2.5.1, with 10.0.0-beta1 as the control: on 2.6.4 or
  later the control would probably pass too, and prove nothing. 10.0.0 waits on that result.
- `writing-adrs` drops from 54,950 bytes to about 45,000, so it has about 3,000 to grow.
- A moved file refers to a command by its name in `SKILL.md`. Tests in `writing-adrs` fail where
  one names a `CLAUDE_` variable or the launcher. A second skill that splits needs the same
  tests, or the checks move to `validate_manifests`.
- The size check reads `SKILL.md` alone. Nothing limits a linked file, whose agent has to read
  on past the limit.
- Project-local skills are exempt, because they reach only this repository's maintainers. The
  same harnesses load them and would cut a long one. The one there is, `releasing`, is about
  27,000 bytes.
- ADR 049, which restates ADR 044, stands. Its fallback relies on the harness reporting the directory, and this keeps
  that line from being cut.

[ADR 044]: 044-spell-skill-text-one-way-for-every-harness.md
[ADR 049]: 049-spell-skill-text-one-way-for-every-harness-and-keep-user-data-apart-from-plugin-state.md
[`archiving.md`]: ../../skills/writing-adrs/archiving.md
[`renumbering.md`]: ../../skills/writing-adrs/renumbering.md
[`tool-output.ts`]: https://github.com/anomalyco/opencode/blob/dev/packages/core/src/tool-output.ts
[`truncate.ts`]: https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/tools/truncate.ts
