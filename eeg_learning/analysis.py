"""Study results (§12.7): one command from the database to the final tables and figure.

    python -m eeg_learning.analysis

Uses study sessions only (setup > Study visit; demos are ignored). For each
participant x condition it collects the immediate quiz %, 48-hour retention quiz %
and raw NASA-TLX, then for each measure:

Retention quizzes taken sooner than config.MIN_RETENTION_DELAY_H (40 h) after the part
are excluded (they are not a 48-hour retention measure); the count is in summary.md.

* descriptives (mean, SD, n) per condition,
* Friedman test across adaptive / random / control (participants with all three),
  with Kendall's W as effect size,
* pairwise Wilcoxon signed-rank tests, Holm-corrected, with matched-pairs
  rank-biserial correlation as effect size.

Non-parametric tests are used throughout: with ~18-24 participants and bounded
quiz scores, normality cannot be assumed. Writes outputs/study/.
"""
from __future__ import annotations

import argparse
import json
from itertools import combinations
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import f as f_dist
from scipy.stats import friedmanchisquare, rankdata, wilcoxon

from . import config
from .db import SessionRepository
from .protocol import CONDITIONS

MEASURES = {
    "immediate_pct": "Immediate quiz (%)",
    "retention_pct": "48-hour retention quiz (%)",
    "raw_tlx": "Workload, raw NASA-TLX (0-100)",
}


def has_human(quiz_row, marks) -> bool:
    return not marks.empty and (marks["quiz_id"] == quiz_row["quiz_id"]).any()


def quiz_pct(quiz_row, marks) -> float:
    """Quiz score in %. Blind human marks (mean over markers, per item) replace the automatic
    marks for every item that has them; unmarked items keep the automatic mark."""
    answers = json.loads(quiz_row["answers_json"]) if quiz_row.get("answers_json") else []
    if not answers:
        return 100 * quiz_row["score"] / quiz_row["max_score"]
    auto = [a.get("score", 0.0) for a in answers]
    if has_human(quiz_row, marks):
        human = marks[marks["quiz_id"] == quiz_row["quiz_id"]].groupby("item_index")["mark"].mean()
        auto = [float(human.get(i, auto[i])) for i in range(len(auto))]
    return 100 * sum(auto) / quiz_row["max_score"]


def retention_hours(quiz_row, session_row) -> float:
    """Hours between the study part's start and its retention quiz (stored since 4 Dec 2026;
    older rows are computed from the timestamps)."""
    h = quiz_row.get("hours_since")
    if h is not None and not pd.isna(h):
        return float(h)
    return (quiz_row["administered_at"] - session_row["started_at"]) / 3600


def rm_anova(wide: pd.DataFrame) -> dict:
    """One-way repeated-measures ANOVA with Greenhouse-Geisser correction (complete cases)."""
    x = wide.to_numpy(dtype=float)
    n, k = x.shape
    grand = x.mean()
    ss_cond = n * ((x.mean(axis=0) - grand) ** 2).sum()
    ss_subj = k * ((x.mean(axis=1) - grand) ** 2).sum()
    ss_err = ((x - grand) ** 2).sum() - ss_cond - ss_subj
    df1, df2 = k - 1, (n - 1) * (k - 1)
    if ss_err <= 0:
        return {}
    F = (ss_cond / df1) / (ss_err / df2)
    centre = np.eye(k) - np.ones((k, k)) / k
    sc = centre @ np.cov(x, rowvar=False) @ centre
    eps = float(np.trace(sc) ** 2 / (df1 * np.trace(sc @ sc))) if np.trace(sc @ sc) > 0 else 1.0
    eps = min(1.0, max(eps, 1.0 / df1))
    return {"rm_anova_F": F, "rm_anova_df": f"{df1}, {df2}", "rm_anova_p": float(f_dist.sf(F, df1, df2)),
            "rm_anova_p_gg": float(f_dist.sf(F, eps * df1, eps * df2)), "gg_epsilon": eps,
            "partial_eta_sq": ss_cond / (ss_cond + ss_err)}


def collect(repo: SessionRepository) -> pd.DataFrame:
    sessions = pd.DataFrame(repo.table("sessions"))
    if sessions.empty:
        return pd.DataFrame()
    sessions = sessions[sessions["notes"] == "study"]
    participants = pd.DataFrame(repo.table("participants"))[["participant_id", "pseudonym"]]
    quizzes = pd.DataFrame(repo.table("quiz_results"))
    tlx = pd.DataFrame(repo.table("nasa_tlx"))
    marks = pd.DataFrame(repo.table("human_marks"))
    ivs = pd.DataFrame(repo.table("interventions"))
    resp = pd.DataFrame(repo.table("responses"))
    epochs = pd.DataFrame(repo.table("eeg_epochs"))
    rows = []
    for _, s in sessions.iterrows():
        sid = s["session_id"]
        q = quizzes[quizzes["session_id"] == sid] if not quizzes.empty else quizzes
        imm = q[q["quiz_type"] == "immediate"] if not q.empty else q
        ret = q[q["quiz_type"] == "retention"] if not q.empty else q
        ret_hours = np.nan
        if not ret.empty:
            ret_hours = retention_hours(ret.iloc[-1], s)
            if not ret_hours >= config.MIN_RETENTION_DELAY_H:     # too early: not a retention measure
                ret = ret.iloc[0:0]
        if imm.empty:            # a part that was abandoned before its quiz is not a completed part
            continue
        t = tlx[tlx["session_id"] == sid] if not tlx.empty else tlx
        iv = ivs[ivs["session_id"] == sid] if not ivs.empty else ivs
        r = resp[resp["intervention_id"].isin(iv["intervention_id"])] if not resp.empty and not iv.empty else pd.DataFrame()
        ep = epochs[(epochs["session_id"] == sid) & (epochs["phase"] == "task")] if not epochs.empty else epochs
        if config.EXCLUDE_ON_SCREEN_EPOCHS and "on_screen" in ep:     # M2: reading time only
            ep = ep[ep["on_screen"].fillna(0) == 0]
        graded = r.dropna(subset=["correct"]) if not r.empty else r
        rows.append({
            "participant": participants.set_index("participant_id").loc[s["participant_id"], "pseudonym"],
            "session_id": sid, "condition": s["condition"], "material_id": s["material_id"],
            "immediate_pct": quiz_pct(imm.iloc[-1], marks),
            "retention_pct": quiz_pct(ret.iloc[-1], marks) if not ret.empty else np.nan,
            "immediate_marked_by": "human" if has_human(imm.iloc[-1], marks) else "auto",
            "retention_marked_by": ("human" if has_human(ret.iloc[-1], marks) else "auto") if not ret.empty else "",
            "retention_hours": ret_hours,
            "raw_tlx": t.iloc[-1]["raw_tlx"] if not t.empty else np.nan,
            "interventions": len(iv),
            "intervention_accuracy_pct": 100 * graded["correct"].mean() if len(graded) else np.nan,
            "clean_epoch_pct": 100 * (1 - ep["artifact_flag"].mean()) if len(ep) else np.nan,
            # wall-clock time on task recorded by the app (not epochs x hop, which is stream time:
            # wrong at replay speeds above 1x and with breaks); NaN for sessions saved before 4 Dec 2026
            "reading_minutes": s["reading_s"] / 60 if pd.notna(s.get("reading_s")) else np.nan,
        })
    return pd.DataFrame(rows)


def holm(pvals):
    order = np.argsort(pvals)
    adj, running = np.empty(len(pvals)), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(pvals) - rank) * pvals[i]))
        adj[i] = running
    return adj


def rank_biserial(x, y):
    d = np.asarray(x) - np.asarray(y)
    d = d[d != 0]
    if not len(d):
        return 0.0
    r = rankdata(np.abs(d))
    return float((r[d > 0].sum() - r[d < 0].sum()) / r.sum())


def test_measure(df: pd.DataFrame, measure: str) -> dict:
    wide = df.pivot_table(index="participant", columns="condition", values=measure)
    wide = wide.reindex(columns=list(CONDITIONS)).dropna()
    out = {"measure": measure, "n_complete": len(wide)}
    for c in CONDITIONS:
        vals = df.loc[df["condition"] == c, measure].dropna()
        out[f"{c}_mean"], out[f"{c}_sd"], out[f"{c}_n"] = vals.mean(), vals.std(ddof=1), len(vals)
    if len(wide) >= 3 and wide.nunique().sum() > 3:
        chi2, p = friedmanchisquare(*[wide[c] for c in CONDITIONS])
        out.update(friedman_chi2=chi2, friedman_p=p, kendalls_w=chi2 / (len(wide) * (len(CONDITIONS) - 1)))
        out.update(rm_anova(wide))
        pairs, ps = list(combinations(CONDITIONS, 2)), []
        for a, b in pairs:
            diff = wide[a] - wide[b]
            ps.append(wilcoxon(wide[a], wide[b]).pvalue if (diff != 0).any() else 1.0)
        for (a, b), p_raw, p_adj in zip(pairs, ps, holm(np.array(ps))):
            out[f"{a}_vs_{b}_p_holm"] = p_adj
            out[f"{a}_vs_{b}_rank_biserial"] = rank_biserial(wide[a], wide[b])
    return out


def describe(t: dict, label: str) -> str:
    means = ", ".join(f"{c} {t[f'{c}_mean']:.1f} (SD {t[f'{c}_sd']:.1f}, n={t[f'{c}_n']})" for c in CONDITIONS
                      if not np.isnan(t[f"{c}_mean"]))
    if "friedman_p" not in t:
        why = (f"Not enough complete participants for a test (n={t['n_complete']}, need 3+)." if t["n_complete"] < 3
               else f"No test: the values do not vary between conditions (n={t['n_complete']}).")
        return f"- **{label}**: {means or 'no data'}. {why}"
    lines = [f"- **{label}**: {means}.",
             (f"  Repeated-measures ANOVA F({t['rm_anova_df']}) = {t['rm_anova_F']:.2f}, p = {t['rm_anova_p']:.3f} "
              f"(Greenhouse-Geisser p = {t['rm_anova_p_gg']:.3f}), partial eta-squared = {t['partial_eta_sq']:.2f}."
              if "rm_anova_F" in t else "  Repeated-measures ANOVA: not computable (no within-condition variance)."),
             f"  Friedman chi2({len(CONDITIONS) - 1}) = {t['friedman_chi2']:.2f}, p = {t['friedman_p']:.3f}, "
             f"Kendall's W = {t['kendalls_w']:.2f} (n = {t['n_complete']})."]
    for a, b in combinations(CONDITIONS, 2):
        lines.append(f"  {a} vs {b}: Holm p = {t[f'{a}_vs_{b}_p_holm']:.3f}, rank-biserial r = {t[f'{a}_vs_{b}_rank_biserial']:+.2f}")
    return "\n".join(lines)


def marking_agreement(repo: SessionRepository) -> str:
    """How well the automatic marker agrees with blind human marks (items with both)."""
    marks = pd.DataFrame(repo.table("human_marks"))
    if marks.empty:
        return "No blind human marks yet - scores are automatic (python -m eeg_learning.marking export)."
    human = marks.groupby(["quiz_id", "item_index"])["mark"].mean()
    pairs = []
    for q in repo.table("quiz_results"):
        for i, a in enumerate(json.loads(q.get("answers_json") or "[]")):
            if (q["quiz_id"], i) in human.index:
                pairs.append((a.get("score", 0.0), human[(q["quiz_id"], i)]))
    if len(pairs) < 3:
        return f"{len(pairs)} items have human marks (too few to compare with the automatic marker)."
    auto, hum = np.array(pairs).T
    r = np.corrcoef(auto, hum)[0, 1] if auto.std() and hum.std() else float("nan")
    markers = marks["marker"].nunique()
    inter = ""
    if markers >= 2:
        wide = marks.pivot_table(index=["quiz_id", "item_index"], columns="marker", values="mark").dropna()
        if len(wide) >= 3:
            inter = f" Agreement between the first two markers: r = {wide.iloc[:, 0].corr(wide.iloc[:, 1]):.2f} (n = {len(wide)})."
    return (f"Blind human marks on {len(pairs)} items from {markers} marker(s); automatic vs human mark: "
            f"r = {r:.2f}, mean difference {np.mean(auto - hum):+.2f}. Human marks are used where present.{inter}")


def figure(df: pd.DataFrame, out: Path):
    fig, axes = plt.subplots(1, len(MEASURES), figsize=(13, 4))
    colors = {"adaptive": "#2f5bd3", "random": "#c27a12", "control": "#667085"}
    for ax, (m, label) in zip(axes, MEASURES.items()):
        means = [df.loc[df.condition == c, m].mean() for c in CONDITIONS]
        ses = [df.loc[df.condition == c, m].std(ddof=1) / max(np.sqrt(df.loc[df.condition == c, m].count()), 1) for c in CONDITIONS]
        ax.bar(CONDITIONS, means, yerr=ses, capsize=4, color=[colors[c] for c in CONDITIONS])
        for p, g in df.groupby("participant"):        # one grey line per participant
            g = g.set_index("condition").reindex(list(CONDITIONS))
            ax.plot(range(3), g[m].values, color="#999", alpha=.35, lw=.8, marker=".")
        ax.set_title(label, fontsize=10)
        ax.spines[["top", "right"]].set_visible(False)
    fig.suptitle("Study results by condition (bars: mean ± SE; lines: participants)")
    fig.tight_layout()
    fig.savefig(out / "fig_study_results.png", dpi=150)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Study results from the session database")
    ap.add_argument("--db", default=str(config.DB_PATH))
    ap.add_argument("--out", default=str(config.OUTPUTS_DIR / "study"))
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    repo = SessionRepository(args.db)
    df = collect(repo)
    if df.empty:
        print("No completed study parts in the database yet (demo sessions are not counted).")
        return 1
    df.to_csv(out / "per_participant.csv", index=False)
    tests = [test_measure(df, m) for m in MEASURES]
    pd.DataFrame(tests).to_csv(out / "tests.csv", index=False)
    figure(df, out)

    per_cond = df.groupby("condition")[["interventions", "intervention_accuracy_pct", "clean_epoch_pct", "reading_minutes"]].mean().round(1)
    participants = df["participant"].nunique()
    complete = df.groupby("participant")["condition"].nunique().eq(3).sum()
    summary = [
        "# Study results", "",
        f"Participants: {participants} ({complete} completed all three parts). "
        f"Retention quizzes: {df['retention_pct'].notna().sum()} of {len(df)} parts "
        f"({int((df['retention_hours'] < config.MIN_RETENTION_DELAY_H).sum())} excluded: taken sooner than "
        f"{config.MIN_RETENTION_DELAY_H} h).", "",
        "## Primary and secondary measures", "",
        *[describe(t, MEASURES[t["measure"]]) for t in tests], "",
        "Predicted ordering: adaptive > random > control on quiz scores. If adaptive and random are about equal, the EEG",
        "is adding nothing beyond the interventions themselves - a valid finding to report.", "",
        "## Process measures (means per condition)", "", "```", per_cond.to_string(), "```", "",
        "## Marking", "", marking_agreement(repo), "",
        "Files: per_participant.csv, tests.csv, fig_study_results.png",
    ]
    (out / "summary.md").write_text("\n".join(summary), encoding="utf-8")
    print("\n".join(summary))
    print(f"\nWritten to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
