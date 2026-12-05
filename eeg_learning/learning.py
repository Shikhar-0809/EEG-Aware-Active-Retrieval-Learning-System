"""Learning intelligence (§8): study material, concept ladder, box-prioritised review, answer scoring.

Review is **box-prioritised**, not spaced repetition: each concept sits in one of three
boxes (1 = weak .. 3 = secure); a correct answer moves it up, a miss sends it back to box 1,
and quiz questions go to the lowest-box concept reached so far, least recently reviewed
first. There are no time intervals - within a 15-minute reading there is no room for them -
so day-scale spaced repetition (SM-2, Leitner intervals) is deliberately not claimed
(§8.3). "Confidence" (§8.2) is the box.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from . import config

LEITNER_BOXES = 3


# ------------------------------------------------------------------ material
class Material:
    """A fixed study reading: data/materials/<id>/material.json (+ fallback.json)."""

    def __init__(self, material_id: str, base: Path = config.MATERIALS_DIR):
        self.material_id = material_id
        self.dir = base / material_id
        data = json.loads((self.dir / "material.json").read_text(encoding="utf-8"))
        self.title = data["title"]
        self.sections: List[dict] = data["sections"]
        self.concepts: List[dict] = data["concepts"]
        self.quizzes: Dict[str, List[dict]] = data.get("quizzes", {})
        fb = self.dir / "fallback.json"
        self.fallback = json.loads(fb.read_text(encoding="utf-8")) if fb.exists() else {}
        cache = self.dir / "pregenerated.json"
        self.pregenerated = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}

    def section(self, section_id: Optional[str]) -> dict:
        for s in self.sections:
            if s["id"] == section_id:
                return s
        return self.sections[0]

    def excerpt_for(self, concept_id: str) -> str:
        """The section that teaches the concept plus the one before it, for context."""
        idx = next((i for i, s in enumerate(self.sections) if concept_id in s.get("concepts", [])), 0)
        parts = self.sections[max(0, idx - 1): idx + 1]
        return "\n\n".join(f"{s['heading']}\n{s['text']}" for s in parts)

    def public(self) -> dict:
        return {"id": self.material_id, "title": self.title,
                "sections": [{"id": s["id"], "heading": s["heading"], "text": s["text"]} for s in self.sections]}

    @staticmethod
    def available(base: Path = config.MATERIALS_DIR) -> List[str]:
        return sorted(p.name for p in base.iterdir() if (p / "material.json").exists()) if base.exists() else []


# ------------------------------------------------------------------ concept ladder
@dataclass
class ConceptState:
    concept_id: str
    box: int = 1                   # 1 = weak .. 3 = secure
    repetitions: int = 0
    correct_count: int = 0
    last_reviewed: Optional[float] = None

    def update(self, correct: bool) -> None:
        self.repetitions += 1
        self.last_reviewed = time.time()
        if correct:
            self.correct_count += 1
            self.box = min(LEITNER_BOXES, self.box + 1)
        else:
            self.box = 1


class ConceptLadder:
    """Prerequisite DAG (A -> B means A is prerequisite to B)."""

    def __init__(self, material: Material, states: Optional[Dict[str, dict]] = None):
        self.material_id = material.material_id
        self.nodes = {c["id"]: c for c in material.concepts}
        self.order = [cid for s in material.sections for cid in s.get("concepts", [])]
        self.states: Dict[str, ConceptState] = {cid: ConceptState(cid) for cid in self.nodes}
        for cid, row in (states or {}).items():
            if cid in self.states:
                self.states[cid] = ConceptState(cid, row["box"], row["repetitions"], row["correct_count"], row["last_reviewed"])
        self.reached: set = set()

    def label(self, cid: str) -> str:
        return self.nodes[cid]["label"]

    def prerequisites_of(self, cid: str) -> List[str]:
        return list(self.nodes[cid].get("prerequisites", []))

    def mark_reached_up_to(self, cid: str) -> None:
        if cid in self.order:
            self.reached.update(self.order[: self.order.index(cid) + 1])

    def is_reachable(self, cid: str) -> bool:
        return cid in self.reached

    def weakest_prerequisite(self, cid: str) -> Optional[str]:
        """A prerequisite in box 1 that has actually been tested and missed, if any."""
        weak = [p for p in self.prerequisites_of(cid) if self.states[p].box == 1 and self.states[p].repetitions > 0]
        return weak[0] if weak else None


class ReviewScheduler:
    """Box-prioritised review order: lowest box first, then least recently reviewed (no time intervals)."""

    def __init__(self, ladder: ConceptLadder):
        self.ladder = ladder

    def record_response(self, cid: str, correct: bool) -> ConceptState:
        cs = self.ladder.states[cid]
        cs.update(correct)
        return cs

    def next_due(self, fallback: Optional[str] = None) -> Optional[str]:
        candidates = [c for c in self.ladder.order if self.ladder.is_reachable(c)]
        if not candidates:
            return fallback
        return min(candidates, key=lambda c: (self.ladder.states[c].box, self.ladder.states[c].last_reviewed or 0, -self.ladder.order.index(c)))


# ------------------------------------------------------------------ scoring
STOPWORDS = set("""a an the of to in on for and or but is are was were be been being it its this that these those
with as by at from into than then so such can could will would should may might must do does did not no only
also each every any all some more most less very just which what when where who whom why how there their them they
you your one two""".split())


NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())}


def _split(text: str, number_words: bool = False):
    """(word stems, numbers). Numbers are kept whole whatever their length -
    "slot 7" vs "slot 6" must not score the same. In learner answers, number
    words count as digits ("slot seven" == "slot 7")."""
    words, nums = set(), set()
    # single capital letters are names (vertex "C", "V - 1"): they must match exactly.
    # Learners may type them in lower case, so in answers any lone letter except a/i counts too.
    for letter in re.findall(r"(?<![A-Za-z0-9])([A-Za-z])(?![A-Za-z0-9])", text):
        if letter.isupper() and letter != "I" or (number_words and letter.lower() not in "ai"):
            nums.add("@" + letter.upper())
    for w in re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.lower()):
        if number_words and w in NUMBER_WORDS:
            nums.add(NUMBER_WORDS[w])
        elif re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", w):
            nums.add(w.lstrip("0") or "0")
        elif any(ch.isdigit() for ch in w):      # "2n", "o1": kept whole, must match exactly
            nums.add(w)
        elif len(w) > 2 and w not in STOPWORDS:
            words.add(_stem(w))
    return words, nums


def _stem(w: str) -> str:
    """Plural -s/-es/-ies off, then the first 5 letters: "slots" == "slot", "hashes" == "hash"
    (a bare 5-letter cut made "slot" != "slots" and "item" != "items")."""
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith(("ches", "shes", "sses", "xes", "zes")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")) and len(w) > 3:
        w = w[:-1]
    return w[:5]


NEGATION = re.compile(r"\b(not|no|never|cannot|can't|cant|isn't|aren't|doesn't|don't|won't|wouldn't|shouldn't|"
                      r"mustn't|without|neither|nor|nothing|none)\b|n't\b", re.I)


def _negated(text: str) -> bool:
    return bool(NEGATION.search(text))


# clause boundaries: punctuation and linking words ("slot 7, not slot 6" is two clauses)
CLAUSE_BREAK = re.compile(r"[.;:,!?]|\b(?:but|so|because|while|whereas|although|though|and|which|since|then)\b", re.I)


def _clauses(text: str):
    """[(word stems, numbers, negated)] per clause of a learner answer."""
    return [(*_split(c, number_words=True), _negated(c)) for c in CLAUSE_BREAK.split(text) if c.strip()]


def _matches(ref: str, ans_words, ans_nums, word_share: float, clauses=()) -> bool:
    words, nums = _split(ref)
    if not words and not nums:
        return False
    if not nums <= ans_nums:              # every number in the reference must be in the answer
        return False
    if words and len(words & ans_words) / len(words) < word_share:
        return False
    # Negation must agree in both directions (V3-12): "slot 7" is not met by "not slot 7", and
    # "must NOT be used" is not met by "must be used". It is judged on the answer clause(s) that
    # carry most of this idea unit, so a negation elsewhere in a correct answer does not count.
    overlap = [len(words & cw) + 2 * len(nums & cn) for cw, cn, _ in clauses]
    best = max(overlap, default=0)
    return any(neg == _negated(ref) for (_, _, neg), o in zip(clauses, overlap) if o == best)


def score_answer(answer: str, required_elements: List[str], acceptable_variants: List[str] = ()) -> float:
    """Partial credit = share of required idea units present in the answer.

    An idea unit counts when at least half its key words appear (5-letter stems),
    every number in it appears exactly, and the answer clause that carries it is
    negative ("not", "never", "cannot"...) exactly when the unit is. Deliberately simple and transparent
    (no second LLM call as a judge): it can under-credit unusual phrasings, so
    acceptable_variants exist, and raw answers are stored for hand-checking.
    """
    ans_words, ans_nums = _split(answer, number_words=True)
    if not (ans_words or ans_nums) or not required_elements:
        return 0.0
    clauses = _clauses(answer)
    for variant in acceptable_variants or ():
        if _matches(variant, ans_words, ans_nums, 0.7, clauses):
            return 1.0
    hits = sum(_matches(el, ans_words, ans_nums, 0.5, clauses) for el in required_elements)
    return hits / len(required_elements)
