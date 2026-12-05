"""Simulated evaluation: Adaptive, Random and Control on every real task recording.

    python tools/simulate.py [--seed 0] [--out outputs/simulation] [--loop-to 900]

No participants: a *scripted learner* reads while a recorded EEG plays. The code that runs is
the real system - the producer's epoch processing (features, classifier, on-screen exclusion)
and the app's decision loop (SessionRuntime._tick: state-triggered cards, quiz timer, gaps,
caps, suppression, breaks) - on a fake clock, so every wall-clock rule runs in recording
seconds and a 15-minute session takes a fraction of a second per minute.

* Recordings: every TUNING and HOLD-OUT task recording (docs/TUNING_SPLIT.md), each with its
  own set's baseline pair. Two variants: "native" (the recording's own length, 1.5-5 min)
  and "looped" (the recording repeated to --loop-to seconds, default the planned 15-min
  reading). Looping repeats real EEG; it is not new data.
* Conditions: Adaptive (EEG-triggered cards + quiz timer); Random (yoked: the same card
  types at the same times as the Adaptive run on the same recording, triggered at random);
  Control (no cards).
* Scripted learner (seeded): answers a quiz after 25-55 s and a flashcard after 5-15 s
  (uniform; the spread lets the behaviour rules' slow/fast judgement work), an explanation
  after 25 s; a quiz/flashcard is right with p = 0.6; a break is accepted with p = 0.5 and then
  lasts the card's suggested time. Cards are the pre-written ones (no LLM). The learner sends
  no interaction pings, so the behaviour "idle" rule never fires here (it is unit-tested).
* Hybrid layer (docs/HYBRID_LOG.md): the producer's lapse detector and the app's lapse and
  behaviour cards run with their defaults. Cards are split by trigger source: eeg_state,
  eeg_lapse (by cause), behaviour (by rule), timer, random_schedule.
* Real length vs looped: results at each recording's REAL length are the evaluation; looped
  runs are system/timing tests only (the seam where the recording restarts is a jump in the
  signal, which can itself look like a blink or movement), and are reported separately.

Outputs (outputs/simulation/): runs.csv (one row per run), cards.csv (one row per card),
summary.csv and summary.md (per condition and variant). Same seed -> same files.
This evaluates the *logic* on development data; it says nothing about learning.
"""
from __future__ import annotations

import argparse
import random
import sys
import tempfile
import time as _time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from eeg_learning import app as app_module  # noqa: E402
from eeg_learning import config, offline  # noqa: E402
from eeg_learning.acquisition import load_openvibe_csv  # noqa: E402
from eeg_learning.db import SessionRepository  # noqa: E402
from eeg_learning.interventions import ADAPTIVE_KINDS, TRIGGER_SOURCE  # noqa: E402
from eeg_learning.processing import epochs_from_signal  # noqa: E402
from eeg_learning.producer import EEGProducer  # noqa: E402

CONDITIONS = ("adaptive", "random", "control")
RESPONSE_DELAY_S = {"quiz": (25, 55), "flashcard": (5, 15), "explanation": (25, 25), "break": (5, 5)}
LAPSE_CAUSES = ("eyes_closed", "movement", "blink_rate")
BEHAVIOUR_RULES = ("idle", "slow_wrong", "repeated_misses", "fast_correct")
EVIDENCE = {"native": "real length (evaluation)", "looped": "system/timing test (looped, may contain seam artefacts)"}
P_CORRECT, P_ACCEPT_BREAK = 0.6, 0.5
TICK_S = 0.5                                   # the app polls twice a second
MATERIAL = "hashing"
TYPES = ("quiz", "flashcard", "explanation", "break")


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class OfflineClient:
    provider, available = "offline", False


class _Producer:
    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


def task_recordings():
    """(recording, label, set, baseline pair) for every task recording of both sets."""
    roles = {rel: (label, role) for label, role, rel in offline.RECORDINGS}
    out = []
    for name, s in offline.SETS.items():
        for rel in s["files"]:
            if roles.get(rel, ("", ""))[1] == "task":
                out.append((rel, roles[rel][0], name, s["baseline"]))
    return out


def baseline_for(rec_dir: Path, pair, cache={}):
    key = tuple(pair)
    if key not in cache:
        df = offline.extract_all(rec_dir, [rel for _, rel in pair])[0]
        cache[key] = offline.compute_baseline(df, pair)
    return cache[key]


def run_one(signal, baseline, condition, seed, yoked=None):
    """One simulated session. Returns (run metrics, card rows, adaptive schedule)."""
    clock = Clock()
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d, \
            mock.patch("time.time", clock), \
            mock.patch.object(app_module.subprocess, "Popen", lambda *a, **k: _Producer()), \
            mock.patch.object(app_module, "make_llm_client", OfflineClient), \
            mock.patch.object(app_module.SessionRuntime, "_poll_loop", lambda self: None), \
            mock.patch.object(app_module, "random_schedule", lambda *a, **k: (list(yoked or []), "yoked to the Adaptive run")):
        repo = SessionRepository(Path(d) / "sim.db")
        sid = repo.create_session(repo.get_or_create_participant("SIM"), condition, MATERIAL, "replay", "demo")
        producer = EEGProducer(sid, None, repo, baseline=baseline)
        repo.set_system_state(sid, "STREAMING")
        rt = app_module.SessionRuntime(repo, sid, [])
        start = clock.t
        answered, delay = set(), {}

        def tick():
            rt._tick()
            while rt.engine.generating:                       # cards are prepared on a worker thread
                _time.sleep(0.001)
            iid = rt.engine.active_id
            if iid is None or iid in answered:
                return
            iv = repo.get_intervention(iid)
            if iid not in delay:
                delay[iid] = rng.uniform(*RESPONSE_DELAY_S[iv["intervention_type"]])
            if iv["status"] != "shown" or clock.t - iv["shown_at"] < delay[iid]:
                return
            answered.add(iid)
            itype, content = iv["intervention_type"], iv.get("content") or {}
            if itype == "quiz":
                payload = {"answer": content.get("answer_key", "") if rng.random() < P_CORRECT else "I am not sure"}
            elif itype == "flashcard":
                payload = {"rating": "got_it" if rng.random() < P_CORRECT else "missed"}
            elif itype == "break":
                payload = {"accepted": rng.random() < P_ACCEPT_BREAK}
            else:
                payload = {}
            rt.respond(iid, payload)

        for epoch, ep_start in epochs_from_signal(signal):
            for _ in range(int(config.HOP_SECONDS / TICK_S)):
                clock.t += TICK_S
                tick()
            producer.process_epoch(epoch, ep_start, 0)
        tick()
        ivs = repo.interventions_for(sid)
        task = [e for e in repo.table("eeg_epochs", sid) if e["phase"] == "task"]
        clean = [e for e in task if not e["artifact_flag"] and not e["on_screen"]]
        repo.close()
    cards = [{"t_s": round(i["timestamp"] - start, 1), "type": i["intervention_type"], "trigger": i["trigger_kind"],
              "trigger_source": TRIGGER_SOURCE.get(i["trigger_kind"], i["trigger_kind"]),
              "trigger_detail": i["trigger_detail"] if i["trigger_kind"] in ("lapse", "behaviour") else "",
              "trigger_state": i["trigger_state"], "status": i["status"]} for i in ivs]
    lapse_epochs = [e["lapse_cause"] for e in task]
    schedule = [(i["timestamp"] - start, i["intervention_type"]) for i in ivs if i["trigger_kind"] in ADAPTIVE_KINDS]
    share = lambda s: round(100 * sum(e["confirmed_state"] == s for e in clean) / len(clean), 1) if clean else float("nan")
    run = {"duration_s": round(clock.t - start, 1), "task_epochs": len(task), "clean_reading_epochs": len(clean),
           "cards": len(cards), **{f"n_{t}": sum(c["type"] == t for c in cards) for t in TYPES},
           "n_eeg_triggered": sum(c["trigger"] == "state" for c in cards),
           "n_timer": sum(c["trigger"] == "timer" for c in cards), "n_random": sum(c["trigger"] == "random" for c in cards),
           **{f"n_lapse_{x}": sum(c["trigger"] == "lapse" and c["trigger_detail"] == x for c in cards) for x in LAPSE_CAUSES},
           **{f"n_behaviour_{x}": sum(c["trigger"] == "behaviour" and c["trigger_detail"] == x for c in cards)
              for x in BEHAVIOUR_RULES},
           **{f"lapse_{x}_pct": round(100 * lapse_epochs.count(x) / len(lapse_epochs), 1) if lapse_epochs else float("nan")
              for x in LAPSE_CAUSES},
           "time_to_first_card_s": cards[0]["t_s"] if cards else float("nan"),
           **{f"{s}_pct": share(s) for s in ("UNKNOWN", "OPTIMAL", "OVERLOAD", "DISENGAGED", "BREAK")}}
    return run, cards, schedule


def simulate(seed=0, loop_to=config.READING_MINUTES * 60, recordings=None, rec_dir=config.RECORDINGS_DIR):
    runs, cards = [], []
    for rel, label, set_name, pair in recordings or task_recordings():
        sig = load_openvibe_csv(Path(rec_dir) / rel)
        baseline = baseline_for(Path(rec_dir), pair)
        native_s = len(sig) / config.FS
        variants = [("native", sig)]
        if loop_to and native_s < loop_to:
            variants.append((f"looped_{loop_to}s", np.tile(sig, int(np.ceil(loop_to * config.FS / len(sig))))[:int(loop_to * config.FS)]))
        for variant, s in variants:
            schedule = None
            for cond in CONDITIONS:
                # one scripted learner per recording, met by all three conditions (a paired comparison):
                # the n-th card gets the same answer time and decision in every condition
                run_seed = f"{seed}:{rel}:{variant}"
                r, c, sched = run_one(s, baseline, cond, run_seed, yoked=schedule)
                if cond == "adaptive":
                    schedule = sched
                meta = {"recording": rel, "label": label, "set": set_name, "variant": variant,
                        "evidence": EVIDENCE[variant.split("_")[0]], "native_s": round(native_s, 1), "condition": cond}
                runs.append({**meta, **r})
                cards += [{**meta, **x} for x in c]
    return pd.DataFrame(runs), pd.DataFrame(cards)


def summarise(runs: pd.DataFrame) -> pd.DataFrame:
    cols = ["cards", "n_eeg_triggered", *[f"n_lapse_{x}" for x in LAPSE_CAUSES],
            *[f"n_behaviour_{x}" for x in BEHAVIOUR_RULES], "n_timer", "n_random", *[f"n_{t}" for t in TYPES],
            "time_to_first_card_s", "OPTIMAL_pct", "OVERLOAD_pct", "DISENGAGED_pct", "UNKNOWN_pct", "BREAK_pct",
            *[f"lapse_{x}_pct" for x in LAPSE_CAUSES]]
    g = runs.groupby(["variant", "condition"], sort=False)
    out = g[cols].mean().round(2)
    out.insert(0, "runs", g.size())
    out.insert(1, "runs_with_a_card", g["cards"].apply(lambda x: int((x > 0).sum())))
    return out.reset_index()


def write(runs, cards, summary, out: Path, seed):
    out.mkdir(parents=True, exist_ok=True)
    runs.to_csv(out / "runs.csv", index=False)
    cards.to_csv(out / "cards.csv", index=False)
    summary.to_csv(out / "summary.csv", index=False)
    show = ["variant", "condition", "runs", "runs_with_a_card", "cards", "n_eeg_triggered", "n_lapse_eyes_closed",
            "n_lapse_movement", "n_behaviour_slow_wrong", "n_behaviour_repeated_misses", "n_behaviour_fast_correct",
            "n_timer", "n_random", "time_to_first_card_s", "OPTIMAL_pct", "OVERLOAD_pct", "lapse_eyes_closed_pct",
            "lapse_blink_rate_pct"]
    per_run = ["recording", "set", "condition", "duration_s", "cards", "n_eeg_triggered", "n_lapse_eyes_closed",
               "n_lapse_movement", "n_behaviour_slow_wrong", "n_behaviour_repeated_misses", "n_behaviour_fast_correct",
               "n_timer", "n_random", "lapse_eyes_closed_pct", "lapse_blink_rate_pct"]

    def table(df, cols):
        head = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
        return head + "".join("| " + " | ".join("-" if pd.isna(v) else str(v) for v in r) + " |\n"
                              for r in df[cols].itertuples(index=False))
    native, looped = summary[summary.variant == "native"], summary[summary.variant != "native"]
    (out / "summary.md").write_text(
        f"# Simulated evaluation (seed {seed})\n\n"
        "Scripted learner on recorded EEG; the real producer and app decision code on a fake clock. "
        "Cards are the pre-written ones. Means per run. Random is yoked to the Adaptive run on the same "
        "recording. Trigger sources: `n_eeg_triggered` = eeg_state, `n_lapse_*` = eeg_lapse by cause, "
        "`n_behaviour_*` = behaviour by rule, `n_timer` = quiz timer, `n_random` = random_schedule. "
        "State shares are of clean reading epochs (card/break time excluded); lapse shares are of all task epochs. "
        "This tests the intervention logic on development data; it says nothing about learning.\n\n"
        "## At each recording's real length (1.5-5 min): the evaluation\n\n" + table(native, show)
        + "\n## Looped to the planned reading length: system/timing test only\n\n"
        "A looped run repeats a short real recording (not new data); the seam where it restarts is a jump "
        "in the signal that can itself look like a blink or movement. Use these rows only to check that the "
        "timing rules hold over 15 minutes, never as evidence about detection.\n\n" + table(looped, show)
        + "\n## Per run, real length\n\n" + table(runs[runs.variant == "native"], per_run)
        + "\n## Per run, looped (system/timing test)\n\n" + table(runs[runs.variant != "native"], per_run),
        encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=str(config.OUTPUTS_DIR / "simulation"))
    ap.add_argument("--loop-to", type=int, default=config.READING_MINUTES * 60,
                    help="also run each recording repeated to this many seconds (0 = native length only)")
    args = ap.parse_args(argv)
    runs, cards = simulate(args.seed, args.loop_to)
    summary = summarise(runs)
    write(runs, cards, summary, Path(args.out), args.seed)
    print(summary.to_string(index=False))
    return runs, cards, summary


if __name__ == "__main__":
    main()
