# Day log (5 Dec 2026, branch `feasibility-2026-12-05`, from `fixes-v3-2026-12-04` @ 9f0b437)

Scope change from the team: **no participant study** (time, Bluetooth instability). The project is a
feasibility prototype with a development-data evaluation. Start: 131 tests, 87 % source-only coverage.

| Time | Task | Commit | Result / skips / decisions |
|---|---|---|---|
| 09:38 | 1. connection robustness | 76f8461 | Done. Decisions: max buffered gap 3 s (old heartbeat behaviour); PAUSED shown after 1 s of silence; reconnect gives up after 12 attempts (~1.5 min). Random-condition card offsets stay wall-clock (unchanged). Not tested on the real headset. |
| 09:41 | 2. short-block validation | 0eb79b3 | Done. Decisions: 2.5-min blocks, vigilance left out of the pilot (DISENGAGED never separated), eyes_open first because it is the baseline. Not tried with the headset. |
| 09:45 | 3. simulate.py | 5a5e1ff | Done. Decisions: scripted learner parameters fixed in the script; Random yoked to Adaptive on the same recording; both native and looped-to-15-min variants reported (looped is labelled as repeated EEG). Native recordings are too short for most rules (cards in 4 of 7 runs). |
| 09:48 | 4. researcher dashboard | 1cabfbb | Done. Decision: raw tail kept in system_state (one row per session, overwritten) rather than a new table; past sessions replay without raw. Not looked at in a real browser (no browser tool used); JS exercised with a fake canvas only. |
| 09:50 | 5. figures.py | b57cfea | Done. Rendered and inspected all four PNGs. Decision: report figures use a colour-vision-safe palette (validated) instead of the app's red/green state colours; tuning timelines not drawn (only the tuning grid is committed, no per-epoch tuning output). |
| 09:53 | 7a. llm_eval.py harness | bda1e95 | Done (offline tests). Live run next. |
| 09:57 | 6. scope docs | c97bd63 | Done. LLM numbers go in with 7b. |
| 10:26 | 7b. LLM eval results + pregenerate | 38a0445 | Done. Leak flags: 2/12 hand-checked. Pregenerate partial due to free-tier 429/504. |

## Summary

- **Done:** all 7 items (8 commits). Tests 131 -> 150; `eeg_learning` coverage 87 % -> 88 %.
  Fresh clone of `feasibility-2026-12-05` with `uv venv` + `requirements-dev.txt`: 150 tests OK.
- **Live calls:** 216/216 eval calls completed without hitting the quota; the pregenerate run
  right after did hit the free-tier limit (80 cards cached, 4 quiz/flashcard items missing).
- **Not done / not checked:** nothing on the real headset (dropout handling, short blocks);
  the dashboard was not opened in a real browser; 10 of 12 leakage flags not hand-checked.
- **Found:** a Gemini read timeout skips the second model (only API errors fall through);
  13/52 generated quiz keys get partial credit from the app's own scorer.
- **Note:** commit c97bd63 (item 6) also picked up a partial `outputs/llm_eval/calls.csv`
  from the run in progress; 38a0445 replaces it with the complete file.
- Frozen tuning values unchanged; no tuning or hold-out re-run; nothing pushed; the API key
  stays only in the original project's `.env` (not in this repo; outputs grepped for it).
