# An init command would set up a consumer's project and a user's preferences

> Recorded 2026-12-07, at the maintainer's request while planning OpenCode and Pi
> support. [ADR 042][] and [ADR 043][] each leave one line for it to write.

## What

Add a command that sets the plugin up, on every harness supported by [ADR 041][]. Decide
its design in an ADR first, because it writes into files not owned by the plugin.

At project level it:

- writes the line telling an agent to read `docs/adr/INDEX.md` into the consumer's
  `AGENTS.md`, which ADR 042 leaves undecided;
- directs the agent to add the index pre-commit hook and the `check` CI job, following
  that project's own conventions.

At user level it offers the opt-in preferences, written to the harness's global
instructions file: always commit with `creative-commits`, and chain each superpowers
skill to its `-conventions` skill (ADR 043).

Three things shape the design:

- [ADR 023][] lets a shipped tool write a fixed template of its own, but not anything
  written by an agent. The `AGENTS.md` line fits. Wiring a hook to a project's conventions
  does not, so that part is the agent's.
- The name differs by harness. Claude Code namespaces a command as `/phx:init`. OpenCode
  has a built-in `init`, and Pi does not namespace commands.
- It must skip anything owned by something else: a project generated from a template that
  already supplies the line and the job, and a global instructions file that is a symlink
  or is generated.

The command would live under `commands/`, with its deterministic half beside
[`skills/writing-adrs/`][].

## Acceptance

- An ADR records what the command writes, where, and what it refuses to touch.
- Running it twice does not change anything the second time.
- Run against a global instructions file that is a symlink, it does not write anything
  there.
- It runs under its harness's name on Claude Code, OpenCode, and Pi.

[ADR 023]: ../adr/023-let-a-shipped-tool-write-what-it-wholly-owns.md
[ADR 041]: ../adr/041-hand-write-the-harness-adapters-and-validate-them.md
[ADR 042]: ../adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 043]: ../adr/043-extend-another-plugin-s-skill-without-requiring-it.md
[`skills/writing-adrs/`]: ../../skills/writing-adrs/
