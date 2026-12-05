# Results so far: development data only (draft)

**Status:** draft, 5 Dec 2026. These results come from **development recordings**. The
project is a feasibility prototype: **no participant study will be run** (decided 5 Dec 2026),
and no validation recordings exist yet.
Nothing here shows that the system detects cognitive states, or that adaptive cards help
learning. Every number below is from a committed output file; the source is named.

## What the data are

- 12 short recordings with **one frontal electrode** (NeuroSky MindWave Mobile 2, sensor
  above the left eyebrow), made with OpenViBE. Who recorded them, under what instructions and
  how the labels ("easy learning", "disengagement", ...) were given **cannot be verified**.
- The files were split before any tuning ([TUNING_SPLIT.md](TUNING_SPLIT.md)). The rules
  were tuned on the TUNING files only. The HOLD-OUT files (including easy / difficult /
  disengagement) were then run **once** with the frozen values and not re-tuned.
- Disclosure: the team had looked at the whole-set analysis during earlier audits, before
  the split was made.

## What the tuning changed

The search tried 216 combinations of six settings on the TUNING files
(`outputs/tuning/tuning_grid.csv`). A combination counted as acceptable only if eyes-closed
rest was almost never labelled OPTIMAL (≤ 5 %), the label did not follow signal amplitude
(|Spearman ρ| ≤ 0.20), and no recording changed state more than once a minute. These rules
were written down before the search ran.

- The old settings failed: eyes-closed rest was 15.8 % OPTIMAL and ρ was 0.61.
- 9 combinations passed. All of them used a **40 µV blink threshold** (was 60 µV) and
  **removed the 1-4 Hz (slow-wave/blink) power from the theta/alpha ratio** (was off). These two
  were adopted. Window (30 s), majority (0.6) and the two thresholds stayed as they were.
- Cost: 6-10 percentage points fewer epochs are accepted as clean on the TUNING files
  (for example reading 92 % → 82 %).

## Hold-out results, as committed (`outputs/holdout/`)

| Recording | OPTIMAL | OVERLOAD | DISENGAGED | UNKNOWN | state changes / min |
|---|---|---|---|---|---|
| eyes closed (rest) | 0 % | 0 % | 52.8 % | 47.2 % | 0.47 |
| reading | 58.5 % | 15.1 % | 0 % | 26.4 % | **1.13** |
| retrieval | 64.4 % | 0 % | 0 % | 35.6 % | 0.42 |
| easy learning | 89.5 % | 0 % | 0 % | 10.5 % | 0.21 |
| difficult learning | 57.1 % | 14.3 % | 0 % | 28.6 % | 0.67 |
| disengagement | 44.3 % | 30.0 % | 0 % | 25.7 % | 0.82 |

(% of clean epochs; `state_distribution_pct.csv`, `stability.csv`.)

What this shows, in plain terms:

1. **Eyes-closed rest is never labelled OPTIMAL** (0 %). This sanity check passes. It holds
   only with a baseline from the same sitting: against another sitting's baseline the same
   rest recording was 69.7 % OPTIMAL.
2. **The amplitude problem is corrected.** Before, the theta/alpha ratio rose with raw signal
   size (Spearman ρ = 0.46 on the analysed segments), so "overload" partly meant "bigger
   signal". With the slow-wave correction, ρ = −0.15. The share of epochs flagged as
   possible overload is about the same across amplitude quartiles (25.5 / 29.4 / 23.8 /
   21.6 %). (`overload_by_amplitude_quartile.csv`)
3. **The states do not separate.** The labels do not distinguish the conditions they are
   meant to distinguish:
   - **DISENGAGED is never confirmed in any task recording.** It appears only in eyes-closed rest.
   - The **"disengagement" recording shows more OVERLOAD (30.0 %) than "difficult learning"
     (14.3 %)**, the opposite of what the labels would predict.
   - None of the four EEG measures differs between those two recordings (Mann-Whitney
     p = 0.12 to 0.98; effect sizes |rank-biserial| ≤ 0.15; 77 vs 70 epochs).
     (`overload_vs_disengaged_separability.csv`)
4. **One stability limit is missed:** the reading recording changes state 1.13 times a
   minute (limit 1.0).

## Simulated evaluation (`outputs/simulation/`, seed 0)

`tools/simulate.py` plays each of the 7 real task recordings (TUNING and HOLD-OUT) through
the real producer and the app's decision loop, on a fake clock, with a scripted learner
(answers a quiz after 25-55 s and a flashcard after 5-15 s; 60 % right; accepts a break half
the time; the same learner meets all three conditions). Cards are the pre-written ones. The
hybrid layer (lapse and behaviour cards) runs with its defaults. Rerun on 4 Dec 2026 with
the hybrid layer; the earlier numbers (fixed answer times) are in git history.

**At each recording's real length (1.5-5 min): the evaluation.** Means per run (7 runs):

| Condition | Runs with a card | Cards | EEG state | EEG lapse | Behaviour | Quiz timer | First card | OPTIMAL | OVERLOAD |
|---|---|---|---|---|---|---|---|---|---|
| Adaptive | 5 / 7 | 0.71 | 0.43 | 0.14 | 0 | 0.14 | 122 s | 70.9 % | 3.0 % |
| Random (yoked) | 5 / 7 | 0.71 | - | - | - | - | 122 s | 70.9 % | 3.0 % |
| Control | 0 / 7 | 0 | - | - | - | - | - | 66.9 % | 8.6 % |

The single lapse card is a **false alarm**: an eyes-closed break card on `retrieval_task`
(a TUNING recording, eyes open) after 18 s.

**Looped to the planned 15-minute reading: a system/timing test only.** A looped run repeats
a short real recording; it is not new data, and the seam where it restarts is a signal jump
that can itself look like a blink or movement. These rows check that the timing rules hold
over 15 minutes and are not evidence about detection.

| Condition | Cards | EEG state | EEG lapse | Behaviour | Quiz timer | First card | DISENGAGED |
|---|---|---|---|---|---|---|---|
| Adaptive | 5.29 | 3.57 | 0.43 (all eyes-closed, all on `retrieval_task`) | 0.29 (1 slow-and-wrong, 1 repeated misses) | 1.00 | 137 s | 4.4 % |
| Random (yoked) | 5.29 | - | - | - | - | 138 s | 5.2 % |
| Control | 0 | - | - | - | - | - | 3.7 % |

What this shows:

1. **The timing rules work as written.** No two cards closer than 2 minutes, never more than
   6, no cards during Control, and Random gets exactly the Adaptive run's card types and
   times (tested in `tests/test_tools.py`). Every card has exactly one trigger source.
2. **The recordings are too short for the rules.** At their real length most runs get no card
   or one; the 2-minute gap, the 4-minute quiz timer and the behaviour rules (which need two
   earlier answers) need a 15-minute reading.
3. **Cards follow the labels in the expected direction, but weakly.** Looped, the reading,
   difficult-learning and disengagement recordings get 5-6 EEG-state cards; easy learning
   and retrieval_task2 get none and are served by the quiz timer. This matches the hold-out
   result above: the labels do not separate. (Per card: `outputs/simulation/cards.csv`.)
4. **DISENGAGED appears only in looped runs**, never in a single pass; not evidence that
   DISENGAGED is detected.

## LLM latency and card quality (`outputs/llm_eval/`, 5 Dec 2026)

`tools/llm_eval.py`: every card type on every section of all three readings, 3 times
(216 live calls, free tier, 4.5 s apart), through the app's own generation path with the
request streamed. Models: gemini-3.1-flash-lite, then gemini-3.6-flash as fallback. Latency in ms;
"total" is what the app waited, over successful calls.

| Card type | Calls | Failed (pre-written card shown) | First byte median / p95 | Total median / p95 |
|---|---|---|---|---|
| quiz | 54 | 2 (4 %) | 1084 / 1635 | 1786 / 2265 |
| flashcard | 54 | 2 (4 %) | 1074 / 2345 | 1284 / 2574 |
| explanation | 54 | 1 (2 %) | 1092 / 1626 | 1830 / 2447 |
| break | 54 | 2 (4 %) | 1111 / 1678 | 1320 / 1982 |

- **Latency is not a problem for the design**: a card is ready in about 2 s (p95 under 2.6 s),
  well inside the 22 s deadline (20 s until 4 Dec) and short next to the 2-minute gap between cards.
- **All 7 failures were 10 s read timeouts** on the first model (3 % of calls). A timeout is
  not an API error, so the app at the time did **not** try the second model; it showed the
  pre-written card straight away. Since 4 Dec a timeout moves on to the second model within
  the (now 22 s) deadline; not yet re-measured live. Every response that arrived was valid
  JSON and passed the app's template rules.
- **Length limits**: 45/52 flashcards, 51/53 explanations, 51/52 breaks and all quizzes were
  within the prompt's word limits (a few flashcard backs ran to 20+ words).
- **Answer keys**: 39/52 quiz keys earn full marks from the app's own automatic scorer. The
  other 13 get partial credit (for example 0.5 or 0.67), so the scorer under-credits some correct
  answers and human marking (docs/MARKING_RUBRIC.md) remains necessary.
- **Leakage check on generated cards**: 12 of 209 generated cards are flagged as answering, or nearly
  copying, an outcome-test question. Two were checked by hand and are false positives:
  same topic, different question, matched loosely on a number. The other flagged cards are
  listed in `summary.md` for a hand check. With no participant study, no outcome test is
  taken, so a leak would not bias any result here.
- Right after the 216 calls, `pregenerate` for all three readings hit the free-tier rate
  limit (429 on the first model, 504 on the second): 80 cards were cached and loaded
  correctly by the app (test); 4 quiz/flashcard items were not cached and would be generated live,
  and 6 breaks use the fixed pre-written break.

## Hybrid layer: attention lapses, learner behaviour, slow trends (4 Dec 2026)

Because the workload states did not separate the tasks, the Adaptive condition now also uses
(details and every decision: [HYBRID_LOG.md](HYBRID_LOG.md)):

* **Attention-lapse cues** from the same Fp1 signal (`eeg_learning/attention.py`): eyes
  closed (alpha/beta z against the reading baseline), blink rate, movement (share of 1 s
  segments lost to long slow excursions or large amplitudes) and lost contact, each judged
  over 30 s. Eyes closed -> break/check-in card, movement -> re-engagement flashcard.
  Blink rate and lost contact are logged but trigger no card.
* **Learner behaviour** (`eeg_learning/behaviour.py`): idle -> check-in; slow and wrong ->
  simplified explanation; two misses on a concept -> flashcard; fast and correct twice ->
  harder quiz. Cut-offs are relative to the learner's own session. Not tuned on any data
  (no recording has behaviour); these are design values.
* **Slow-trend detector** (`TREND_DETECTION`, off by default): slope of log TAR against the
  learner's first minute. Logged only; it triggers nothing.

Thresholds were chosen on the TUNING files only, by a rule committed before the search
(`eeg_learning/tune_cues.py`), frozen on 4 Dec 2026 and run **once** on HOLD-OUT
(`outputs/cues/`, `outputs/figures/fig5_lapse_rates.png`). Share of epochs per lapse cause:

| Set | Recording | Eyes closed | Movement | Blink rate | No lapse |
|---|---|---|---|---|---|
| TUNING | eyes_closed | 19.4 % | 9.7 % | 0 | 71.0 % |
| TUNING | eyes_open | 0 | 0 | 6.7 % | 93.3 % |
| TUNING | reading_task | 0 | 0 | 17.6 % | 82.4 % |
| TUNING | retrieval_task | 2.9 % | 0 | 0 | 97.1 % |
| HOLD-OUT | eyes_closed2 | **78.1 %** | 0 | 12.5 % | 9.4 % |
| HOLD-OUT | eyes_open2, reading_task2, retrieval_task2 | 0 | 0 | 0 | 100 % |
| HOLD-OUT | easy_learning | 0 | 0 | **50.7 %** | 49.3 % |
| HOLD-OUT | difficult_learning, disengagement | 0 | 0 | 0 | 100 % |

* **Eyes closed** is the one cue that works here: 78 % of the hold-out eyes-closed recording
  and no false alarm on any hold-out eyes-open or task recording. On the TUNING eyes-closed
  recording it caught only 19 % (with the most sensitive grid value), so this rests on one
  hold-out recording and needs the validation blocks.
* **Blink rate** could not meet the 5 % false-alarm budget on TUNING even at the largest
  factor (reading_task 17.6 %), and on hold-out flagged half of easy_learning. It is logged,
  never used for cards.
* **Movement** was never flagged on hold-out; no recording is labelled as movement, so its
  sensitivity is untested (its 9.7 % on the TUNING eyes-closed file is unexplained).
* **Lost contact**: 0 everywhere; the files have no poor-contact data.
* **Trend**: no flag on any hold-out recording at 0.5 SD/min (the smallest grid value; the
  TUNING files gave a slope for only 25 epochs, so the value is barely tuned). The longest
  recording is 5 min: a slow drift over a 15-minute reading cannot be seen in these data,
  and looped recordings are never used for a trend claim.
* **eSense** (NeuroSky attention/meditation): now captured and stored live; none of the 12
  recordings contains it, so no comparison was possible.

## What the EEG can and cannot detect in this system

| Can (on this data) | Cannot (on this data) |
|---|---|
| Eyes closed for most of 30 s (alpha up at Fp1): 78 % of the hold-out eyes-closed recording, 0 false alarms on hold-out tasks | Workload: OVERLOAD vs OPTIMAL does not separate easy from difficult learning |
| Blinks as events (each counted), and a poor-contact signal from the headset | Disengagement: DISENGAGED never appears on any real task recording in a single pass |
| That a stretch of signal is contaminated (movement / muscle) and should not be trusted | A blink *rate* that means anything: normal reading blink rates vary too much (budget failed on TUNING) |
| | Slow drifts over a reading: the recordings are too short to test |
| | Anything about learning: no participant study was run |

In short: the single frontal electrode reliably tells **eyes closed vs open** and **clean vs
contaminated signal**; it does not, on these recordings, tell **how hard someone is
thinking**. That is why the Adaptive condition now leans on behaviour as well, with EEG as
a modifier (a lapse card pre-empts a behaviour card, and poor contact holds back only
EEG-based cards).

## What we can and cannot say

- We **can** say the pipeline runs end to end on real recordings, rejects most blink
  contamination, no longer ties OVERLOAD to signal size, and does not call eyes-closed rest
  OPTIMAL when the baseline comes from the same sitting.
- We **cannot** say the system detects overload or disengagement. On these recordings it
  does not separate them, and easy learning vs difficult learning is a single recording each.
- If the validation recordings confirm this, the prepared two-state mode
  (`TWO_STATE_MODE`: OPTIMAL vs NOT_OPTIMAL) is the honest fallback. The team decides this,
  and it is not switched on.

## Limitations

- **Single frontal electrode**, consumer headset: theta/alpha measures at one site, with eye
  and muscle artefacts close to the sensor.
- **12 short recordings of unknown provenance**: one sitting per label, an unknown number of
  people, labels not verified. Every hold-out comparison is a single recording
  against another single recording, so no result here generalises.
- **No validation recordings yet** (protocol: [VALIDATION_PROTOCOL.md](VALIDATION_PROTOCOL.md)).
  The tuned values are provisional until those recordings confirm or replace them.
- The rules were tuned and checked on the same kind of short, unverified data; the hold-out
  set was small and was looked at (as a whole set) before the split.
- The hybrid lapse thresholds rest on 4 TUNING files and are judged on 7 HOLD-OUT files, one
  per label; the behaviour rules are untuned design values; nothing in the hybrid layer has
  been tried with the headset or a real learner (validation blocks: VALIDATION_PROTOCOL.md).
- No study data, by decision: nothing about learning outcomes, the adaptive vs random vs
  control comparison on learning, or retention. The simulation compares only what each
  condition *shows*. A sample-size estimate is in `tools/power.py` (for a medium
  effect, about 30 participants; for a small effect, 168 or more).
