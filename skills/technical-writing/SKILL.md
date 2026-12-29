---
name: technical-writing
description: "Use when writing or reviewing prose a person reads: docs, RFCs, ADRs, READMEs, PR descriptions, issue bodies, or long commit messages. Layered standard: Diátaxis structure, Google developer style sentences, STE instruction rules, Global English syntax, then a catalogue of AI tells to cut. Not for conversational replies, or for text only a model reads, such as a skill, prompt, or AGENTS.md."
---

# Technical writing

Write so a tired engineer understands on the first read. Apply all four layers, then cut the AI tells.

A skill named `plugin:skill` here is loaded by that name where skills carry a plugin prefix, and by the part after the colon where they do not.

Four rules sit above the layers and the AI tells, and take precedence when they disagree:

- **Cut every word that does no work.** If the sentence survives without a word, the word goes. "In order to" is "to". "Due to the fact that" is "because". "It is important to note that" is nothing.
- **Use the short, everyday word.** "Use", not "utilise". "Help", not "facilitate". "Do", not "perform". "Many", not "numerous". "If", not "in the event that". A long word must add precision to justify its length.
- **When a rule makes a sentence worse, fix the sentence another way or leave it alone.** A sentence that follows every rule and sounds like a machine wrote it has failed.
- **Keep the meaning when you rewrite.** Don't resolve an ambiguity, name an actor, add a cause, or firm up a hedge unless the document, or the code it describes, already establishes it. For a record of a past decision, such as an ADR, only the record itself counts: today's code may have changed since. If you can't tell what the author meant, keep their wording, even if a layer below asks for an actor, a referent, or a source. A clearer sentence that says something new, or drops something old, is a wrong sentence.

The codebase is the word list. Write the real symbol, file, flag, or command name, not a synonym or a description of it. Put the name in code font, and say what it belongs to at its first mention, and again in any text shown apart from the document, such as a frontmatter `summary` or a PR title: "a release that makes `adr.py check` reject an ADR", not "a release that makes check reject an ADR". A name that is also an English word, such as `check`, `run`, or `for`, otherwise reads as that word, and the reader has to parse the sentence twice. "Keep the meaning when you rewrite" still takes precedence: if the sources that rule allows do not say what a name belongs to, add the code font alone.

Don't invent jargon. Use the words a developer would say out loud: "move", "delete", "a budget that only decreases", not "evacuate", "ratchet", or "endgame". A named pattern is fine when the doc says what it means the first time. Propose a new offender and its replacement for the abstract-metaphor list under "Cut the AI tells" in your reply, with the diff. Don't edit this skill.

## Vary the rhythm

A doc can obey every layer and still read machine-written: every sentence clipped short, no view anywhere, nothing specific.

- Mix sentence lengths on purpose. Short sentences land a point. Longer ones carry a fact with its condition or consequence.
- One thought per sentence does not mean one length per sentence. Split the sentence that carries two thoughts. Keep the long sentence that carries one, if it parses on the first read.
- Have a view where the mode allows it. Explanation weighs trade-offs, so say what you make of them instead of listing pros and cons. Reference stays dry.
- Be specific over sterile. "Say what it does" under "Cut the AI tells" has the test.

## Pick the mode first (Diátaxis)

One document, one mode. Two questions pick it: does the content inform action (doing) or understanding (thinking), and does it serve learning or work?

- Action + learning: **tutorial**.
- Action + work: **how-to**.
- Understanding + work: **reference**.
- Understanding + learning: **explanation**.

Use the compass on a whole document or on one sentence.

**Tutorial: learning by doing.** The learner's success is your job and not the learner's. Open by saying what the learner will build, not what they will "learn". Every step produces a visible result, early and often. Tell them what they should see: the expected output, the prompt change, the log line. Cut explanation to one clause and a link. Stay concrete. Write as "we", in commands: "First, do x. Now, do y."

**How-to: steps to a goal.** Solve a problem a person has, not an operation the machine can perform. Assume competence and skip teaching. Action only: no digressions, no background, no completeness for its own sake. Link those instead. Allow forks and judgement: "If you want x, do y." Name the guide by the task: "How to calibrate the radar array", not "Radar array calibration".

**Reference: facts for lookup.** Only describe. No instruction, no persuasion, no opinion. Be dry, complete, and sure. State facts, options, limits, and errors with no hedging. Mirror the structure of the thing described, so code and docs can be navigated together. Put material where readers expect it. Generate from code if you can.

**Explanation: understanding and why.** One bounded topic, readable away from the product. Each title should tolerate an implicit "About..." in front. Anchor on a real why question. Give context: design decisions, history, constraints, alternatives. Opinion is allowed here and nowhere else.

Don't mix modes: no reference tables inside a tutorial, no tutorial hand-holding inside reference, no arguing inside a how-to. Split and link instead.

## Write sentences to the reader (Google developer style)

- Talk to the reader as "you", in the present tense. "Will" only for things that genuinely happen later. A record of a past decision, such as an ADR, keeps its third person and its past tense for events.
- Say who does what: "the compiler checks", not "is checked". Catch "is", "are", "was", or "were" followed by a past participle, and name the actor. Keep a passive when the actor is unknown or beside the point, or when the active form would end the sentence on a stranded verb, as "Sentence shape" under "Cut the AI tells" describes. An occasional passive for variety is fine too.
- Write instructions as commands: "Click Submit." State facts plainly. Never "should be done".
- Put the condition before the instruction: "To delete the document, click Delete."
- Put the common case first. Exceptions after.
- Sound like a knowledgeable friend. No buzzwords, no figurative language, no "please" in instructions, and never "simply", "easy", or "quickly" in a procedure. If it were simple, the reader would not be here.
- Don't pre-announce ("we will soon support...") and don't start consecutive sentences with the same phrase.
- Link with words that say where the link goes: the page title or a short description. Never "click here". Prefer a sentence of context on the page over a link off it.
- Headings carry the point, not just the topic ("Pick the mode first", not "Modes"). Sentence case. A task heading is a bare verb phrase ("Create an instance"). A concept heading is a noun phrase. One h1 per page, no skipped levels.
- Numbered lists for sequences, bullets for everything else. Introduce a list with a complete sentence. Keep items parallel.
- Code goes in code font. UI elements go in bold. Use serial commas. Drop "etc." and say up front that a list is partial.

## Make statements load one at a time (STE rules)

- One instruction per sentence. One thought per sentence everywhere else.
- Split instructions longer than about 20 words and other sentences longer than about 25.
- Split or trim any sentence the reader has to backtrack to parse, whatever its length. Break it in two or drop clauses. Split at a point that lets the second sentence open with its own subject, not with "So" or "And".
- Put the warning or condition before the step it guards: "If hot oil touches your skin, injuries can occur."
- Keep "the" and "a": "Remove backup file" reads two ways. "Remove the backup file" reads one.
- Give each word one meaning and one job, then keep it. If "check" means inspect, don't also use it for restrain.
- Pick one word per action and stick to it: "start", not "start" here and "initiate" there.
- Write procedures as direct commands, never as narration and never in the passive: "Install the component", not "the component must be installed".
- Avoid "-ing" words where you can.

## Give every sentence one reading (Global English)

- Keep words like "only" and "not" next to the word they change: "only fails on growth" and "fails only on growth" say different things.
- Break up long noun strings: "the proto import budget check script" becomes "the script that checks the proto-import budget".
- Make every "it", "they", and "this" point at one obvious thing. Repeat the noun when in doubt. Never use "this", "that", or "which" to point at a whole clause: "The pointer can go stale. That is a weaker guarantee." becomes "A pointer that can go stale is a weaker guarantee."
- Keep "where" for a place, which includes a place in a document or in code. For a condition, write "if": "Where the tool cannot write the file back, it keeps the ref" becomes "If the tool cannot write the file back, it keeps the ref". A "when" that states a condition stays.
- Don't drop verbs: "Phase 1 moves the converters and Phase 2 the runtime" leaves Phase 2 without one. Give it one.
- Keep the small words that show structure, such as "that" in "Ensure that the switch is off". Never trade clarity for word count.
- Repeat the article in a series when it prevents a misread: "the client and the host", not "the client and host", when they are two things.
- Say which parts "and" or "or" joins when a sentence can group two ways. "Both...and", "either...or", and "if...then" are free disambiguators.
- Prefer a period to a semicolon, and a new sentence or a comma to an em dash. Keep the semicolon or em dash if it does work a split would lose, such as a deliberate inversion, and keep that sentence's wording too, whatever the mannered-prose and dropped-verb rules say. Don't swap in an en dash or a hyphen as a dash.
- Make text in parentheses a full grammatical unit or its own sentence. Never form plurals with "(s)".
- No slashes: write "a, b, or both" instead of "a/b" or "and/or".
- Call each thing by one name, everywhere. A doc that says "the gate", "the ratchet", and "the budget check" for one thing teaches three things. Give a numbered record its label every time: "ADR 024 reverses the claim in ADR 016", not "024 reverses 016's claim". Don't churn what didn't change.
- Skip idioms, colloquialisms, Latin abbreviations, and metaphors.

## Cut the AI tells

These patterns mark text as machine-written. Scan for each one, then rewrite. Keep the meaning and the intended tone.

### Content

- **Superficial "-ing" phrases.** "highlighting...", "ensuring...", "reflecting...", "showcasing...", "fostering...". Delete them, or expand them with a real source.
- **Vague attributions.** "Experts believe", "Industry reports suggest", "Some critics argue". Name the source or delete the claim.
- **Say what it does, not how it feels.** "the database stays close at hand", "SQL you can read", and "types that follow your schema" describe a feeling. Name the mechanism or a number instead: "`.toSQL()` returns the exact string sent to the database", "a column rename fails the build". Ask what the sentence tells the reader to do or know, then write that. If you can't restate it as a concrete instruction, fact, or number, cut it. If the sentence could appear unchanged in another project's docs, it says nothing about this one. Cut it.
- **Generic conclusions.** "The future looks bright." State specific plans or facts.

### Language

- **AI vocabulary.** Additionally, crucial, delve, enduring, enhance, fostering, garner, interplay, intricate, landscape (abstract), leverage, name (as a verb for what a document or a thing does: write "lists" for several things, so "every item names the paths it binds" becomes "every item lists the paths it binds", and "identifies" or "notes" for one thing, as in "the error message identifies the missing flag"; write "mentions" or "refers to" for a text that cites a thing by its name, as in "the skill mentions the `AskUserQuestion` tool", "specifies" for a setting that gives a value, and "passes" for an argument; a person still names a source or a file), pivotal, showcase, tapestry (abstract), testament, underscore, vibrant, wholly. Replace with plain words.
- **Fancy ways to say "is".** "serves as", "stands as", "boasts", "features". Say "is" or "has".
- **"Not just X, but Y."** State the point directly.
- **Clipped contrast.** A sentence that gives a reason and ends by denying another with ", not Y": "We rejected it on cost, not correctness", "Option 3 fails on timing, not merit". Give the denied reason a sentence and a verb of its own, and claim no more than the original did: "We rejected it because of its cost. Its correctness was not the reason." An instruction that tells the reader which of two things to use stays: "Run `uv run`, not `python3`."
- **Contrast by denial.** "X, not Y" that describes a thing by what it is not: "the drift is structural, not incidental", "the refusal is the point, not a side effect". Keep the denial only if the document raises Y, or the reader would otherwise assume Y. If Y is only the opposite of X, the denial makes no claim of its own, so state X alone: "the drift is structural". If two such contrasts in one paragraph both stay, give the second denial a sentence and a verb of its own, as "Clipped contrast" does.
- **Verdict sentences.** A short sentence that only rates the sentence before it, often with "That is" or "is real": "That is the point.", "The gap is real.", "That is the current failure, written down instead of fixed." Put the rating in the sentence that carries the fact: "The hook fails on a fork. That is the real cost." becomes "The real cost is that the hook fails on a fork." Delete a verdict that adds no fact.
- **Empty emphasis.** "Own", "exact", "the one", "whole", and "precisely" added for force: "the tool's own writer", "the exact condition", "the one place a reader looks". Drop the word. Keep it if it separates two things the reader could confuse: "each skill keeps its own `pyproject.toml`".
- **Rule of three.** Don't force ideas into groups of three. Use the natural number.
- **False ranges.** "from X to Y" where X and Y aren't on a meaningful scale. List the topics directly.
- **Excessive hedging.** "could potentially possibly be argued that it might" becomes "may".
- **Adverbs propping up a weak verb.** "runs quickly" becomes "is fast" or the number. "significantly improves" becomes the measured delta. Pick the stronger verb.
- **Abstract metaphor nouns.** Substrate (base), wedge, wedge in (add), vector (way, method), locus, vantage, nexus, primitive as a noun, harness as a metaphor, surface as in "API surface", bedrock, scaffolding as a metaphor, modality, paradigm, gold-plating (more than the job needs), ratchet as a metaphor (the mechanism's real name, or a limit that only tightens), evacuate for moving code (move out), endgame (the last phase), north star, flywheel, bet (decision, assumption). These read as technical, but a plainer concrete word usually exists. Pick the concrete word.
- **Mannered prose.** Metaphor or flourish when a literal phrase exists: aphorisms ("wire it or delete it"), rhetorical fragments for effect, personified code ("the plan holds it"), figurative verbs ("rides along", "stands on"), contest verbs for options ("Option 1 loses", "CI wins over hooks"), money verbs for cost or worth ("buys tidiness", "earns a delegation"), a place that stands for a relation ("the same failure, one layer up"), and stock framing phrases ("Three forces apply."). Say which option the document chose, what the change gains, and which layer. "A dial worth turning" becomes "a parameter worth varying". Say what you mean. The table after this list gives more families. A figurative word that the document uses as the name of a thing stays, as the one-name rule says.
- **Over-compression.** Dropped articles, verbless fragments, symbol-speak, and abbreviations that make the reader decode instead of read. "Parser rejects bad date → exit 2, no write" becomes "The parser rejects a bad date, then exits with code 2 without writing anything." Write whole sentences with their articles and verbs, and spell out arrows and abbreviations.

| Family | Tell | Write |
|---|---|---|
| A place verb for where a thing is kept or recorded | "the setting lives in the shared config", "a fix lands in the skill", "a backlog item holds the question" | "is in", "is merged into", "records" |
| A speech verb for output | "if the sync fails, the session says so" | the message, and where it appears |
| Sound for reporting | "scope rots loudly", "kept that quiet" | "is reported", "was not reported" |
| Decay for staleness | "the index rots", "the declaration decays" | "goes stale", "becomes wrong" |
| Structure | "the block is load-bearing" | "the block is required" |
| A half with no name | "the other half of the problem" | the name of the part |
| A hazard | "leaves the same trap", "the failure is a phantom" | "leaves the same fault", "the failure cannot happen" |
| A verdict verb for a decision | "ADR 023 stands", "the character class goes" | "ADR 023 is unchanged", "this change removes the character class" |
| A possessive with an infinitive | "that is the maintainer's to decide" | "the maintainer decides that" |
| The document remarking on itself | "this ADR does not pretend otherwise", "stated here rather than discovered later" | delete it |
| A trailing "included" | "security fixes included" | "including security fixes" |

### Sentence shape

Each of these makes the reader rebuild a relation that the writer left out.

- **Stranded verbs.** The tell is a sentence, or a clause before a pause, that ends on a verb whose object came earlier: "a shipped tool never rewrites a sentence the agent wrote", "admit an edit the tool reverses", "a tool may write what it owns", "a client needs a fact only the server holds". The reader reaches the verb and has to look back for its object. Rewrite by the job the clause does. If the clause states a condition, write the condition first and give the verb its object: "if the agent wrote the sentence, a shipped tool never rewrites it", "if the tool reverses the edit, admit it". A "what" clause is a tell only if the clause sets the limit of a rule. Two things mark that. The sentence is a command, or uses "may", "must", "can", "only", or "never". And "what" stands for the things that the action acts on, so "whatever" could replace it with no change of meaning, as in "a tool may write what it owns". A "what" clause that poses a question to answer fails the second test and stays: "check what the command printed". The reader must work out the limit before acting, and the clause does not state the thing it limits. If the document identifies the thing, name it and put the condition first: "if a tool owns a file, the tool may write that file". If the document gives no noun for the thing, do not pick one. Use "anything" with a participle: "a tool may write anything owned by that tool". Any other "what" clause stays: "the opposite of what it promises", "a diff shows what a change became". If a clause after a noun only identifies the thing, use the noun for the thing if one exists ("an implementation detail of the server"). Otherwise use a passive participle, with the actor if the document gives one: "a sentence written by the agent", "a file generated by the build". If the subject is "it" or "they", repeat its noun: "the files it created" becomes "the files created by the installer". A preposition can be stranded in the same way: "a cap the result does not depend on", "the text the samples ran on". Make the thing the subject of its clause, or use a participle: "a cap that does not affect the result", "the text used by the samples". If neither reads naturally, leave the clause, because "on which" is worse. Adding "that" does not fix it: "a sentence that the agent wrote" still ends on the verb. Four shapes stay as they are. A verb that takes no object is not stranded: "If the count exceeds the budget, CI fails." A clause whose subject is "you" or "we" stays, because "the branch created by you" is worse than "the branch you created". A clause after a noun stays if its "it" or "they" is the subject of the same sentence, because "every item lists the paths bound by that item" is worse than "every item lists the paths it binds". This shape does not cover "anything". The fourth shape is the clause that "Negation on a noun" writes for a class: "PRs that humans aren't reviewing".
- **Negation on a noun.** "changes nothing", "an assumption nobody had examined", "nothing else holds the lock", "leave no sentence open to two readings". A negative word ("nothing", "nobody", "no one", "none", "neither", "nowhere"), or "no" before the object of any verb except "has", "is", and "needs" ("builds no virtualenv", "carries no version"), does the verb's job, and the sentence reads as a slogan. First try to say what is true instead: "give every sentence one reading", "only the daemon holds the lock". Otherwise negate the verb: "does not change anything", "is not recorded anywhere", "the two loaders do not check it". If the negative word was the subject, the active form needs an actor. If the negative subject is a class, the class is the actor: "no human reviews these PRs" becomes "humans do not review these PRs", and after a noun, "PRs that humans aren't reviewing". If the sentence says "nothing here", the thing that "here" stands for is the actor: "this ADR does not depend on the answer", "this repository cannot run the declaration". If the document does not show which thing "here" stands for, keep "nothing here". If the document gives no actor, use the passive: "an assumption that had not been examined". The commonest case is the tag that closes a sentence, as in "the pin can drift, and nothing checks it". The passive keeps the claim as wide as "nothing" made it, so use the passive and repeat the noun: "and the pin is not checked". Six shapes stay. "No" after "has", "is", "there is", "needs", or "with" is ordinary English: "has no lockfile", "needs no setup", "with no project at the root". A fixed idiom stays: "no longer", "takes no arguments". "Nobody" or "no one" with "has to" or "needs to" stays, because the passive is worse: "so nobody has to remember it". A warning stays, a sentence that tells the reader about a loss they cannot undo: "This command keeps no backup." A negative subject stays if the document gives no actor and the verb has no passive: "nobody can guarantee the order", "nothing else moves". A report of what a search or a tool found stays, because "the agent reported no instructions" and "the agent did not report instructions" say different things.
- **Flattened logic.** "And", or a full stop, between two facts when one causes, prevents, allows, or follows the other leaves the reader to work out how they relate. "The checkout aborts and changes nothing" does it, and so does "the checkout aborts and does not change anything". Write the relation with the word that states it, such as "because", "so", "so that", "before", "until", "unless", or "but": "the checkout aborts before it changes anything". A fact with its cause or its consequence is one thought, so the one-thought-per-sentence rule keeps them in one sentence. Keep "and" for facts that are parallel. A positive statement joined by "and" to a negative statement about the same subject is rarely a pair of parallel facts. If the negative limits what the positive would lead the reader to expect, write "but": "the tool reports and never edits" becomes "the tool reports but never edits", and "this ADR postpones the check and does not reject it" becomes "this ADR postpones the check but does not reject it". If the negative follows from the positive, write "so": "the report is advisory, so it never blocks". Keep "and" if neither holds: "the tool reads the manifest and does not cache it". Two negatives are parallel and keep "and": "the tool does not log the password or write it to disk". Two commands in a procedure take a sentence each, as the STE layer says, and need no connective: "Pass a fixture root. Do not call `chdir`." Connect only what the document, or the code it describes, establishes, as "Keep the meaning when you rewrite" says. If you cannot tell how two facts relate, leave the "and", and still apply the other rules to each fact.
- **Connective openers.** A sentence that opens with "So", "And", "But", or "Yet" is usually one sentence split in the wrong place, and the split rules in the STE layer produce such sentences. Rejoin it to the sentence before, or put the cause first with "because": "The id is shared. So there is no redundancy." becomes "Because the id is shared, there is no redundancy." A joined sentence that runs past the length limit but parses on the first read is better than the pair. One such opener in a paragraph is fine.

The fixes in this section produce passives, and a run of passives is a tell too. Compare each fix with the sentence it replaced, and restore the original if the fix opens with a dummy "it" ("it has not been stated what a skill owes"), ends on "by any" or "by anyone" ("a copy that will never be deleted by any branch"), or puts a subject of more than about eight words before a passive verb. Do not leave passives made by these fixes in two sentences running. Find the actor for one of them, or leave one as the author wrote it.

### Style

- **Colon overuse.** A colon is fine before a list or an example. As a mid-sentence connector it adds nothing. "If you're coming from traditional automation: instead of registering event handlers, you describe conditions" leans on the colon and on comparison framing. "Describing when the scheduler should fire works best as plain English" says the same with neither.
- **Boldface overuse.** Don't bold every proper noun or acronym.
- **Inline-header lists.** The tell is a bold label and colon that restates the line: "**Performance:** Performance improved...". Convert those to prose. A bold lead-in that ends in a period, labels the item, and is followed by new detail ("**Schema in TypeScript.** Tables live in one file.") is fine.
- **Decorative emoji.** Remove them from headings and bullets.
- **Curly quotes.** Use straight quotes.

### Chatbot residue

- **Chatbot phrases.** "I hope this helps!", "Let me know if...", "Of course!", "Certainly!", "Found the smoking gun!" Remove them.
- **Sycophantic tone.** "Great question! You're absolutely right!" Respond directly.

## Question each number before you check it

A count or measurement of something that changes goes stale when its source moves, and a reader who counts under a slightly different question gets a different answer. Checking that a number is true does not show that the prose needs it. Before you check a number, ask how important it is to the message:

1. If the number can be left out and the remaining prose loses no clarity, drop it. A command that lists the things counted, or the names of the things themselves, usually carries the point.
2. If not, look for a more durable way to say it: "an overwhelming majority", not "20" or "75%".
3. If the number itself is what conveys the message, keep it and hedge it: "48 violations as of this writing". A hedge says when the number was true, and covers only the figure it is attached to. The exception is a block that opens by stating when and with what it was measured: it hedges every number in it, parts and remainders included, so leave that block whole.

Where no durable wording keeps what the reader needs, go to step 3. Where "Cut the AI tells" asks for a number, it means one that reaches step 3. A commit message, a PR description, or a release-notes entry under its version is dated by its commit or release, so a number kept there needs no hedge.

Outside such a block, a number repeated from it or derived from another, such as a part, a remainder, "the other 8", or "its ninth", is a separate number. Ask again. So is a count of what one change added or fixed ("gains 11 suppressions"): a reader recounts the tree as it stands.

Leave these numbers alone. An identifier does not go stale: an issue or ADR number, a version, a date, a commit hash. A number that is itself the rule is the message: a line-length limit, a threshold, a default, a value an instruction tells the reader to use, the output a tutorial tells the reader to expect.

A count that restates a list the text then gives ("three rules", then their names) falls under step 1 only if the list can grow: the count goes stale when the list gains an item. A count of a fixed list, such as the terms of a recorded decision, stays.

Apply these steps to prose you draft. In prose someone else wrote, report the number and whether it still holds, and leave it as written.

## Voice and project specifics

- Where a template or another skill fixes a document's form, that form takes precedence over this skill. For an ADR, the template is the Format section of `phx:writing-adrs`, so leave every heading in the ADR as written, punctuation included, along with its **Pros:**, **Cons:**, and **Risks:** labels and the keys of its frontmatter. The `summary` value is prose, so this skill applies to it, but it stays the one sentence that the template asks for. In any document, search the repository for a heading's anchor before you rename it, and leave the heading alone if a link targets it.
- Leave a sentence verbatim where another document quotes it, and leave quotations inside the document verbatim too. A copy that a tool generates from the sentence, such as an index row built from a `summary`, is not a quotation: change the source and regenerate the copy. Before you reword a sentence in a document that others cite, such as an ADR, search the repository for a short, distinctive phrase from it. Hard-wrapped files split sentences across lines, so a search for the whole sentence can miss.
- PR descriptions and commit messages are writing too. Every layer except Diátaxis applies to them. A PR body is a briefing that a reviewer can read in under a minute. Do not paste logs, SHA lists, or metric tables. Link them.
- Product UI strings are not documentation. Use your product's copy guidelines for those.
- Write real paths. Make every tree claim, and every count or measurement that survives "Question each number before you check it", true at the commit that lands it. Include the command that regenerates it, or if no command does, say when and how it was measured.

## Worked example

Before:

> Configuration of the proto import ratchet budget script parameters is performed via budget.json. Note that it's important to remember that running with --write, which updates the committed budget to reflect the current count, should only be done when lowering it. If exceeded, CI fails.

After:

> `budget.mjs` reads the committed budget from `budget.json` and counts the files that import protos. If the count exceeds the budget, CI fails. `budget.mjs --write` sets the committed budget to the current count. Run it only to lower the budget.

The actor, the count, and the condition come from reading `budget.mjs`, not from guessing. Without the code to hand, keep the original's wording for them.
