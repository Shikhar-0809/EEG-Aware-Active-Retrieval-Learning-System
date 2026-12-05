# Demo notes (feasibility prototype)

**What to show, in order (about 15 minutes).** Scope: a feasibility prototype evaluated on
development data; no participant study (README, "Scope").

1. **Live demo, no headset**: `run_app.bat` > Demo tab (source preset to "SYNTHETIC: all four
   states"), speed 1, Start demo. Calibration replays real recorded EEG (~4½ min; use speed 10 to skip).
   Then every card type appears. Say clearly: the synthetic signal is **not brain data**.
2. **Researcher panel** on the right of the same page (unlock with the PIN; Ctrl+Shift+L hides
   it). For a bigger view or a replay: http://127.0.0.1:5000/dashboard.
   Raw signal, band powers, TAR against the OVERLOAD line, attention cues (lapse cause,
   eyes-closed index, blink rate, eSense), state timeline with card markers by trigger
   source (E state, L lapse, B behaviour, T timer, R random).
   Switch to **Replay** at 50x to show a whole stored session in seconds.
3. **Dropout**: with the headset, switch it off for a few seconds: the participant screen
   shows "Paused", the reading timer stops, no card appears; it resumes on reconnect and the
   session report lists the dropout.
4. **Results figures** (`outputs/figures/`): eyes-closed rest is never OPTIMAL (fig 1, 4);
   the 1-4 Hz correction removes the amplitude-TAR link, ρ 0.46 → −0.15 (fig 2); the
   "disengagement" and "difficult" recordings do not separate (fig 3).
5. **Simulation** (`outputs/simulation/summary.md`, fig 6): at the recordings' real length
   Adaptive shows 0.71 cards per run (0.43 EEG state, 0.14 eyes-closed lapse, 0.14 timer).
   Looped to 15 minutes (a timing test, not evidence): 5.3 per run. Random is yoked; Control none.
6. **Hybrid layer** (fig 5): with a headset, close your eyes for ~30 s: the dashboard's lapse
   strip turns "eyes_closed" and (Adaptive) a check-in card follows if no card was shown in
   the last 2 minutes. Say what the EEG can and cannot detect (RESULTS_DRAFT.md): eyes closed
   yes (78 % on the hold-out eyes-closed recording), workload no. Answer two quizzes quickly
   and correctly to get a "harder" quiz; get one concept wrong twice to get a flashcard.

## AI card latency (live Gemini, 216 calls, `outputs/llm_eval/summary.md`)

| Card | Median total | 95th percentile | Failed |
|---|---|---|---|
| quiz | 1.8 s | 2.3 s | 4 % |
| flashcard | 1.3 s | 2.6 s | 4 % |
| explanation | 1.8 s | 2.4 s | 2 % |
| break | 1.3 s | 2.0 s | 4 % |

First byte arrives after about 1.1 s. Failures (3 % overall) were all 10 s timeouts. On a
timeout the pre-written card is shown and the participant only sees a 10 s wait.

**If the network or the free tier fails during the demo**, the app shows pre-written cards
and everything else works. For a demo that cannot wait on the network, set
`USE_PREGENERATED_CACHE = True` in `eeg_learning/config.py`: the cards cached by
`python -m eeg_learning.pregenerate --material <id>` (80 committed) are served at once.
Say so if you do: those cards are targeted but not generated in real time.

## Questions to expect

- *Does it detect overload?* Not shown: on our recordings OVERLOAD and DISENGAGED do not
  separate (RESULTS_DRAFT.md). What works: the pipeline, artifact handling, and the
  eyes-closed sanity check, with a baseline from the same sitting.
- *So what is the EEG for, if behaviour drives cards?* It detects what one forehead
  electrode can: eyes closed (a lapse) and contaminated signal. A lapse card pre-empts a
  behaviour card; poor contact holds EEG cards back. The behaviour rules are untuned design
  values; the lapse thresholds were set on TUNING and checked once on HOLD-OUT.
- *Does it help learning?* Not measured; no participant study. The study is built and
  tested (counterbalancing, retention quiz, statistics) but not run.

## How to test (for Mridul)

Same as in the README.

**Set up once** (Windows, Python 3.12), in the project folder:

```
uv venv --python 3.12                    # or: py -3.12 -m venv .venv
.venv\Scripts\activate
uv pip install -r requirements-dev.txt   # or: pip install -r requirements-dev.txt
python -m unittest discover tests        # 203 tests, under a minute (the JS tests need node)
```

Create a file named `.env` in the project folder (it is git-ignored; never commit or share it):

```
EEG_RESEARCHER_PIN=choose-at-least-6-characters
GEMINI_API_KEY=your-key        # optional: without it the pre-written cards are used
```

**Run the app:** `python -m eeg_learning.app` (or `run_app.bat`), then open
http://127.0.0.1:5000. The console lists the names it loaded from `.env`, never the values.
Everything is on that one page: the top bar, the learner view (left) and the researcher panel
(right; unlock it with the PIN). Card gaps are real time (2 minutes), so for a quick look start
the app with `python -m eeg_learning.app --fast-timing 10` (cards up to every 10 s; testing only).

**Run 1: synthetic all-states demo.** Demo tab; the source is preset to
"SYNTHETIC: all four states". Speed 1 (about 4½ min calibration on real recorded EEG, then about
8½ min); start the app with `--fast-timing 10` to see many cards. Start demo. Check:
- top bar: status goes calibrating -> running, elapsed time counts, the signal bar is green;
- states, in minutes after calibration (researcher panel, PIN): OPTIMAL from ~0:30, OVERLOAD ~1:40,
  BREAK ~3:40, OPTIMAL ~4:40, DISENGAGED ~5:40 (with an eyes-closed lapse cue), OPTIMAL ~7:00;
- the panel shows "Cards / cap" (12 in a demo; a study visit keeps 6);
- type two quiz answers wrong in a row: the next card is an explanation with trigger source
  `behaviour:wrong_streak` (two wrong on the same concept: a flashcard, `behaviour:repeated_misses`);
- every card you see (quiz, explanation, flashcard, break) is in the panel's card log with its
  trigger source and result: correct / incorrect / missed (missed = left unanswered until it closed);
- Ctrl+Shift+L or "Learner only" hides the panel completely; turning it off asks for the PIN again;
- when the replay ends ("Recording finished"), press **Finish reading** -> workload form -> quiz ->
  session report, all on the same page. The report shows minutes in OPTIMAL, OVERLOAD, DISENGAGED
  and BREAK, each card's result, and "Concepts to revisit" (incorrect or missed answers).

**Run 2: a REAL recording replay.** Source "REAL: reading task" (or "REAL: difficult learning"),
speed 1 or 2. Check: calibration, then the reading; mostly OPTIMAL / UNKNOWN states and few or no
cards (the real recordings last 1.5-5 min; see docs/RESULTS_DRAFT.md); the attention-cue chart
shows the eyes-closed index and blink rate; no eSense lines (the recordings contain none).

**Run 3: the live headset via the bridge.** Headset on (fresh battery), OpenViBE closed. Run
`python -m eeg_learning.diagnose` (about 500 samples/s), then `python -m eeg_learning.bridge` in
its own window and wait for "Headset connected". Source "Headset via bridge". Check:
- panel: about 512 samples/s, contact 0, the raw signal moves;
- close your eyes for about 30 s: the lapse strip shows eyes_closed and, in Adaptive, a check-in
  (break) card follows if no card was shown in the last 2 minutes;
- eSense attention / meditation lines appear in the attention-cue chart (if they never do, the
  headset does not send eSense over this link: please note it);
- switch the headset off for a few seconds: status "paused", reading time stops, then it resumes;
  the panel counts the dropout.

Optional: `python tools/ui_check.py` repeats Run 1 in a headless browser and saves screenshots
(needs `pip install playwright` and `playwright install chromium`; not a project requirement).
