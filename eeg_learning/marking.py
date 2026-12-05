"""Blind human marking of quiz answers.

    python -m eeg_learning.marking export            -> outputs/blind_marking/
    python -m eeg_learning.marking import FILE.csv --marker M1

The automatic marker (learning.score_answer) is simple and transparent, but the outcome
measures of the study should be checked by people who cannot tell which participant or
condition an answer came from.

* **export** writes `answers_to_mark.csv` - every study quiz answer (immediate and
  48-hour) in shuffled order with a random code, the question, the model answer and the
  rubric (required idea units). No participant, condition, session or reading position.
  The link back to the data is in `KEY_do_not_give_to_markers.csv`, kept separately.
* Markers fill the `mark` column with 0, 0.5 or 1 per answer, following docs/MARKING_RUBRIC.md.
* **import** stores the marks (one marker per run). The analysis then uses the mean human
  mark for every marked item instead of the automatic mark, and reports how well the two agree.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import secrets
import time
from pathlib import Path

from . import config
from .db import SessionRepository
from .learning import Material

OUT_DIR = config.OUTPUTS_DIR / "blind_marking"


def _rubric(material_id, quiz_type, question):
    try:
        items = Material(material_id).quizzes.get(quiz_type, [])
    except FileNotFoundError:
        return "", ""
    for it in items:
        if it["question"] == question:
            ideas = " | ".join(it.get("required_elements", []))
            return it.get("answer_key", ""), ideas + (f" || Rubric: {it['rubric']}" if it.get("rubric") else "")
    return "", ""


def export(repo: SessionRepository, out_dir: Path = OUT_DIR, seed=None) -> int:
    study = {s["session_id"] for s in repo.table("sessions") if s.get("notes") == "study"}
    rows, key = [], []
    for q in repo.table("quiz_results"):
        if q["session_id"] not in study or not q.get("answers_json"):
            continue
        for i, a in enumerate(json.loads(q["answers_json"])):
            code = secrets.token_hex(4)
            model, rubric = _rubric(q["material_id"], q["quiz_type"], a["question"])
            rows.append({"code": code, "question": a["question"], "model_answer": model,
                         "required_ideas": rubric, "answer": a.get("answer", ""), "mark": ""})
            key.append({"code": code, "quiz_id": q["quiz_id"], "item_index": i})
    random.Random(seed).shuffle(rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "answers_to_mark.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["code", "question", "model_answer",
                                                                       "required_ideas", "answer", "mark"])
        w.writeheader()
        w.writerows(rows)
    with open(out_dir / "KEY_do_not_give_to_markers.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["code", "quiz_id", "item_index"])
        w.writeheader()
        w.writerows(key)
    return len(rows)


def import_marks(repo: SessionRepository, marked_csv: Path, marker: str, key_csv: Path = None) -> int:
    key_csv = key_csv or marked_csv.parent / "KEY_do_not_give_to_markers.csv"
    with open(key_csv, encoding="utf-8") as f:
        key = {r["code"]: r for r in csv.DictReader(f)}
    n = 0
    with open(marked_csv, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if not (r.get("mark") or "").strip():
                continue
            mark = float(r["mark"])
            if not 0 <= mark <= 1:
                raise ValueError(f"mark must be between 0 and 1 (code {r['code']}: {mark})")
            k = key.get(r["code"])
            if k is None:
                raise ValueError(f"code {r['code']} is not in the key file")
            repo._exec("INSERT OR REPLACE INTO human_marks(quiz_id, item_index, mark, marker, marked_at) VALUES (?,?,?,?,?)",
                       (int(k["quiz_id"]), int(k["item_index"]), mark, marker, time.time()))
            n += 1
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out", default=str(OUT_DIR))
    i = sub.add_parser("import")
    i.add_argument("file")
    i.add_argument("--marker", required=True, help="marker code, e.g. M1 (not a name)")
    i.add_argument("--key", default=None)
    ap.add_argument("--db", default=str(config.DB_PATH))
    args = ap.parse_args(argv)
    repo = SessionRepository(args.db)
    if args.cmd == "export":
        n = export(repo, Path(args.out))
        print(f"{n} answers written to {args.out}/answers_to_mark.csv (give markers only this file and "
              f"docs/MARKING_RUBRIC.md; keep KEY_do_not_give_to_markers.csv separate)")
    else:
        n = import_marks(repo, Path(args.file), args.marker, Path(args.key) if args.key else None)
        print(f"{n} marks imported for marker {args.marker}. Re-run python -m eeg_learning.analysis.")


if __name__ == "__main__":
    main()
