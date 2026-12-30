# `renumber` should let the caller say which of two colliding ADRs to move

> Recorded 2026-12-31, from testing the split of `writing-adrs` on OpenCode. Not a GitHub
> issue (ADR 020).

## What

Where two ADRs share a number, `renumber OLD` in [`skills/writing-adrs/adr.py`][] moves
whichever file sorts first by name. That can be the ADR that merged first, whose number is
already cited, when the one to move is the caller's own. No argument chooses the other file.
[`skills/writing-adrs/renumbering.md`][] says to check which file will move, and doesn't say
what to do when it is the wrong one.

[ADR 033][] records this as a known limitation that it left unfixed, and settles the command's
`OLD [NEW]` arguments. So decide first whether a way to name the file needs a new ADR.

Let the caller name the file, by its path or slug. Decide whether `renumber` should also
refuse to choose where nothing names one: today's choice depends on the two titles and
nothing else.

The work binds `renumber()` and its docstring in `adr.py`, `renumbering.md`, the command table
and Renumbering section of [`skills/writing-adrs/SKILL.md`][], and the tests under
[`skills/writing-adrs/tests/`][]. `renumber-cannot-close-a-gap-it-did-not-open.md`, in this
directory, changes the same function, and asks what happens where a gap and a collision both
stand. Read the two together.

## Why it is still worth doing

The tool can move the wrong file, and the titles alone decide whether it does. In three
test sessions on 2026-12-30, with the wrong file sorting first, two agents did the whole
move by hand and the third proposed to. A move by hand skips what the tool does for them:
updating links to the file, refusing a number that leaves a gap, and listing the citations
left to change.

## Acceptance

- With `009-a.md` and `009-b.md` on disk, one command moves `009-b.md`, and `009-a.md`
  keeps its number and filename.
- A test covers each file of the pair being the one moved.
- `renumbering.md` gives that command in place of the warning.

[ADR 033]: ../adr/033-report-a-gap-in-adr-numbering-and-let-renumber-close-it.md
[`skills/writing-adrs/adr.py`]: ../../skills/writing-adrs/adr.py
[`skills/writing-adrs/renumbering.md`]: ../../skills/writing-adrs/renumbering.md
[`skills/writing-adrs/SKILL.md`]: ../../skills/writing-adrs/SKILL.md
[`skills/writing-adrs/tests/`]: ../../skills/writing-adrs/tests/
