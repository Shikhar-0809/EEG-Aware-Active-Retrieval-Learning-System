# Changes for AUDIT_REPORT_v3 (branch `fixes-v3-2026-12-04`)

One logical fix per commit; the suite was green after each one. Commit ids are
from `git log` on this branch.

**Tests:** 74 → 103, all passing on Python 3.12.13.
**Line coverage of the source package** (`eeg_learning/` only, tests excluded):
78 % → 81 %. The old docs said 82 %, and the audit measured 77 %; neither said what the
figure covered. Command: `python -m coverage run -m unittest discover tests && python -m
coverage report --include="eeg_learning/*"`.

## Fixes

| Audit ID | Commit | What changed and why | Test |
|---|---|---|---|
| V3-4 | fdf2b25 | Retention quizzes store `hours_since`. Quizzes taken < 40 h after the part are excluded from the analysis and counted in the summary. **Changed 4 Dec 2026** (COMPARISON_REPORT, B:app.py:688-701): saving an early quiz blocked the real 48 h one (it then returned `saved: 0`). The API now refuses a retention submit before 40 h with 409 and saves nothing; the page shows "opens in X h". The analysis exclusion stays for older data. | `test_early_retention_quiz_is_excluded_from_analysis`, `test_early_retention_is_refused_and_does_not_block_the_48h_quiz` |
| V3-5 | 9e9780f | An answer is accepted only by `UPDATE ... WHERE status='shown'` (rowcount 1), so two simultaneous answers cannot both count. The answer is validated before the card is used up. | `test_simultaneous_answers_accept_exactly_one`, `test_malformed_answer_does_not_use_up_the_card` |
| V3-8 | 7ff2a73, c8e0365 | A second NASA-TLX for the same part is refused (409). The front end treats "already submitted" on a retry as done. | asserts in `test_adaptive_part_end_to_end` (front end: none, JavaScript) |
| V3-7 | 82d4cc8 | The immediate quiz (GET/POST) is available only after the reading has finished (409 before). | asserts in `test_adaptive_part_end_to_end` |
| V3-13 | 906f463 | Answer fields (`answer_key`, `required_elements`, ...) are removed from `/api/status` for participants. | `test_status_does_not_leak_the_answer_key` |
| M9 | 6f67a7f | After a headset dropout, the classifier's window and run counters start again. | `test_disconnect_resets_classifier_evidence` |
| M8 | 53134ab | Bad checksums are counted across reconnects, logged, and included in the session report. | `test_bad_checksums_are_logged_and_reported` |
| V3-12 | ae6d33c | The scorer treats a negation mismatch in either direction as a miss, judged on the answer clause that carries the idea unit. | `test_negation_mismatch_in_either_direction_is_a_miss` |
| L (stem) | 0ec8149 | Plural -s/-es/-ies is stripped before the 5-letter stem ("slot" = "slots"). | `test_plural_and_singular_match` |
| V3-6 | 413711d | `pregenerate.py` uses `InterventionEngine.generate`, so prompts get the live slots and the real do-not-use list. | `PregenerateTests` |
| V3-11 | f270aec, 64d18e4 | A leakage test fails any outcome item answered word for word by the reading or a practice card. The 18 flagged items (docs/LEAKING_ITEMS.md) were rewritten as transfer questions (table below). | `test_outcome_items_are_not_answered_by_the_reading_or_a_card` (passes) |
| v2 N11 | 81f1e53 | DISENGAGED transitions log `eng`, the feature their rule uses (was `tbr`). | `test_disengaged_transition_logs_the_engagement_index` |
| v2 N12 | cef6aca | `reading_minutes` = wall-clock time on task stored at session end (was epochs × hop). `describe()` tells "n < 3" apart from "values do not vary". | `test_reading_minutes_is_wall_clock_time_on_task`, `test_constant_values_are_not_reported_as_too_few_participants` |
| H9 | cd80906 | Docstrings name the configured LLM provider, not only Claude. | none (comments) |
| L (dead code) | 5173ba7 | Removed: unused `CircularBuffer`, `latest_state`, `section_for_concept`, `ladder.edges`, `generate_quiz/flashcard/explanation`, `ArtifactRejector.check/is_clean`, and six unused imports. | tests of the removed code removed |
| V3-9 | ff23b21 | Gemini fallback `gemini-3.5-flash` → `gemini-3.6-flash`. Google's deprecations page, checked 4 Dec 2026, says 3.5-flash is no longer served and routes to 3.6-flash. `gemini-3.1-flash-lite` stays (stable; earliest shutdown 7 May 2027 → switch to `gemini-3.5-flash-lite` before then). The Claude Haiku 5.5 path uses plain `messages.create` without `fallbacks`/beta (Haiku 5.5 has no server-side fallback). `max_tokens` is 16000 (Haiku thinks by default, and thinking counts against the cap); the Gemini cap is its own value (4096). Model ids stay in config. **No live call was made.** | `LLMClientTests` |
| V3-14 | e571b92 | One baseline list `config.BASELINE_RECORDINGS` for demo replay, synth and offline (offline used both eyes-open files). Figure titles come from config (1 s Welch segments, 50 Hz notch). | `test_app_and_offline_use_one_baseline_list` |
| V3-3 | b389713 | New `UNKNOWN` start state (`config.START_STATE`): OPTIMAL needs the same window majority as any state. UNKNOWN→OPTIMAL triggers no quiz; the quiz timer runs in UNKNOWN; a BREAK timeout returns to UNKNOWN. `state_log`'s CHECK constraint is migrated in place, rows kept. | `UnknownStartTests`, `test_unknown_to_optimal_is_not_a_quiz_trigger`, `StateLogMigrationTests` |
| Item 16 | c0e0078 | Two-state mode `config.TWO_STATE_MODE` (off): OPTIMAL vs NOT_OPTIMAL + BREAK with the same timeout. `ENABLE_DISENGAGED` is ignored in this mode. A NOT_OPTIMAL card is an explanation. | `test_two_state_mode` |
| Item 14 | 884676f | Window / majority / dwell are config values; the documented alternative is 16 s / 0.5 / 16 s. `offline.py --window --majority --dwell` compares them. Defaults unchanged. | `test_window_and_majority_come_from_config` |
| V3-1 | 5ef2968, 57165d0 | Amplitude is measured on the kept (analysed) segments (`p2p_kept_uv`). Optional regression of 1–4 Hz power out of TAR (`TAR_DELTA_REGRESSION`): the slope is fitted on the reference phase, stored with the baseline, and applied live, offline and in `validate.py`. The offline output reports the old and new correlations. | `test_amplitude_is_measured_on_the_kept_segments`, `DeltaRegressionTests`, `test_tar_gets_the_same_delta_correction_as_live` |
| Tuning | f2edcf3, 991e4f1, e0907ec, f50b913 | Split committed first, then tooling and selection rule, then frozen values, then a single hold-out run. See below. | `TuningSplitTests`, `test_offline_analysis_runs_on_the_tuning_set` |
| Outputs | 63ddc49 | `outputs/offline` regenerated with the current code (see "Changed outputs"). | - |

## Overnight fixes (4-5 Dec 2026)

Log with times: [OVERNIGHT_LOG.md](OVERNIGHT_LOG.md). Tests 103 → 131, source coverage 81 % → 86 %.

| Audit ID | Commit | What changed and why | Test |
|---|---|---|---|
| V3-18 | 398ba4f, 0506466 | Researcher PIN (`EEG_RESEARCHER_PIN` in `.env` or the environment; never in code) for `/api/visit/<pid>`, `/api/monitor` and `?researcher=1` reports, sent as the `X-Researcher-PIN` header; 403 otherwise. Unset or shorter than 6 characters: a random 8-character PIN is printed at start. After 5 wrong PINs all PIN checks are refused for 5 min (429). The participant page never stores the PIN. | `test_researcher_endpoints_need_the_pin`, `test_pin_comes_from_env_file_or_is_random`, `test_wrong_pins_lock_out_and_short_pins_are_ignored` |
| M2 | 9ec6628 | Epochs recorded while a card is shown or an accepted break runs are stored with `on_screen = 1`, count as rejected for state confirmation (time still runs), and are left out of the study analysis (`config.EXCLUDE_ON_SCREEN_EPOCHS`). The session report still shows the full timeline. | `test_epochs_while_a_card_or_break_is_on_screen_are_flagged_and_not_used`, `test_analysis_leaves_out_epochs_with_a_card_on_screen` |
| V3-17 | 7955a9d | Random parts are yoked to a fixed partner from the plan (`protocol.yoke_partner`: the latest earlier participant whose Adaptive part used the same reading, n − 2). P01/P02, or a partner who has not finished, get the seeded schedule, logged with the reason. | `test_yoke_partner_is_earlier_and_read_the_same_text`, `test_random_condition_is_yoked_to_another_participants_adaptive_part` |
| v2 N7 | bb04fdc, daa31eb | A baseline is reused only from the same participant and only within `BASELINE_MAX_AGE_MIN` (120) of its session start; otherwise the part recalibrates (app) or the producer refuses it. | `test_baseline_reuse_needs_same_participant_and_recent_session`, `test_later_part_reuses_only_a_recent_baseline` |
| M7 | 92d157b | The first task epoch after calibration (or after a reused baseline) is stored as `calibration_transition` and not classified. | assertions in the M2 producer test |
| M1 | e7747bf | `POST_INTERVENTION_SUPPRESS_S` comment now says what the code does (blocks new cards; does not ignore transitions). | none (comment) |
| M10 | 73b286b | One overall LLM deadline `LLM_DEADLINE_S` = 20 s across retries and fallback models; then the authored card (reason `deadline:20s`). | `test_slow_llm_falls_back_at_the_overall_deadline` |
| Content | 111b5e1 | Hashing retention item: key says the next resize comes at the 0.75 threshold (about 96 of 128 slots), not "all 128". Leakage test re-run: passes. | `test_outcome_items_are_not_answered_by_the_reading_or_a_card`, `test_each_reading` |
| JS tests | b4c0edd | `tests/js/app_test.mjs` (plain node, no packages): TLX retry past the 409, other TLX errors, quiz-submit failure keeps answers. Run by `tests/test_js.py` (skipped without node). | `test_tlx_retry_and_quiz_submit_failure` |
| Power | 528c81a | `tools/power.py`: medium effect 28 (30 in blocks of 6), small 163 (168) for the RM-ANOVA; paired comparison 34-45 / 199-265. Assumptions in the script. | `test_sample_sizes_match_gpower_reference_values` |
| Coverage | 6166e14 | Sources and LLM clients tested against fakes (reconnects, driver errors, refusals, retries, model fallback). | `tests/test_sources_llm.py` |
| Fuzz | b8deb4c | Every endpoint fuzzed; ids beyond SQLite's range gave 500, now 400. | `test_no_endpoint_returns_500_on_bad_input` |
| Real data | d79d3e2 | The TUNING recordings reproduce the committed tuning row (state shares, ρ). Hold-out not read. | `test_tuning_recordings_reproduce_the_committed_tuning_result` |
| Concurrency | aef95e8 | **Bug found:** check-then-insert let two simultaneous submits both save a quiz or TLX. The insert is now conditional in one statement; duplicates get 409. | `test_parallel_sessions_keep_every_row_and_save_each_answer_once` |
| Lint | 11ad7c5 | ruff bug rules: two real findings fixed; the rest reviewed (false positives / style). | - |
| Docs | 17da572, c8c83da | README (PIN, every command, two-state mode, data); docs/RESULTS_DRAFT.md. | - |

## EEG tuning (development tuning on recordings of unknown provenance)

**Label:** this is development tuning on 12 short recordings whose origin, instructions and
labels we cannot verify. Every value below is provisional until the validation recordings
(docs/VALIDATION_PROTOCOL.md) confirm it.

**Split** (docs/TUNING_SPLIT.md, committed before any search): the file without a number
suffix of each pair goes to TUNING and the `...2` file to HOLD-OUT. Easy/difficult/disengagement
are in HOLD-OUT, and `eeg_recording.csv` is excluded. Each set uses its own baseline pair.
Disclosure: the whole-set analysis had been read during the audits before the split.

**Search** (`python -m eeg_learning.tune`, TUNING files only, 216 combinations):

| Parameter | Tried | Before | Chosen |
|---|---|---|---|
| Decision window `STATE_WINDOW_S` (dwell = window) | 16, 30 s | 30 | 30 |
| Majority `STATE_MAJORITY` | 0.5, 0.6 | 0.6 | 0.6 |
| OVERLOAD threshold k `OVERLOAD_ENTRY_SD` | 0.75, 1.0, 1.5 | 1.0 | 1.0 |
| Alpha ceiling `OPTIMAL_ALPHA_SD` | 0.5, 1.0, 1.5 | 1.0 | 1.0 |
| Blink threshold `SLOW_ARTIFACT_UV` | 40, 60, 80 µV | 60 | **40** |
| 1–4 Hz regression `TAR_DELTA_REGRESSION` | off, on | off | **on** |

**Criteria** (in `tune.py`, committed before the run): a combination is feasible if
- eyes-closed rest is confirmed OPTIMAL in ≤ 5 % of its clean epochs;
- |Spearman(kept-segment p2p, TAR as classified)| ≤ 0.20 on task epochs;
- every task recording has ≤ 1 state change per minute.

Among feasible combinations, the rule picks the fewest changed parameters, then the smallest |ρ|, then the most decided (non-UNKNOWN) epochs. "Every state appears" was not a criterion.
9 of 216 combinations were feasible, and all of them had 40 µV with the regression on. The
current values failed: eyes-closed OPTIMAL 15.8 %, ρ = 0.61. Full grid:
`outputs/tuning/tuning_grid.csv`. Cost of the chosen values: accepted epochs on the tuning
files fall 6–10 points (eyes-open 93 → 87 %, reading 92 → 82 %, eyes-closed 61 → 53 %).

**State proportions** (% of clean epochs, frozen values, each set with its own baseline):

| Set | Recording | OPTIMAL | OVERLOAD | DISENGAGED | UNKNOWN | changes / min |
|---|---|---|---|---|---|---|
| TUNING | eyes_closed | 0 | 0 | 51.5 | 48.5 | 0.48 |
| TUNING | reading_task | 78.6 | 0 | 0 | 21.4 | 0.59 |
| TUNING | retrieval_task | 75.4 | 0 | 0 | 24.6 | 0.43 |
| HOLD-OUT | eyes_closed2 | 0 | 0 | 52.8 | 47.2 | 0.47 |
| HOLD-OUT | reading_task2 | 58.5 | 15.1 | 0 | 26.4 | **1.13** |
| HOLD-OUT | retrieval_task2 | 64.4 | 0 | 0 | 35.6 | 0.42 |
| HOLD-OUT | easy_learning | 89.5 | 0 | 0 | 10.5 | 0.21 |
| HOLD-OUT | difficult_learning | 57.1 | 14.3 | 0 | 28.6 | 0.67 |
| HOLD-OUT | disengagement | 44.3 | 30.0 | 0 | 25.7 | 0.82 |

**Amplitude vs TAR** (Spearman over clean classified epochs, eyes-closed rest included):

| | whole epoch (old figure) | kept segments, raw TAR | kept segments, TAR as classified |
|---|---|---|---|
| TUNING | 0.29 | 0.34 | 0.04 |
| HOLD-OUT | 0.26 | 0.46 | −0.15 |
| All recordings (`outputs/offline`) | 0.27 | 0.43 | −0.19 |

The old "0.27" was measured on whole epochs, which still contain the blinks that were cut
out of the spectrum. On the analysed segments the raw TAR correlation is higher (0.34–0.46),
so the earlier figure understated how much TAR followed amplitude. With the 1–4 Hz regression
the correlation is small (|ρ| ≤ 0.19). On the hold-out set, the OVERLOAD candidate share is
flat across amplitude quartiles (25.5 / 29.4 / 23.8 / 21.6 %).

**Hold-out verdict (run once, not re-tuned):**
- Met: eyes closed is never OPTIMAL. OVERLOAD does not follow amplitude.
- Not met: reading_task2 changes state 1.13 times a minute (limit 1.0).
- **The states do not separate.** DISENGAGED is never confirmed in any task recording; it
  appears only in eyes-closed rest. The "disengagement" recording shows *more* OVERLOAD
  (30 %) than "difficult learning" (14 %). None of TAR, TBR, ABR or the engagement index
  differs between the two (Mann-Whitney p = 0.12–0.98, |rank-biserial| ≤ 0.15).
- The eyes-closed result depends on the baseline pairing. In the all-recordings run,
  `eyes_closed.csv` classified against the `eyes_open2` baseline is 69.7 % OPTIMAL. With its
  own baseline it is 0 %. A personal baseline from the same sitting is therefore essential,
  and the alpha ceiling is not robust across sittings.

## Changed outputs (`outputs/offline`, all recordings) and why

- **State distribution:** the old run was ~100 % OPTIMAL in every task, because the
  classifier held an assumed OPTIMAL until shown otherwise. Now it starts UNKNOWN (V3-3).
  Values above.
- **Baseline:** now from `eyes_open2` only (V3-14; was both eyes-open files). TAR mean
  1.85 → 1.27, SD 1.51 → 0.67. The smaller SD makes thresholds tighter.
- **Eyes-closed rest is classified** as a check (new rows in every table).
- **Amplitude table:** now uses kept segments and reports three correlations (V3-1).
- **Acceptance:** lower, from `SLOW_ARTIFACT_UV` 40 µV.
- **Stability:** 0.2–1.1 changes per minute (was 0–0.4 while nothing ever left OPTIMAL).
- **Hold-out outputs:** `outputs/holdout/` (log in `holdout_run.log`). **Grid:** `outputs/tuning/tuning_grid.csv`.

## Skipped or not done, and why

- **Live LLM call / latency of `gemini-3.6-flash` and Haiku 5.5:** needs an API key. Run
  `python -m eeg_learning.pregenerate --material hashing --out <tmp>` once with a key.
- **Hardware session:** needs the headset. M8/M9 were tested with fakes only.
- **Front-end TLX retry (c8e0365):** now tested overnight (`tests/js/app_test.mjs`).
- **Design docs** (`docs/design/PROJECT_CONTEXT.md`): left as historical specification. They
  still describe `ArtifactRejector.is_clean`, and their "Python 3.10+" was changed to 3.12+.

## Known limits (not fixed)

- The scorer accepts hedged numeric answers ("maybe slot 7"). It also misses the wording
  "not deterministic" for the determinism item; the rubric line says so.
- 7 of 36 deliberately negated model answers still pass the scorer (36 of 36 before V3-12).
- (Fixed overnight) The hashing retention item said no resize happens "until all 128 slots
  fill", contradicting the 0.75 threshold in the reading; the key now says about 96 of 128.
- Live `eeg_epochs.tar` stores raw TAR. The delta-corrected TAR is recomputed from the stored
  `delta` (validate.py does this).

## Team decisions needed

1. **Window values:** keep 30 s / 0.6, or adopt the documented 16 s / 0.5 alternative.
   Neither was better on the tuning set; decide from the validation recordings.
2. **DISENGAGED / two-state mode:** on these recordings DISENGAGED does not separate from
   OVERLOAD. `TWO_STATE_MODE = True` is ready if the validation recordings confirm this.
3. **Frozen tuning values** (40 µV, delta regression): confirm or replace them on the validation recordings.
4. **The rewritten questions** (below): a content review by the course team (the hashing
   "128 slots" key was corrected overnight; please check the new wording).
5. **Researcher PIN:** set `EEG_RESEARCHER_PIN` in `.env` on the study laptop.
6. **Recruit in plan order:** a Random part copies its partner's (participant n − 2) Adaptive
   part, so that partner should have finished first; otherwise the seeded schedule is used.
7. **Sample size:** `tools/power.py`. About 30 participants for a medium effect; 168 or more for a small one.
8. **Keys / hardware / ethics:** an API key for one latency run; a hardware pilot; ethics
   approval for the study.

## Rewritten outcome questions (V3-11): old → new

### amortised

| Quiz | Old question | New question | Key |
|---|---|---|---|
| immediate | Why is n × n a misleading bound for n stack operations that include multipop? | A stack starts empty. A program pushes 30 items and then calls multipop(50). What does that multipop cost, and why not 50? | It costs 30, because a multipop can only remove items that were pushed before it, and only 30 were pushed. |
| immediate | Starting with capacity 2, a doubling array receives 20 appends. How many items are copied in total? | Starting with capacity 3, a doubling array receives 25 appends. How many items are copied in total? | Resizes happen when the array holds 3, 6, 12 and 24 items, so 3 + 6 + 12 + 24 = 45 items are copied. |
| immediate | With Φ = 2n − m, why is the amortised cost of an ordinary append 3? | With Φ = 2n − m, an array holds 6 items and has capacity 8. One more item is appended without a resize. What is Φ before and after, and what is the amortised cost of that append? | Φ is 2 × 6 − 8 = 4 before and 2 × 7 − 8 = 6 after, so it rises by 2; the actual cost is 1, so the amortised cost is 1 + 2 = 3. |
| retention | An operation costs 1 nine times and 91 once in every block of 10 operations. What is its amortised cost per operation? | An operation costs 4 in 19 out of every 20 calls and 164 in the 20th. What is its amortised cost per operation? | (19 × 4 + 164) / 20 = 240 / 20 = 12 per operation. |

### hashing

| Quiz | Old question | New question | Key |
|---|---|---|---|
| immediate | In separate chaining, when does a search become as slow as searching an unsorted list? | A chained table with h(k) = k mod 10 holds the keys 13, 23, 33, 43, 53 and 63. How many records does a search for 73, which is absent, have to check, and why? | 6 records, because all the keys hash to slot 3, so the search walks the whole chain at slot 3 before it can stop. |
| immediate | With linear probing and m = 10, where does 35 go after inserting 15 and 25? | With linear probing, m = 10 and h(k) = k mod 10, the keys 16, 26 and 17 are inserted in that order. Which slot does 17 end up in? | Slot 8: 16 takes slot 6, 26 finds 6 taken and goes to 7, so 17 finds its slot 7 taken and moves on to 8. |
| immediate | Why can't a deleted record simply be removed from its slot under open addressing? | With linear probing and m = 10, the keys 41, 51 and 61 sit in slots 1, 2 and 3. If 51 is deleted by simply emptying slot 2, what happens to a later search for 61, and what should deletion do instead? | The search for 61 checks slot 1, then stops at empty slot 2 and wrongly reports 61 as absent; deletion should mark slot 2 with a tombstone instead. |
| immediate | Why must records be reinserted, not copied, when a hash table doubles in size? | A table using h(k) = k mod m grows from m = 8 to m = 16. Which slot holds the key 27 before the resize, which slot after, and why can't records simply be copied to the same positions? | Slot 3 before (27 mod 8) and slot 11 after (27 mod 16); the slot depends on m, so every record must be reinserted rather than copied. |
| retention | What two properties should a good hash function have? | A hash function is h(k) = (k + t) mod 10, where t is the current second on the clock. Key 42 is stored when t = 3 and searched for when t = 7. Which slot is it stored in, which slot does the search look in, and which property of a good hash function is broken? | It is stored in slot 5, but the search looks in slot 9, so it is not found; the function breaks determinism: the same key must always give the same slot. |
| retention | What is primary clustering in linear probing, and why does it get worse over time? | With linear probing and m = 10, slots 3, 4, 5 and 6 are full and all other slots are empty. A new key hashes to slot 4. Which slot does it land in, how long is the run of full slots afterwards, and what is this effect called? | It lands in slot 7, making a run of 5 full slots (3 to 7); this growth of runs is called primary clustering. |
| retention | What does the load factor measure, and why must it stay below 1 in open addressing? | An open-addressing table has 50 slots and holds 30 records. What is its load factor, and at most how many more records can it take before it is completely full? | The load factor is 30 / 50 = 0.6, and it can take at most 20 more records, because each slot holds one record. |
| retention | How does separate chaining handle two keys that hash to the same slot? | A chained table with h(k) = k mod 10 starts empty. The keys 18, 28, 38, 48 and 51 are inserted. How many records are in the list at slot 8, and why does none of them move to an empty slot such as slot 9? | 4 records (18, 28, 38 and 48) are in the list at slot 8; in separate chaining a record always stays in the list at its own slot h(k), and only open addressing moves keys to other slots. |

### shortest_paths

| Quiz | Old question | New question | Key |
|---|---|---|---|
| immediate | Why does breadth-first search give the wrong answer on a weighted graph? | Edges: S→X weight 7, S→Y weight 2, Y→Z weight 2, Z→X weight 2. Which path to X does breadth-first search find, with what length, and what is the true shortest path and its length? | BFS finds the one-edge path S→X with length 7, but the true shortest path is S→Y→Z→X with length 2 + 2 + 2 = 6. |
| immediate | Why can Dijkstra's algorithm safely stop revisiting a finished vertex when all weights are non-negative? | All edge weights are non-negative. Dijkstra has just finished P with dist[P] = 5, and the unfinished vertices are Q with dist 9 and R with dist 7. Could a route through Q or R later lower dist[P]? Explain with the numbers. | No: any such route already costs at least 7 when it reaches R (or 9 at Q), and edges can only add weight, so it can never get below 5. |
| retention | In a weighted graph, how can a path with more edges be shorter than a path with fewer edges? | Route 1 from S to T has 4 edges, each of weight 2. Route 2 has 2 edges, of weights 5 and 4. Which route is shorter, and what are the two lengths? | Route 1 is shorter: its length is 4 × 2 = 8, while route 2 has length 5 + 4 = 9. |
| retention | Which data structure keeps Dijkstra's algorithm fast, and what does it provide? | A graph has 500 vertices, and Dijkstra keeps the unfinished ones in a plain unsorted list. In the first round, how many vertices must it check to find the smallest dist, and which data structure avoids this scan? | It must check all 500 unfinished vertices; a priority queue (binary heap) gives the smallest dist quickly instead. |
| retention | A delivery map has some edges of weight -3 (discounts). Which shortest-path algorithm should be used, and why not Dijkstra? | A delivery map has edges S→P 5, S→Q 8 and a discount edge Q→P −4, with no negative cycle. Which shortest-path algorithm should be used, and what is the true shortest distance from S to P? | Bellman-Ford, because Dijkstra must not be used with a negative edge; the true distance to P is 4, along S→Q→P (8 − 4). |
| retention | After V - 1 rounds of Bellman-Ford, one extra round still lowers dist[C] from 4 to 2. What does that show? | A graph has 5 vertices. In Bellman-Ford, a 5th round still lowers dist[R], and the graph contains the cycle R→S→R with edge weights 6 and −10. What is the total weight of that cycle, and what does the extra improvement show? | The cycle's total weight is 6 − 10 = −4, so it is a negative cycle: going round it keeps lowering the cost and no shortest path to R exists. |
