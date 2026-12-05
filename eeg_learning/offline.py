"""Offline evaluation of recorded OpenViBE sessions with the *live* pipeline code.

    python -m eeg_learning.offline

Writes CSVs and figures to outputs/offline/ - this is the evidence for report
Section 4.4 and the pilot questions in §14 (do the states occur, do OVERLOAD and
DISENGAGED separate, how stable is the classifier, what artifact threshold).
"""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

from . import config
from .acquisition import load_openvibe_csv
from .classifier import Baseline, BaselineCalibrator, CalibrationError, CognitiveStateClassifier
from .processing import FeatureExtractor, SignalFilter, epochs_from_signal
from .reporting import stability_metrics

# (label, role, relative path). role: baseline_closed / baseline_open / task / other
RECORDINGS = [
    ("Eyes closed (rest) #1", "baseline_closed", "eyes_closed.csv"),
    ("Eyes closed (rest) #2", "baseline_closed", "eyes_closed2.csv"),
    ("Reading baseline (eyes open) #1", "baseline_open", "eyes_open.csv"),
    ("Reading baseline (eyes open) #2", "baseline_open", "eyes_open2.csv"),
    ("Reading", "task", "reading_task.csv"),
    ("Reading", "task", "reading_task2.csv"),
    ("Retrieval", "task", "retrieval_task.csv"),
    ("Retrieval", "task", "retrieval_task2.csv"),
    ("Easy learning", "task", "cognitive_tasks/easy_learning/easy_learning_1.csv"),
    ("Difficult learning", "task", "cognitive_tasks/difficult_learning/difficult_learning_1.csv"),
    ("Disengagement", "task", "cognitive_tasks/disengagement/disengagement_1.csv"),
    ("Unknown task (excluded)", "other", "eeg_recording.csv"),
]
# docs/TUNING_SPLIT.md (fixed 4 Dec 2026 before tuning): files and baseline pair of each set
SETS = {
    "tuning": {"files": ["eyes_closed.csv", "eyes_open.csv", "reading_task.csv", "retrieval_task.csv"],
               "baseline": (("eyes_closed", "eyes_closed.csv"), ("easy_reading", "eyes_open.csv"))},
    "holdout": {"files": ["eyes_closed2.csv", "eyes_open2.csv", "reading_task2.csv", "retrieval_task2.csv",
                          "cognitive_tasks/easy_learning/easy_learning_1.csv",
                          "cognitive_tasks/difficult_learning/difficult_learning_1.csv",
                          "cognitive_tasks/disengagement/disengagement_1.csv"],
                "baseline": config.BASELINE_RECORDINGS},
}
STATE_COLORS = {"UNKNOWN": "#9aa0a6", "OPTIMAL": "#1f8a4c", "OVERLOAD": "#c2372f", "DISENGAGED": "#c27a12",
                "NOT_OPTIMAL": "#7b3fa0", "BREAK": "#2f5bd3"}


def extract_all(rec_dir: Path, files=None):
    fx = FeatureExtractor()
    rows, signals = [], {}
    for label, role, rel in RECORDINGS:
        if files is not None and rel not in files:
            continue
        path = rec_dir / rel
        if not path.exists():
            print(f"  missing: {rel}")
            continue
        sig = load_openvibe_csv(path)
        signals[rel] = sig
        for i, (ep, start) in enumerate(epochs_from_signal(sig)):
            fs = fx.extract(ep, start)
            rows.append({"recording": rel, "label": label, "role": role, "epoch": i, **fs.as_dict()})
    return pd.DataFrame(rows), signals


def amplitude_sweep(df):
    out = []
    for thr in (80, 100, 120, 150, 200, 250, 300):
        for rel, g in df.groupby("recording", sort=False):
            out.append({"threshold_uv": thr, "recording": rel, "accepted_pct": round(100 * (g.p2p_uv <= thr).mean(), 1)})
    return pd.DataFrame(out).pivot(index="recording", columns="threshold_uv", values="accepted_pct")


def compute_baseline(df, files=config.BASELINE_RECORDINGS) -> Baseline:
    """The same phase -> recording list the app replays (V3-14); it used both eyes-open files before."""
    cal = BaselineCalibrator()
    for phase, rel in files:
        for _, r in df[df.recording == rel].iterrows():
            cal.add(phase, _fs(r))
    return cal.compute_baseline()


def _fs(r):
    from .processing import FeatureSet
    eng = r.eng if "eng" in r else r.beta / (r.alpha + r.theta)
    return FeatureSet(r.timestamp, r.theta, r.alpha, r.beta, r.tar, r.tbr, r.abr, r.p2p_uv, None, bool(r.artifact),
                      r.reject_reason, eng, r.get("delta", float("nan")), r.get("p2p_kept_uv", float("nan")),
                      int(r.get("blink_count", 0)), r.get("move_frac", float("nan")))


def classify_tasks(df, baseline):
    out = []
    # eyes-closed rest is classified too: it must not come out OPTIMAL
    for rel, g in df[df.role.isin(["task", "baseline_closed"])].groupby("recording", sort=False):
        clf = CognitiveStateClassifier(baseline)
        for _, r in g.iterrows():
            fs = _fs(r)
            step = clf.update(fs)
            out.append({**r.to_dict(), "tar_classified": baseline.adjust(fs).tar, "candidate_state": step.candidate.value if step.candidate else "",
                        "confirmed_state": step.state.value, "changed": step.changed, "reason": step.reason})
    return pd.DataFrame(out)


def overload_by_amplitude(results, baseline):
    """Does OVERLOAD just track signal size (blinks, movement)? Share of clean task epochs
    whose raw candidate is OVERLOAD, by quartile of peak-to-peak amplitude over the analysed
    (kept) 1 s segments - the signal the spectrum was computed from (V3-1). The Spearman
    correlation with TAR is reported both ways: whole epoch (the old figure, which includes
    the blinks that were cut out of the spectrum) and kept segments only."""
    clean = results[~results.artifact].copy()
    clean["quartile"] = pd.qcut(clean.p2p_kept_uv, 4, labels=["Q1 (smallest)", "Q2", "Q3", "Q4 (largest)"])
    rows = []
    for q, g in clean.groupby("quartile", observed=True):
        rows.append({"amplitude_quartile": q, "p2p_uv_range": f"{g.p2p_kept_uv.min():.0f}-{g.p2p_kept_uv.max():.0f}",
                     "epochs": len(g), "overload_candidate_pct": round(100 * (g.candidate_state == "OVERLOAD").mean(), 1)})
    rho = lambda a, b: round(clean[[a, b]].corr(method="spearman").iloc[0, 1], 2)
    for name, a, b in (("Spearman(p2p whole epoch, TAR) [old figure]", "p2p_uv", "tar"),
                       ("Spearman(p2p kept segments, TAR)", "p2p_kept_uv", "tar"),
                       ("Spearman(p2p kept segments, TAR as classified)", "p2p_kept_uv", "tar_classified")):
        rows.append({"amplitude_quartile": name, "p2p_uv_range": "", "epochs": len(clean), "overload_candidate_pct": rho(a, b)})
    return pd.DataFrame(rows)


def separability(df):
    """Open item #7: do the 'difficult' and 'disengagement' recordings differ on the features?"""
    clean = df[~df.artifact]
    a = clean[clean.label == "Difficult learning"]
    b = clean[clean.label == "Disengagement"]
    rows = []
    for f in ("tar", "tbr", "abr", "eng"):
        if len(a) > 2 and len(b) > 2:
            u, p = mannwhitneyu(a[f], b[f])
            rbc = 1 - 2 * u / (len(a) * len(b))         # rank-biserial effect size
            rows.append({"feature": f, "difficult_median": a[f].median(), "disengagement_median": b[f].median(),
                         "n_difficult": len(a), "n_disengagement": len(b), "mann_whitney_p": p, "rank_biserial": rbc})
    return pd.DataFrame(rows)


def figures(df, results, signals, out: Path):
    filt = SignalFilter()
    # 1. raw vs filtered segment
    rel = "eyes_open2.csv" if "eyes_open2.csv" in signals else next(iter(signals))
    seg = signals[rel][config.FS * 20: config.FS * 24] * config.COUNTS_TO_UV
    t = np.arange(seg.size) / config.FS
    fig, ax = plt.subplots(2, 1, figsize=(10, 5), sharex=True)
    ax[0].plot(t, seg, lw=.7, color="#555"); ax[0].set_title(f"Raw EEG, 4 s from {rel} (Fp1, MindWave Mobile 2)"); ax[0].set_ylabel("µV")
    ax[1].plot(t, filt.apply(seg), lw=.7, color="#2f5bd3"); ax[1].set_title(f"After {config.BANDPASS[0]}–{config.BANDPASS[1]:.0f} Hz Butterworth band-pass (order {config.FILTER_ORDER}, zero-phase)"
                + (f" + {config.LINE_FREQ} Hz notch" if config.LINE_FREQ else ""))
    ax[1].set_ylabel("µV"); ax[1].set_xlabel("time (s)")
    fig.tight_layout(); fig.savefig(out / "fig_raw_vs_filtered.png", dpi=150); plt.close(fig)

    # 2. mean Welch PSD per condition with bands marked
    fx = FeatureExtractor()
    fig, ax = plt.subplots(figsize=(10, 5))
    for label in ["Eyes closed (rest) #2", "Reading baseline (eyes open) #2", "Retrieval", "Difficult learning", "Disengagement"]:
        rels = [r for l, _, r in RECORDINGS if l == label and r in signals]
        psds = []
        for r in rels:
            for ep, _ in epochs_from_signal(signals[r]):
                f_ = filt.apply(ep * config.COUNTS_TO_UV)
                if not fx.extract(ep).artifact:
                    freqs, p = fx.compute_psd(f_); psds.append(p)
        if psds:
            ax.semilogy(freqs, np.mean(psds, axis=0), label=f"{label} (n={len(psds)} clean epochs)")
    for name, (lo, hi) in config.BANDS.items():
        ax.axvspan(lo, hi, alpha=.08, color={"theta": "C0", "alpha": "C1", "beta": "C2"}[name])
        ax.text((lo + hi) / 2, 0.96, name, ha="center", va="top", transform=ax.get_xaxis_transform())
    ax.set_xlim(0, 40); ax.set_xlabel("frequency (Hz)"); ax.set_ylabel("PSD (µV²/Hz)"); ax.set_title(f"Welch PSD ({config.WELCH_NPERSEG / config.FS:g} s Hann, 50 % overlap), clean epochs only")
    ax.legend(fontsize=8); fig.tight_layout(); fig.savefig(out / "fig_psd_bands.png", dpi=150); plt.close(fig)

    # 3. ratios by condition (clean epochs)
    clean = df[~df.artifact & (df.role != "other")]
    labels = list(dict.fromkeys(clean.label))
    fig, axes = plt.subplots(1, 4, figsize=(16, 4.5))
    for ax, f in zip(axes, ("tar", "tbr", "abr", "eng")):
        ax.boxplot([clean[clean.label == l][f] for l in labels], showfliers=False)
        ax.set_xticks(range(1, len(labels) + 1), labels, rotation=55, ha="right", fontsize=8); ax.set_title(f.upper())
    fig.suptitle("Band ratios by recording condition (clean epochs)"); fig.tight_layout(); fig.savefig(out / "fig_ratios_by_condition.png", dpi=150); plt.close(fig)

    # 4. state timelines
    recs = list(dict.fromkeys(results.recording))
    fig, axes = plt.subplots(len(recs), 1, figsize=(11, 0.7 * len(recs) + 1), squeeze=False)
    for ax, rel in zip(axes[:, 0], recs):
        g = results[results.recording == rel]
        for _, r in g.iterrows():
            ax.axvspan(r.timestamp, r.timestamp + config.HOP_SECONDS, color="#ddd" if r.artifact else STATE_COLORS[r.confirmed_state], lw=0)
        ax.set_yticks([]); ax.set_xlim(0, g.timestamp.max() + config.HOP_SECONDS)
        ax.set_ylabel(f"{g.label.iloc[0]}\n{Path(rel).name}", rotation=0, ha="right", va="center", fontsize=7)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in STATE_COLORS.values()] + [plt.Rectangle((0, 0), 1, 1, color="#ddd")]
    fig.legend(handles, list(STATE_COLORS) + ["rejected epoch"], loc="upper center", ncol=5, fontsize=8)
    axes[-1, 0].set_xlabel("time (s)"); fig.tight_layout(rect=(0, 0, 1, .93)); fig.savefig(out / "fig_state_timelines.png", dpi=150); plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--recordings", default=str(config.RECORDINGS_DIR))
    ap.add_argument("--out", default=str(config.OUTPUTS_DIR / "offline"))
    ap.add_argument("--window", type=float, help=f"decision window in s (config: {config.STATE_WINDOW_S})")
    ap.add_argument("--majority", type=float, help=f"share a state needs (config: {config.STATE_MAJORITY})")
    ap.add_argument("--dwell", type=float, help=f"minimum dwell in s (config: {config.MIN_DWELL_S})")
    ap.add_argument("--set", choices=["all", *SETS], default="all", help="docs/TUNING_SPLIT.md")
    ap.add_argument("--delta-regression", action="store_true", help="regress 1-4 Hz power out of TAR (V3-1)")
    args = ap.parse_args(argv)
    config.TAR_DELTA_REGRESSION = config.TAR_DELTA_REGRESSION or args.delta_regression
    for name, val in (("STATE_WINDOW_S", args.window), ("STATE_MAJORITY", args.majority), ("MIN_DWELL_S", args.dwell)):
        if val is not None:
            setattr(config, name, val)
    print(f"Decision window {config.STATE_WINDOW_S} s, majority {config.STATE_MAJORITY}, dwell {config.MIN_DWELL_S} s")
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)

    print("Extracting features ...")
    chosen = SETS.get(args.set, {"files": None, "baseline": config.BASELINE_RECORDINGS})
    df, signals = extract_all(Path(args.recordings), chosen["files"])
    df.to_csv(out / "epoch_features.csv", index=False)
    quality = df.groupby(["recording", "label"], sort=False).agg(
        epochs=("epoch", "size"), accepted=("artifact", lambda s: int((~s).sum())), median_p2p_uv=("p2p_uv", "median")).reset_index()
    quality["accepted_pct"] = (100 * quality.accepted / quality.epochs).round(1)
    quality.to_csv(out / "recording_quality.csv", index=False)
    amplitude_sweep(df).to_csv(out / "amplitude_acceptance.csv")

    try:
        baseline = compute_baseline(df, chosen["baseline"])
    except CalibrationError as exc:
        print("Baseline failed:", exc); return 1
    pd.DataFrame({"feature": list(baseline.means), "mean": list(baseline.means.values()),
                  "std": list(baseline.stds.values()), "n_epochs": [baseline.counts[f] for f in baseline.means]}).to_csv(out / "baseline.csv", index=False)

    results = classify_tasks(df, baseline)
    results.to_csv(out / "classifier_results.csv", index=False)
    clean_res = results[~results.artifact]
    dist = (clean_res.groupby(["label", "confirmed_state"]).size() / clean_res.groupby("label").size() * 100).round(1).unstack(fill_value=0)
    dist.to_csv(out / "state_distribution_pct.csv")
    cand = (clean_res.assign(candidate_state=clean_res.candidate_state.replace("", "INDETERMINATE"))
            .groupby(["label", "candidate_state"]).size().unstack(fill_value=0))
    cand.to_csv(out / "candidate_counts.csv")
    stab = []
    for rel, g in results.groupby("recording", sort=False):
        m = stability_metrics([{"phase": "task", "candidate_state": r.candidate_state, "confirmed_state": r.confirmed_state,
                                "artifact_flag": r.artifact} for r in g.itertuples()])
        stab.append({"recording": rel, "label": g.label.iloc[0], **{k: v for k, v in m.items() if k != "mean_dwell_s"},
                     **{f"dwell_{k}_s": v for k, v in m["mean_dwell_s"].items()}})
    pd.DataFrame(stab).to_csv(out / "stability.csv", index=False)
    sep = separability(df)
    sep.to_csv(out / "overload_vs_disengaged_separability.csv", index=False)
    amp = overload_by_amplitude(results, baseline)
    amp.to_csv(out / "overload_by_amplitude_quartile.csv", index=False)
    figures(df, results, signals, out)

    pd.set_option("display.width", 160)
    print("\nRecording quality (artifact threshold %.0f uV p2p):" % config.ARTIFACT_P2P_UV)
    print(quality.to_string(index=False))
    print(f"\nBaseline (reference phase {config.CALIBRATION_REFERENCE_PHASE}: "
          f"{dict(chosen['baseline'])[config.CALIBRATION_REFERENCE_PHASE]}):")
    for f in baseline.means:
        print(f"  {f.upper()}: mean {baseline.means[f]:.3f}  sd {baseline.stds[f]:.3f}  (n={baseline.counts[f]})")
    print("\nConfirmed state, % of clean epochs per task condition:\n", dist.to_string())
    print("\nRaw candidate per clean epoch (before hysteresis):\n", cand.to_string())
    print("\nOVERLOAD candidate by kept-segment amplitude (flat = OVERLOAD is not just signal size):\n",
          amp.to_string(index=False))
    print("\nOVERLOAD vs DISENGAGED separability (Difficult vs Disengagement recordings):\n", sep.round(4).to_string(index=False))
    print("\nStability:\n", pd.DataFrame(stab).to_string(index=False))
    print(f"\nAll outputs written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
