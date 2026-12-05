# EEG-Aware Active Retrieval Learning System - Project Overview

**CPG 283, Thapar Institute of Engineering and Technology**
Mentor: Dr. Rajkumar Tekchandani
Team: Mridul Batra (102317082), Anmol Kaushal (102203703), Shikhar Kumar Sanjay (102317017), Gazal (102317232)

---

> **Scope (decided 5 Dec 2026): feasibility prototype, evaluated on development data.**
> No participant study will be run (time, and Bluetooth instability of the headset). The
> evidence is: the pipeline on the team's recordings (tuning / hold-out), a **simulated
> evaluation** of Adaptive / Random / Control on those recordings with a scripted learner,
> live **LLM latency and card-quality** measurements, and optional **short pilot
> validation blocks on team members**. Nothing here measures learning. The study protocol,
> retention quiz and statistics remain in the code, built and tested but not run.

## 1. Problem

* Learners are poor judges of their own understanding. Re-reading feels productive but
  builds little memory; **retrieval practice** (recalling without looking) builds durable
  memory but feels harder, so students avoid it.
* An **overloaded** learner and a **disengaged** learner look the same from outside (both
  staring at a page), but need opposite help: simplification versus re-activation.
* Adaptive learning tools react to behaviour (clicks, errors, time on page), which lags
  behind the cognitive event. EEG-based AI tutors such as MIT's NeuroChat (2025) changed
  *what the student receives* and raised engagement, but did not improve learning.

## 2. What the system does

A learner reads a passage while wearing a single-channel NeuroSky MindWave Mobile 2
(forehead electrode, Fp1). The system estimates their cognitive state from the EEG and, at
the right moment, makes them **do** something:

| State | Detected when (relative to the learner's own baseline) | Intervention (written by Gemini from the paragraph being read) |
|---|---|---|
| OPTIMAL | theta/alpha and theta/beta within the normal range | **Retrieval question**: apply / analyse level, typed answer, auto-marked |
| OVERLOAD | theta/alpha ratio above mean + 1 SD | **Simplified explanation**: one worked example, no new terms |
| DISENGAGED | engagement index beta/(alpha+theta) below mean - 0.5 SD | **Flashcard**: easy active recall to re-engage |
| BREAK | OVERLOAD or DISENGAGED sustained for 2 minutes | **Pause card**: one idea to hold, rest without new input |

**Hybrid layer (Dec 2026).** On the recordings these workload states did not separate the
tasks, so the Adaptive condition now also reacts to attention lapses the electrode does see
(eyes closed -> check-in/break, movement -> flashcard) and to the learner's behaviour (idle,
slow and wrong, repeated misses, fast and correct), with EEG as a modifier. See
[RESULTS_DRAFT.md](RESULTS_DRAFT.md), "What the EEG can and cannot detect in this system".

**Novelty:** the closed loop. Physiological state directly triggers LLM-generated
*retrieval practice* in real time, evaluated by **48-hour delayed retention**, not just
immediate recall. Neither the EEG nor the LLM part is claimed as new on its own.

## 3. Architecture

```
 MindWave Mobile 2 --Bluetooth--> headset bridge (holds the one connection)
                                        | raw EEG, 512 samples/s
                                        v
 PRODUCER PROCESS  (eeg_learning/producer.py)
   4 s epochs every 2 s -> 0.5-40 Hz band-pass + 50 Hz notch -> artifact rejection
   -> Welch PSD -> theta / alpha / beta power -> ratios TAR, TBR, ABR, engagement index
   -> compare with personal baseline -> state decided over the last 30 s
                                        |
                                        v
 SQLite database (WAL mode) - session log AND the channel between the two processes
                                        |
                                        v
 CONSUMER / WEB APP  (eeg_learning/app.py, Flask + HTML/JS)
   intervention engine (rate limits, condition logic) -> Gemini API (background thread)
   participant screen: reading, cards, NASA-TLX, quizzes
   researcher screen (/monitor): live state, signal quality, events, session reports
```

* **Two processes** so the 512 Hz acquisition loop is never blocked by a 2-8 s AI call.
* **Rule-based classifier, not machine learning**: there is no labelled ground truth for
  "overloaded at second 340"; rules against a personal baseline need no labels and every
  decision is explainable.
* **Personal calibration** (4 min: 2 min eyes closed, 2 min easy reading) gives each
  learner's mean and SD for every feature.
* **Stable states**: measured every 2 s, but a state is confirmed only when it holds for
  60 % of the clean epochs in the last 30 s, and lasts at least 30 s.
* **Rate limits**: at least 2 minutes of reading between cards, at most 6 cards per
  15-minute reading.
* **Privacy**: EEG and all data stay on the laptop. The AI receives only the reading text,
  a concept label and the task; never EEG, the detected state, or a participant ID.
  Participants are stored by pseudonym (P01, P02, ...).

## 4. Experiment design (built into the app; not run - see Scope)

The study below is fully built and tested but **will not be run** in this project. It is
kept so the prototype can be evaluated with participants later. In its place: the
simulated evaluation and LLM measurements in section 5b.

* **Within-subjects, three conditions**, one 15-minute reading each:
  * **Adaptive**: cards triggered by the EEG state (the system under test);
  * **Random**: the same card types at random times (isolates the value of the EEG timing);
  * **Control**: reading only.
* **Counterbalancing**: participant number maps to a Graeco-Latin square, so every block of
  6 participants is balanced on condition x position, reading x position and
  condition x reading. Recruit in multiples of 6.
* **Materials**: three matched readings (hashing, shortest paths, amortised analysis):
  about 1,160 words, 6 sections, 7 concepts, immediate and retention questions that test transfer (not copied sentences) and never appear as practice cards,
  plus pre-written backup items for every concept.
* **Measures**: immediate quiz, **48-hour retention quiz (primary)**, raw NASA-TLX,
  intervention counts and accuracy, classifier stability.
* **Marking**: quiz answers are auto-scored, and can be exported anonymised and shuffled
  for blind human marking with a rubric (docs/MARKING_RUBRIC.md); human marks replace the
  automatic score in the analysis.
* **Analysis** (`python -m eeg_learning.analysis`): repeated-measures ANOVA
  (Greenhouse-Geisser), Friedman test, Holm-corrected Wilcoxon pairwise tests, effect sizes.
* **Expected**: adaptive > random > control on 48-hour retention. Adaptive ≈ random
  would mean the EEG timing adds nothing, which would also be reported.

## 5. Results so far (team recordings, OpenViBE) - read with care

Twelve recordings (eyes closed / eyes open baselines and five task types) were run through
the same pipeline the live system uses (`python -m eeg_learning.offline`, figures and
tables in `outputs/offline/`). These are a handful of short recordings from the team, so
they show the pipeline works; they **do not** validate the states.

* **Raw 512 Hz EEG is available** from the headset. Live link measured at 500 samples/s.
* **Artifact handling (Dec 2026)**: PSDs are averaged over 1-second segments that exclude
  blinks / slow eye movements and the filter edges. The often-quoted "correlation between
  amplitude and TAR fell to 0.27" was measured on **whole epochs**, which still contain the
  blinks that were cut out of the spectrum. On the analysed (kept) segments, raw TAR still
  follows amplitude (Spearman 0.43 over all recordings). With TAR corrected for 1-4 Hz power
  (`TAR_DELTA_REGRESSION`, on since 4 Dec 2026) it is -0.19, and OVERLOAD candidates are
  flat across amplitude quartiles (docs/CHANGES_V3_FIXES.md).
* **An earlier result was an artifact**: the earliest version confirmed OVERLOAD in 54 % of
  the "difficult learning" recording, mostly from eye blinks raising low-frequency power.
* **These 12 recordings are development data, not test data.** On 4 Dec 2026 a few
  parameters were tuned on 4 of them (TUNING set, docs/TUNING_SPLIT.md), frozen, and then
  evaluated once on the other 7 (HOLD-OUT): blink threshold 60 -> 40 uV and the 1-4 Hz
  correction. On hold-out, eyes closed is never OPTIMAL and OVERLOAD does not follow
  amplitude, but one reading recording changes state 1.1 times a minute. Their origin
  is unknown; the validation recordings must confirm every value.
* **Eyes closed vs "focused"**: OPTIMAL needs alpha/beta below mean + 1 SD. With a baseline
  from the same sitting, eyes-closed rest is never OPTIMAL. Against another sitting's
  baseline it was 70 % OPTIMAL, so the personal baseline is essential.
* **Stability**: 0.2-1.1 state changes per minute with the 30 s window. The classifier now
  starts UNKNOWN (no assumed OPTIMAL). The earlier "0-0.4 per minute" was measured while it
  almost never left its assumed OPTIMAL.
* **DISENGAGED is not validated**: the "disengagement" recording is not distinguishable
  from the "difficult" one on TAR, TBR, ABR or the engagement index (hold-out Mann-Whitney
  p = 0.12-0.98), and DISENGAGED is never confirmed in a task recording. A two-state mode
  (OPTIMAL vs NOT_OPTIMAL) is ready behind `TWO_STATE_MODE`.
  It is a core part of the design and stays (team decision, 3 Dec 2026); the validation
  recordings below measure how reliably it is detected.

**Next evidence needed** - validation recordings (docs/VALIDATION_PROTOCOL.md): 3-5 people
do eyes-closed rest, easy reading, a 2-back task and a boring vigilance task, 5 minutes
each, in the app's *Validation recording* mode. `python -m eeg_learning.validate` then
reports, per person, how often the rules give the expected state, with thresholds fitted
leave-one-person-out (always tested on a person not used to fit them).

## 5b. Evaluation without participants (Dec 2026)

* **Simulated evaluation** (`tools/simulate.py`, `outputs/simulation/`): the real producer
  and decision loop on all 7 real task recordings, with a scripted learner, under Adaptive,
  Random (yoked) and Control. On the recordings' own lengths (1.5-5 min) the 2-minute card
  gap and 4-minute quiz timer allow at most one card (0.71 per run: 0.43 EEG state, 0.14 EEG
  lapse, 0.14 timer). Looped to 15 min as a timing test only (repeated EEG, possible seam
  artefacts): 5.3 cards per run (3.6 EEG state, 0.4 lapse, 0.3 behaviour, 1.0 timer).
  Random gets the same number and types at the same times, by construction. This checks the
  intervention logic; it says nothing about learning.
* **Hybrid attention-lapse detector** (`outputs/cues/`): thresholds set on TUNING, checked
  once on HOLD-OUT: eyes closed in 78 % of the hold-out eyes-closed recording, no false
  eyes-closed or movement alarm on any hold-out task; blink rate unusable (logged only).
* **LLM evaluation** (`tools/llm_eval.py`, `outputs/llm_eval/`): live Gemini calls for every
  card type on every section, with latency, failure rate and automatic quality checks; see
  [RESULTS_DRAFT.md](RESULTS_DRAFT.md).
* **Report figures** (`tools/figures.py`, `outputs/figures/`).
* **Researcher dashboard** (`/dashboard`) for live and replayed sessions.

## 6. Changes from the mid-semester report, and why

| Mid-sem design | Now | Reason |
|---|---|---|
| Streamlit dashboard | Flask web app + HTML/JS, separate researcher screen | Streamlit's rerun model could not run a background polling loop or a modal intervention view cleanly |
| ThinkGear Connector socket | Direct Bluetooth COM port, plus a "bridge" that holds one connection per visit | The headset refuses new connections after one is closed |
| Claude API | Gemini API (Claude still supported, one setting) | Free tier; same prompts, JSON schemas and checks |
| Per-epoch hysteresis | 30-second majority window (hysteresis kept as an option, with a working exit gate) | States flickered every few seconds on real data |
| DISENGAGED via TBR and ABR | Engagement index beta/(alpha+theta) | The old rule fired on 1 of ~370 clean epochs and shared theta with OVERLOAD |
| Blink-based fatigue | Removed; BREAK = sustained overload/disengagement | Blinks cannot be told apart from other artifacts on one dry electrode |
| SM-2 spaced repetition | "Box-prioritised review" (Leitner boxes within a session; not true spaced repetition) | Day-scale intervals cannot be evaluated in a 2-hour + 48-hour study |
| Cards only on state changes | State-triggered cards plus a retrieval question every 4 min while focused (own timer) | Retrieval practice should not depend on a state that may be rare |
| Random condition at random times | Random condition copies the number and kinds of cards of an earlier adaptive part (yoked), seeded | Otherwise adaptive vs random also differs in how many cards people got |
| Fixed 0.5-40 Hz band-pass | Band-pass + 50 Hz notch | Indian mains is 50 Hz; the 40 Hz low-pass alone left ~30 % of it |

## 7. Status

* **Done and tested** (103 automated tests, 81 % line coverage of the
  `eeg_learning` package (tests excluded); full simulated visits from
  setup to statistics): acquisition, processing, classifier, AI interventions with
  fallbacks, study protocol, quizzes, retention quiz, researcher monitor, blind human
  marking, analysis (Friedman, Holm-Wilcoxon, repeated-measures ANOVA), validation mode.
* **Added Dec 2026**: dropout handling (reconnect with back-off, PAUSED state, dropout
  statistics), short-block pilot validation, simulated evaluation, report figures,
  researcher dashboard, live LLM evaluation (150 tests in total).
* **Added 4 Dec 2026 (hybrid layer)**: attention-lapse cues and cards, eSense capture,
  behaviour-driven cards, trend detector (off), lapse validation blocks, trigger-source
  reporting in simulation, figures and dashboard (185 tests; log: [HYBRID_LOG.md](HYBRID_LOG.md)).
* **Not done**: participant study and its ethics sign-off (out of scope, see Scope);
  pilot validation blocks on team members (needs the headset; now including frequent
  blinking and fidgeting); a full 15-20 minute live session with the headset through the
  bridge; a check that the headset actually sends eSense values over the COM port.
* Every item of the team's Dec 2026 fix list: [FIX_LIST_STATUS.md](FIX_LIST_STATUS.md).
* Details: [STATUS_AND_NEXT_STEPS.md](STATUS_AND_NEXT_STEPS.md).

A note on the code: comments marked "§" refer to sections of the team's internal design
document.
