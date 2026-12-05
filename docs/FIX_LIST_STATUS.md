# Fix list status (team fix list of 3 Dec 2026)

Status: **Done** = changed and covered by a test or a re-run; **Checked** = looked at,
no change needed (reason given); **Team** = needs people / the headset / a decision.
Commits are in the local git repository (`git log`).

## Priority 1 - repository and inputs

| Item | Status | What was done / where |
|---|---|---|
| Git repository | Done | Local repo, commits from the mentor snapshot (`da81c74`) onward. Not pushed anywhere yet. The group zip includes `EEG-Capstone.bundle` (the full history): `git clone EEG-Capstone.bundle EEG-Capstone`, then push it to GitHub if the team wants. |
| PROJECT_CONTEXT.md, PROMPT_TEMPLATES.md | Done | `docs/design/` |
| Recording inventory | Done (partly Team) | `data/recordings/RECORDINGS.md` - lengths and quality measured; **who / when / exact task** marked "?" for the team to fill in |
| Synthetic files renamed and moved | Done | `data/synthetic/synthetic_demo_*.csv` + README; never mixed with real recordings |

## Priority 2 - signal and classifier

| Item | Status | What was done / where |
|---|---|---|
| One calibration procedure, minimum clean epochs per phase | Done | Baseline mean/SD from the easy-reading phase; each phase needs >= 15 clean epochs or calibration repeats (`classifier.BaselineCalibrator`) |
| Blink handling; re-measure OVERLOAD by amplitude | Done (corrected 4 Dec) | Blink/movement segments are cut out of the PSD (`processing.FeatureExtractor`). Correction (V3-1): the "Spearman(amplitude, TAR) 0.62 -> 0.27" was on whole epochs. On the analysed segments raw TAR gives 0.43; with the 1-4 Hz correction (now on) it gives -0.19, and OVERLOAD candidates are flat over amplitude quartiles (`outputs/offline/overload_by_amplitude_quartile.csv`, docs/CHANGES_V3_FIXES.md) |
| OPTIMAL must exclude eyes closed | Done | OPTIMAL also needs ABR < mean + 1 SD; eyes-closed OPTIMAL candidates 55 % -> 29 % (test `test_high_alpha_is_not_optimal`) |
| BREAK must be leavable | Done | Rejected epochs no longer reset the exit count; BREAK ends after 180 s at most (tests for both decision modes) |
| Hysteresis exit gate had no effect | Done | Exit level is now stricter than OPTIMAL entry (`EXIT_OFFSET_SD`); test `test_exit_gate` |
| Signal-quality bug in overlapping epochs | Done | Contact quality tracked per sample; each epoch uses the worst value among its own samples (test on overlapping epochs) |
| Re-check DISENGAGED | Done / Team | Hold-out re-run (4 Dec): not separable from "difficult" on any feature (p = 0.12-0.98), never confirmed in a task. **Team decision (3 Dec 2026): DISENGAGED stays**; `TWO_STATE_MODE` is ready if the validation recordings agree it does not separate |
| **Honest finding** | - | The earlier "OVERLOAD in 54 % of difficult learning" was mostly blink artifacts. Correction: the 12 recordings are **development data**. On 4 Dec 2026 two parameters were tuned on a pre-declared TUNING subset and evaluated once on the HOLD-OUT subset (docs/TUNING_SPLIT.md, docs/CHANGES_V3_FIXES.md); the earlier "thresholds not re-tuned" no longer holds |

## Priority 3 - validation recordings

| Item | Status | What was done / where |
|---|---|---|
| 3-5 people: easy reading, n-back, boring task, eyes closed | Tooling done, recordings **Team** | App tab *Validation recording* (IDs V01...), 4 guided 5-min blocks in a balanced (Latin square) order, 2-back and vigilance tasks with performance logged, raw EEG saved. Procedure: `docs/VALIDATION_PROTOCOL.md` |
| Plots, thresholds from held-out data, agreement per person | Done (runs once data exists) | `python -m eeg_learning.validate`: plots per person, Kruskal-Wallis, agreement of current rules per person, thresholds fitted leave-one-person-out. Tested on simulated people and once end-to-end in the browser |

## Priority 4 - live session

| Item | Status | What was done / where |
|---|---|---|
| Live 15-20 min headset session | **Team** | Bridge and diagnose tools ready; the headset link was healthy (500 samples/s) in two tests but a full session has not been run. Checklist in STATUS_AND_NEXT_STEPS.md section 3 |

## Learning and interventions

| Item | Status | What was done / where |
|---|---|---|
| Quiz timer | Done | Retrieval question every 4 min while focused (`QUIZ_EVERY_S`), own clock |
| Explanations / breaks must not reset the quiz clock | Done | Separate `last_quiz_time` (test `test_quiz_clock_is_not_reset_by_other_cards`) |
| Scoring: short numbers and "not" ignored | Done | Numbers and single letters must match exactly; negation must match (tests). Plus blind human marking with a rubric: `python -m eeg_learning.marking`, `docs/MARKING_RUBRIC.md`; analysis uses human marks when present |
| Spaced review: real intervals or rename | Done | Renamed "box-prioritised review" everywhere (no time intervals claimed) |
| Flashcards record the concept shown; all concepts targetable (load factor) | Done | Concept re-mapped from the generated card; least-targeted concept of the section chosen (tests) |
| Accept a quiz answer once, reject after timeout | Done | Returns 409 for a closed or already-answered card; UI shows the message instead of locking (tests) |
| 48-h quiz needs an existing pseudonym, linked to the session | Done | Unknown ID -> 404; results stored against that participant's study sessions (test) |
| Validate inputs | Done | All POST bodies checked (mode, source, speed, IDs, TLX 0-100, answers); JSON errors (tests) |
| UI lock-up on quiz failure | Done | Error shown with a "Back to reading" button |
| Log the real LLM provider; supported Claude model | Done / Checked | Provider and the model that answered are recorded per card (e.g. `gemini:gemini-3.1-flash-lite`, or `fallback` with the reason; test). `claude-haiku-5-5` is a current, supported model; Gemini remains the default (free tier) |

## Study design

| Item | Status | What was done / where |
|---|---|---|
| Replay must not loop; default 1x | Done | Replay stops at the end ("Recording finished"); default speed 1 (test) |
| Random condition matched to adaptive and seeded | Done | Random copies the card count, timing and types of an earlier adaptive part (yoked); seeded schedule until one exists (tests) |
| Hide the state panel in all study conditions | Done | Shown only in Demo mode; hidden in study and validation sessions (tests) |
| Counterbalancing | Done | Graeco-Latin square, balanced per block of 6 (`protocol.py`, tests) |
| Two readings + outcome quizzes separate from teaching; rewrite hashing questions that copy the reading | Done | 18 outcome questions rewritten as transfer items; test that no outcome question is used as a practice card or in generation |
| Lengthen calibration passage | Done | ~440 words (`data/materials/calibration_passage.txt`) |
| Statistics script (RM test) | Done | `python -m eeg_learning.analysis`: repeated-measures ANOVA with Greenhouse-Geisser, Friedman, Holm-Wilcoxon (RM-ANOVA checked against a hand calculation in a test) |

## Engineering

| Item | Status | What was done / where |
|---|---|---|
| Tests (> 31 % coverage) | Done | 103 tests; 81 % line coverage of the source package only: `coverage report --include="eeg_learning/*"` (78 % before the v3 fixes; the earlier "82 %" did not say what it covered) |
| Pin dependencies and Python version | Done | `requirements.txt` exact versions, `requirements-dev.txt`, `.python-version` 3.12; verified on 3.12.13 (4 Dec). The earlier 3.13 claim is not re-verified. `setup.bat` now checks for 3.12+ (it said 3.10) |
| README matches the code | Done | README, PROJECT_OVERVIEW and STATUS rewritten for the current code and numbers |
| Consent text names the right LLM provider | Done | `docs/CONSENT_FORM.md` names Google Gemini; states EEG never leaves the laptop |
| Delete / archive dead code | Done | The old ChatGPT-era code is in `archive/` (git-ignored, not in the mentor package) |
| Everyone can explain the rules | **Team** | One-paragraph summary to learn: STATUS_AND_NEXT_STEPS.md section 7 |
| Re-run the audit | **Team** | Suggested: whoever wrote the fix list re-checks against this table |

## Open team questions (from the fix list)

1. **Keep DISENGAGED?** Decided: **yes, it stays** (core part of the project). The
   validation recordings report how well it is detected; that result goes in the report.
2. **Feasibility-prototype framing?** Recommendation: yes, unless the validation clearly
   supports the states - the honest claim today is a working closed loop with a rigorous
   evaluation plan.
3. **Who records validation sessions?** Team to decide (proposal in STATUS_AND_NEXT_STEPS.md).

## Audit v3 fixes (4 Dec 2026, branch `fixes-v3-2026-12-04`)

Details, commits and test names: [CHANGES_V3_FIXES.md](CHANGES_V3_FIXES.md).

| Item | Status | Where |
|---|---|---|
| V3-1 amplitude on analysed segments; 1-4 Hz regression | Done | `processing.FeatureExtractor`, `classifier.Baseline.adjust` |
| V3-3 UNKNOWN start state | Done | `config.START_STATE`, `app._tick` |
| V3-4 retention delay stored and enforced | Done | `db.write_quiz`, `analysis.collect` |
| V3-5 atomic answer | Done | `db.claim_intervention` |
| V3-6 pregenerate uses the live engine | Done | `pregenerate.py` |
| V3-7 immediate quiz only after the reading | Done | `app.py` |
| V3-8 duplicate NASA-TLX refused | Done | `app.py`, `static/app.js` |
| V3-9 Gemini model id, Claude fallbacks/caps | Done (no live call) | `config.py`, `interventions.ClaudeClient` |
| V3-11 leaking outcome items | Done (content review: Team) | `data/materials/*/material.json`, docs/LEAKING_ITEMS.md |
| V3-12 negation both ways | Done | `learning.score_answer` |
| V3-13 answer key not in status | Done | `app.py` |
| V3-14 one baseline file list; figure titles | Done | `config.BASELINE_RECORDINGS`, `offline.py` |
| Decision window configurable + alternative | Done (choice: Team) | `config.py`, `offline.py --window --majority --dwell` |
| Two-state mode | Done (off; choice: Team) | `config.TWO_STATE_MODE` |
| Tuning / hold-out | Done (development only) | docs/TUNING_SPLIT.md, `tune.py`, `outputs/tuning`, `outputs/holdout` |
| M8 bad checksums, M9 dropout reset | Done (fakes only; hardware: Team) | `acquisition.py`, `producer.py` |
| v2 N11, N12, H9, stem, dead code | Done | see CHANGES_V3_FIXES.md |
| V3-18 researcher PIN (+ lockout) | Done (set the PIN: Team) | `config.RESEARCHER_PIN`, `app.require_researcher` |
| M2 on-screen epochs excluded | Done | `db.screen_busy`, `producer.process_epoch`, `analysis.collect` |
| V3-17 fixed yoking partner | Done (recruit in order: Team) | `protocol.yoke_partner`, `interventions.random_schedule` |
| v2 N7 baseline owner and age | Done | `db.baseline_reusable` |
| M7 first task epoch dropped | Done | `producer.process_epoch` |
| M1 suppression comment | Done | `config.POST_INTERVENTION_SUPPRESS_S` |
| M10 overall LLM deadline | Done | `config.LLM_DEADLINE_S`, `InterventionEngine.generate` |
| Hashing "128 slots" item | Done (wording review: Team) | `data/materials/hashing/material.json` |
| JS tests, power analysis, fuzz, concurrency, real-data regression | Done | `tests/`, `tools/power.py` |
| Duplicate quiz/TLX on simultaneous submits (found overnight) | Done | `db.write_quiz`, `db.write_tlx` |
| Live LLM latency run | Team (needs an API key) | `python -m eeg_learning.pregenerate --material hashing --out <tmp>` |
