# Renumbering an ADR

Expect to need this. Numbers are allocated by reading the directory, so two branches open at
once often take the same one. Nothing surfaces that while the branches are apart; the tool
reports a collision once both land in one tree — after a rebase or a merge from the trunk
brings a sibling's now-merged ADR in beside yours.

**Do not renumber ahead of that moment to dodge a collision you have only heard about** — from
a sibling PR's diff, a teammate, wherever. Skipping to a number nothing claims yet leaves the
one you vacated unclaimed too, and `check` now refuses that (ADR 033) the same way it refuses
two files sharing a number. Keep your own number until a real collision exists in your own
tree; two branches landing on the same number is resolved once, by whichever merges second,
not by one guessing ahead of the other.

Once a real collision exists — your rebase brought a sibling's ADR in under the same number as
your own — run the `renumber OLD` command from `SKILL.md`'s table on your own file, `OLD` being
the number you now share; leave `NEW` for the tool to pick (one past everything now in the
tree). It picks whichever of the two `OLD`-numbered files sorts first by filename — check
that this is the one you meant to move before trusting the result, since the tool has no
other way to tell your file from the sibling's, and refuses outright rather than guess if a
third file also claims `OLD`. It moves the file, the heading, and the index outright, and a
peer's link target naming the moved file's own slug follows too, since that slug belongs to
no other file. Everything else a peer says about `OLD` — a bare `ADR OLD` citation,
`superseded-by: OLD`, `revisit-discharged-by: [OLD]` — is safe to rewrite the same way only
while `OLD` names one file; the moment it names two, nothing left in that text says which one
was meant, so every one of those is left naming `OLD` and reported for you to move by hand —
alongside every citation outside `docs/adr/` (a code comment, `AGENTS.md`, a plan, a skill),
which this never edits either. The search covers the `ADR NNN` and `NNN-<slug>` forms alone: a
path form such as `docs/adr/NNN` matches neither, and the renumbered ADR's own `summary`,
`revisit-when` or body naming its number is yours too. Searching by hand, anchor the number at both ends and allow any padding (`rg '\bADR 0*100\b'`): a bare `ADR 100` also matches `ADR 1000`. Miss one and it still resolves — to
whichever decision kept the number — which is the silent failure the numbering rule exists to
prevent. Where the ADR had already merged to a shared branch under its old number, say in its
Context that it was renumbered and from what, so a citation you could not reach — a review
comment, a link from outside the repository — still leads somewhere. A shared branch is the
trunk or any branch others build on. An ADR renumbered before it first merges takes no such
note: nothing that outlives its own pull request cites the old number.

Give `NEW` yourself only to land on a specific, already-gap-free number for a reason unrelated
to the collision — grouping related decisions adjacently, say. The tool refuses either way, an
omitted or a given `NEW` alike, if the move would leave a hole behind.

A renumber is a mechanical edit, like the edits `SKILL.md`'s supersession and discharge workflows make to an older ADR, so it does not re-owe the
Review passes: the decision itself is untouched.
