# Decide whether `renumber` closes a numbering gap that already stands

> Recorded 2026-12-28, from the review of the migration playbooks for ADR 047. Never a
> GitHub issue.

## What

`renumber()` in [`adr.py`] refuses while any finding stands other than a collision on the
number it moves. A gap is such a finding, so `renumber` cannot close one. In a corpus that
holds `001-first.md` and `003-third.md`:

```text
$ uv run python skills/writing-adrs/adr.py --repo-root <corpus> renumber 3 2
Error: no ADR claims number 2, between 1 and 3 (to migrate, follow <path>/migrations/8.0.0.md)
```

`renumber 3` fails the same way.

That is what ADR 033 decided: its accepted option says `renumber` "still refuses on any
other existing fault". The 8.0.0 entry in `CHANGELOG.md` says otherwise. It tells a
consumer whose corpus already has a gap to "renumber an existing one to fill it", which
the tool refuses.

So a consumer with a gap has no command that closes it. [`8.0.0.md`] has an agent do it by
hand: its step 4 moves the highest-numbered ADR into a skipped number, sets the heading,
and changes each citation.

**This needs an ADR before any code.** Letting `renumber` run while a gap stands reverses
ADR 033's claim for one case, which the `phx:writing-adrs` skill treats as a partial
supersession. The ADR settles these questions, which this item leaves open:

- Whether `renumber` closes a standing gap at all, or the by-hand step stays the answer.
- Whether a move that closes one gap and leaves another is allowed. `renumber`
  regenerates the index after it writes, and that step refuses while any finding stands.
- Whether `renumber OLD` with no `NEW` picks the lowest missing number in such a corpus.
  Today it picks one past the highest, which never closes a gap.
- What happens where a gap and a collision on `OLD` both stand.
  `renumber-can-move-the-other-branchs-adr.md`, in this directory, asks which of the two
  files then moves.

The work binds `renumber()` and its docstring in `adr.py`, [`renumbering.md`] and the
Renumbering an ADR section of [`SKILL.md`] that names it, the tests under [`tests/`], and `8.0.0.md`.

## Why it is still worth doing

The by-hand step is what `renumber` exists to do, and the hand version depends on the
agent finding every citation. `renumber` rewrites the citations it can attribute and
reports the rest.

## Acceptance

- An ADR records the decision and supersedes or narrows ADR 033 as the skill requires.
- If the ADR lets `renumber` close a standing gap:
  - a test copies the `before-8.0.0` corpus under [`corpora/`] to a temporary directory,
    runs the move there, and `check` then passes. The corpora are read in place and never
    written.
  - `renumber` still refuses a move that opens a gap.
  - step 4 of `8.0.0.md` runs `renumber` in place of the by-hand move. Its steps 1 to 3
    stay as they are: restoring a deleted ADR, and stopping where something still cites
    the missing number.
- If the ADR keeps the refusal, `renumbering.md` says that
  `renumber` does not close a standing gap and names `8.0.0.md`. The released 8.0.0 entry in
  `CHANGELOG.md` stays as written.

[`8.0.0.md`]: ../../skills/writing-adrs/migrations/8.0.0.md
[`adr.py`]: ../../skills/writing-adrs/adr.py
[`corpora/`]: ../../skills/writing-adrs/tests/fixtures/corpora/
[`renumbering.md`]: ../../skills/writing-adrs/renumbering.md
[`SKILL.md`]: ../../skills/writing-adrs/SKILL.md
[`tests/`]: ../../skills/writing-adrs/tests/
