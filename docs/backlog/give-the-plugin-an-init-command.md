# An init command would set up a consumer's project and a user's preferences

> Recorded 2026-12-07, at the maintainer's request while planning OpenCode and Pi
> support. [ADR 042][] and [ADR 043][] each leave one line for it to write.

## What

Add a command that sets the plugin up, on every harness [ADR 041][] supports. Decide its
design in an ADR first, because it writes into files the plugin does not own.

At project level it:

- writes the line telling an agent to read `docs/adr/INDEX.md` into the consumer's
  `AGENTS.md`, which ADR 042 leaves undecided;
- directs the agent to add the index pre-commit hook and the `check` CI job, following
  that project's own conventions;
- sends a project whose `docs/adr/` holds a retired ADR shape to the migration playbooks
  that [ADR 047][] puts under `skills/writing-adrs/migrations/`.

At user level it offers the opt-in preferences, written to the harness's global
instructions file: always commit with `creative-commits`, and chain each superpowers
skill to its `-conventions` skill (ADR 043).

At user level it also offers to set where the `reflection` ledger lives ([ADR 048][]). It
writes that choice through the ledger tool in [`skills/reflection/`][], so that only one
program knows the configuration file's format. In a cloud session the choice is an
environment variable of the cloud environment, which the command cannot set, so there it
tells the user what to set.

Three things shape the design:

- [ADR 023][] lets a shipped tool write a fixed template of its own, and nothing an
  agent wrote. The `AGENTS.md` line fits. Wiring a hook to a project's conventions does
  not, so that part is the agent's.
- The name differs by harness. Claude Code namespaces a command as `/phx:init`. OpenCode
  has a built-in `init`, and Pi does not namespace commands.
- It must skip what something else owns: a project generated from a template that
  already supplies the line and the job, and a global instructions file that is a
  symlink or is generated.

The command would live under `commands/`, with its deterministic half beside
[`skills/writing-adrs/`][].

## Acceptance

- An ADR records what the command writes, where, and what it refuses to touch.
- Running it twice changes nothing the second time.
- Run against a global instructions file that is a symlink, it writes nothing there.
- It runs under its harness's name on Claude Code, OpenCode, and Pi.

[ADR 023]: ../adr/023-let-a-shipped-tool-write-what-it-wholly-owns.md
[ADR 041]: ../adr/041-hand-write-the-harness-adapters-and-validate-them.md
[ADR 042]: ../adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 043]: ../adr/043-extend-another-plugin-s-skill-without-requiring-it.md
[ADR 047]: ../adr/047-detect-a-retired-adr-format-by-its-shape-and-ship-a-playbook-for-each-break.md
[ADR 048]: ../adr/048-keep-reflection-s-cross-session-evidence-in-a-ledger-the-user-owns.md
[`skills/reflection/`]: ../../skills/reflection/
[`skills/writing-adrs/`]: ../../skills/writing-adrs/
