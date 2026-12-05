# Tuning / hold-out split of the 12 real recordings

Written and committed on 4 Dec 2026, **before** any parameter search was run.

The 12 recordings in `data/recordings/` are **development data of unknown provenance**:
we do not know who recorded them, under what instructions, or whether the "difficult"
and "disengagement" labels describe the learner's real state. Any values tuned on them
are provisional until the validation recordings (docs/VALIDATION_PROTOCOL.md) confirm them.

## Rule

The split is fixed by a mechanical rule, not by looking at results: of each pair of
recordings, the file **without** a number suffix goes to TUNING and the `...2` file goes
to HOLD-OUT. The single labelled cognitive-task recordings stay in HOLD-OUT, as the
instructions ask. (The `...2` baseline pair is also the one the app replays in demo mode.)

| Set | Recording | Role |
|---|---|---|
| TUNING | `eyes_closed.csv` | baseline (eyes-closed phase) and "eyes closed must not be OPTIMAL" check |
| TUNING | `eyes_open.csv` | baseline (reference reading phase) |
| TUNING | `reading_task.csv` | task |
| TUNING | `retrieval_task.csv` | task |
| HOLD-OUT | `eyes_closed2.csv` | baseline (eyes-closed phase) and "eyes closed must not be OPTIMAL" check |
| HOLD-OUT | `eyes_open2.csv` | baseline (reference reading phase) |
| HOLD-OUT | `reading_task2.csv` | task |
| HOLD-OUT | `retrieval_task2.csv` | task |
| HOLD-OUT | `cognitive_tasks/easy_learning/easy_learning_1.csv` | task |
| HOLD-OUT | `cognitive_tasks/difficult_learning/difficult_learning_1.csv` | task |
| HOLD-OUT | `cognitive_tasks/disengagement/disengagement_1.csv` | task |
| excluded | `eeg_recording.csv` | unknown task, not used in either set (as before) |

Each set computes its own personal baseline from its own eyes-closed / eyes-open pair,
so no hold-out data influences the tuned thresholds.

## Disclosure

Before this split, the whole-set offline analysis (`outputs/offline/`) had already been run
and read during the audits, so the hold-out recordings are not "never seen" in the strict
sense. What the split guarantees is that the parameter search below uses only the TUNING
files, and that the hold-out set is evaluated once, with the frozen values, and reported
as it comes out.

## Procedure

1. Search only on TUNING (window length, majority, threshold k, blink/amplitude settings,
   alpha ceiling). Criteria: eyes closed is not OPTIMAL; OVERLOAD does not simply follow
   amplitude on the analysed segments; states are stable (few changes per minute).
   "Every state appears" is **not** a criterion.
2. Freeze the chosen values in `eeg_learning/config.py` with a dated comment and commit.
3. Run the hold-out evaluation once (`python -m eeg_learning.offline --set holdout`) and
   report the result in docs/CHANGES_V3_FIXES.md, without re-tuning.

## Hybrid batch (4 Dec 2026): lapse and trend thresholds

The same split and the same per-set baseline pairs are used for the new detectors
(`eeg_learning/attention.py`). The selection rule is in the docstring of
`eeg_learning/tune_cues.py` and was committed **before** the search was run. In short:

- eyes-closed z, movement share and blink factor are tuned one at a time, in the detector's
  order of precedence. Each is the **smallest (most sensitive) value** for which that cause
  covers **<= 5 % of the epochs** of each eyes-open / task TUNING recording (`eyes_open`,
  `reading_task`, `retrieval_task`). If no value meets the budget, the largest is taken.
  The eyes-closed TUNING recording is reported (expected: well above 50 % eyes_closed) but
  is not a criterion.
- trend threshold: the smallest value that flags nothing in any TUNING recording at its real
  length; if no TUNING recording is long enough to give a slope, the largest value, reported
  as "could not be tuned". No looped recording is used.
- Window (30 s), majority (0.6) and the blink definition (<= 0.5 s) are fixed, not searched.

Procedure: `python -m eeg_learning.tune_cues` (TUNING only) -> freeze in `config.py` with a
dated comment and commit -> `python -m eeg_learning.tune_cues --evaluate holdout` once ->
report in docs/HYBRID_LOG.md without re-tuning.
