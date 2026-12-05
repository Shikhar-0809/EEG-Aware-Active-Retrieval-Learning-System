"""Thresholds of the attention-lapse and trend detectors: search on TUNING, evaluate once on HOLD-OUT.

    python -m eeg_learning.tune_cues                    # search, TUNING files only -> outputs/tuning/
    python -m eeg_learning.tune_cues --evaluate tuning  # frozen config values -> outputs/cues/tuning/
    python -m eeg_learning.tune_cues --evaluate holdout # run ONCE after freezing -> outputs/cues/holdout/

Split and baselines as in docs/TUNING_SPLIT.md: each set uses its own eyes-closed / eyes-open
pair. The search never reads a hold-out file. Window (30 s) and majority (0.6) are fixed, as is
the blink definition (<= 0.5 s); only the thresholds below are searched.

Selection rule, written and committed on 4 Dec 2026 BEFORE the search was run
("% of epochs" = share of all epochs of a recording whose lapse cause is the given cause):

  Lapse causes are tuned one at a time in the detector's order of precedence, because a cause
  checked earlier can only take epochs away from a later one:
  1. LAPSE_EYES_CLOSED_Z in [0.5, 1.0, 1.5, 2.0, 2.5, 3.0]: feasible if eyes_closed is the
     lapse cause in <= 5 % of the epochs of EACH eyes-open / task TUNING recording (eyes_open,
     reading_task, retrieval_task). Pick the SMALLEST feasible value (most sensitive).
  2. LAPSE_MOVEMENT_SHARE in [0.2, 0.3, 0.4, 0.5, 0.6, 0.8], with the z from step 1: same
     5 % budget for "movement" on the same three recordings; pick the smallest feasible.
  3. LAPSE_BLINK_FACTOR in [1.5, 2.0, 2.5, 3.0, 4.0], with steps 1-2 fixed: same 5 % budget
     for "blink_rate"; pick the smallest feasible.
  If no value is feasible, pick the largest (most conservative) and report that the budget
  could not be met. The eyes-closed TUNING recording is not in any budget; its eyes_closed
  share is reported (expected: well above 50 %) but is not a selection criterion.
  Assumption behind the budget: people reading or answering at a desk rarely have a sustained
  lapse of 30 s, so >5 % of such epochs flagged would mostly be false alarms.

  4. TREND_SLOPE_SD_PER_MIN in [0.5, 1.0, 1.5, 2.0, 3.0, 5.0] (log TAR, TREND_FEATURE):
     pick the SMALLEST value that flags no trend in any TUNING recording at its real length
     (no looping). If no TUNING recording is long enough for the detector to give a slope at
     all, pick the largest value and report that it could not be tuned.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from . import config, offline
from .attention import CAUSES, lapse_timeline, trend_timeline

EYES_Z = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
MOVE = [0.2, 0.3, 0.4, 0.5, 0.6, 0.8]
BLINK = [1.5, 2.0, 2.5, 3.0, 4.0]
TREND = [0.5, 1.0, 1.5, 2.0, 3.0, 5.0]
BUDGET_PCT = 5.0
BUDGET_FILES = ("eyes_open.csv", "reading_task.csv", "retrieval_task.csv")
LAPSE_KEYS = ("LAPSE_EYES_CLOSED_Z", "LAPSE_MOVEMENT_SHARE", "LAPSE_BLINK_FACTOR")


def load_set(name: str, rec_dir=config.RECORDINGS_DIR):
    """(per-recording FeatureSets, baseline, roles) of one set, with that set's own baseline pair."""
    s = offline.SETS[name]
    df = offline.extract_all(Path(rec_dir), s["files"])[0]
    baseline = offline.compute_baseline(df, s["baseline"])
    recs = {rel: [offline._fs(r) for _, r in g.iterrows()] for rel, g in df.groupby("recording", sort=False)}
    roles = df.groupby("recording", sort=False).role.first().to_dict()
    return recs, baseline, roles


def lapse_rates(recs, baseline, roles, eyes_z, move, blink) -> pd.DataFrame:
    rows = []
    for rel, fss in recs.items():
        causes = [c.lapse_cause for c in lapse_timeline(fss, baseline, eyes_closed_z=eyes_z, movement_share=move,
                                                        blink_factor=blink)]
        minutes = len(fss) * config.HOP_SECONDS / 60
        row = {"recording": rel, "role": roles[rel], "epochs": len(fss), "minutes": round(minutes, 2)}
        for cause in CAUSES:
            on = [c == cause for c in causes]
            row[f"{cause}_pct"] = round(100 * float(np.mean(on)), 1) if on else float("nan")
            row[f"{cause}_onsets_per_min"] = round(sum(b and not a for a, b in zip([False] + on, on)) / minutes, 2)
        row["no_lapse_pct"] = round(100 * float(np.mean([c is None for c in causes])), 1)
        rows.append(row)
    return pd.DataFrame(rows)


def trend_rates(recs, baseline, roles, threshold) -> pd.DataFrame:
    rows = []
    for rel, fss in recs.items():
        out = trend_timeline(fss, baseline, threshold)
        slopes = np.array([s for s, _ in out], dtype=float)
        rows.append({"recording": rel, "role": roles[rel], "seconds": round(len(fss) * config.HOP_SECONDS + 2, 0),
                     "epochs_with_slope": int(np.isfinite(slopes).sum()),
                     "max_abs_slope_sd_per_min": round(float(np.nanmax(np.abs(slopes))), 2) if np.isfinite(slopes).any() else float("nan"),
                     "flagged_pct": round(100 * float(np.mean([f is not None for _, f in out])), 1),
                     "rising_flags": sum(f == "rising" and (i == 0 or out[i - 1][1] != "rising") for i, (_, f) in enumerate(out)),
                     "falling_flags": sum(f == "falling" and (i == 0 or out[i - 1][1] != "falling") for i, (_, f) in enumerate(out))})
    return pd.DataFrame(rows)


def _pick(grid, feasible):
    ok = [v for v, f in zip(grid, feasible) if f]
    return (min(ok), True) if ok else (max(grid), False)


def search(rec_dir=config.RECORDINGS_DIR):
    """The rule in the module docstring, on the TUNING files only. Returns (chosen, lapse grid, trend grid)."""
    recs, baseline, roles = load_set("tuning", rec_dir)
    chosen, rows = {}, []
    fixed = {k: float("inf") for k in LAPSE_KEYS}        # a cause not tuned yet is switched off
    for key, grid, cause in (("LAPSE_EYES_CLOSED_Z", EYES_Z, "eyes_closed"), ("LAPSE_MOVEMENT_SHARE", MOVE, "movement"),
                             ("LAPSE_BLINK_FACTOR", BLINK, "blink_rate")):
        feas = []
        for v in grid:                 # later causes switched off (unreachable limits) while an earlier one is tuned
            p = {**fixed, **chosen, key: v}
            r = lapse_rates(recs, baseline, roles, p["LAPSE_EYES_CLOSED_Z"], p["LAPSE_MOVEMENT_SHARE"], p["LAPSE_BLINK_FACTOR"])
            budget = r[r.recording.isin(BUDGET_FILES)][f"{cause}_pct"]
            feas.append(bool((budget <= BUDGET_PCT).all()))
            for _, x in r.iterrows():
                rows.append({"step": key, "value": v, "feasible": feas[-1], **{k: p[k] for k in LAPSE_KEYS}, **x.to_dict()})
        chosen[key], met = _pick(grid, feas)
        chosen[f"{key}_budget_met"] = met
    trows, feas = [], []
    for v in TREND:
        t = trend_rates(recs, baseline, roles, v)
        feas.append(bool((t.flagged_pct == 0).all()))
        trows += [{"TREND_SLOPE_SD_PER_MIN": v, "feasible": feas[-1], **x.to_dict()} for _, x in t.iterrows()]
    tunable = bool(pd.DataFrame(trows).epochs_with_slope.sum() > 0)
    chosen["TREND_SLOPE_SD_PER_MIN"], _ = _pick(TREND, feas) if tunable else (max(TREND), False)
    chosen["TREND_tunable"] = tunable
    return chosen, pd.DataFrame(rows), pd.DataFrame(trows)


def evaluate(set_name: str, out: Path, rec_dir=config.RECORDINGS_DIR):
    """Frozen config values on one set; per-recording lapse rates by cause and trend output."""
    recs, baseline, roles = load_set(set_name, rec_dir)
    lapses = lapse_rates(recs, baseline, roles, config.LAPSE_EYES_CLOSED_Z, config.LAPSE_MOVEMENT_SHARE,
                         config.LAPSE_BLINK_FACTOR)
    trend = trend_rates(recs, baseline, roles, config.TREND_SLOPE_SD_PER_MIN)
    out.mkdir(parents=True, exist_ok=True)
    lapses.insert(0, "set", set_name)
    trend.insert(0, "set", set_name)
    lapses.to_csv(out / "lapse_rates.csv", index=False)
    trend.to_csv(out / "trend.csv", index=False)
    rows = []                              # per epoch, for the figures (tools/figures.py)
    for rel, fss in recs.items():
        cues = lapse_timeline(fss, baseline, eyes_closed_z=config.LAPSE_EYES_CLOSED_Z,
                              movement_share=config.LAPSE_MOVEMENT_SHARE, blink_factor=config.LAPSE_BLINK_FACTOR)
        tr = trend_timeline(fss, baseline, config.TREND_SLOPE_SD_PER_MIN)
        rows += [{"set": set_name, "recording": rel, "t_s": f.timestamp, "lapse_cause": c.lapse_cause or "",
                  "eyes_closed_index": round(c.eyes_closed_index, 3), "blink_rate": round(c.blink_rate, 2),
                  "artefact_burst_rate": round(c.artefact_burst_rate, 3),
                  "trend_slope": round(slope, 3), "trend_flag": flag or ""}
                 for f, c, (slope, flag) in zip(fss, cues, tr)]
    pd.DataFrame(rows).to_csv(out / "timeline.csv", index=False)
    return lapses, trend, baseline


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--recordings", default=str(config.RECORDINGS_DIR))
    ap.add_argument("--evaluate", choices=["tuning", "holdout"], help="evaluate the frozen config values on one set")
    ap.add_argument("--out", help="output folder (default outputs/tuning or outputs/cues/<set>)")
    args = ap.parse_args(argv)
    if args.evaluate:
        out = Path(args.out or config.OUTPUTS_DIR / "cues" / args.evaluate)
        lapses, trend, baseline = evaluate(args.evaluate, out, args.recordings)
        print(f"{args.evaluate}: frozen values z={config.LAPSE_EYES_CLOSED_Z}, movement={config.LAPSE_MOVEMENT_SHARE}, "
              f"blink x{config.LAPSE_BLINK_FACTOR}, trend {config.TREND_SLOPE_SD_PER_MIN} SD/min; "
              f"reading-phase blink rate {baseline.blink_rate:.1f}/min")
        print(lapses.to_string(index=False))
        print(trend.to_string(index=False))
        return lapses, trend
    out = Path(args.out or config.OUTPUTS_DIR / "tuning")
    out.mkdir(parents=True, exist_ok=True)
    chosen, grid, tgrid = search(args.recordings)
    grid.to_csv(out / "lapse_grid.csv", index=False)
    tgrid.to_csv(out / "trend_grid.csv", index=False)
    print("Chosen (TUNING only):", chosen)
    return chosen, grid, tgrid


if __name__ == "__main__":
    main()
