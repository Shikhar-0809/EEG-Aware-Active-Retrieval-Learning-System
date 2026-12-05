"""Report figures from the committed outputs only (nothing is re-run).

    python tools/figures.py [--out outputs/figures]

Each figure is saved as PNG together with the CSV of exactly the data drawn (the table view):

1. fig1_state_timelines     confirmed state per epoch, every HOLD-OUT recording
                            (outputs/holdout/classifier_results.csv)
2. fig2_amplitude_vs_tar    kept-segment amplitude vs TAR, before and after the 1-4 Hz
                            correction, clean epochs, with Spearman rho (same source)
3. fig3_features_by_task    TAR, TBR, ABR and engagement per recording, clean epochs
                            (outputs/holdout/epoch_features.csv; TAR here is uncorrected)
4. fig4_state_proportions   state shares of clean epochs, TUNING (frozen row of
                            outputs/tuning/tuning_grid.csv) vs HOLD-OUT (state_distribution_pct.csv)
Hybrid batch (docs/HYBRID_LOG.md):
5. fig5_lapse_rates         % of epochs per lapse cause, every recording, TUNING vs HOLD-OUT
                            (outputs/cues/<set>/lapse_rates.csv, frozen thresholds)
6. fig6_card_triggers       cards per run by trigger source and condition, real length vs looped
                            (outputs/simulation/runs.csv)
7. fig7_trend_examples      trend slope over time on the recordings long enough to give one
                            (outputs/cues/holdout/timeline.csv), with the frozen threshold
No eSense figure: none of the recordings contains eSense values (docs/HYBRID_LOG.md, Part 3).

Colours: one validated categorical set (blue/orange/aqua/yellow, checked for colour-vision
deficiency) for the states, grey for "no decision"; every figure has a legend or a title naming
its single series.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from eeg_learning import config  # noqa: E402

STATES = ["OPTIMAL", "OVERLOAD", "DISENGAGED", "BREAK", "UNKNOWN"]
COLORS = {"OPTIMAL": "#257de0", "OVERLOAD": "#f47230", "DISENGAGED": "#00b894", "BREAK": "#f2a600",
          "UNKNOWN": "#c8ccd2"}
REJECTED = "#ffffff"
INK, MUTED, GRID = "#1d2330", "#667085", "#e3e6eb"
plt.rcParams.update({"font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": INK, "xtick.color": MUTED,
                     "ytick.color": MUTED, "axes.titlesize": 10, "axes.titlecolor": INK, "axes.spines.top": False,
                     "axes.spines.right": False, "savefig.dpi": 150})
HOLDOUT, TUNING = config.OUTPUTS_DIR / "holdout", config.OUTPUTS_DIR / "tuning"
CUES, SIMULATION = config.OUTPUTS_DIR / "cues", config.OUTPUTS_DIR / "simulation"
CAUSE_COLORS = {"eyes_closed": "#257de0", "blink_rate": "#f47230", "movement": "#00b894", "signal_lost": "#f2a600"}
SOURCE_COLORS = {"eeg_state": "#257de0", "eeg_lapse": "#00b894", "behaviour": "#f47230", "timer": "#f2a600",
                 "random_schedule": MUTED}


def short(rel: str) -> str:
    return Path(rel).stem.replace("_1", "")


def save(fig, data: pd.DataFrame, out: Path, name: str):
    fig.savefig(out / f"{name}.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    data.to_csv(out / f"{name}.csv", index=False)


def legend(ax, states, extra=()):
    handles = [plt.Rectangle((0, 0), 1, 1, color=COLORS[s]) for s in states]
    handles += [plt.Rectangle((0, 0), 1, 1, facecolor=REJECTED, edgecolor=MUTED, hatch="////") for _ in extra]
    ax.legend(handles, [*states, *extra], ncol=len(states) + len(extra), frameon=False, loc="lower left",
              bbox_to_anchor=(0, 1.02), fontsize=8)


def fig1_state_timelines(out):
    res = pd.read_csv(HOLDOUT / "classifier_results.csv")
    data = res[["recording", "label", "timestamp", "confirmed_state", "artifact"]]
    recs = list(dict.fromkeys(data.recording))
    fig, axes = plt.subplots(len(recs), 1, figsize=(9, 0.55 * len(recs) + 1.2), sharex=True)
    for ax, rel in zip(axes, recs):
        g = data[data.recording == rel]
        for _, r in g.iterrows():
            kw = ({"facecolor": REJECTED, "edgecolor": MUTED, "hatch": "////", "lw": 0} if r.artifact
                  else {"color": COLORS.get(r.confirmed_state, COLORS["UNKNOWN"]), "lw": 0})
            ax.axvspan(r.timestamp, r.timestamp + config.HOP_SECONDS, **kw)
        ax.set_yticks([])
        ax.set_ylabel(f"{g.label.iloc[0]}", rotation=0, ha="right", va="center", fontsize=8, color=INK)
        ax.spines["left"].set_visible(False)
    axes[-1].set_xlabel("time in recording (s)")
    legend(axes[0], [s for s in STATES if s in set(data.confirmed_state)], extra=["rejected epoch"])
    fig.suptitle("Confirmed state per 2 s step, hold-out recordings (frozen settings)", y=1.0, fontsize=10, color=INK)
    save(fig, data, out, "fig1_state_timelines")


def fig2_amplitude_vs_tar(out):
    res = pd.read_csv(HOLDOUT / "classifier_results.csv")
    clean = res[~res.artifact.astype(bool)][["recording", "p2p_kept_uv", "tar", "tar_classified"]]
    rho_raw = clean[["p2p_kept_uv", "tar"]].corr(method="spearman").iloc[0, 1]
    rho_cor = clean[["p2p_kept_uv", "tar_classified"]].corr(method="spearman").iloc[0, 1]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), sharey=True)
    for ax, col, rho, title in ((axes[0], "tar", rho_raw, "Before: raw TAR"),
                                (axes[1], "tar_classified", rho_cor, "After: TAR with 1-4 Hz power regressed out")):
        ax.scatter(clean.p2p_kept_uv, clean[col], s=10, color=COLORS["OPTIMAL"], alpha=.55, edgecolors="white", linewidths=.4)
        ax.set_title(f"{title}\nSpearman ρ = {rho:.2f} (n = {len(clean)} clean epochs)")
        ax.set_xlabel("peak-to-peak amplitude of the analysed segments (µV)")
        ax.set_yscale("log")
        ax.grid(axis="y", color=GRID, lw=.6)
    axes[0].set_ylabel("theta/alpha ratio (log scale)")
    fig.suptitle("Does TAR follow signal size? Hold-out recordings, clean epochs", y=1.04, fontsize=10, color=INK)
    data = clean.assign(rho_raw=round(rho_raw, 2), rho_corrected=round(rho_cor, 2))
    save(fig, data, out, "fig2_amplitude_vs_tar")
    return round(rho_raw, 2), round(rho_cor, 2)


def fig3_features_by_task(out):
    ep = pd.read_csv(HOLDOUT / "epoch_features.csv")
    clean = ep[~ep.artifact.astype(bool) & (ep.role != "other")]
    labels = list(dict.fromkeys(clean.label))
    feats = (("tar", "TAR (θ/α, uncorrected)"), ("tbr", "TBR (θ/β)"), ("abr", "ABR (α/β)"), ("eng", "engagement β/(α+θ)"))
    fig, axes = plt.subplots(1, 4, figsize=(12, 3.8), sharey=False)
    for ax, (f, name) in zip(axes, feats):
        ax.boxplot([clean[clean.label == lab][f] for lab in labels], showfliers=False, widths=.55,
                   patch_artist=True, boxprops={"facecolor": "#cce3fd", "edgecolor": COLORS["OPTIMAL"], "lw": 1},
                   medianprops={"color": INK, "lw": 1.5}, whiskerprops={"color": MUTED}, capprops={"color": MUTED})
        ax.set_xticks(range(1, len(labels) + 1), labels, rotation=50, ha="right", fontsize=8)
        ax.set_title(name)
        ax.grid(axis="y", color=GRID, lw=.6)
    fig.suptitle("Feature distributions per hold-out recording (clean epochs; box = middle half, line = median)",
                 y=1.02, fontsize=10, color=INK)
    data = clean[["recording", "label", "role", "tar", "tbr", "abr", "eng"]]
    save(fig, data, out, "fig3_features_by_task")


def fig4_state_proportions(out):
    grid = pd.read_csv(TUNING / "tuning_grid.csv")
    for k in ("STATE_WINDOW_S", "STATE_MAJORITY", "OVERLOAD_ENTRY_SD", "OPTIMAL_ALPHA_SD", "SLOW_ARTIFACT_UV",
              "TAR_DELTA_REGRESSION"):
        grid = grid[grid[k] == getattr(config, k)]
    frozen = grid.iloc[0]
    rows = []
    for col in [c for c in grid.columns if ".csv:" in c]:
        rec, state = col.split(":")
        rows.append({"set": "TUNING", "recording": short(rec), "state": state, "pct": 0 if pd.isna(frozen[col]) else frozen[col]})
    labels = {short(r): lab for r, lab in pd.read_csv(HOLDOUT / "classifier_results.csv")[["recording", "label"]]
              .drop_duplicates().itertuples(index=False)}
    hold = pd.read_csv(HOLDOUT / "state_distribution_pct.csv")
    by_label = {v: k for k, v in labels.items()}
    for _, r in hold.iterrows():
        for s in STATES:
            if s in hold.columns:
                rows.append({"set": "HOLD-OUT", "recording": by_label.get(r.label, r.label), "state": s, "pct": r[s]})
    data = pd.DataFrame(rows)
    wide = data.pivot_table(index=["set", "recording"], columns="state", values="pct", fill_value=0, sort=False)
    wide = wide[[s for s in STATES if s in wide.columns]]
    fig, ax = plt.subplots(figsize=(9, 0.42 * len(wide) + 1.4))
    y = list(range(len(wide)))[::-1]
    left = pd.Series(0.0, index=wide.index)
    for s in wide.columns:
        ax.barh(y, wide[s], left=left, color=COLORS[s], edgecolor="white", linewidth=2, height=.7, label=s)
        for yi, (w, l) in zip(y, zip(wide[s], left)):
            if w >= 8:
                ax.text(l + w / 2, yi, f"{w:.0f}", ha="center", va="center", fontsize=7, color=INK)
        left += wide[s]
    ax.set_yticks(y, [f"{st}  {rec}" for st, rec in wide.index], fontsize=8)
    ax.set_xlim(0, 100)
    ax.set_xlabel("% of clean epochs")
    legend(ax, list(wide.columns))
    ax.set_title("State shares, tuning vs hold-out recordings (frozen settings)", pad=26)
    save(fig, data, out, "fig4_state_proportions")
    return data


def fig5_lapse_rates(out):
    data = pd.concat([pd.read_csv(CUES / s / "lapse_rates.csv") for s in ("tuning", "holdout")], ignore_index=True)
    data = data.assign(recording=data.recording.map(short))
    causes = list(CAUSE_COLORS)
    fig, ax = plt.subplots(figsize=(9, 0.42 * len(data) + 1.4))
    y = list(range(len(data)))[::-1]
    left = pd.Series(0.0, index=data.index)
    for c in causes:
        ax.barh(y, data[f"{c}_pct"], left=left, color=CAUSE_COLORS[c], edgecolor="white", linewidth=2, height=.7)
        for yi, w, lft in zip(y, data[f"{c}_pct"], left):
            if w >= 8:
                ax.text(lft + w / 2, yi, f"{w:.0f}", ha="center", va="center", fontsize=7, color=INK)
        left += data[f"{c}_pct"]
    ax.set_yticks(y, [f"{st.upper().replace('HOLDOUT', 'HOLD-OUT')}  {r}" for st, r in zip(data.set, data.recording)], fontsize=8)
    ax.set_xlim(0, 100)
    ax.set_xlabel("% of epochs with a lapse of this cause (rest: no lapse)")
    handles = [plt.Rectangle((0, 0), 1, 1, color=CAUSE_COLORS[c]) for c in causes]
    ax.legend(handles, causes, ncol=4, frameon=False, loc="lower left", bbox_to_anchor=(0, 1.02), fontsize=8)
    ax.set_title("Attention-lapse causes per recording, frozen thresholds (tuning vs hold-out)", pad=26)
    save(fig, data, out, "fig5_lapse_rates")
    return data


def fig6_card_triggers(out):
    runs = pd.read_csv(SIMULATION / "runs.csv")
    lapse = [c for c in runs if c.startswith("n_lapse_")]
    beh = [c for c in runs if c.startswith("n_behaviour_")]
    runs = runs.assign(eeg_state=runs.n_eeg_triggered, eeg_lapse=runs[lapse].sum(axis=1), behaviour=runs[beh].sum(axis=1),
                       timer=runs.n_timer, random_schedule=runs.n_random,
                       length=runs.variant.map(lambda v: "real length" if v == "native" else "looped to 15 min (timing test)"))
    data = runs.groupby(["length", "condition"], sort=False)[list(SOURCE_COLORS)].mean().round(2).reset_index()
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.4), sharey=False)
    for ax, (length, g) in zip(axes, data.groupby("length", sort=False)):
        bottom = pd.Series(0.0, index=g.index)
        for src, col in SOURCE_COLORS.items():
            ax.bar(g.condition, g[src], bottom=bottom, color=col, edgecolor="white", linewidth=1.5, width=.6)
            bottom += g[src]
        ax.set_title(length)
        ax.set_ylabel("cards per run (mean of 7 recordings)")
        ax.grid(axis="y", color=GRID, lw=.6)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in SOURCE_COLORS.values()]
    axes[0].legend(handles, list(SOURCE_COLORS), ncol=5, frameon=False, loc="lower left", bbox_to_anchor=(0, 1.1), fontsize=8)
    fig.suptitle("What triggered each card, simulated sessions (scripted learner)", y=1.12, fontsize=10, color=INK)
    save(fig, data, out, "fig6_card_triggers")
    return data


def fig7_trend_examples(out):
    tl = pd.read_csv(CUES / "holdout" / "timeline.csv")
    has = tl.dropna(subset=["trend_slope"]).groupby("recording").size()
    recs = [r for r in has.sort_values(ascending=False).index[:3]]
    data = tl[tl.recording.isin(recs)][["recording", "t_s", "trend_slope", "trend_flag"]]
    fig, axes = plt.subplots(len(recs), 1, figsize=(9, 1.9 * len(recs) + 0.6), sharex=True)
    thr = config.TREND_SLOPE_SD_PER_MIN
    for ax, rel in zip(axes, recs):
        g = data[data.recording == rel]
        ax.plot(g.t_s, g.trend_slope, color=COLORS["OPTIMAL"], lw=1.5)
        for sign in (1, -1):
            ax.axhline(sign * thr, color=MUTED, lw=.8, ls="--")
        ax.set_ylabel("slope (SD/min)")
        ax.set_title(f"{short(rel)}: log TAR slope vs the first {config.TREND_REF_S} s (flags: {int(g.trend_flag.notna().sum())} epochs)",
                     loc="left", fontsize=9)
        ax.grid(axis="y", color=GRID, lw=.6)
    axes[-1].set_xlabel("time in recording (s)")
    fig.suptitle(f"Trend detector on the longest hold-out recordings (dashed: ±{thr:g} SD/min threshold)",
                 y=1.0, fontsize=10, color=INK)
    save(fig, data, out, "fig7_trend_examples")
    return data


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(config.OUTPUTS_DIR / "figures"))
    out = Path(ap.parse_args(argv).out)
    out.mkdir(parents=True, exist_ok=True)
    fig1_state_timelines(out)
    rhos = fig2_amplitude_vs_tar(out)
    fig3_features_by_task(out)
    fig4_state_proportions(out)
    fig5_lapse_rates(out)
    fig6_card_triggers(out)
    fig7_trend_examples(out)
    print(f"Figures and their data written to {out} (Spearman rho before/after correction: {rhos[0]} / {rhos[1]})")
    return rhos


if __name__ == "__main__":
    main()
