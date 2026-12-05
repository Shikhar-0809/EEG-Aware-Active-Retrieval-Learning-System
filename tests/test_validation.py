"""Validation recording: block API and the leave-one-person-out analysis (temp databases)."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from eeg_learning import config, validate
from eeg_learning.classifier import Baseline
from eeg_learning.db import SessionRepository

# z-scores per block that a working pipeline should produce (TAR, TBR, ABR, eng)
PATTERN = {"rest_eyes_closed": (-1.0, -0.5, 2.0, -0.2), "easy_reading": (-0.3, -0.3, -0.2, 0.3),
           "two_back": (1.8, 0.8, 0.0, 0.2), "vigilance": (0.0, 0.2, 0.3, -1.2)}


def fake_person(repo, name, rng, t0=1_000_000.0):
    sid = repo.create_session(repo.get_or_create_participant(name), "control", "hashing", "socket", "validation")
    base = Baseline({f: 1.0 for f in config.FEATURES}, {f: 0.1 for f in config.FEATURES}, {})
    repo.write_baseline(sid, base)
    t = t0
    for pos, block in enumerate(config.VALIDATION_BLOCKS):
        repo._exec("INSERT INTO validation_blocks(session_id, position, block, started_at, ended_at, performance_json) "
                   "VALUES (?,?,?,?,?,?)", (sid, pos, block, t, t + 120, '{"task": "%s", "hits": 5}' % block))
        for k in range(4, 120, 2):                     # epochs end at t+4 .. t+118
            z = np.array(PATTERN[block]) + rng.normal(0, 0.3, 4)
            vals = 1.0 + 0.1 * z
            repo._exec("INSERT INTO eeg_epochs(session_id, timestamp, phase, tar, tbr, abr, eng, artifact_flag) "
                       "VALUES (?,?,?,?,?,?,?,0)", (sid, t + k, "task", *map(float, vals)))
        t += 150                                       # 30 s gap between blocks: those epochs are not labelled
    repo._exec("INSERT INTO eeg_epochs(session_id, timestamp, phase, tar, tbr, abr, eng, artifact_flag) "
               "VALUES (?,?,?,?,?,?,?,0)", (sid, t0 + 135, "task", 9.0, 9.0, 9.0, 9.0))   # between blocks
    return sid


class ValidateTests(unittest.TestCase):
    def test_tar_gets_the_same_delta_correction_as_live(self):
        """V3-1: validate.py must judge the TAR the live classifier used, not the raw one."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            sid = repo.create_session(repo.get_or_create_participant("V01"), "control", "hashing", "socket", "validation")
            repo.write_baseline(sid, Baseline({f: 1.0 for f in config.FEATURES}, {f: 0.1 for f in config.FEATURES}, {},
                                              delta_slope=1.0, delta_ref=0.0))
            repo._exec("INSERT INTO validation_blocks(session_id, position, block, started_at, ended_at, performance_json) "
                       "VALUES (?,?,?,?,?,?)", (sid, 0, "easy_reading", 1000.0, 1120.0, "{}"))
            repo._exec("INSERT INTO eeg_epochs(session_id, timestamp, phase, tar, tbr, abr, eng, delta, artifact_flag) "
                       "VALUES (?,?,?,?,?,?,?,?,0)", (sid, 1010.0, "task", 2.0, 1.0, 1.0, 1.0, float(np.e)))
            df = validate.load_epochs(repo)
            repo.close()
            self.assertAlmostEqual(df.tar.iloc[0], 2.0 / np.e)        # 2 * (e / e**0) ** -1

    def test_labels_rules_and_held_out_thresholds(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            db = Path(d) / "t.db"
            repo = SessionRepository(db)
            rng = np.random.default_rng(3)
            for n in range(1, 4):
                fake_person(repo, f"V0{n}", rng)
            df = validate.load_epochs(repo)
            repo.close()
            self.assertEqual(set(df.block), set(config.VALIDATION_BLOCKS))
            self.assertLess(df.tar.max(), 5)                         # the between-blocks epoch is dropped
            self.assertEqual(len(df), 3 * 4 * 58)                    # epochs ending t+4 .. t+118
            pred = validate.predict(df)
            self.assertGreater(validate.agreement(df, pred), 0.6)
            ho = validate.held_out(df, "overload")
            self.assertTrue((ho.held_out_balanced_accuracy > 0.8).all())
            out = Path(d) / "out"
            with contextlib.redirect_stdout(io.StringIO()) as text:
                self.assertEqual(validate.main(["--db", str(db), "--out", str(out)]), 0)
            for f in ("summary.md", "epochs.csv", "features_V01.png", "held_out_disengaged.csv", "task_performance.csv"):
                self.assertTrue((out / f).exists(), f)
            self.assertIn("leave-one-person-out", text.getvalue())

    def test_no_validation_sessions(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            db = Path(d) / "t.db"
            SessionRepository(db).close()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(validate.main(["--db", str(db), "--out", str(Path(d) / "o")]), 1)


if __name__ == "__main__":
    unittest.main()


class ShortBlockPilotTests(unittest.TestCase):
    def test_pilot_classifies_each_block_against_the_persons_own_baseline(self):
        """Item 2: block files from real recordings (eyes_open2 / eyes_closed2 as the baseline blocks)."""
        import shutil
        import tempfile
        from pathlib import Path
        from eeg_learning import validate
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            person = Path(d) / "blocks" / "V01"
            person.mkdir(parents=True)
            for block, src in (("eyes_open", config.RECORDINGS_DIR / "eyes_open2.csv"),
                               ("rest_eyes_closed", config.RECORDINGS_DIR / "eyes_closed2.csv"),
                               ("easy_reading", config.RECORDINGS_DIR / "reading_task2.csv"),
                               ("two_back", config.SYNTHETIC_DIR / "synthetic_demo_struggling.csv"),
                               # stand-ins only (no real blinking / fidgeting block exists yet): the pipeline check
                               ("frequent_blinking", config.SYNTHETIC_DIR / "synthetic_demo_drifting.csv"),
                               ("fidgeting", config.SYNTHETIC_DIR / "synthetic_demo_focused.csv")):
                shutil.copy(src, person / f"{block}__session1_pos0.csv")
            with contextlib.redirect_stdout(io.StringIO()):
                res = validate.main(["--blocks", str(Path(d) / "blocks"), "--out", str(Path(d) / "out")])
            self.assertEqual(res, 0)
            table = pd.read_csv(Path(d) / "out" / "pilot" / "pilot_blocks.csv").set_index("block")
            self.assertEqual(sorted(table.index), sorted(config.VALIDATION_SHORT_BLOCKS))
            closed = table.loc["rest_eyes_closed"]
            self.assertEqual(closed["OPTIMAL_pct"], 0.0)                     # as in the hold-out run
            self.assertEqual(closed["expected_pct"], 100.0)                  # "not OPTIMAL" for every clean epoch
            self.assertEqual(table.loc["easy_reading", "expected_pct"], table.loc["easy_reading", "OPTIMAL_pct"])
            self.assertTrue((Path(d) / "out" / "pilot" / "pilot_summary.md").exists())
            # hybrid Part 5: per-block lapse rate for each cause, expected cause, workload index
            for c in ("signal_lost", "eyes_closed", "movement", "blink_rate"):
                self.assertTrue(table[f"lapse_{c}_pct"].between(0, 100).all(), c)
            self.assertEqual(table.loc["rest_eyes_closed", "expected_lapse"], "eyes_closed")
            self.assertEqual(table.loc["rest_eyes_closed", "expected_lapse_pct"], table.loc["rest_eyes_closed", "lapse_eyes_closed_pct"])
            self.assertEqual(table.loc["easy_reading", "expected_lapse"], "none")
            self.assertTrue(table.workload_index.notna().all())
