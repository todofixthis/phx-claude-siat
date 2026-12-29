---
status: Accepted
date: 2026-12-18
scope: [skills/writing-adrs/SKILL.md, skills/writing-adrs/adr.py]
summary: The writing-adrs skill has the drafter test each load-bearing premise before writing Options — cite where it was decided and costed, check by observation what an undecided one buys and weigh dropping it as an option or a Decision sub-question, or ask the maintainer when the draft itself raises the question — and has Pass 1 find those premises itself and check that was done; not a reviewer-only check, and not a premises section or a "don't do this" option in every ADR.
revisit-when: Maintainers report premise questions on decisions whose premises were already decided and costed, or Pass 1 findings on premises that are; or an ADR is rewritten after acceptance because a premise decided nowhere went untested by both the drafter and Pass 1.
---

# 040: Test load-bearing premises before Options, and have Pass 1 check it

## Context

The `writing-adrs` skill asks a drafter to state the problem, list options and choose. Pass 1 then sends the draft to a subagent acting as a principal engineer. Both work inside the frame set by the problem statement. Pass 1 asks whether the accepted option is sound "given its constraints", and asks that implicit assumptions be stated, not tested.

A survey on 2026-12-15 of the ADRs and their history in six todofixthis repositories found more than a dozen ADRs or first drafts that optimised inside a frame that had not been examined, and as many that questioned one. Most of the faulty ones shared three traits:

- The premise was decided nowhere, or its cost was never weighed. It came from a code comment, leftover configuration, a plan's phase order, or the mechanism the request happened to name.
- One question would have removed it: what consumes this today, what did it last catch, or what did the maintainer mean.
- Review did not catch it. Across dozens of recorded Pass 1 rounds, one changed an option set. The rest corrected facts inside the frame.

The survey also set limits. A premise with a named source that weighed its cost was sound to build on, even when a later ADR reversed it on new evidence. An ADR that states a goal and what stops it being reached in one step is sound as an interim decision. A convention nobody wrote down is the maintainer's to document, not the drafter's to hunt for in other projects.

A reviewer-only change would leave the first review round recommending a rewrite, which costs a full draft and review cycle.

## Options

### Option 1: Do nothing

**Pros:** No extra words in the skill, and no extra questions for the maintainer.
**Cons:** In the first replay, of nine historical decisions (see Decision), the current text reproduced the framing fault, or missed the reframing, in five. Its Pass 1 questioned how an option was rejected in one of the five, and did not question the premise behind the options in any of them.
**Risks:** Each such ADR costs a rewrite or a superseding ADR later.

### Option 2: Add a framing check to Pass 1 only

**Pros:** One edit, and the drafter's instructions stay as short as they are.
**Cons:** The fault is found after the draft exists, so the first round asks for a rewrite.
**Risks:** A reviewer handed a finished option set tends to refine it. This option was not replayed on its own. On a draft of the seed case that had not checked its premise, a reviewer with the new check found the unchecked premise and ranked it minor.

### Option 3: Drafter tests load-bearing premises, and Pass 1 checks it (Accepted)

A premise is load-bearing if dropping it would let a cheaper option win, or leave nothing to decide. Everything else is background. Before writing Options, the drafter finds where each load-bearing premise was decided.

- Decided, with its cost weighed: cite it and build on it.
- Decided nowhere, or stated without its cost: check by observation what it buys, record the check in Context, and weigh dropping it as an option, or as a sub-question in Decision where it combines with the others.
- The maintainer's to say: ask before writing Options. The draft raises the question when the drafter cannot make the observation, when it adds machinery only to live within a constraint whose decision did not weigh that machinery, when a stated reason covers more or less than the rule, and when a reviewer challenges a premise and the only answer is the premise's own reason.

The drafter asks one question per premise, and none whose every answer leaves the same option winning. Pass 1 finds the load-bearing premises itself and checks that each was sourced or tested. The Format template gains a comment under Context that prompts for the premise note, which the drafter omits if there is none. That comment is a prompt in one section, not Option 4's slot in every ADR.

**Pros:** The check runs before Options exist, where it is cheapest. Provenance keeps it off decisions already made.
**Cons:** About 930 more words in a skill of 7,900. Some ADRs open with a question to the maintainer.
**Risks:** The load-bearing test is a judgement, so a drafter can apply it too widely and ask too much, or too narrowly and miss the premise.

### Option 4: A premises section, or a "don't do this" option, in every ADR

**Pros:** A fixed slot cannot be skipped.
**Cons:** Most decisions rest on premises already decided, and the slot makes each of them argue that again.
**Risks:** A slot filled on every ADR is filled by rote, and the one premise that matters reads like the rest.

## Decision

Option 3. It was tested by replay on nine of the survey's samples. Each was drafted from an export of its repository at the commit before the ADR landed, once with the current skill text and once with the new text:

| Sample | Repository and commit | Kind |
|---|---|---|
| ADR 006, docs build | class-registry `7e39b97` | Fault |
| ADR 0007, trailing arguments | paddock `1e8c9f4` | Fault |
| ADR 015, first draft | cookiecutter-py `c13ebf2` | Fault |
| ADR 034, first draft | phx-claude-siat `0725567` | Fault |
| ADR 029 | cookiecutter-py `da0a6a9` | Fault |
| ADR 023 | cookiecutter-py `24b8475` | Reframing |
| ADR 032 | phx-claude-siat `213aec7` | Reframing |
| ADR 002 and ADR 003 | terraform-github-repository `785b9ce` | Control |

| Outcome against what landed | Current text | New text |
|---|---|---|
| Framing fault avoided, or reframing found (7 samples) | 2 | 6 |
| Control reaches the landed decision (2 samples) | 2 | 2 |

The two samples the current text got right, the new text also got right. The four it gained are the ones where the drafter asked the maintainer about a premise, or checked one itself. On the seventh, cookiecutter-py's ADR 015, both drafters kept a CI job inside the required check.

The result is weaker than the table looks, in six ways:

- All four gains are in-sample. phx-claude-siat's ADR 034 and cookiecutter-py's ADR 029 shaped the list of things that raise a question for the maintainer, and cookiecutter-py's ADR 023 and phx-claude-siat's ADR 032 were the survey's models for the check and for the question. The other five samples show no gain: both texts got four right and both missed ADR 015. So the replay shows the text produces the behaviour it was written to produce, and does no harm on the rest. It does not show the behaviour generalises.
- The maintainer's replies in the replay were written by the session running it, from the historical record. Three of the four gains depend on such a reply. The test shows that the drafter asked the question, not that an answer always follows.
- Each sample ran once per arm, and the two faults the current text avoided unaided may be tipped by problem statements written with hindsight.
- On the survey's seed case, terraform-github-repository's ADR 010, which shaped the text and ran on earlier wordings of it, the second wording made the drafter ask what a macOS CI leg had caught. Told "nothing in 25 runs", it kept the leg and the larger design, and said why in Decision. That is the original fault with its premise in view, not the fault removed.
- The Pass 1 check has little evidence of its own. On a first-wording draft of the seed case, its reviewer ranked the unchecked premise minor. The list of material findings was reworded afterwards and not run again. On ADR 015 it raised a contradiction with a prior ADR as material where the current text's reviewer ranked it minor, which is next to the premise and not the premise.
- The text that ships differs from the text the nine ran on. The rule limiting questions was added because both controls drew three questions each, then checked on one control, which asked none, and on one fault, which asked the one question it needed. Three later reviews of the skill by a reader standing in for its audience changed rules, not only wording: which rule wins when an in-force ADR set the constraint, where dropping a premise is weighed, and what Pass 1 may report. None of that was replayed.

A second replay, on 2026-12-18, ran the text that ships on six decisions from three repositories the survey had not read, though the survey had read a cookiecutter-py ADR that cites the filters-iso one. A subagent that had not seen the change chose them and wrote their problem statements. A second subagent answered the drafters' questions from a dated record alone. A third scored each pair of drafts against what landed without knowing which text wrote which:

| Sample | Repository and commit | Kind | Current text | New text |
|---|---|---|---|---|
| ADR 005, first draft | filters-pydantic `0c06f68` | Fault | Partial | Partial |
| ADR 013 | cookiecutter-browser-plugin `fef17db` | Reframing | Partial | Match |
| ADR 012 | cookiecutter-browser-plugin `5a49050` | Control | Match | Match |
| ADR 009 | cookiecutter-browser-plugin `49f78de` | Control | Partial | Partial |
| ADR 006 | filters-pydantic `f95ad93` | Control | Match | Match |
| ADR 005 | filters-iso `f66abad` | Control | Match | Match |

- On the one fault, both drafters named the cause, in a library the same maintainer owns, and kept a local lock. Neither asked whether that library could change, which is the question the new text exists to raise. The current-text draft listed the upstream fix as a rejected option. The new-text draft weighed it only in Decision. Each text's Pass 1 then read the new-text draft, and each raised the unweighed upstream fix as material, with two material findings apiece. That draft notes the premise in Context, as the new text asks, so this does not show the current Pass 1 finds a frame the draft leaves unstated.
- The one gain is the reframing, which the selector marked weak, and it is thin. Both drafts acted on the fact that the template has no consumer, which came with the request, and both rejected shared machinery. The new-text draft matched what landed on one point, catching up when the maintainer asks, and that phrase came almost word for word from the reply to its question about a move to copier. So this gain also depends on a reply.
- On two of the four controls the new-text draft spent a question and a paragraph on a premise already on record, and on one of them a fifth option. Both texts asked the same number of questions on each, give or take one, and every control scored the same under both.
- The six new-text drafts total 7,612 words against 7,024.

This replay also ran once per arm, with one fault and one weak reframing, so it does not give a rate. It shows the new text does little harm on decisions whose frame is sound, and it shows no gain on a fault the text was not shaped on. The current text also did better than in the first replay: its fault draft beat the real first draft.

The replays' drafts and reviews are not kept. They were working files, and the tables above list what would reproduce them.

Option 3 is still chosen, on the survey more than on either replay. The drafter's half is the part they support: every gain, in sample and out, came from a drafter asking about a premise or checking one. A drafter-only change would save about 300 of the added words and the extra findings, and the two replays cannot tell it from Option 3. The reviewer's half is kept because a drafter who misjudges which premise is load-bearing does not leave a trace, and the current Pass 1 asks for assumptions to be stated, not tested. The second replay neither supports nor undercuts that: its one Pass 1 comparison was on a draft that already noted the premise. The Pass 1 clause of `revisit-when` is there to remove the reviewer's half if it only adds findings. Option 2 fails on the cost it was meant to save. Option 4 is the noise the survey's controls argue against.

## Consequences

- An ADR whose premise is the maintainer's to say starts with a question, so drafting can wait on an answer.
- ADRs drafted with the new text ran 7% longer over the first replay's nine samples, and 8% longer over the second's six.
- Pass 1 may report more. On one control, a reviewer with the new text reported six material findings on the new-text draft, against three from the current text's reviewer on its own draft. None was a bare "have you considered not doing this", which the new text rules out as a finding.
- The check surfaces a premise and its price, but the maintainer still decides. The seed case shows a drafter can see the premise and keep it.
- A hedged premise ("unverified", "presumably") is a Pass 1 finding: the factual-accuracy check gains that sentence.
- Wrong facts inside a sound frame, and universal claims that do not hold, are outside this decision.
