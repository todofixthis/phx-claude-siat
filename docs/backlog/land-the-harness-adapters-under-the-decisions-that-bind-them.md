# The adapters still owe the ADR hooks on OpenCode, and everything on Pi

> Recorded 2026-12-07, from [ADR 041][] and [ADR 042][]. Narrowed 2026-12-31, once
> [`.opencode/plugins/phx.js`][] registered the skills on OpenCode.

## What

Two pieces remain.

**The hook shim on OpenCode.** `phx.js` registers skills and runs no hook. ADR 042 describes
the shim that passes each OpenCode event to `skills/writing-adrs/hook.py`. Until it exists,
an agent on OpenCode looks up the decisions that bind a file only if its instructions say to.

**The Pi module**, `.pi/extensions/phx.ts`, with the same shim. The change that adds it also:

- adds the file to the `scope` of ADR 041 and ADR 042
- adds a `pi` key to `package.json` that names the module and `skills/`, and lists Pi's own
  packages as peer dependencies there
- adds `.pi/*` to the `adapters` and `manifests` path filters in [`pr.yml`][]. Without that, a
  pull request touching only the module skips both jobs
- has `check_package()` in [`validate_manifests.py`][] require the module, as it does
  `phx.js`
- adds `.pi/extensions/*.ts` to `include` in `scripts/adapters/tsconfig.json`, and Pi's types
  to the `package.json` beside it
- adds a Pi smoke test to `pr.yml` and [`harness-smoke.yml`][]

Settle one question with the first shim: whether seeing a hook deliver needs a model turn, and
so a key or a fake provider. The smoke test for the skills needs neither.

## Why it is still worth doing

In a test on 2026-12-31, two agents on OpenCode were told in their instructions to look up the
decisions for a file before changing it. One did. The hooks don't depend on the agent
remembering.

## Acceptance

- On OpenCode and Pi, a session that touches a file bound by a decision is given that decision
  without asking for it.
- `adr.py for .pi/extensions/phx.ts` lists ADR 041 and ADR 042.
- A pull request that changes only an adapter file runs the `adapters` and `manifests` jobs.
- Each adapter has a smoke test against the real harness, on pull requests and weekly.

[ADR 041]: ../adr/041-hand-write-the-harness-adapters-and-validate-them.md
[ADR 042]: ../adr/042-let-a-skill-use-a-claude-code-feature-only-with-a-fallback-elsewhere.md
[`harness-smoke.yml`]: ../../.github/workflows/harness-smoke.yml
[`.opencode/plugins/phx.js`]: ../../.opencode/plugins/phx.js
[`pr.yml`]: ../../.github/workflows/pr.yml
[`validate_manifests.py`]: ../../scripts/ci/validate_manifests.py
