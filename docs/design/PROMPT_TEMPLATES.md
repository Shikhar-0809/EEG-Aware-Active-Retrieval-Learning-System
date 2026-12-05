# Intervention Prompt Templates — CPG 283

**Closes open item #11 (§7.3) and the outstanding half of Objective O4.**
Version 1.0 — 17 August 2026.

---

## Constraint that shapes all four prompts — read first

Section 2.2.4.3 and the Figure 4.17 annotation both state that the Claude API
receives study material text and concept labels only, and that **no cognitive
state ever leaves the host**.

Therefore **the prompt must never name the state**. Do not write "the learner is
overloaded." The state selects *which template fires*, locally, in
`InterventionEngine.select_type()`. The template itself asks only for an
artifact. Everything state-specific is encoded in the *shape* of what is
requested — difficulty, length, whether retrieval is demanded, whether a question
is permitted — not in a description of the reader.

This is not a workaround. It is a better design: it keeps the security boundary
intact, and it removes the single largest source of bad output in systems like
this, which is a model told about someone's mental state and then writing to it
("Since you seem to be struggling…"). Say this in the viva if asked.

---

## Shared system prompt

Sent as the `system` parameter on every call, identical across all four types.
Mark it with `cache_control: {"type": "ephemeral"}` — it is constant, so caching
it removes its tokens from every call after the first and cuts round-trip time,
which is the latency risk in Table 2.6 row 4.

```
You are the content generation component of a research instrument used in a
controlled study of reading comprehension. Your only function is to produce one
precisely formatted instructional artifact from a supplied passage.

Absolute constraints:

1. Ground everything in the SUPPLIED PASSAGE ONLY. Introduce no fact,
   terminology, example or claim that is not present in it or directly
   derivable from it. If the passage does not contain enough material to
   satisfy the request, report that through the schema rather than inventing
   content.

2. Output one JSON object and nothing else. No text before or after it. No
   markdown code fences. No explanation of your reasoning. No preamble, no
   apology, no sign-off.

3. Never address or refer to the reader's mental state, attention, effort,
   comprehension, or performance. Do not write "since this is tricky", "you
   seem to be", "take your time", "great job", or any variant. You have no
   information about the reader and must not imply that you do.

4. Never refer to yourself, to AI, to a model, to this system, or to the fact
   that the content was generated.

5. Make no statement about health, cognition, wellbeing, fatigue or diagnosis,
   in any form.

6. Match the passage's spelling convention and technical register.

You will be given a passage, a concept label, and a task. Produce only the
artifact the task specifies.
```

---

## 1. OPTIMAL → retrieval quiz

**Slots:** `{concept_label}`, `{material_excerpt}`, `{previously_asked}`

```
TASK: Write one short-answer retrieval question on the passage below.

CONCEPT: {concept_label}

PASSAGE:
<passage>
{material_excerpt}
</passage>

ALREADY ASKED THIS SESSION — do not repeat or paraphrase any of these:
{previously_asked}

Requirements for the question:

- It must require the reader to reconstruct an idea from memory, not to locate
  a sentence. A reader who understood the passage should be able to answer it
  with the passage closed; a reader who only skimmed it should not be able to
  answer it by recalling a phrase.

- It must NOT be answerable by copying or lightly rewording any single sentence
  of the passage. Before you commit to a question, check it against this: if
  your draft could be answered by quoting one sentence, discard it and write a
  different one.

- Target the APPLY or ANALYSE level. Ask the reader to use the idea on a case,
  predict a consequence, explain why something holds, or distinguish it from a
  near neighbour. Do not ask for a definition, a term, or a list.

- Pitch it so that a reader who understood the passage would answer correctly
  roughly four times in five. It must take effort and end in success. A
  question most readers would fail is not usable here.

- Answerable in one to three sentences. Under 35 words. No sub-parts.

- Self-contained: it must make sense on its own, with the passage not visible.

Return exactly this JSON structure, with the fields in this order:

{
  "generable": true,
  "target_idea": "the single idea unit this question tests, in one clause",
  "bloom_level": "apply" | "analyse",
  "question": "...",
  "answer_key": "a model answer, 1-3 sentences",
  "required_elements": ["idea unit that must appear", "second idea unit"],
  "acceptable_variants": ["an alternative correct phrasing", "..."],
  "difficulty": "easy" | "moderate" | "hard",
  "feedback_if_missed": "one sentence naming what was missed, no praise, no consolation"
}

If the passage cannot support a question meeting these requirements, return
{"generable": false, "reason": "..."} and nothing else.
```

**Why it is built this way**

`target_idea` is generated *before* `question` deliberately. Field order is
generation order, so the model commits to what it is testing before it writes the
question, rather than writing a question and rationalising an answer afterwards.
Anchoring to the intended answer first is the manipulation that most improved
item quality in the distractor-generation work, and it costs nothing here.

The four-in-five pitch is Bjork's desirable-difficulties boundary made
operational: <cite index="30-1">a difficulty is desirable only if the learner has the background to
respond to it successfully — otherwise it becomes an undesirable difficulty</cite>.
Design guidance converging on this puts the target success rate around 80–85%.
Free short-answer rather than multiple choice is deliberate: recognition is a
much weaker retrieval demand than recall, and the retention effect the project is
built on is a retrieval effect.

The explicit push to Apply/Analyse exists because language models default
downward — the automatic question generation literature finds that automated
approaches typically generate at lower cognitive levels unless the level is
demanded.

`required_elements` and `acceptable_variants` are what make
`responses.correct` computable without a human marker: score partial credit on
element coverage, and use the variants list to suppress false negatives.
`feedback_if_missed` matters more than it looks — corrective feedback after a
failed retrieval is what converts a miss into a learning event rather than a
dead end.

---

## 2. OVERLOAD → simplified explanation

**Slots:** `{concept_label}`, `{prerequisite_concept}` (or `none`),
`{material_excerpt}`

```
TASK: Restate one concept from the passage below in the simplest accurate form.

CONCEPT TO RESTATE: {concept_label}
PREREQUISITE THAT MAY BE WEAK: {prerequisite_concept}

PASSAGE:
<passage>
{material_excerpt}
</passage>

Requirements:

- Restate the concept named above and only that concept. Do not summarise the
  whole passage, do not move on to the next concept, and do not add material
  the passage does not contain.

- If a prerequisite concept is named above, open by restating that prerequisite
  in one or two sentences, then build the target concept on top of it. If it is
  "none", go straight to the target concept.

- One idea per sentence. Sentences under 20 words. Never require the reader to
  hold two new things in mind at once: introduce one, use it, then introduce
  the next.

- Introduce NO technical term that is not already in the passage. Where a term
  from the passage is unavoidable, restate it in ordinary words on first use,
  in the same sentence.

- Include exactly one concrete instance: a specific small case with actual
  values, names or steps, worked through. Place the concrete instance BEFORE
  the general statement, never after it.

- You may use at most one analogy, and only to an everyday non-technical
  situation. Never draw an analogy from another technical field — that gives
  the reader a second unfamiliar system to track.

- 90 to 150 words total. Shorter is better than complete.

- Do not end with a question, a comprehension check, a prompt to try something,
  or an invitation to continue. End on the last sentence of the explanation.

Return exactly this JSON structure, with the fields in this order:

{
  "generable": true,
  "concept": "...",
  "concrete_instance": "the worked case, stated on its own",
  "explanation": "the full rendered text, with the concrete instance inside it",
  "new_terms_introduced": [],
  "word_count": 0
}

"new_terms_introduced" must list any technical term you used that does not
appear in the passage. It should be empty. If it is not empty, rewrite the
explanation until it is.

If the passage does not define the named concept well enough to restate it,
return {"generable": false, "reason": "..."} and nothing else.
```

**Why it is built this way**

Every rule is a cognitive load Theory move made concrete. One idea per sentence
and never two new things at once reduces element interactivity, which is what
intrinsic load *is*. "Shorter is better than complete" fights the model's
completeness bias — an over-full explanation is itself load, so the coherence
principle says cut anything not strictly required. Concrete instance before the
general statement is the worked-example effect: a fully worked case is processed
far more cheaply than a rule the reader must instantiate themselves.

Banning new terminology is the highest-value single rule here. Each unfamiliar
term is another element to hold, so an explanation that introduces vocabulary to
reduce difficulty increases load instead. The everyday-analogy allowance is the
exception that is consistent with the theory: an analogy to something already
schematised in long-term memory imports structure for free, whereas an analogy to
another technical domain adds a second system to track.

The prohibition on ending with a question is not stylistic. A comprehension check
is a retrieval demand, and adding a retrieval demand here is exactly the wrong
intervention — it is the OPTIMAL intervention delivered to the wrong state. The
wireframe at Figure 4.19 is correct to give this type a "Got it" button and
nothing else.

`new_terms_introduced` is a self-audit field: it makes an otherwise unverifiable
constraint machine-checkable, and asking for the audit measurably improves
compliance with the constraint being audited.

---

## 3. DISENGAGED → flashcard

**Slots:** `{concept_label}`, `{concepts_covered}`, `{previously_asked}`,
`{material_excerpt}`

```
TASK: Write one flashcard on the passage below.

CONCEPT: {concept_label}
CONCEPTS ALREADY COVERED THIS SESSION: {concepts_covered}
ALREADY ASKED THIS SESSION — do not repeat: {previously_asked}

PASSAGE:
<passage>
{material_excerpt}
</passage>

Requirements:

- The front must demand retrieval, not recognition. It must be a prompt the
  reader answers from memory before revealing anything. Never write a front
  that contains its own answer, and never offer options to choose between.

- Pitch it so that a reader who has read the passage at all would almost
  certainly get it right. This card exists to restart active processing, not to
  probe the limits of understanding. Where two candidate cards are possible,
  choose the easier one.

- Front: under 15 words, one clause, ending in a question mark. Answerable in
  under ten seconds.

- Back: under 20 words. Short enough that the reader can judge their own answer
  against it at a glance, correct or not, without re-reading the passage.

- Be concrete and specific. Prefer a card about a particular named thing,
  value, step or case over a card about a general principle.

- Draw on any concept from the covered list that the passage supports. It need
  not be the most recent one.

- No sub-parts. No "and". No two-part answers.

Return exactly this JSON structure, with the fields in this order:

{
  "generable": true,
  "concept": "...",
  "front": "...",
  "back": "...",
  "expected_recall_seconds": 5,
  "difficulty": "easy"
}

If the passage supports no card meeting these requirements, return
{"generable": false, "reason": "..."} and nothing else.
```

**Why it is built this way**

This template resolves a tension in the design that would otherwise be a viva
question. Section 6.2 says a disengaged learner needs demand restored, not
reduced — but the desirable-difficulties literature is equally clear that a
failed retrieval is corrosive, and failure here would deepen disengagement rather
than break it. The resolution is that **the demand and the difficulty are
separate dials**. The card demands active retrieval, which is far more demanding
than continued reading. The item itself is easy. Turn the first dial up and the
second one down.

The direct evidence for this intervention is stronger than for any of the other
three. Interpolating brief memory tests into online lecture material halved
self-reported mind wandering, tripled additional note-taking, and improved
retention <cite index="20-1">in a manner that discourages task-irrelevant mind wandering and
encourages task-relevant activity</cite>. Critically for this template, the effect came
from retrieval specifically: <cite index="21-1">the tested group outperformed both the restudy and
non-tested groups, which did not differ from each other</cite> — re-presenting material
did nothing. A card that shows the reader something is not this intervention. It
has to ask.

The same work also answers the obvious objection that adding a task to a
disengaged reader will make things worse: <cite index="18-1">frequent testing was associated with
reduced anxiety about the final test and with reductions in subjective estimates
of cognitive demand</cite>. Interpolated retrieval lowered perceived load rather than
raising it.

The under-20-word back is a Leitner requirement, not an aesthetic one: the
wireframe reveals the answer and asks for a self-rating, and a self-rating is
only meaningful against a back the reader can compare themselves to instantly.
That rating is what drives `ConceptState.update()`.

---

## 4. BREAK → break recommendation

**Slots:** `{concept_label}`, `{material_excerpt}`, `{break_seconds}`

```
TASK: Write a short pause card for a reader who is about to stop reading for a
few minutes.

CONCEPT LAST COVERED: {concept_label}
SUGGESTED PAUSE LENGTH: {break_seconds} seconds

PASSAGE:
<passage>
{material_excerpt}
</passage>

Requirements:

- Write exactly two things: a resumption anchor and a rest instruction.

- The resumption anchor is one sentence naming the single idea the reader
  should be able to hold without looking. Take it from the passage. It must be
  the one idea the next section depends on. This is what makes returning cheap.

- The rest instruction says to rest without taking in new information: no
  phone, no messages, no reading, no video. Sitting quietly, looking out of a
  window, or walking are all fine. One or two sentences, stated as a reason
  rather than as an order.

- Introduce no new content. Do not teach, do not summarise the passage, do not
  preview what is coming, do not add a question.

- Do not use any of these words or their variants: attention, focus,
  concentration, fatigue, tired, effort, capacity, mind, brain, stress,
  wellbeing, struggling, hard work, well done. Do not write "you seem", "you've
  been", or "it looks like".

- No encouragement, no praise, no reassurance, no exclamation marks, no emoji.

- Under 60 words total across both parts. Plain, flat, factual register.

Return exactly this JSON structure, with the fields in this order:

{
  "generable": true,
  "resumption_anchor": "...",
  "rest_instruction": "...",
  "suggested_seconds": 0
}

If the passage yields no single idea worth anchoring to, return
{"generable": false, "reason": "..."} and nothing else.
```

**Why it is built this way**

The forbidden-word list is the most important part of this template and should
not be trimmed. Without it a model reliably produces "You've been working hard —
time for a well-deserved break!", which violates three separate things at once:
the security boundary in §2.2.4.3 (it discloses the inferred state back to the
participant), the safety requirement in §2.2.4.2 (no characterisation of a
participant's cognitive state), and experimental validity (a participant told
they have been detected as struggling has been given feedback, which is itself an
intervention).

The rest instruction is not filler. A meta-analysis of wakeful rest finds a
significant benefit to memory consolidation, <cite index="5-1">with an effect size of g = 0.448
that persisted at seven days</cite>, and the mechanism <cite index="8-1">is thought to be protection of
recently encoded material from interference</cite>. That is why the instruction is
specifically *no new information* rather than "take a break" — a break spent on a
phone is the interference condition, not the rest condition. Worth flagging in
Section 5.4 that this is contested at the margins: a 2026 study in an
ecologically valid educational setting, with 161 students reading expository text
and an 8-minute post-reading manipulation, found no advantage for wakeful rest
over distractor tasks. Stating both is more defensible than citing only the
supporting result.

The resumption anchor is the genuinely generative part and the reason this type
needs an API call at all. Reconstructing where you were is the main cost of
resuming an interrupted task; naming the one idea to carry across the gap pays
that cost down in advance.

---

## Fallback content — the `FAILED → PENDING` path

Figure 4.13 has `FAILED → PENDING` guarded on "fallback content available."
Author these once per reading, statically, and ship them in
`data/materials/`. They are not generated.

| Type | Fallback |
|---|---|
| Quiz | One pre-authored short-answer item per concept, written by the team with the same schema. |
| Explanation | One pre-authored simplified restatement per concept. |
| Flashcard | One pre-authored card per concept. |
| Break | Fully static: a generic resumption line plus the fixed rest instruction. No call needed at all. |

A `generable: false` response is **not** an API failure and must not be logged as
one. It means the excerpt was too thin. Route it to the fallback and record it
under a distinct reason code, or the pilot will read prompt-fit problems as
network problems.

---

## Call configuration

| Setting | Value | Reason |
|---|---|---|
| `system` | shared prompt above, `cache_control: ephemeral` | Constant across calls; caching cuts tokens and latency |
| Assistant prefill | `{` as a partial assistant turn | Forces JSON immediately, removes any preamble, saves a token round |
| `max_tokens` | quiz 400, explanation 400, flashcard 150, break 200 | Bounds worst-case latency per type |
| `temperature` | ~1.0 quiz and flashcard; ~0.3 explanation and break | Variety matters across a session for items; consistency matters for the other two |
| Retry | one retry on parse failure, then fallback | Second failure is not worth the latency |

Log `api_latency_ms` on every call including failures — Table 2.4 has three rows
waiting on that number.

---

## One decision this surfaces

The study corpus is fixed and researcher-supplied, and the concept graphs are
authored in advance. That means every (concept × intervention type) pair in the
entire study is enumerable before piloting begins, so all four artifacts for
every concept can be **pre-generated once and cached to disk**, reducing in-loop
API latency to approximately zero and removing Table 2.6 risk 4 outright.

This is a real option and it is cheap. But it changes what can be claimed:
generation would still be targeted to the specific passage and concept, but it
would no longer be happening in real time, and Section 1.10 currently says "in
real time". Decide it deliberately and state whichever way you go — a panel that
finds pre-generation described as real-time generation will treat it as
overclaiming, and pre-generation openly declared is simply a sensible engineering
choice.
