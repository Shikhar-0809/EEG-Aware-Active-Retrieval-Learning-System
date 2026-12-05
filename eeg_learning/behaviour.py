"""Behaviour-driven cards for the Adaptive condition (hybrid Part 2.2-2.3).

The EEG workload states did not separate tasks on the development recordings, so the
Adaptive condition also reacts to what the learner does. Every cut-off is relative to the
learner's own behaviour in this session, never a global constant:

* "slow" / "fast": a quiz answer slower / faster than the median response time of the
  learner's OTHER answered quizzes this session (needs BEHAVIOUR_MIN_HISTORY of them);
* "idle": no interaction for longer than BEHAVIOUR_IDLE_FACTOR x the learner's own median
  gap between interactions, and at least BEHAVIOUR_IDLE_MIN_S (needs that many gaps too).

Rules, in order of precedence (the first that applies and has not been served wins):

1. idle                      -> a check-in card (the break card: the learner may decline it);
2. slow AND wrong            -> a simplified explanation of that quiz's concept;
3. repeated misses           -> a flashcard on that concept (BEHAVIOUR_REPEATED_MISSES wrong quiz
                                answers or missed flashcards, again at every further multiple);
4. wrong in a row            -> a simplified explanation of the last quiz's concept
                                (BEHAVIOUR_WRONG_STREAK wrong quiz answers in a row, any concepts;
                                added 4 Dec after a demo where quizzes rotated through concepts);
5. fast AND correct, twice   -> a harder (transfer) quiz on the concept just answered.

Each suggestion carries a key (the idle spell, or the response it reacts to) and is served at
most once. The app decides *when* (gaps, cap, suppression, EEG precedence), not this class.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Optional

from . import config


@dataclass(frozen=True)
class Suggestion:
    itype: str
    rule: str
    concept: Optional[str]
    difficulty: Optional[str]
    key: tuple


def _quizzes(responses):
    return [r for r in responses if r["intervention_type"] == "quiz" and r["response_latency_ms"] is not None
            and r["correct"] is not None]


def _speed(q, quizzes):
    """'slow', 'fast' or None: this answer against the median of the learner's other quiz answers."""
    others = [r["response_latency_ms"] for r in quizzes if r["response_id"] != q["response_id"]]
    if len(others) < config.BEHAVIOUR_MIN_HISTORY:
        return None
    med = statistics.median(others)
    return "slow" if q["response_latency_ms"] > med else "fast" if q["response_latency_ms"] < med else None


class BehaviourPolicy:
    def __init__(self):
        self.served: set = set()

    def suggest(self, responses, now: float, last_activity: Optional[float], gaps: list) -> Optional[Suggestion]:
        for s in (self._idle(now, last_activity, gaps), self._slow_wrong(responses),
                  self._repeated_misses(responses), self._wrong_streak(responses), self._fast_correct(responses)):
            if s is not None and s.key not in self.served:
                return s
        return None

    def mark_served(self, s: Suggestion):
        self.served.add(s.key)

    @staticmethod
    def idle_cutoff(gaps) -> Optional[float]:
        if len(gaps) < config.BEHAVIOUR_MIN_HISTORY:
            return None
        return max(config.BEHAVIOUR_IDLE_MIN_S, config.BEHAVIOUR_IDLE_FACTOR * statistics.median(gaps))

    def _idle(self, now, last_activity, gaps):
        cut = self.idle_cutoff(gaps)
        if last_activity is None or cut is None or now - last_activity <= cut:
            return None
        return Suggestion("break", "idle", None, None, ("idle", last_activity))

    @staticmethod
    def _slow_wrong(responses):
        qs = _quizzes(responses)
        if qs and not qs[-1]["correct"] and _speed(qs[-1], qs) == "slow":
            return Suggestion("explanation", "slow_wrong", qs[-1]["concept_id"], None, ("slow_wrong", qs[-1]["response_id"]))
        return None

    @staticmethod
    def _repeated_misses(responses):
        n = config.BEHAVIOUR_REPEATED_MISSES
        misses = [r for r in responses if r["intervention_type"] in ("quiz", "flashcard") and r["correct"] == 0
                  and r["concept_id"]]
        for r in reversed(misses):                                   # the most recently missed concept first
            k = sum(m["concept_id"] == r["concept_id"] for m in misses)
            if k >= n:
                return Suggestion("flashcard", "repeated_misses", r["concept_id"], None,
                                  ("repeated_misses", r["concept_id"], k // n))
        return None

    @staticmethod
    def _wrong_streak(responses):
        n, qs = config.BEHAVIOUR_WRONG_STREAK, _quizzes(responses)
        if len(qs) >= n and not any(q["correct"] for q in qs[-n:]):
            return Suggestion("explanation", "wrong_streak", qs[-1]["concept_id"], None, ("wrong_streak", qs[-1]["response_id"]))
        return None

    @staticmethod
    def _fast_correct(responses):
        qs = _quizzes(responses)
        if len(qs) >= 2 and all(q["correct"] and _speed(q, qs) == "fast" for q in qs[-2:]):
            return Suggestion("quiz", "fast_correct", qs[-1]["concept_id"], "harder", ("fast_correct", qs[-1]["response_id"]))
        return None
