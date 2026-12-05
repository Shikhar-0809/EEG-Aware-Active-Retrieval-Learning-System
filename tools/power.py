"""Participants needed for the within-subjects 3-condition design (adaptive / random / control).

    python tools/power.py [--alpha 0.05] [--power 0.8] [--rho 0.5]

Two calculations, both a priori, using only scipy:

1. Omnibus repeated-measures ANOVA, one group, 3 conditions (G*Power "ANOVA: repeated
   measures, within factors"): lambda = f^2 * N * m / (1 - rho) * eps,
   df1 = (m - 1) * eps, df2 = (N - 1) * (m - 1) * eps.
2. One planned pairwise comparison (e.g. adaptive vs control) as a paired t-test on the
   difference scores, effect size d_z, two-sided; also at alpha / 3 (Bonferroni bound for
   the three pairwise comparisons, conservative relative to the Holm procedure analysis.py uses).

Assumptions (state them with the result):
* effect sizes are Cohen's conventions, not estimates from pilot data: f = 0.10 small,
  0.25 medium; d_z = 0.2 small, 0.5 medium;
* rho = correlation between a participant's scores in different conditions (default 0.5;
  higher rho -> fewer participants for the ANOVA); sphericity holds (eps = 1);
* the outcome is roughly normal; no participant drops out (recruit extra for dropouts);
* N is also rounded up to a multiple of 6, the counterbalancing block (protocol.py).
"""
from __future__ import annotations

import argparse
import math

from scipy import stats

M = 3          # conditions


def power_rm_anova(n, f, alpha=0.05, rho=0.5, m=M, eps=1.0):
    df1, df2 = (m - 1) * eps, (n - 1) * (m - 1) * eps
    lam = f ** 2 * n * m / (1 - rho) * eps
    return stats.ncf.sf(stats.f.ppf(1 - alpha, df1, df2), df1, df2, lam)


def power_paired_t(n, dz, alpha=0.05):
    df, nc = n - 1, dz * math.sqrt(n)
    crit = stats.t.ppf(1 - alpha / 2, df)
    return stats.nct.sf(crit, df, nc) + stats.nct.cdf(-crit, df, nc)


def smallest_n(power_fn, target, start=3, limit=100_000):
    n = start
    while power_fn(n) < target:
        n += 1
        if n > limit:
            raise ValueError("no N below the limit reaches the target power")
    return n


def block_of_6(n):
    return 6 * math.ceil(n / 6)


def table(alpha=0.05, power=0.8, rho=0.5):
    rows = []
    for label, f in (("small", 0.10), ("medium", 0.25)):
        n = smallest_n(lambda k: power_rm_anova(k, f, alpha, rho), power)
        rows.append(("RM-ANOVA, 3 conditions", f"{label} f = {f}", f"{alpha:g}", n, block_of_6(n)))
    for label, dz in (("small", 0.2), ("medium", 0.5)):
        for a, note in ((alpha, ""), (alpha / 3, " (Bonferroni /3)")):
            n = smallest_n(lambda k: power_paired_t(k, dz, a), power)
            rows.append((f"paired t, one pair{note}", f"{label} d_z = {dz}", f"{a:.4g}", n, block_of_6(n)))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--power", type=float, default=0.8)
    ap.add_argument("--rho", type=float, default=0.5, help="correlation between conditions (RM-ANOVA only)")
    args = ap.parse_args(argv)
    rows = table(args.alpha, args.power, args.rho)
    head = ("test", "effect", "alpha", "N", "N (x6)")
    widths = [max(len(str(r[i])) for r in (*rows, head)) for i in range(len(head))]
    print(f"Power {args.power:g}, within-subjects, {M} conditions, rho = {args.rho:g}, sphericity assumed")
    for r in (head, *rows):
        print("  ".join(str(v).ljust(w) for v, w in zip(r, widths)))
    print("N (x6) = rounded up to whole counterbalancing blocks. Effect sizes are conventions, not estimates;"
          " add participants for dropouts and unusable EEG.")
    return rows


if __name__ == "__main__":
    main()
