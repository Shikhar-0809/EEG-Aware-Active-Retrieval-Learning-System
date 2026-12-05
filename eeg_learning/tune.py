"""Development tuning of the EEG rules on the TUNING recordings only (docs/TUNING_SPLIT.md).

    python -m eeg_learning.tune [--out outputs/tuning]

Grid over: decision window / majority (dwell = window), OVERLOAD threshold k
(OVERLOAD_ENTRY_SD), alpha ceiling (OPTIMAL_ALPHA_SD), blink threshold
(SLOW_ARTIFACT_UV) and the 1-4 Hz regression of TAR. Never reads a hold-out file.

Selection rule, fixed before the search was run:
  feasible  = eyes-closed rest confirmed OPTIMAL in <= 5 % of its clean epochs
              AND |Spearman(kept-segment p2p, TAR as classified)| <= 0.20 on task epochs
              AND <= 1 confirmed state change per minute in every task recording
  among feasible: fewest parameters changed from the current config, then the
  smallest |rho|, then the largest share of clean task epochs with a confirmed
  (not UNKNOWN) state. "Every state appears" is deliberately not a criterion.
"""
from __future__ import annotations

import argparse
import itertools
from pathlib import Path

import pandas as pd

from . import config
from . import offline

GRID = {
    "STATE_WINDOW_S": [16, 30],
    "STATE_MAJORITY": [0.5, 0.6],
    "OVERLOAD_ENTRY_SD": [0.75, 1.0, 1.5],
    "OPTIMAL_ALPHA_SD": [0.5, 1.0, 1.5],
    "SLOW_ARTIFACT_UV": [40.0, 60.0, 80.0],
    "TAR_DELTA_REGRESSION": [False, True],
}
MAX_CLOSED_OPTIMAL_PCT, MAX_ABS_RHO, MAX_CHANGES_PER_MIN = 5.0, 0.20, 1.0


def evaluate(df, results):
    """Criteria for one parameter combination (TUNING files only)."""
    clean = results[~results.artifact]
    closed = clean[clean.role == "baseline_closed"]
    task = clean[clean.role == "task"]
    rho = task[["p2p_kept_uv", "tar_classified"]].corr(method="spearman").iloc[0, 1]
    changes = [g.changed.sum() / (len(g) * config.HOP_SECONDS / 60) for _, g in results[results.role == "task"].groupby("recording")]
    out = {"closed_optimal_pct": round(100 * (closed.confirmed_state == "OPTIMAL").mean(), 1),
           "rho_p2p_kept_tar": round(rho, 3), "max_changes_per_min": round(max(changes), 2),
           "decided_pct": round(100 * (task.confirmed_state != "UNKNOWN").mean(), 1)}
    for rel, g in clean.groupby("recording"):
        for s, v in (g.confirmed_state.value_counts(normalize=True) * 100).round(1).items():
            out[f"{rel}:{s}"] = v
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--recordings", default=str(config.RECORDINGS_DIR))
    ap.add_argument("--out", default=str(config.OUTPUTS_DIR / "tuning"))
    args = ap.parse_args(argv)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    tuning = offline.SETS["tuning"]
    current = {k: getattr(config, k) for k in GRID}
    saved = {k: getattr(config, k) for k in (*GRID, "MIN_DWELL_S")}
    rows, features = [], {}
    try:
        for combo in itertools.product(*GRID.values()):
            p = dict(zip(GRID, combo))
            for k, v in p.items():
                setattr(config, k, v)
            config.MIN_DWELL_S = p["STATE_WINDOW_S"]
            if p["SLOW_ARTIFACT_UV"] not in features:        # only the blink threshold changes the features
                features[p["SLOW_ARTIFACT_UV"]] = offline.extract_all(Path(args.recordings), tuning["files"])[0]
            df = features[p["SLOW_ARTIFACT_UV"]]
            results = offline.classify_tasks(df, offline.compute_baseline(df, tuning["baseline"]))
            rows.append({**p, "changed_params": sum(p[k] != current[k] for k in GRID), **evaluate(df, results)})
    finally:
        for k, v in saved.items():
            setattr(config, k, v)
    grid = pd.DataFrame(rows)
    grid["feasible"] = ((grid.closed_optimal_pct <= MAX_CLOSED_OPTIMAL_PCT) & (grid.rho_p2p_kept_tar.abs() <= MAX_ABS_RHO)
                        & (grid.max_changes_per_min <= MAX_CHANGES_PER_MIN))
    grid = grid.assign(abs_rho=grid.rho_p2p_kept_tar.abs()).sort_values(
        ["feasible", "changed_params", "abs_rho", "decided_pct"], ascending=[False, True, True, False])
    grid.to_csv(out / "tuning_grid.csv", index=False)
    print(f"{grid.feasible.sum()} of {len(grid)} combinations feasible. Best 10:")
    print(grid.drop(columns="abs_rho").head(10).to_string(index=False))
    return grid


if __name__ == "__main__":
    main()
