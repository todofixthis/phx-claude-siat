# The harness adapters need their paths added to the decisions and checks that bind them

> Recorded 2026-12-07, from [ADR 041][] and [ADR 042][]. Neither ADR could name the
> adapter files in its `scope`, because the tool refuses a path that does not exist yet.

## What

The change that adds each adapter file also does the following. The files are
`package.json`, `.opencode/plugins/phx.js`, and `.pi/extensions/phx.ts`.

- Add the file to ADR 041's `scope`. Add the OpenCode module to [ADR 046][]'s, which forbids
  raising the harness's output limit. Add the two modules to ADR 042's `scope`, and
  `package.json` to [ADR 001][]'s, so a session editing it is told the version lives in
  `plugin.json` alone. Add the two modules to [ADR 049][]'s, which forbids a per-user path
  written by hand in a shim.
- Add the files to the `manifests` path filter in [`pr.yml`][]. Without that, a pull
  request touching only an adapter skips [`validate_manifests.py`][].
- Extend `validate_manifests.py` as ADR 041's Consequences list: both modules exist,
  `package.json` names the plugin as `plugin.json` does and carries no version, and the
  install commands in [`README.md`][] name `main`.

Keep `package.json` free of `dependencies`, and name Pi's own packages as peer
dependencies: Pi installs a package's dependencies on every user's machine at each install
and update.

Settle the smoke test for each adapter at the same time. ADR 041 leaves two questions
open: whether seeing a hook deliver needs a model turn, and so a key or a fake provider,
and what schedule the test runs on besides pull requests.

## Acceptance

- `adr.py for` on each adapter file lists ADR 041, and ADR 042 for the two modules.
- A pull request that changes only an adapter file runs the `manifests` job.
- `adr.py for package.json` lists ADR 001.
- Each of these fixtures fails `validate_manifests.py`: a README install command with no
  ref, a `package.json` with a `version`, and a `package.json` naming another plugin.
- Each adapter has a smoke test against the real harness, and its schedule is recorded.

[ADR 001]: ../adr/001-co-locate-marketplace-and-plugin.md
[ADR 041]: ../adr/041-hand-write-the-harness-adapters-and-validate-them.md
[ADR 042]: ../adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[ADR 046]: ../adr/046-keep-a-published-skill-md-short-enough-to-arrive-whole.md
[ADR 049]: ../adr/049-spell-skill-text-one-way-for-every-harness-and-keep-user-data-apart-from-plugin-state.md
[`pr.yml`]: ../../.github/workflows/pr.yml
[`README.md`]: ../../README.md
[`validate_manifests.py`]: ../../scripts/ci/validate_manifests.py
