# Overnight log (4 Dec 2026, branch `fixes-v3-2026-12-04`)

## Summary

**Done:** all 22 items. Phase A 1-10, Phase B 11-15, Phase C 16-18, and Phase D 19-22.
Each logical change is its own commit with its audit ID, and the suite was green after every commit.
Nothing was pushed. The frozen tuning values, `data/recordings/`, `data/synthetic/` and the
committed tuning/hold-out outputs are unchanged (checked with `git diff 3523e8e..HEAD`).

**Tests:** 103 → 131 (Python) plus 3 node tests run by one of them. **Source-only coverage:**
81 % → 87 %. The fresh clone, with a fresh venv and the pinned requirements, also passed:
131 tests OK and 87 % coverage.

**Skipped:** nothing on the list was skipped. These were not done, as the hard rules required:
- no live LLM call (needs a key);
- no headset run, so the M8/M9 and source tests use fakes only;
- tuning and the hold-out evaluation were not re-run. Item 13 evaluates the frozen config once on the TUNING files.

**Bugs found tonight beyond the list:**
1. Duplicate answers. Two quiz or TLX submits at the same moment could both be saved.
   Fixed in aef95e8 with a conditional insert.
2. Huge ids gave a 500. Fixed in b8deb4c.
3. A regression I introduced in V3-17: a demo session in the Random condition crashed the app
   tick. Found in the review and fixed in 5c33c8c.

**Decisions made on your behalf (conservative choices):**
- **PIN:** read from `.env` or the environment. If unset or shorter than 6 characters, a random
  PIN is printed at start; the app is never left open. After 5 wrong PINs, all PIN checks are
  locked for 5 min. The participant page never stores the PIN.
- **M2:** on-screen epochs count as *rejected*, so they hold the state and the time still runs.
  The analysis leaves them out by default. The session report still shows them.
- **V3-17:** the partner is the latest earlier participant whose Adaptive part used the same
  reading (n − 2). P01 and P02 always get the seeded schedule.
- **N7:** a baseline is reused only from the same participant and within 120 min of its
  session's start. Otherwise the part recalibrates; it is not refused.
- **M7:** the first task epoch is dropped after a reused baseline as well.
- **M10:** the overall deadline is 20 s.
- **Power:** ρ = 0.5; Cohen's conventional effect sizes; N rounded up to blocks of 6.
- **Hashing item:** the answer key was reworded. The question is unchanged.

**What the team must decide or do next:**
1. Set `EEG_RESEARCHER_PIN` (at least 6 characters) in `.env` on the study laptop.
2. Review the reworded hashing retention key (docs/CHANGES_V3_FIXES.md).
3. Recruit in plan order: participant n's Random part copies participant n − 2's Adaptive part.
4. Sample size (tools/power.py): about 30 participants for a medium effect; 168 or more for a small one.
5. Record the validation sessions, then decide the window values, two-state mode and the frozen values.
6. Do one API-key latency run and a hardware pilot. Get ethics approval.
7. Changes that **alter study behaviour** compared with yesterday's branch, so the team should
   know them before the first participant:
   - M2: states hold while a card or break is on screen, and the analysis excludes those epochs;
   - V3-17: the source of the Random schedule;
   - N7: a part recalibrates if more than 120 min have passed;
   - M7;
   - M10: more fallback cards if the LLM is slow;
   - the hashing key changes the scoring of that one item;
   - duplicate submits now get 409.

**Known limits left (from the review):**
- The PIN lockout is global. Someone sending wrong PINs can lock the researcher out for
  5 minutes; this is acceptable for a local laptop app.
- M10: an abandoned LLM call keeps running in its worker until its own timeout. Its reply is
  discarded, and app shutdown may wait for it.
- Existing duplicate quiz or TLX rows in an old database are not cleaned up.
- diagnose.py (24 %), synth.py (57 %) and tune.py (60 %) are still lightly tested.

## Log

Start: commit `3523e8e`, 103 tests, 81 % source-only coverage. Times are local.

| Time | Task | Commit | Result / skips / decisions |
|---|---|---|---|
| 03:04 | 1. V3-18 researcher PIN | 398ba4f | Done. Decisions: PIN from env/.env, random printed PIN if unset (never open); /api/monitor also protected (same leak); header, not query string (keeps it out of logs/history). |
| 03:08 | 2. M2 on-screen epochs | 9ec6628 | Done. Decision: excluded epochs count as rejected (time runs) rather than being skipped, so the BREAK timeout still works; session report (reporting.py) still shows the full timeline. |
| 03:09 | 1b. V3-18 security follow-up | 0506466 | Done (from automated security review). Monitor page still keeps the PIN in sessionStorage for its tab - researcher-only page, accepted. |
| 03:10 | 3. V3-17 fixed yoking partner | 7955a9d | Done. Decision: partner = latest earlier participant with Adaptive on the same reading (n-2); P01/P02 always seeded (logged). Team: recruit in plan order so partners finish first. |
| 03:12 | 4. v2 N7 baseline age/owner | bb04fdc | Done. Decision: limit 120 min from the baseline session's start (a visit is ~1.5 h); refused baselines recalibrate rather than blocking the part. |
| 03:12 | 4b. N7 test precision | daa31eb | Replaced a vague length assertion with the actual calibration file check. |
| 03:13 | 5. M7 drop first task epoch | 92d157b | Done. Decision: also drop it when a baseline is reused (the stream start is the same kind of transition); stored, not deleted. |
| 03:14 | 6. M1 suppression comment | e7747bf | Done (comment only). |
| 03:15 | 7. M10 LLM deadline | 73b286b | Done. Note: the abandoned call keeps running in a daemon-less worker until its own timeout; result ignored. pregenerate.py inherits the 20 s deadline. |
| 03:16 | 8. hashing 128-slot item | 111b5e1 | Done (2nd attempt: first wording failed the key-scores-1.0 check). Leakage test passes. Team should review the wording. |
| 03:19 | 9. JS tests (node 24) | b4c0edd | Done. Mutation check: dropping the 409 catch fails the TLX test. |
| 03:20 | 10. tools/power.py | 528c81a | Done. Medium effect: 30 participants (RM-ANOVA), 36-48 for a powered pairwise comparison; small effect: 168-270. Decision: rho=0.5 default, Cohen conventions (no pilot data). |
| 03:23 | 11. coverage | 6166e14 | Done: 82 % -> 86 % source-only. Still low: diagnose.py 24 % (interactive hardware check), synth.py 57 %, tune.py 60 % (grid run takes minutes; not re-run per the hard rules). |
| 03:25 | 12. API fuzz | b8deb4c | Done. One 500 found (huge ids -> OverflowError), fixed centrally in the error handler; all other bad input already gave 4xx with a message. |
| 03:26 | 13. real-data regression | d79d3e2 | Done. Reproduces committed tuning row exactly (rho 0.013, eyes closed 0 % OPTIMAL). Decision: compare with tuning_grid.csv (the committed TUNING output); hold-out not touched. |
| 03:28 | 14. concurrency | aef95e8 | Done. Real bug found and fixed: check-then-insert race could save duplicate quiz/TLX answers. Existing duplicate rows (if any) in old DBs are not touched. |
| 03:29 | 15. lint | 11ad7c5 | Done. 2 real findings fixed; 21 bugbear findings reviewed, false positives or style (listed in commit). Pyflakes/E9/PLE clean. |
| 03:31 | 16. README | 17da572 | Done. Links docs/RESULTS_DRAFT.md (next commit). |
| 03:32 | 17. RESULTS_DRAFT.md | c8c83da | Done. Every number traced to a committed output file; no new analysis run. |
| 03:33 | 18. change docs | 8c36776 | Done. |
| 03:37 | 20a. review fix: V3-17 demo crash | 5c33c8c | Fixed regression from 7955a9d found in the skeptical review (demo + random condition raised ValueError). |
| 03:38 | 20b. review fix: yoking test strength | dac1e48 | Restored the app-level assertion that the earlier rewrite had weakened. |
| 03:41 | 19. fresh clone check | (no commit) | Fresh `git clone` of the branch into the scratch directory, `uv venv` Python 3.12.13, `pip install -r requirements-dev.txt` (numpy 2.5.5, scipy 1.18.1, pandas 3.1.1, flask 3.1.3, coverage 7.18.0). `unittest discover`: **131 tests OK**, none skipped (node found), coverage 87 %. `python -m eeg_learning.offline --set tuning`: exit 0; state distribution identical to the committed TUNING values (eyes closed 0 % OPTIMAL / 51.5 % DISENGAGED; reading 78.6 % OPTIMAL; retrieval 75.4 % OPTIMAL). Hold-out not run (hard rule). |
| 03:43 | 20. skeptical review of `3523e8e..HEAD` | 5c33c8c, dac1e48 | Two real problems found and fixed (rows 20a, 20b). Results-affecting changes listed in the summary. Weakened tests: one, restored. Hardcoded secrets: none (only test PIN `432109` in tests; secret scan of the diff clean). Frozen values and data/outputs: no diff. |
| 03:39 | 21. bundle | (this commit) | `git bundle create ../EEG-Capstone-fixes-v3-overnight.bundle --all`, then `git bundle verify`: "is okay", complete history. Re-created after this log commit so the bundle includes it, and verified again. |
| 03:39 | 22. summary | (this commit) | Summary at the top of this file. End: 131 tests OK, 87 % source-only coverage. |
