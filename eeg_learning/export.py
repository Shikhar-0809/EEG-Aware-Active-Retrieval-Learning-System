"""Export every database table to CSV for statistical analysis (functional requirement 16).

    python -m eeg_learning.export            -> outputs/export/<table>.csv
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from . import config
from .db import TABLES, SessionRepository


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(config.DB_PATH))
    ap.add_argument("--out", default=str(config.OUTPUTS_DIR / "export"))
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    repo = SessionRepository(args.db)
    for t in TABLES:
        rows = repo.table(t)
        pd.DataFrame(rows).to_csv(out / f"{t}.csv", index=False)
        print(f"{t:15s} {len(rows):6d} rows")
    print(f"Written to {out}")


if __name__ == "__main__":
    main()
