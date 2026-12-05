"""Validation of the EEG state rules against tasks with a known state.

    python -m eeg_learning.validate [--db data/sessions.db] [--out outputs/validation]
    python -m eeg_learning.validate --blocks [data/validation_blocks]   (short-block pilot)

Uses every *validation* session (participant IDs V01, V02, ...; recorded from the
"Validation recording" tab, see docs/VALIDATION_PROTOCOL.md). Each session has four
5-minute blocks whose start/end times are stored in the validation_blocks table:

    rest_eyes_closed  - expected: NOT OPTIMAL (high alpha must not count as "focused")
    easy_reading      - expected: OPTIMAL
    two_back          - expected: OVERLOAD     (working-memory load)
    vigilance         - expected: DISENGAGED   (boring, low-demand watching)

Every clean task epoch is labelled with the block it falls in and z-scored against that
person's own calibration baseline. The script then reports

1. features per block and person (figures; Friedman test on per-person block medians),
2. how often the CURRENT rules (config.py) give the expected state, per person,
3. thresholds fitted leave-one-person-out: the OVERLOAD and DISENGAGED cut-offs are
   chosen on everyone except one person and tested on that person, so the reported
   agreement is on held-out data, never on the data that set the threshold,
4. task performance (2-back accuracy, vigilance hits / reaction time) as a check that
   people actually did the tasks.

Nothing here changes config.py; the recommended thresholds are a suggestion for the team.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import friedmanchisquare, kruskal

from . import config
from .db import SessionRepository
from .processing import FeatureSet

BLOCKS = list(config.VALIDATION_BLOCKS)                   # fixed display order
EXPECTED = config.VALIDATION_BLOCKS                       # block -> expected state (None = "not OPTIMAL")
K_GRID = np.round(np.arange(0.0, 2.51, 0.1), 2)


# ---------------------------------------------------------------------------- data
def load_epochs(repo: SessionRepository) -> pd.DataFrame:
    """One row per clean task epoch of every validation session, labelled by block."""
    rows = []
    for s in repo.table("sessions"):
        if s["notes"] != "validation":
            continue
        sid = s["session_id"]
        base = repo.load_baseline(sid)
        blocks = [b for b in repo.validation_blocks(sid) if b["started_at"] and b["ended_at"]]
        if base is None or not blocks:
            continue
        if s["source"] == "replay":
            print(f"Note: session {sid} replays a recording, so its EEG does not belong to these blocks "
                  "(useful only to test the tooling).")
        person = repo._one("SELECT pseudonym FROM participants WHERE participant_id=?", (s["participant_id"],))["pseudonym"]
        for e in repo.table("eeg_epochs", sid):
            if e["phase"] != "task" or e["artifact_flag"] or e["tar"] is None:
                continue
            mid = e["timestamp"] - config.EPOCH_SECONDS / 2      # epoch is stored when it ends
            block = next((b["block"] for b in blocks if b["started_at"] <= mid - config.EPOCH_SECONDS / 2
                          and mid + config.EPOCH_SECONDS / 2 <= b["ended_at"]), None)
            if block is None:
                continue                                          # between blocks / instructions
            row = {"person": person, "session_id": sid, "block": block}
            if base.delta_slope is not None and (e.get("delta") or 0) > 0:   # same TAR correction as live
                e = {**e, "tar": base.adjust(FeatureSet(0, 0, 0, 0, e["tar"], 0, 0, 0, delta=e["delta"])).tar}
            for f in config.FEATURES:
                v = e.get(f)
                row[f] = v
                row["z_" + f] = None if v is None else base.z_score(f, v)
            rows.append(row)
    return pd.DataFrame(rows)


def load_performance(repo: SessionRepository) -> pd.DataFrame:
    rows = []
    for s in repo.table("sessions"):
        if s["notes"] != "validation":
            continue
        person = repo._one("SELECT pseudonym FROM participants WHERE participant_id=?", (s["participant_id"],))["pseudonym"]
        for b in repo.validation_blocks(s["session_id"]):
            perf = json.loads(b["performance_json"] or "{}")
            rows.append({"person": person, "position": b["position"], "block": b["block"],
                         "minutes": None if not b["ended_at"] else round((b["ended_at"] - b["started_at"]) / 60, 2),
                         **{k: v for k, v in perf.items() if k != "task"}})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------- rules
def predict(df: pd.DataFrame, overload_k=config.OVERLOAD_ENTRY_SD, disengaged_k=config.DISENGAGED_ENTRY_SD) -> pd.Series:
    """The live candidate rule (classifier.candidate) applied to z-scores."""
    out = np.full(len(df), "INDETERMINATE", dtype=object)
    opt = ((df.z_tar < config.OPTIMAL_ENTRY_SD) & (df.z_tbr < config.OPTIMAL_ENTRY_SD)
           & (df.z_abr < config.OPTIMAL_ALPHA_SD)).to_numpy()
    out[opt] = "OPTIMAL"
    if config.ENABLE_DISENGAGED and "z_eng" in df:
        out[(df.z_eng < -disengaged_k).fillna(False).to_numpy()] = "DISENGAGED"
    out[(df.z_tar > overload_k).to_numpy()] = "OVERLOAD"
    return pd.Series(out, index=df.index)


def agreement(df: pd.DataFrame, pred: pd.Series) -> float:
    """Share of epochs whose predicted state is the one expected for the block
    (eyes closed counts as agreeing when it is NOT called OPTIMAL)."""
    if df.empty:
        return float("nan")
    ok = [(p != "OPTIMAL") if EXPECTED[b] is None else (p == EXPECTED[b]) for b, p in zip(df.block, pred)]
    return float(np.mean(ok))


def balanced_accuracy(pos: np.ndarray, neg: np.ndarray) -> float:
    if not len(pos) or not len(neg):
        return float("nan")
    return (pos.mean() + (1 - neg.mean())) / 2


def fit_k(df: pd.DataFrame, which: str) -> tuple:
    """Best cut-off k on this data: OVERLOAD = z_tar > k (2-back vs reading + vigilance);
    DISENGAGED = z_eng < -k (vigilance vs reading + 2-back). Returns (k, balanced accuracy)."""
    feat, target = ("z_tar", "two_back") if which == "overload" else ("z_eng", "vigilance")
    sub = df[df.block.isin(["easy_reading", "two_back", "vigilance"])].dropna(subset=[feat])
    pos, neg = sub[sub.block == target][feat].to_numpy(), sub[sub.block != target][feat].to_numpy()
    best = (None, -1.0)
    for k in K_GRID:
        flag = (lambda x: x > k) if which == "overload" else (lambda x: x < -k)
        ba = balanced_accuracy(flag(pos), flag(neg))
        if not np.isnan(ba) and ba > best[1] + 1e-9:
            best = (float(k), ba)
    return best


def held_out(df: pd.DataFrame, which: str) -> tuple:
    """Balanced accuracy for each person with k fitted on everyone else."""
    feat, target = ("z_tar", "two_back") if which == "overload" else ("z_eng", "vigilance")
    rows = []
    for person in sorted(df.person.unique()):
        train, test = df[df.person != person], df[df.person == person]
        k, train_ba = fit_k(train, which)
        sub = test[test.block.isin(["easy_reading", "two_back", "vigilance"])].dropna(subset=[feat])
        if k is None or sub.empty:
            rows.append({"person": person, "k_fitted_on_others": k, "held_out_balanced_accuracy": None})
            continue
        flag = (sub[feat] > k) if which == "overload" else (sub[feat] < -k)
        ba = balanced_accuracy(flag[sub.block == target].to_numpy(), flag[sub.block != target].to_numpy())
        rows.append({"person": person, "k_fitted_on_others": k, "train_balanced_accuracy": round(train_ba, 3),
                     "held_out_balanced_accuracy": None if np.isnan(ba) else round(ba, 3)})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------- output
def plot_person(df: pd.DataFrame, person: str, out: Path):
    sub = df[df.person == person]
    fig, axes = plt.subplots(1, len(config.FEATURES), figsize=(4 * len(config.FEATURES), 3.6))
    for ax, f in zip(axes, config.FEATURES):
        data = [sub[sub.block == b]["z_" + f].dropna() for b in BLOCKS]
        ax.boxplot(data, showfliers=False)
        ax.set_xticks(range(1, len(BLOCKS) + 1), ["closed", "reading", "2-back", "vigil."], fontsize=8)
        ax.axhline(0, color="grey", lw=0.6)
        ax.set_title(f"{f.upper()} (z vs own baseline)", fontsize=9)
    fig.suptitle(f"{person}: features per known-state block (n={len(sub)} clean epochs)")
    fig.tight_layout()
    fig.savefig(out / f"features_{person}.png", dpi=110)
    plt.close(fig)


# ---------------------------------------------------------------------- short-block pilot
PILOT_EXPECTED = {"rest_eyes_closed": "not OPTIMAL", "easy_reading": "OPTIMAL", "two_back": "OVERLOAD"}
# hybrid Part 5: the lapse cause each block should produce (None = no lapse expected)
LAPSE_EXPECTED = {"rest_eyes_closed": "eyes_closed", "frequent_blinking": "blink_rate", "fidgeting": "movement",
                  "eyes_open": None, "easy_reading": None, "two_back": None}


def pilot(blocks_dir: Path, out: Path) -> pd.DataFrame:
    """Short-block pilot on team members: one folder per person (V01, ...) of labelled block
    recordings <block>__....csv. Each person's baseline comes from their own eyes-open
    (reference phase) and eyes-closed blocks; every block file is then classified on its own,
    with a fresh classifier, exactly as offline.py classifies a recording."""
    from .acquisition import load_openvibe_csv
    from .attention import CAUSES, lapse_timeline
    from .classifier import BaselineCalibrator, CalibrationError, CognitiveStateClassifier
    from .processing import FeatureExtractor, epochs_from_signal
    rows = []
    for person_dir in sorted(p for p in Path(blocks_dir).iterdir() if p.is_dir()):
        feats = {}
        for f in sorted(person_dir.glob("*.csv")):
            fx = FeatureExtractor()
            feats[f] = [fx.extract(ep, start) for ep, start in epochs_from_signal(load_openvibe_csv(f))]
        cal = BaselineCalibrator()
        for f, fss in feats.items():
            phase = {"rest_eyes_closed": "eyes_closed", "eyes_open": "easy_reading"}.get(f.name.split("__")[0])
            for fs in (fss if phase else ()):
                cal.add(phase, fs)
        try:
            baseline = cal.compute_baseline()
        except CalibrationError as exc:
            print(f"{person_dir.name}: no baseline ({exc}) - record the eyes-open and eyes-closed blocks")
            continue
        for f, fss in feats.items():
            block = f.name.split("__")[0]
            clf = CognitiveStateClassifier(baseline)
            states = [clf.update(fs).state.value for fs in fss]
            causes = [c.lapse_cause for c in lapse_timeline(fss, baseline)]
            tar_z = [baseline.z_score("tar", baseline.adjust(fs).tar) for fs in fss if not fs.artifact]
            want = LAPSE_EXPECTED.get(block, "?")
            lapse_hit = (round(100 * float(np.mean([c == want for c in causes])), 1) if want
                         else round(100 * float(np.mean([c is None for c in causes])), 1)) if causes and want != "?" else float("nan")
            clean = [st for st, fs in zip(states, fss) if not fs.artifact]

            def share(state, clean=clean):
                return round(100 * clean.count(state) / len(clean), 1) if clean else float("nan")
            expected = PILOT_EXPECTED.get(block)
            hit = (round(100 - share("OPTIMAL"), 1) if expected == "not OPTIMAL" else share(expected)) if expected else float("nan")
            rows.append({"person": person_dir.name, "block": block, "file": f.name, "epochs": len(fss),
                         "clean_pct": round(100 * len(clean) / len(fss), 1) if fss else float("nan"),
                         **{f"{st}_pct": share(st) for st in ("UNKNOWN", "OPTIMAL", "OVERLOAD", "DISENGAGED")},
                         "expected": expected or "(baseline)", "expected_pct": hit,
                         **{f"lapse_{c}_pct": round(100 * causes.count(c) / len(causes), 1) if causes else float("nan")
                            for c in CAUSES},
                         "expected_lapse": "none" if want is None else want, "expected_lapse_pct": lapse_hit,
                         "workload_index": round(float(np.median(tar_z)), 2) if tar_z else float("nan")})
    res = pd.DataFrame(rows)
    out.mkdir(parents=True, exist_ok=True)
    res.to_csv(out / "pilot_blocks.csv", index=False)
    lines = ["# Short-block pilot validation (team members)", "",
             "Each block classified separately against the person's own eyes-open/eyes-closed baseline.",
             "expected_pct = share of clean epochs in the expected state (for eyes closed: NOT OPTIMAL).",
             "lapse_<cause>_pct = share of the block's epochs with that lapse cause (frozen thresholds);",
             "expected_lapse_pct = share with the expected cause (for 'none': share with no lapse).",
             "workload_index = median z of TAR as classified (clean epochs) against the person's baseline.",
             "Pilot data from team members: a check of the procedure and the rules, not a validation study.", ""]
    if not res.empty:
        table = res.drop(columns="file")
        lines += [table.to_markdown(index=False) if _has_tabulate() else table.to_string(index=False), ""]
    (out / "pilot_summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default=str(config.DB_PATH))
    ap.add_argument("--out", default=str(config.OUTPUTS_DIR / "validation"))
    ap.add_argument("--blocks", nargs="?", const=str(config.VALIDATION_BLOCKS_DIR),
                    help="short-block pilot: analyse the saved block recordings (default folder %(const)s)")
    args = ap.parse_args(argv)
    if args.blocks:
        return 0 if not pilot(Path(args.blocks), Path(args.out) / "pilot").empty else 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    repo = SessionRepository(args.db)
    df, perf = load_epochs(repo), load_performance(repo)
    repo.close()
    if df.empty:
        print("No completed validation sessions found. Record some from the 'Validation recording' tab "
              "(see docs/VALIDATION_PROTOCOL.md).")
        return 1

    df["predicted"] = predict(df)
    df.to_csv(out / "epochs.csv", index=False)
    perf.to_csv(out / "task_performance.csv", index=False)
    people = sorted(df.person.unique())
    for p in people:
        plot_person(df, p, out)

    lines = ["# Validation of the EEG state rules", "",
             f"People: {len(people)} ({', '.join(people)}). Clean labelled epochs: {len(df)}.", ""]

    # 1. features per block
    med = df.groupby(["person", "block"])[[f"z_{f}" for f in config.FEATURES]].median().round(2)
    med.to_csv(out / "median_z_per_person_block.csv")
    lines += ["## 1. Median z-score per block (all people pooled)", "",
              "| block | n | " + " | ".join(f.upper() for f in config.FEATURES) + " |",
              "|---|---|" + "---|" * len(config.FEATURES)]
    for b in BLOCKS:
        s = df[df.block == b]
        lines.append(f"| {b} | {len(s)} | " + " | ".join(
            "-" if s.empty else f"{s['z_' + f].median():.2f}" for f in config.FEATURES) + " |")
    # epochs overlap by 50 % and come in groups per person, so they are not independent:
    # the test that counts is on per-person block medians (Friedman, people as blocks)
    lines += ["", "Friedman test on per-person block medians (needs >= 3 people with all four blocks):", ""]
    wide_ok = False
    for f in config.FEATURES:
        wide = df.groupby(["person", "block"])["z_" + f].median().unstack().reindex(columns=BLOCKS).dropna()
        if len(wide) >= 3:
            wide_ok = True
            stat, p = friedmanchisquare(*[wide[b] for b in BLOCKS])
            lines.append(f"* {f.upper()}: chi2 = {stat:.1f}, p = {p:.2g} (n = {len(wide)} people)")
    if not wide_ok:
        lines.append("* not enough people yet")
    lines += ["", "Kruskal-Wallis on pooled epochs - descriptive only (epochs are not independent, "
              "so these p-values overstate the evidence):", ""]
    for f in config.FEATURES:
        groups = [df[df.block == b]["z_" + f].dropna() for b in BLOCKS]
        groups = [g for g in groups if len(g) > 1]
        if len(groups) >= 2:
            h, p = kruskal(*groups)
            lines.append(f"* {f.upper()}: H = {h:.1f}, p = {p:.2g}")
    lines.append("")

    # 2. current rules
    rows = []
    for p in people:
        s = df[df.person == p]
        r = {"person": p, "agreement_current_rules": round(agreement(s, s.predicted), 3)}
        for b in BLOCKS:
            sb = s[s.block == b]
            for st in ("OPTIMAL", "OVERLOAD", "DISENGAGED", "INDETERMINATE"):
                r[f"{b}:{st}"] = None if sb.empty else round(float((sb.predicted == st).mean()), 3)
        rows.append(r)
    per_person = pd.DataFrame(rows)
    per_person.to_csv(out / "agreement_current_rules.csv", index=False)
    conf = pd.crosstab(df.block, df.predicted, normalize="index").round(2)
    conf.to_csv(out / "confusion_current_rules.csv")
    lines += ["## 2. Current rules (config.py) - share of epochs per predicted state", "",
              "Expected: eyes closed -> not OPTIMAL, easy reading -> OPTIMAL, 2-back -> OVERLOAD, vigilance -> DISENGAGED.", "",
              conf.to_markdown() if hasattr(conf, "to_markdown") and _has_tabulate() else conf.to_string(), "",
              "Per person agreement (share of epochs with the expected state):", ""]
    lines += [f"* {r['person']}: {r['agreement_current_rules']:.0%}" for r in rows]
    lines.append("")

    # 3. leave-one-person-out thresholds
    lines += ["## 3. Thresholds fitted leave-one-person-out", ""]
    recommended = {}
    if len(people) < 2:
        lines.append("Needs at least 2 people (better 3-5) - not run.")
    else:
        for which, cfg_k in (("overload", config.OVERLOAD_ENTRY_SD), ("disengaged", config.DISENGAGED_ENTRY_SD)):
            ho = held_out(df, which)
            ho.to_csv(out / f"held_out_{which}.csv", index=False)
            k_all, ba_all = fit_k(df, which)
            recommended[which] = k_all
            vals = ho.held_out_balanced_accuracy.dropna()
            lines += [f"**{which.upper()}** (current k = {cfg_k}; "
                      + ("TAR z > k" if which == "overload" else "engagement z < -k") + ")", ""]
            lines += [f"* {r.person}: k fitted on the others = {r.k_fitted_on_others}, held-out balanced accuracy = "
                      + ("-" if pd.isna(r.held_out_balanced_accuracy) else f"{r.held_out_balanced_accuracy:.2f}")
                      for r in ho.itertuples()]
            lines += ["", f"Mean held-out balanced accuracy: {vals.mean():.2f} (chance = 0.50)." if len(vals) else "",
                      f"k fitted on everyone (suggested value for config.py): {k_all}", ""]
    pd.DataFrame([{"which": k, "k": v} for k, v in recommended.items()]).to_csv(out / "recommended_thresholds.csv", index=False)

    # 4. task performance
    lines += ["## 4. Task performance (did people do the tasks?)", ""]
    if perf.empty:
        lines.append("No task performance recorded.")
    else:
        cols = [c for c in ("person", "block", "minutes", "hits", "misses", "false_alarms", "hit_rate",
                            "false_alarm_rate", "mean_rt_ms") if c in perf]
        lines.append(perf[cols].to_string(index=False))
    lines += ["", "Interpretation: the rules are supported only if held-out agreement is clearly above chance "
              "for most people. Do not tune thresholds on the same sessions you report."]
    text = "\n".join(lines)
    (out / "summary.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"\nFiles written to {out}")
    return 0


def _has_tabulate() -> bool:
    try:
        import tabulate  # noqa: F401
        return True
    except ImportError:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
