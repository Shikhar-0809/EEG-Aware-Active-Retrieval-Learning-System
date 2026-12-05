"""End-of-session metacognitive report (§8.4) and classifier stability metrics (§12.3)."""
from __future__ import annotations

from collections import Counter, defaultdict

from . import config


def stability_metrics(epochs: list) -> dict:
    """(a) mean dwell time per state, (b) transitions/min, (c) % INDETERMINATE epochs.

    ``epochs``: task-phase rows with keys candidate_state, confirmed_state, artifact_flag.
    """
    task = [e for e in epochs if e.get("phase", "task") == "task"]
    accepted = [e for e in task if not e["artifact_flag"]]
    hop = config.HOP_SECONDS
    dwell = defaultdict(list)
    transitions = 0
    run_state, run_len = None, 0
    for e in task:
        s = e["confirmed_state"]
        if s == run_state:
            run_len += 1
        else:
            if run_state is not None:
                dwell[run_state].append(run_len * hop)
                transitions += 1
            run_state, run_len = s, 1
    if run_state is not None:
        dwell[run_state].append(run_len * hop)
    minutes = max(len(task) * hop / 60.0, 1e-9)
    indeterminate = sum(1 for e in accepted if not e["candidate_state"])
    return {
        "task_epochs": len(task),
        "accepted_epochs": len(accepted),
        "acceptance_rate": round(len(accepted) / len(task), 3) if task else None,
        "mean_dwell_s": {k: round(sum(v) / len(v), 1) for k, v in dwell.items()},
        "transitions_per_min": round(transitions / minutes, 2) if task else None,
        "indeterminate_rate": round(indeterminate / len(accepted), 3) if accepted else None,
    }


def card_result(iv: dict, response) -> str:
    """What became of a card, the same words in the report, the card log and the dashboard.

    Quiz and flashcard: 'correct' / 'incorrect' (a typed answer that scored < 0.5, or a flashcard
    rated "I missed it") / 'missed' (closed without any answer, e.g. timed out). Explanation and
    break: the learner's choice (acknowledged, accepted, declined ...) or 'missed'. A card still
    being prepared or on screen keeps its status ('pending' / 'shown').
    In the database: responses.correct is 1 or 0 for an answer; no response row = not answered."""
    if response is None:
        return iv["status"] if iv["status"] in ("pending", "shown") else "missed"
    if iv["intervention_type"] in ("quiz", "flashcard") and response["correct"] is not None:
        return "correct" if response["correct"] else "incorrect"
    return response["learner_answer"]


class MetacognitiveReporter:
    def __init__(self, session_id: int, repository, ladder=None):
        self.session_id, self.repository, self.ladder = session_id, repository, ladder

    def generate(self) -> dict:
        repo, sid = self.repository, self.session_id
        session = repo.get_session(sid)
        epochs = repo.table("eeg_epochs", sid)
        task = [e for e in epochs if e["phase"] == "task"]
        counts = Counter(e["confirmed_state"] for e in task)
        hop = config.HOP_SECONDS
        time_in_state = {s: counts.get(s, 0) * hop for s in ("UNKNOWN", "OPTIMAL", "OVERLOAD", "DISENGAGED", "NOT_OPTIMAL", "BREAK")}
        timeline = [{"t": e["stream_time_s"], "state": e["confirmed_state"], "artifact": bool(e["artifact_flag"])} for e in task]

        interventions = repo.interventions_for(sid)
        responses = {r["intervention_id"]: r for r in repo.responses_for(sid)}
        items = []
        by_concept = defaultdict(lambda: [0, 0])
        for iv in interventions:
            r = responses.get(iv["intervention_id"])
            items.append({
                "type": iv["intervention_type"], "trigger": iv["trigger_state"], "kind": iv["trigger_kind"],
                "concept": iv["concept_id"], "source": iv["source"], "latency_ms": iv["api_latency_ms"],
                "status": iv["status"], "correct": None if not r else r["correct"], "score": None if not r else r["score"],
                "result": card_result(iv, r),
            })
            if r and r["correct"] is not None and iv["concept_id"]:
                by_concept[iv["concept_id"]][0] += r["correct"]
                by_concept[iv["concept_id"]][1] += 1
        accuracy = {c: {"correct": a, "attempts": n, "label": self.ladder.label(c) if self.ladder else c}
                    for c, (a, n) in by_concept.items()}
        # weak: an incorrect OR missed (unanswered) quiz / flashcard on the concept this session, or
        # the review box says so (box 1 after a wrong answer, possibly from an earlier part)
        misses = defaultdict(lambda: {"incorrect": 0, "missed": 0})
        for iv, item in zip(interventions, items):
            if item["type"] in ("quiz", "flashcard") and item["result"] in ("incorrect", "missed") and iv["concept_id"]:
                misses[iv["concept_id"]][item["result"]] += 1
        if self.ladder:
            for c, cs in self.ladder.states.items():
                if cs.repetitions > 0 and cs.box == 1:
                    misses[c]
        label = self.ladder.label if self.ladder else (lambda c: c)
        order = self.ladder.order if self.ladder else []
        weak = [{"id": c, "label": label(c), **n} for c, n in
                sorted(misses.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))]
        latencies = [i["latency_ms"] for i in items if i["source"] not in ("fallback", "cache", None) and i["latency_ms"]]
        return {
            "session": session,
            "time_in_state_s": time_in_state,
            "timeline": timeline,
            "interventions": items,
            "accuracy_by_concept": accuracy,
            "weak_concepts": weak,
            "stability": stability_metrics(epochs),
            # headset packets dropped for a wrong checksum (serial source; None for other sources)
            "bad_checksums": (repo.get_system_state(sid) or {}).get("bad_checksums"),
            # connection dropouts: count, total and longest gap in seconds
            "dropouts": repo.dropout_stats(sid),
            "api_latency_ms": {
                "n": len(latencies),
                "median": sorted(latencies)[len(latencies) // 2] if latencies else None,
                "max": max(latencies) if latencies else None,
            },
        }
