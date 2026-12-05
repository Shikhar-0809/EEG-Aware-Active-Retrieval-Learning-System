# Status and next steps (3 Dec 2026)

## Done

The software is complete and tested end to end on recorded and simulated EEG:
three study parts per participant, AI interventions from Gemini with pre-written
fallbacks, NASA-TLX, immediate and 48-hour retention quizzes, blind human marking,
statistics, and a validation-recording mode. 103 automated tests pass on Python 3.12
(`python -m unittest discover tests`; 81 % line coverage of `eeg_learning/`). Fixes for
audit v3: [CHANGES_V3_FIXES.md](CHANGES_V3_FIXES.md). Every item of the team's fix list and its
status: [FIX_LIST_STATUS.md](FIX_LIST_STATUS.md).

What remains needs **people and the headset**, not code. In order:

## 1. Decide as a team (before recording anyone)

* **DISENGAGED stays** (decided 3 Dec 2026: it is a core part of the project). The
  validation recordings measure how well it is detected; report that number honestly.
* **Framing:** if the validation does not support the states, present the project as a
  *feasibility prototype* (a working closed loop + honest evaluation), not as proof that
  EEG timing improves learning.
* **Who records:** one person runs the headset and app, one handles consent and notes.

## 2. Ethics and consent

Confirm with the supervisor whether TIET needs ethics-committee approval and fill in the
bracketed fields of docs/CONSENT_FORM.md (it already names Google Gemini and states that EEG
never leaves the laptop).

## 3. Headset: one full live session (15-20 min)

* `python -m eeg_learning.diagnose` should show about 500 samples/s.
* Start `python -m eeg_learning.bridge`, then the app with source "Headset via
  bridge", and run a demo part for 15-20 minutes. On /monitor check: signal mostly
  "clean", poorSignal near 0, the link not dropping, states changing a few times at most.
* Known issues: solid red light = low battery; the headset often refuses a second
  Bluetooth connection, which is why the bridge holds one for the whole visit.

## 4. Validation recordings (3-5 people, ~30 min each)

Follow [VALIDATION_PROTOCOL.md](VALIDATION_PROTOCOL.md): app tab *Validation recording*,
IDs V01, V02, ... Then `python -m eeg_learning.validate` and decide, using the rule written
in that document *before* looking at the results, whether OVERLOAD and DISENGAGED are
supported and whether to change their thresholds.

## 5. Review the three readings

`data/materials/hashing`, `shortest_paths` and `amortised`: correctness review and a check
that the end-of-reading questions are fair. After any edit, run the tests (they check every
model answer still scores full marks and that no test question is used as a practice card).

## 6. Pilot (2-3 people), then the main study - out of scope

Decided 5 Dec 2026: no participant study (time, Bluetooth instability). The project is a
feasibility prototype with a development-data evaluation (README, "Evaluation without
participants"). The steps below are kept for anyone who runs the study later.

* Pilot exactly as in the README. Watch on /monitor: cards per part, BREAK share, quiz
  scores (aim 30-90 %). Adjust in `eeg_learning/config.py` only for practical problems
  (e.g. `MIN_GAP_S`, `BREAK_AFTER_S`), not to make the results look better.
* Pilot data is not study data: move `data/sessions.db` aside before the main study.
* Main study: 18-24 participants (a multiple of 6), one visit plus the 48-hour quiz.
  Over-recruit by about 20 %.
* Marking: `python -m eeg_learning.marking export`, two team members mark blind with
  docs/MARKING_RUBRIC.md, `python -m eeg_learning.marking import ...`.
* Statistics: `python -m eeg_learning.analysis` (results in `outputs/study/`).

## 7. Everyone must be able to explain the rules

Before the final evaluation each member should be able to explain, without notes:
the baseline (4-minute calibration, mean and SD per feature), the three rules
(OVERLOAD: TAR > mean + 1 SD; DISENGAGED: engagement < mean - 0.5 SD; OPTIMAL: TAR and TBR
< mean + 0.5 SD and ABR < mean + 1 SD), the 30-second majority window, BREAK after 2 minutes,
the 2-minute / 6-card limits, why random is yoked, and why the result on "difficult
learning" was withdrawn (blink artifacts).

## Open design question

The March proposal described an AI **chat tutor**; the implemented design uses a fixed
reading with system-initiated cards. A chat panel could be added later without changing
the EEG pipeline, classifier or analysis.

## Team responsibilities (proposal - confirm in the group)

| Member | Responsibility |
|---|---|
| Mridul Batra | Headset, live session, validation recordings |
| Shikhar Kumar Sanjay | Ethics and consent; recruitment |
| Gazal | Review of readings and quizzes; blind marking |
| Anmol Kaushal | Second review of readings; blind marking; presentation |
