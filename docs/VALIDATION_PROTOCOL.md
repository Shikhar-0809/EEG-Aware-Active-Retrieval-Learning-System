# Validation recordings: do the EEG rules match tasks with a known state?

**Why:** the state rules (OPTIMAL / OVERLOAD / DISENGAGED) have so far only been checked
on our own few OpenViBE recordings, and the "overload during difficult reading" result
turned out to be eye-blink artifacts. Before the main study we need evidence from
tasks where we *know* what state the person should be in.

**Who:** 3-5 volunteers (team members are fine). About 30 minutes each.
Use IDs **V01, V02, ...** - never the P-codes of the main study.
Get consent first (docs/CONSENT_FORM.md - adapt the "What will I do" section).

## Pilot validation on team members (short blocks) - the recommended route now

The project is now a feasibility prototype and will not run a participant study. The
Bluetooth link also drops too often for 5-minute blocks. So the first evidence comes from
a **pilot on team members** with short blocks:

| Block | Length | Role | Expected |
|---|---|---|---|
| `eyes_open` (look at the cross) | 2.5 min | baseline (reference phase) | - |
| `rest_eyes_closed` | 2.5 min | baseline (eyes closed) and check | **not** OPTIMAL |
| `easy_reading` | 2.5 min | test | OPTIMAL |
| `two_back` | 2.5 min | test | OVERLOAD |
| `frequent_blinking` (look at the cross, blink about once a second) | 2.5 min | lapse-cue test | lapse cause `blink_rate` |
| `fidgeting` (look at the cross, shift, shrug, tap feet; do not touch the headset) | 2.5 min | lapse-cue test | lapse cause `movement` |

The last two blocks (hybrid batch, `config.VALIDATION_LAPSE_BLOCKS`, on by default) check the
attention-lapse cues. The `eyes_open` fixation block is the "relaxed blinking" comparison and the
`rest_eyes_closed` block should give the `eyes_closed` cue. Expected lapse cause per block:
`rest_eyes_closed` -> eyes_closed, `frequent_blinking` -> blink_rate, `fidgeting` -> movement,
all other blocks -> no lapse. With these two blocks the pilot takes about 15 min of recording
per person (six 2.5-min blocks) plus the 2-min calibration.

Vigilance is left out of the pilot: DISENGAGED has not separated on any recording so far.

1. Start the bridge and check the link (`python -m eeg_learning.diagnose`, about 500 samples/s).
2. Open the app, then go to **Validation recording**. Enter ID `V01` and tick **Short blocks**.
   The live calibration is 1 + 1 min, and `eyes_open` always comes first.
3. Each finished block is saved as **its own recording**, in
   `data/validation_blocks/V01/<block>__session<id>_pos<n>.csv` (OpenViBE CSV layout,
   git-ignored). A block hit by a dropout is **not** saved; the screen says so, and the block
   is repeated at the end. If the app has to be restarted, start again with the same ID and
   **Short blocks**: only the blocks that are still missing are offered.
4. Analyse: `python -m eeg_learning.validate --blocks`. This writes
   `outputs/validation/pilot/pilot_blocks.csv` and `pilot_summary.md`. Each person's
   baseline comes from their own eyes-open and eyes-closed blocks. Each block is classified
   on its own. `expected_pct` is the share of clean epochs in the expected state.
   For the lapse cues, each block also gets `lapse_<cause>_pct` (share of its epochs with each
   cause, frozen thresholds from `config.py`), `expected_lapse_pct` (share with the expected
   cause; for "none", the share without any lapse) and `workload_index` (median z of TAR as
   classified, against the person's own baseline).
5. How to read the lapse cues (decided before recording): a cue is **supported** for a person if
   its expected block shows the cause in at least half of its epochs while `eyes_open`,
   `easy_reading` and `two_back` each show it in at most 5 % (the TUNING budget). The thresholds
   were set on 12 development recordings of unknown provenance; if the pilot disagrees, report
   it and re-tune only on the pilot data with the same rule (`eeg_learning/tune_cues.py`).
6. Report it as a **pilot on team members**: a check of the procedure and a first look at
   the rules, not a validation study. The team knows the hypotheses, and with 2.5-minute
   blocks the 30 s decision window gives only about 4 or 5 independent decisions per block.

The full protocol below (5-minute blocks, volunteers, leave-one-person-out thresholds)
still applies if there is time for it later.

## Blocks (5 minutes each)

Order: a balanced Latin square by V number (V01-V04 cover every order position once), so
fatigue does not always fall on the same block.

| Block | What the person does | Expected state |
|---|---|---|
| Eyes closed | Sit still, eyes closed, relax (a tone marks the end) | **not** OPTIMAL (high alpha) |
| Easy reading | Read a very easy story (data/materials/validation_easy_passage.txt) | OPTIMAL |
| 2-back | Letters every 2.5 s; press SPACE when the letter matches the one two back | OVERLOAD |
| Vigilance | Digits every 2 s; press SPACE only on a rare 7 | DISENGAGED |

Task performance (hits, misses, false alarms, reaction time) is saved, so we can show
people actually did the tasks.

## Steps on the day

1. Headset on, switched on, then in a terminal: `python -m eeg_learning.bridge`
   and wait for "Headset connected" (or use the COM port option).
2. Start the app (`run_app.bat`), open http://127.0.0.1:5000.
3. Tab **Validation recording**, enter `V01`, source = headset, **Start validation recording**.
4. The normal 4-minute calibration runs (eyes closed, then easy reading).
5. The four blocks follow. Before each block the screen explains the task; the researcher
   presses **Start block** when the person is ready. Between blocks the person may rest.
6. After block 4 the screen says "Validation recording complete".
7. Keep the room quiet; ask the person to avoid frowning, talking and big movements.
   Note anything unusual (sneezes, phone, headset adjusted) with the time.

Raw EEG of each validation session is also saved to `data/raw/session_<id>.f32`
(float32 µV, 512 Hz) with a timing file, so the analysis can be re-run with a changed
signal chain. This folder is not committed to git and must not be shared.

## Analysis (after all volunteers)

```
python -m eeg_learning.validate
```

Writes to `outputs/validation/`:

* `features_V0x.png` - TAR, TBR, ABR and engagement per block, per person
* `confusion_current_rules.csv`, `agreement_current_rules.csv` - how often the current
  rules in config.py give the expected state, per person
* `held_out_overload.csv`, `held_out_disengaged.csv` - thresholds fitted
  **leave-one-person-out**: fitted on everyone but one person, tested on that person
* `task_performance.csv`, `summary.md`

## How to read the result (decide before looking)

* A rule is **supported** if its held-out balanced accuracy is clearly above 0.5 (chance)
  for most people - as a rough bar, mean >= 0.65 and no person below 0.5.
* DISENGAGED stays in the system (team decision). If it is not well supported, report its
  held-out accuracy as a limitation and future work (e.g. a better boring-task baseline or
  more channels), rather than removing it.
* If OVERLOAD is not supported, the adaptive condition is mostly the timed-quiz schedule;
  frame the project as a feasibility prototype.
* **Limitation:** the baseline comes from the easy-reading part of calibration, so the
  easy-reading block sits near z = 0 almost by design. Its OPTIMAL agreement is partly
  built in; the informative blocks are eyes closed, 2-back and vigilance.
* Only change thresholds in config.py to the value fitted on *all* validation people,
  and never re-tune them on the main-study data.
