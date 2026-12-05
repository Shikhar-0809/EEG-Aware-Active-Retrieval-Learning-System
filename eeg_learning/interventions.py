"""Intervention engine and LLM clients - Gemini (default) and Claude, config.LLM_PROVIDER (§7, PROMPT_TEMPLATES.md).

Security boundary: the prompt never names the learner's state. The state only
selects which template fires (``select_type``); the API receives study text,
a concept label and a task - never EEG data, state, or participant identity.
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Optional

from . import config, protocol
from .classifier import State

log = logging.getLogger("interventions")

STATE_TO_TYPE = {
    State.OPTIMAL: "quiz",
    State.OVERLOAD: "explanation",
    State.DISENGAGED: "flashcard",
    State.BREAK: "break",
    State.NOT_OPTIMAL: "explanation",   # two-state mode: cause unknown; a re-explanation is the gentler card
}
URGENT = {"explanation", "break"}
# interventions.trigger_kind -> the trigger source named in reports (hybrid Part 2.5). The stored
# values stay as they were; trigger_detail holds the lapse cause or the behaviour rule.
TRIGGER_SOURCE = {"state": "eeg_state", "lapse": "eeg_lapse", "behaviour": "behaviour", "timer": "timer",
                  "random": "random_schedule"}
ADAPTIVE_KINDS = ("state", "lapse", "behaviour", "timer")     # what a yoked Random part copies

# ---------------------------------------------------------------- prompts
SYSTEM_PROMPT = """You are the content generation component of a research instrument used in a
controlled study of reading comprehension. Your only function is to produce one
precisely formatted instructional artifact from a supplied passage.

Absolute constraints:

1. Ground everything in the SUPPLIED PASSAGE ONLY. Introduce no fact,
   terminology, example or claim that is not present in it or directly
   derivable from it. If the passage does not contain enough material to
   satisfy the request, set "generable" to false and give the reason, rather
   than inventing content.

2. Never address or refer to the reader's mental state, attention, effort,
   comprehension, or performance. Do not write "since this is tricky", "you
   seem to be", "take your time", "great job", or any variant. You have no
   information about the reader and must not imply that you do.

3. Never refer to yourself, to AI, to a model, to this system, or to the fact
   that the content was generated.

4. Make no statement about health, cognition, wellbeing, fatigue or diagnosis,
   in any form.

5. Match the passage's spelling convention and technical register.

You will be given a passage, a concept label, and a task. Produce only the
artifact the task specifies, in the JSON schema provided. When "generable" is
false, fill every other string field with an empty string and every list with
an empty list."""

QUIZ_PROMPT = """TASK: Write one short-answer retrieval question on the passage below.

CONCEPT: {concept_label}
TARGET DIFFICULTY: {difficulty}

PASSAGE:
<passage>
{material_excerpt}
</passage>

DO NOT USE - already asked this session, or reserved for the end-of-reading test.
Do not repeat or paraphrase any of these:
{previously_asked}

Requirements for the question:

- Difficulty: "standard" means the four-in-five pitch below. "easier" means the
  reader recently found this material hard: test a single idea with a concrete
  case and no multi-step reasoning, still from memory, still not a definition.
  "harder" means the reader has answered quickly and correctly: ask for transfer,
  applying the idea to a new case the passage does not describe, still answerable
  from the passage's ideas alone.

- It must require the reader to reconstruct an idea from memory, not to locate
  a sentence. A reader who understood the passage should be able to answer it
  with the passage closed; a reader who only skimmed it should not be able to
  answer it by recalling a phrase.
- It must NOT be answerable by copying or lightly rewording any single sentence
  of the passage. If your draft could be answered by quoting one sentence,
  discard it and write a different one.
- Target the APPLY or ANALYSE level. Ask the reader to use the idea on a case,
  predict a consequence, explain why something holds, or distinguish it from a
  near neighbour. Do not ask for a definition, a term, or a list.
- Pitch it so that a reader who understood the passage would answer correctly
  roughly four times in five. It must take effort and end in success.
- Answerable in one to three sentences. Under 35 words. No sub-parts.
- Self-contained: it must make sense on its own, with the passage not visible.

Field notes: write "target_idea" first - the single idea unit the question tests,
in one clause. "answer_key" is a model answer of 1-3 sentences.
"required_elements" are the 1-3 idea units a correct answer must contain, each as
a short phrase using words a correct answer would naturally use.
"acceptable_variants" are alternative correct phrasings of a full answer.
"feedback_if_missed" is one sentence naming what was missed, no praise, no consolation."""

EXPLANATION_PROMPT = """TASK: Restate one concept from the passage below in the simplest accurate form.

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
  situation. Never draw an analogy from another technical field.
- 90 to 150 words total. Shorter is better than complete.
- Do not end with a question, a comprehension check, a prompt to try something,
  or an invitation to continue. End on the last sentence of the explanation.

Field notes: "concrete_instance" is the worked case stated on its own;
"explanation" is the full rendered text with the concrete instance inside it.
"new_terms_introduced" must list any technical term you used that does not
appear in the passage. It should be empty; if it is not, rewrite the
explanation until it is."""

FLASHCARD_PROMPT = """TASK: Write one flashcard on the passage below.

CONCEPT: {concept_label}
CONCEPTS ALREADY COVERED THIS SESSION: {concepts_covered}
DO NOT USE - already asked, or reserved for the end-of-reading test: {previously_asked}

PASSAGE:
<passage>
{material_excerpt}
</passage>

Requirements:

- The front must demand retrieval, not recognition. It must be a prompt the
  reader answers from memory before revealing anything. Never write a front
  that contains its own answer, and never offer options to choose between.
- Pitch it so that a reader who has read the passage at all would almost
  certainly get it right. Where two candidate cards are possible, choose the
  easier one.
- Front: under 15 words, one clause, ending in a question mark. Answerable in
  under ten seconds.
- Back: under 20 words.
- Be concrete and specific. Prefer a card about a particular named thing,
  value, step or case over a card about a general principle.
- Draw on any concept from the covered list that the passage supports.
- No sub-parts. No "and". No two-part answers."""

BREAK_PROMPT = """TASK: Write a short pause card for a reader who is about to stop reading for a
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
  the one idea the next section depends on.
- The rest instruction says to rest without taking in new information: no
  phone, no messages, no reading, no video. Sitting quietly, looking out of a
  window, or walking are all fine. One or two sentences, stated as a reason
  rather than as an order.
- Introduce no new content. Do not teach, do not summarise the passage, do not
  preview what is coming, do not add a question.
- Do not use any of these words or their variants: attention, focus,
  concentration, fatigue, tired, effort, capacity, mind, brain, stress,
  wellbeing, struggling, hard work, well done. Do not write "you seem",
  "you've been", or "it looks like".
- No encouragement, no praise, no reassurance, no exclamation marks, no emoji.
- Under 60 words total across both parts. Plain, flat, factual register.
- "suggested_seconds" repeats the suggested pause length."""

FORBIDDEN_BREAK = re.compile(
    r"attention|focus|concentrat|fatigue|tired|effort|capacity|\bmind|brain|stress|wellbeing|well-being|"
    r"struggl|hard work|well done|you seem|you've been|it looks like|!", re.I)


def _schema(props: dict) -> dict:
    props = {"generable": {"type": "boolean"}, "reason": {"type": "string"}, **props}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


S, L = {"type": "string"}, {"type": "array", "items": {"type": "string"}}
SCHEMAS = {
    "quiz": _schema({
        "target_idea": S, "bloom_level": {"type": "string", "enum": ["apply", "analyse", ""]},
        "question": S, "answer_key": S, "required_elements": L, "acceptable_variants": L,
        "difficulty": {"type": "string", "enum": ["easy", "moderate", "hard", ""]}, "feedback_if_missed": S,
    }),
    "explanation": _schema({"concept": S, "concrete_instance": S, "explanation": S, "new_terms_introduced": L, "word_count": {"type": "integer"}}),
    "flashcard": _schema({"concept": S, "front": S, "back": S, "expected_recall_seconds": {"type": "integer"}, "difficulty": S}),
    "break": _schema({"resumption_anchor": S, "rest_instruction": S, "suggested_seconds": {"type": "integer"}}),
}
TEMPLATES = {"quiz": QUIZ_PROMPT, "explanation": EXPLANATION_PROMPT, "flashcard": FLASHCARD_PROMPT, "break": BREAK_PROMPT}


class NotGenerable(Exception):
    """The model reported the excerpt was too thin - NOT an API failure (distinct reason code)."""


class ContentRejected(Exception):
    """Output violated a machine-checkable template rule."""


@dataclass
class Generated:
    content: dict
    source: str            # 'gemini:<model>' | 'claude:<model>' | fallback | cache
    latency_ms: float
    reason_code: Optional[str] = None


class ClaudeClient:
    provider = "claude"
    def __init__(self, model=config.CLAUDE_MODEL, timeout=config.CLAUDE_TIMEOUT_S):
        self.model, self.timeout = model, timeout
        self.templates = TEMPLATES
        self._client = None

    @property
    def available(self) -> bool:
        return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))

    def _sdk(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(timeout=self.timeout, max_retries=1)
        return self._client

    def generate(self, itype: str, **slots) -> dict:
        prompt = self.templates[itype].format(**slots)
        last_error = None
        for _attempt in range(2):                     # one retry on parse/rule failure (§ Call configuration)
            # Haiku 5.5 has no server-side refusal fallback, so no fallbacks/beta (V3-9): a refusal
            # raises ContentRejected below and the pre-written card is shown instead.
            resp = self._sdk().messages.create(
                model=self.model,
                max_tokens=config.CLAUDE_MAX_TOKENS,
                system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": config.CLAUDE_EFFORT, "format": {"type": "json_schema", "schema": SCHEMAS[itype]}},
            )
            if resp.stop_reason == "refusal":
                raise ContentRejected("model declined the request")
            text = next((b.text for b in resp.content if b.type == "text"), "")
            try:
                data = json.loads(text)
            except ValueError as exc:
                last_error = ContentRejected(f"unparseable output: {exc}")
                continue
            if not data.get("generable", False):
                raise NotGenerable(data.get("reason", ""))
            try:
                self._validate(itype, data)
                return data
            except ContentRejected as exc:
                last_error = exc
        raise last_error or ContentRejected("unknown")

    @staticmethod
    def _validate(itype, d):
        if itype == "quiz" and (not d["question"].strip() or not d["required_elements"]):
            raise ContentRejected("quiz missing question or required elements")
        if itype == "explanation" and (d["new_terms_introduced"] or not d["explanation"].strip()):
            raise ContentRejected(f"explanation introduced new terms {d['new_terms_introduced']}")
        if itype == "flashcard" and (not d["front"].strip().endswith("?") or not d["back"].strip()):
            raise ContentRejected("flashcard front must be a question")
        if itype == "break" and FORBIDDEN_BREAK.search(d["resumption_anchor"] + " " + d["rest_instruction"]):
            raise ContentRejected("break card used a forbidden word")


class GeminiClient(ClaudeClient):
    """Same prompts, JSON schemas and rule checks as ClaudeClient, sent to Google Gemini.

    Free tier: rate-limited, and Google may use free-tier prompts to improve its
    products. Only study text and concept labels are ever sent (no EEG, no state,
    no participant identity) - still, state this in the consent form.
    """

    provider = "gemini"

    def __init__(self, models=None, timeout=config.LLM_TIMEOUT_S):
        self.models = list(models or config.GEMINI_MODELS)
        super().__init__(self.models[0], timeout)
        self.last_model = None

    @property
    def available(self) -> bool:
        return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))

    def _sdk(self):
        if self._client is None:
            from google import genai
            from google.genai import types
            self._client = genai.Client(http_options=types.HttpOptions(timeout=int(self.timeout * 1000)))
        return self._client

    def _call(self, prompt, cfg, started):
        """Try each configured model in turn when Google reports it overloaded,
        timed out or unavailable (5xx / 404 / 429, or a request timeout). Other errors
        are raised. A further request is started if the failure came fast, or - after
        a timeout - if the overall deadline still leaves room for one full request, so
        a slow first model falls back to the backup model before the pre-written card."""
        from google.genai import errors
        last, timed_out = None, False
        for model in self.models:
            if last is not None:
                spent = time.perf_counter() - started
                room = timed_out and config.LLM_DEADLINE_S - spent >= self.timeout + 0.5
                if spent > config.LLM_START_ANOTHER_WITHIN_S and not room:
                    break
            try:
                resp = self._sdk().models.generate_content(model=model, contents=prompt, config=cfg)
                self.last_model = model
                return resp
            except errors.APIError as exc:
                code = getattr(exc, "code", None) or 0
                if code >= 500 or code in (404, 429):
                    log.warning("gemini %s unavailable (%s), trying next model", model, code)
                    last, timed_out = exc, code == 504
                    continue
                raise
            except Exception as exc:      # httpx / httpx2 TimeoutException: the request ran out of time
                if not (isinstance(exc, TimeoutError) or "Timeout" in type(exc).__name__):
                    raise
                log.warning("gemini %s timed out, trying next model", model)
                last, timed_out = exc, True
        raise last

    def generate(self, itype: str, **slots) -> dict:
        from google.genai import types
        prompt = self.templates[itype].format(**slots)
        cfg = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_json_schema=SCHEMAS[itype],
            max_output_tokens=config.GEMINI_MAX_OUTPUT_TOKENS,
            # measured 28 Nov 2026: "minimal" thinking is the fastest setting on Gemini 3.x (~1-2 s)
            thinking_config=types.ThinkingConfig(thinking_level="minimal"),
        )
        last_error = None
        started = time.perf_counter()
        for attempt in range(2):                # one retry on unparseable / rule-breaking output
            if attempt and time.perf_counter() - started > config.LLM_START_ANOTHER_WITHIN_S:
                break
            resp = self._call(prompt, cfg, started)
            try:
                data = json.loads(resp.text or "")
            except ValueError as exc:
                last_error = ContentRejected(f"unparseable output: {exc}")
                continue
            if not data.get("generable", False):
                raise NotGenerable(data.get("reason", ""))
            try:
                self._validate(itype, data)
                return data
            except ContentRejected as exc:
                last_error = exc
        raise last_error or ContentRejected("unknown")


def make_llm_client():
    return GeminiClient() if config.LLM_PROVIDER == "gemini" else ClaudeClient()


def static_break(break_seconds=config.BREAK_SECONDS, anchor=""):
    return {"generable": True, "reason": "",
            "resumption_anchor": anchor or "When you return, continue from the section you were reading.",
            "rest_instruction": "Rest for a few minutes without taking in anything new - no phone, messages or reading - "
                                "so that what you just read is not overwritten.",
            "suggested_seconds": break_seconds}


# ---------------------------------------------------------------- engine
class InterventionEngine:
    """Decides whether and what to intervene with, and produces the content (§7).

    Timing rules (config): at least MIN_GAP_S between any two cards, at most
    MAX_INTERVENTIONS_PER_SESSION per part, nothing for POST_INTERVENTION_SUPPRESS_S
    after a card closes. Quizzes additionally have their own clock (last_quiz_time):
    explanations, flashcards and breaks do not reset it.
    """

    def __init__(self, repository, session: dict, material, ladder, scheduler, claude: ClaudeClient):
        self.repository = repository
        self.session = session
        self.condition = session["condition"]
        self.material = material
        self.ladder = ladder
        self.scheduler = scheduler
        self.claude = claude
        self.last_intervention_time = 0.0
        self.last_closed_time = 0.0
        self.last_quiz_time: Optional[float] = None
        self.last_unproductive_time: Optional[float] = None
        self.min_gap = config.MIN_GAP_S
        self.count = 0
        self.max_cards = None          # None: config.MAX_INTERVENTIONS_PER_SESSION (the app raises it for a demo)
        self.asked: list = []
        self.targeted: Counter = Counter()
        # outcome-test questions must never be shown as practice: they go on the do-not-use list
        self.reserved = [q["question"] for kind in ("immediate", "retention") for q in material.quizzes.get(kind, [])]
        self.active_id: Optional[int] = None
        self.generating = False
        self._lock = threading.Lock()

    def should_intervene(self, itype: str, now: float):
        if self.condition == "control":
            return False, "control condition"
        if self.active_id is not None or self.generating:
            return False, "an intervention is already on screen"
        if self.count >= self.cap:
            return False, "session intervention cap reached"
        if now - self.last_closed_time < config.POST_INTERVENTION_SUPPRESS_S:
            return False, "suppressed: too soon after the previous intervention"
        gap = config.HARD_MIN_GAP_S if itype in URGENT else self.min_gap
        if now - self.last_intervention_time < gap:
            return False, f"rate limit ({gap}s)"
        return True, "ok"

    @property
    def cap(self) -> int:
        return self.max_cards or config.MAX_INTERVENTIONS_PER_SESSION

    def quiz_due(self, now: float, reading_started: float) -> bool:
        """Quiz timer: a learner who simply stays focused still gets a quiz every QUIZ_EVERY_S."""
        since = self.last_quiz_time if self.last_quiz_time is not None else reading_started
        return now - since >= config.QUIZ_EVERY_S

    def quiz_difficulty(self, concept: str, now: float) -> str:
        """EEG adjusts difficulty: easier right after overload/disengagement or on a concept just missed."""
        recent = self.last_unproductive_time is not None and now - self.last_unproductive_time < config.EASIER_AFTER_S
        cs = self.ladder.states.get(concept)
        missed = cs is not None and cs.repetitions > 0 and cs.box == 1
        return "easier" if recent or missed else "standard"

    @staticmethod
    def select_type(state: State) -> str:
        return STATE_TO_TYPE[state]

    def choose_concept(self, itype: str, section_concepts: list) -> str:
        """Quizzes: the box-prioritised review picks the weakest concept reached so far.
        Other cards: the least-targeted concept of the section being read, so every
        concept of a multi-concept section (e.g. load factor) can be targeted."""
        section_concepts = [c for c in section_concepts if c in self.ladder.nodes] or [self.ladder.order[0]]
        local = min(section_concepts, key=lambda c: (self.targeted[c], self.ladder.states[c].box,
                                                       -section_concepts.index(c)))
        if itype == "quiz":
            return self.scheduler.next_due(fallback=local) or local
        return local

    def concept_from_label(self, label: Optional[str]) -> Optional[str]:
        """Map a concept label returned by the model back to its id (None if unknown)."""
        if not label:
            return None
        norm = label.strip().lower()
        for cid, node in self.ladder.nodes.items():
            if node["label"].lower() == norm or cid.replace("_", " ") == norm:
                return cid
        for cid, node in self.ladder.nodes.items():
            if node["label"].lower() in norm or norm in node["label"].lower():
                return cid
        return None

    def start(self, itype: str, trigger_state: Optional[str], trigger_kind: str, section_concepts: list,
              detail: Optional[str] = None, concept: Optional[str] = None, difficulty: Optional[str] = None) -> int:
        """Records the intervention and generates content on a worker thread (non-blocking).
        concept / difficulty: set by a behaviour rule (hybrid Part 2); otherwise chosen as usual."""
        if concept not in self.ladder.nodes:
            concept = self.choose_concept(itype, section_concepts)
        now = time.time()
        with self._lock:
            iid = self.repository.write_intervention(self.session["session_id"], trigger_state, trigger_kind, itype,
                                                     concept, detail)
            self.active_id = iid
            self.generating = True
            self.count += 1
            self.targeted[concept] += 1
            self.last_intervention_time = now
            if itype == "quiz":
                self.last_quiz_time = now
        difficulty = difficulty or self.quiz_difficulty(concept, now)
        threading.Thread(target=self._generate_into, args=(iid, itype, concept, difficulty), daemon=True).start()
        return iid

    def _generate_into(self, iid, itype, concept, difficulty="standard"):
        try:
            g = self.generate(itype, concept, difficulty)
            if itype == "flashcard":
                # the model may write the card on another covered concept: record the one shown
                shown = self.concept_from_label(g.content.get("concept"))
                if shown and shown != concept:
                    self.repository.set_intervention_concept(iid, shown)
            self.repository.complete_intervention(iid, g.content, g.source, g.latency_ms, g.reason_code)
        except Exception as exc:  # never let a worker crash the session
            log.exception("intervention generation failed")
            self.repository.complete_intervention(iid, self.fallback(itype, concept), "fallback", None, f"error:{exc}")
        finally:
            self.generating = False

    def generate(self, itype: str, concept: str, difficulty: str = "standard") -> Generated:
        label = self.ladder.label(concept)
        if config.USE_PREGENERATED_CACHE:
            cached = self.material.pregenerated.get(itype, {}).get(concept)
            if cached:
                return Generated(cached, "cache", 0.0)
        if itype == "break" and not self.claude.available:
            return Generated(static_break(), "fallback", 0.0, "no_api_key")
        do_not_use = self.asked + self.reserved
        slots = {
            "concept_label": label,
            "material_excerpt": self.material.excerpt_for(concept),
            "previously_asked": "\n".join(f"- {q}" for q in do_not_use) or "(none)",
            "concepts_covered": ", ".join(self.ladder.label(c) for c in self.ladder.order if self.ladder.is_reachable(c)) or label,
            "prerequisite_concept": self.ladder.label(p) if (p := self.ladder.weakest_prerequisite(concept)) else "none",
            "break_seconds": config.BREAK_SECONDS,
            "difficulty": difficulty,
        }
        reason = None
        t0 = time.perf_counter()
        if self.claude.available:
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                # M10: one deadline over every retry and fallback model; a late reply is dropped
                content = pool.submit(self.claude.generate, itype, **slots).result(timeout=config.LLM_DEADLINE_S)
                latency = (time.perf_counter() - t0) * 1000
                self._remember(itype, content)
                # record provider AND the model that answered (Gemini may fall back to its second model)
                model = getattr(self.claude, "last_model", None) or getattr(self.claude, "model", None)
                return Generated(content, f"{self.claude.provider}:{model}" if model else self.claude.provider, latency)
            except NotGenerable as exc:
                reason = f"not_generable:{exc}"[:200]
            except ContentRejected as exc:
                reason = f"rejected:{exc}"[:200]
            except FutureTimeout:
                reason = f"deadline:{config.LLM_DEADLINE_S:g}s"
            except Exception as exc:          # timeout, network, auth, rate limit ...
                reason = f"api_error:{type(exc).__name__}"
            finally:
                pool.shutdown(wait=False)
        else:
            reason = "no_api_key"
        latency = (time.perf_counter() - t0) * 1000 if self.claude.available else None
        content = self.fallback(itype, concept)
        self._remember(itype, content)
        return Generated(content, "fallback", latency, reason)

    def fallback(self, itype: str, concept: str) -> dict:
        if itype == "break":
            return static_break()
        item = self.material.fallback.get(itype, {}).get(concept)
        if item is None:     # any concept's item beats nothing
            pool = self.material.fallback.get(itype, {})
            item = next(iter(pool.values()), None)
        return item or static_break()

    def _remember(self, itype, content):
        q = content.get("question") or content.get("front")
        if q:
            self.asked.append(q)

    def close(self, iid: int, status: str):
        with self._lock:
            if self.active_id == iid:
                self.active_id = None
            self.last_closed_time = time.time()
        self.repository.close_intervention(iid, status)


INTERVENTION_TYPES = ("quiz", "explanation", "flashcard", "break")


def random_schedule(repository, pseudonym: str, material_id: str, reading_s: float):
    """Random condition: when and which cards, matched to the Adaptive condition.

    Yoked design (V3-17): copy the card times (relative to reading start) and types of the
    completed Adaptive part of this participant's fixed partner (protocol.yoke_partner: an
    earlier participant whose Adaptive part used the same reading), so Random gets the same
    number, timing and mix of cards as Adaptive. Only if there is no partner (P01, P02) or
    the partner has not completed that part, a schedule is drawn from a generator seeded
    with the participant and reading (reproducible); the description says why.
    Returns (schedule [(offset_s, type)], description).
    """
    try:
        partner = protocol.yoke_partner(protocol.participant_number(pseudonym))
    except ValueError:                      # demo users (DEMO-...) are not in the plan
        partner = None
    yoked = repository.adaptive_schedule_of(protocol.pseudonym_for(partner)) if partner else None
    if yoked:
        source_id, items = yoked
        items = [(t, k) for t, k in items if t < reading_s]
        return items, f"yoked to partner {protocol.pseudonym_for(partner)}'s adaptive session {source_id} ({len(items)} cards)"
    why = (f"partner {protocol.pseudonym_for(partner)} has no completed adaptive part yet" if partner
           else "no partner in the plan for this participant")
    rng = random.Random(f"{pseudonym}:{material_id}")
    n = config.RANDOM_DEFAULT_COUNT
    usable = max(reading_s - config.MIN_GAP_S, config.MIN_GAP_S)
    times, tries = [], 0
    while len(times) < n and tries < 1000:
        tries += 1
        t = rng.uniform(config.MIN_GAP_S / 2, usable)
        if all(abs(t - u) >= config.MIN_GAP_S for u in times):
            times.append(t)
    items = [(t, rng.choice(INTERVENTION_TYPES)) for t in sorted(times)]
    log.warning("Random condition for %s: seeded fallback (%s)", pseudonym, why)
    return items, f"seeded schedule ({len(items)} cards; {why})"
