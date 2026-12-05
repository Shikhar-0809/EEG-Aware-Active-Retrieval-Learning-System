# EEG-Aware Active Retrieval Learning System

**Capstone Project CPG 2026-283 · Computer Science and Engineering Department, TIET Patiala**

A learner reads a passage while wearing a NeuroSky MindWave Mobile 2 EEG headset. The system estimates their cognitive state (OPTIMAL, OVERLOAD, DISENGAGED or BREAK) from the raw 512 Hz signal. At a suitable moment it shows a card written by a language model: a retrieval question, a simpler explanation, a flashcard or a pause. A built-in study design compares three conditions: Adaptive (cards triggered by the EEG), Random (the same cards at times copied from an Adaptive session) and Control (no cards). It measures immediate and 48-hour retention.

## Project scope

This is a **feasibility prototype evaluated on development data**. No participant study was run, because of the time available and the instability of the headset's Bluetooth link. The evaluation consists of:

- the signal pipeline run on the team's EEG recordings, split into tuning and hold-out sets;
- a simulated comparison of Adaptive, Random and Control on those recordings, with a scripted learner;
- live measurements of LLM latency and card quality;
- an automated test suite (203 tests, 89% line coverage).

Nothing here measures learning. The study protocol, the retention quiz and the statistical analysis are implemented and tested but have not been run.

More detail is in `docs/PROJECT_OVERVIEW.md` (problem, design, results) and `docs/STATUS_AND_NEXT_STEPS.md`.

## Key results

- **Artefact correction works.** Eye blinks at the frontal electrode inflated the theta/alpha ratio. After segment masking and a 1–4 Hz correction, the correlation between signal amplitude and the ratio fell from 0.46 to −0.15 on hold-out data.
- **The workload states did not separate the task conditions** on the hold-out recordings, and DISENGAGED was never confirmed in a task recording.
- **Eyes-closed detection worked** on the one hold-out eyes-closed recording (78%), with no false alarms on the hold-out tasks.
- **LLM cards arrive fast:** the median time per card was 1.3–1.8 s over 216 live calls, and pre-written cards cover failures.

## Architecture

```
MindWave Mobile 2 --Bluetooth--> bridge --> producer process --> SQLite (WAL) <-- Flask app --> browser
                                           (filter, features,                    (intervention engine,
                                            classifier, lapses)                   LLM calls, reports)
```

The producer and the consumer are separate processes. Their only connection is the SQLite database in write-ahead-logging mode. This keeps acquisition independent of network-bound LLM calls, and every session is logged durably.

## Quick start (no headset needed)

Requirements: Windows with **Python 3.12** (the exact package versions are pinned in `requirements.txt`).

1. Double-click `setup.bat` once to install the packages.
2. Double-click `run_app.bat`. This starts the app and opens http://127.0.0.1:5000.
3. Open the **Demo** tab. The EEG source is preset to "SYNTHETIC: all four states". Choose speed 1, then click **Start demo**.
4. The researcher panel on the right shows the signal, the states, the attention cues and every card. Unlock it with the researcher PIN (see below). **Learner only** (or Ctrl+Shift+L) hides the panel.

The demo calibrates for about 4½ minutes by replaying real recorded EEG. It then plays a 7-minute synthetic recording that moves through every state, so every card type appears. Press **Stop** to see the workload form, the quiz and the session report.

> The synthetic recordings are generated signals for demonstration. They are not real brain data and are never used for any result.

To install manually instead of using `setup.bat`:

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

(`requirements-dev.txt` adds coverage, which the tests use.)

## Configuration

Create a file named `.env` in the project folder. Git ignores it; never commit or share it.

```
EEG_RESEARCHER_PIN=at-least-6-characters
GEMINI_API_KEY=your-key
```

- **Researcher PIN:** this protects the visit plan, `/monitor` and the session reports. Without it, the app generates a random PIN at each start and prints it in the console. After 5 wrong PINs, every PIN check is refused for 5 minutes. The PIN is never stored in the browser.
- **Gemini key** (free from Google AI Studio): this is optional. Without it, the app uses the pre-written backup cards and everything else still works. The console lists only the names it loaded from `.env`, never their values.

## Using the headset

1. Use a fresh AAA battery (a solid red light means the battery is low). Put the headset on with the sensor above the left eyebrow and the clip on the left earlobe. Close OpenViBE.
2. Check the link: `python -m eeg_learning.diagnose` should show about 500 samples/s.
3. Start the bridge in its own window and leave it running: `python -m eeg_learning.bridge`.
4. Start the app and choose the source **Headset via bridge**.

## Testing

```
pip install -r requirements-dev.txt
python -m unittest discover tests
```

This runs 203 tests in under a minute. It needs no headset, API key or network. The JavaScript tests need `node`.

Suggested manual checks:

| Run | Source | What to check |
|---|---|---|
| Synthetic demo | SYNTHETIC: all four states | States in order: OPTIMAL, OVERLOAD, BREAK, OPTIMAL, DISENGAGED (with an eyes-closed cue), OPTIMAL. Every card appears in the card log with its trigger source. Two wrong quiz answers in a row bring an explanation. |
| Real replay | REAL: reading task / difficult learning | Calibration, then mostly OPTIMAL and UNKNOWN, with few or no cards (the recordings are 1.5–5 minutes long). |
| Live headset | Headset via bridge | About 512 samples/s with contact 0. Closing your eyes for about 30 s gives an eyes-closed cue. Switching the headset off pauses the session, and the dropout is counted. |

To see cards quickly, start the app with `python -m eeg_learning.app --fast-timing 10`. This is for testing only: cards can then appear every 10 s instead of every 2 minutes.

## Hybrid layer: attention lapses and learner behaviour

Because the workload states did not separate the tasks, the Adaptive condition also reacts to the following:

| Source | Rule | Card |
|---|---|---|
| EEG lapse | eyes closed for most of 30 s | break / check-in |
| EEG lapse | most 1-s segments lost to movement over 30 s | re-engagement flashcard |
| EEG lapse | blink rate far above the reading baseline | none (logged only) |
| Behaviour | no interaction for 3× the learner's usual gap (at least 2 min) | check-in |
| Behaviour | a quiz answer that is slower than the learner's median and wrong | simplified explanation |
| Behaviour | two misses on a concept | flashcard on that concept |
| Behaviour | two quiz answers in a row that are fast and correct | harder (transfer) quiz |

When several triggers are due at once, they take precedence in this order: EEG state, then EEG lapse, then behaviour, then the 4-minute quiz timer. Poor electrode contact holds back only the EEG-based cards. The 2-minute gap between cards and the cap of 6 cards apply to every source. Every card records its trigger source.

## Connection dropouts

A gap of more than 1 s pauses the session: the reading timer stops and no cards are shown. The producer reconnects with back-off. Gaps of up to 3 s keep the 30-second state window; longer gaps reset it. Every dropout is logged and appears in the session report.

## Evaluation without participants

| Command | Output |
|---|---|
| `python -m eeg_learning.offline --set tuning\|holdout` | Pipeline results on the recorded files (`outputs/offline/`, `outputs/holdout/`) |
| `python -m eeg_learning.tune_cues [--evaluate tuning\|holdout]` | Lapse-threshold search on the tuning set, or evaluation of the frozen values |
| `python tools/simulate.py --seed 0` | Adaptive, Random and Control simulated on every task recording (`outputs/simulation/`) |
| `python tools/llm_eval.py --env-file .env` | Live LLM latency and quality (`outputs/llm_eval/`; needs a Gemini key) |
| `python tools/figures.py` | Report figures, each with its data CSV (`outputs/figures/`) |
| `python tools/power.py` | Number of participants needed for a future study |

## Running a study (implemented, not run in this project)

1. Get signed consent (`docs/CONSENT_FORM.md`) and fit the headset.
2. In **Setup**, choose **Study visit**, enter a participant ID (P01, P02, …) and click **Show plan**. The order of conditions and readings is assigned automatically and balanced in blocks of 6.
3. Part 1 begins with a 4-minute calibration; parts 2 and 3 reuse it. Each part is 15 minutes of reading followed by NASA-TLX and a quiz. The participant never sees their condition or their state.
4. Forty-eight hours later, open the retention quiz from Setup.
5. Analysis:
   - Blind marking: run `python -m eeg_learning.marking export`, mark the answers with `docs/MARKING_RUBRIC.md`, then run `python -m eeg_learning.marking import marked.csv --marker M1`.
   - Statistics: run `python -m eeg_learning.analysis`.

A short validation protocol on known-state tasks is in `docs/VALIDATION_PROTOCOL.md` (run it with `python -m eeg_learning.validate --blocks`). A two-state mode (`TWO_STATE_MODE` in `config.py`) merges OVERLOAD and DISENGAGED into NOT_OPTIMAL. It is switched off.

## Code layout

```
eeg_learning/
  config.py         every setting, with the reason for each value
  acquisition.py    headset sources (serial port, bridge socket, OpenViBE replay)
  bridge.py         holds one headset connection for a whole visit
  processing.py     band-pass and notch filtering, artefact masking, Welch PSD, band ratios
  classifier.py     baseline calibration and rule-based states over a 30-s window
  attention.py      attention-lapse detector
  behaviour.py      behaviour-driven card rules
  producer.py       the EEG process
  db.py             SQLite (WAL): session log and the channel between the processes
  interventions.py  intervention engine, LLM prompts, JSON schemas, fallbacks
  learning.py       readings, concept graph, review scheduling, answer scoring
  protocol.py       balanced assignment of conditions and readings
  app.py, static/   web app: main page, /retention, /monitor, /dashboard
  reporting.py      session report
  analysis.py, marking.py, offline.py, validate.py, tune_cues.py, synth.py, diagnose.py
data/materials/     three readings with concepts, quizzes and backup cards
data/recordings/    the team's OpenViBE recordings (tuning / hold-out split)
data/synthetic/     generated demo signals (not real brain data)
outputs/            committed evaluation outputs
tests/              unit and integration tests (tests/js: front-end tests)
tools/              simulation, figures, LLM evaluation, power analysis
docs/               overview, validation protocol, consent form, marking rubric
```

## Privacy

All EEG and session data stay on the laptop, in `data/sessions.db`. The LLM receives only text:
- the section that teaches the target concept and the section before it;
- the concept label, and a prerequisite only if the learner has missed it;
- the concepts covered so far, a difficulty level and the task;
- a list of questions not to reuse.

No EEG data, state label or participant identity is ever sent. Participants are stored under pseudonyms.

## Team

Mridul Batra · Anmol Kaushal · Shikhar Kumar Sanjay · Gazal
Mentor: Dr. Rajkumar Tekchandani, Associate Professor, CSED, TIET
