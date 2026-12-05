"""Command-line tools: statistics, export, marking CLI, diagnose verdicts, bridge, synthetic EEG."""
import contextlib
import csv
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from eeg_learning import config
from eeg_learning.db import SessionRepository
from eeg_learning.learning import Material
from eeg_learning.protocol import plan, pseudonym_for


def fill_study(repo, n_participants=3):
    """Fake completed visits: adaptive scores best, control worst."""
    level = {"adaptive": 0.8, "random": 0.6, "control": 0.4}
    rng = np.random.default_rng(0)
    for n in range(1, n_participants + 1):
        pid = repo.get_or_create_participant(pseudonym_for(n))
        for cond, mid in plan(n):
            sid = repo.create_session(pid, cond, mid, "replay", "study")
            repo.write_state(sid, "OPTIMAL", None, None, "initial")
            if cond != "control":
                repo.write_intervention(sid, "OVERLOAD", "state" if cond == "adaptive" else "random", "quiz", None)
            repo.end_session(sid, reading_s=900.0)
            repo.write_tlx(sid, cond, {k: float(rng.integers(20, 80)) for k in
                                       ("mental", "physical", "temporal", "performance", "effort", "frustration")})
            for kind in ("immediate", "retention"):
                items = Material(mid).quizzes[kind]
                p = level[cond] + rng.normal(0, 0.05) - (0.15 if kind == "retention" else 0)
                answers = [{"question": q["question"], "answer": "x", "score": float(np.clip(p, 0, 1))} for q in items]
                repo.write_quiz(sid, pid, mid, kind, sum(a["score"] for a in answers), len(items), answers,
                                hours_since=48.0 if kind == "retention" else None)


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = Path(self.tmp.name) / "t.db"

    def tearDown(self):
        self.tmp.cleanup()

    def quiet(self, fn, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = fn(*args)
        return rc, out.getvalue()

    def test_analysis_end_to_end(self):
        from eeg_learning import analysis
        repo = SessionRepository(self.db)
        fill_study(repo)
        out = Path(self.tmp.name) / "study"
        rc, text = self.quiet(analysis.main, ["--db", str(self.db), "--out", str(out)])
        self.assertEqual(rc, 0)
        for f in ("per_participant.csv", "tests.csv", "fig_study_results.png", "summary.md"):
            self.assertTrue((out / f).exists(), f)
        self.assertIn("Repeated-measures ANOVA", text)
        self.assertIn("Friedman", text)
        self.assertIn("automatic", text)                          # no human marks yet
        repo.close()

    def test_reading_minutes_is_wall_clock_time_on_task(self):
        """v2 N12: reading_minutes comes from the app's time-on-task clock, not from epoch counts."""
        from eeg_learning import analysis
        repo = SessionRepository(self.db)
        fill_study(repo, 1)
        sid = repo.table("sessions")[0]["session_id"]
        for i in range(450):           # 450 task epochs would have read as 15 "minutes" before
            repo._exec("INSERT INTO eeg_epochs(session_id, timestamp, phase, artifact_flag) VALUES (?,?,?,0)",
                       (sid, float(i), "task"))
        repo._exec("UPDATE sessions SET reading_s=60 WHERE session_id=?", (sid,))
        df = analysis.collect(repo).set_index("session_id")
        self.assertEqual(df.loc[sid, "reading_minutes"], 1.0)
        repo.close()

    def test_constant_values_are_not_reported_as_too_few_participants(self):
        from eeg_learning import analysis
        t = {"measure": "raw_tlx", "n_complete": 3, **{f"{c}_{k}": v for c in ("adaptive", "random", "control")
                                                        for k, v in (("mean", 50.0), ("sd", 0.0), ("n", 3))}}
        self.assertIn("do not vary", analysis.describe(t, "TLX"))

    def test_early_retention_quiz_is_excluded_from_analysis(self):
        """V3-4: a retention quiz taken < 40 h after the part is not a retention measure."""
        from eeg_learning import analysis
        repo = SessionRepository(self.db)
        fill_study(repo, 1)
        first = repo.table("quiz_results")
        early = next(q for q in first if q["quiz_type"] == "retention")
        repo._exec("UPDATE quiz_results SET hours_since=0.2 WHERE quiz_id=?", (early["quiz_id"],))
        legacy = [q for q in first if q["quiz_type"] == "retention" and q["quiz_id"] != early["quiz_id"]][0]
        repo._exec("UPDATE quiz_results SET hours_since=NULL WHERE quiz_id=?", (legacy["quiz_id"],))  # old row
        df = analysis.collect(repo).set_index("session_id")
        self.assertTrue(np.isnan(df.loc[early["session_id"], "retention_pct"]))
        self.assertAlmostEqual(df.loc[early["session_id"], "retention_hours"], 0.2)
        self.assertTrue(np.isnan(df.loc[legacy["session_id"], "retention_pct"]))     # computed from timestamps: ~0 h
        self.assertEqual(df["retention_pct"].notna().sum(), 1)                        # the 48 h one stays
        repo.close()

    def test_analysis_with_no_study_data(self):
        from eeg_learning import analysis
        SessionRepository(self.db).close()
        rc, _ = self.quiet(analysis.main, ["--db", str(self.db), "--out", str(Path(self.tmp.name) / "s")])
        self.assertEqual(rc, 1)

    def test_export_and_marking_cli(self):
        from eeg_learning import export, marking
        repo = SessionRepository(self.db)
        fill_study(repo, 1)
        repo.close()
        out = Path(self.tmp.name) / "exp"
        self.quiet(export.main, ["--db", str(self.db), "--out", str(out)])
        self.assertTrue((out / "quiz_results.csv").exists())
        bm = Path(self.tmp.name) / "bm"
        _, text = self.quiet(marking.main, ["--db", str(self.db), "export", "--out", str(bm)])
        self.assertIn("answers written", text)

    def test_diagnose_verdicts(self):
        from eeg_learning.diagnose import verdict
        base = {"opened": True, "error": None, "samples": 1}
        self.assertIn("Healthy", verdict({**base, "rate": 505}))
        self.assertIn("losing data", verdict({**base, "rate": 300}))
        self.assertIn("degraded", verdict({**base, "rate": 100}))
        self.assertIn("no data", verdict({**base, "samples": 0, "rate": 0}))
        self.assertIn("could not reach", verdict({"opened": False, "error": "semaphore timeout (121)"}))

    def test_bridge_serves_replayed_eeg(self):
        from eeg_learning.acquisition import ReplaySource, ThinkGearSocketSource
        from eeg_learning.bridge import HeadsetBridge
        with socket.socket() as s:                                # a free port
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        src = ReplaySource([config.RECORDINGS_DIR / "eyes_open2.csv"], speed=4, loop_last=True)
        bridge = HeadsetBridge(src, port=port)
        with contextlib.redirect_stdout(io.StringIO()):
            threading.Thread(target=bridge.run, daemon=True).start()
            client = ThinkGearSocketSource(port=port)
            for _ in range(50):
                try:
                    client.connect()
                    break
                except Exception:
                    time.sleep(0.1)
            got, t0 = 0, time.monotonic()
            while time.monotonic() - t0 < 1.0:
                got += len(client.read_chunk()[0])
            client.close()
            bridge.running = False
        self.assertGreater(got, 1000)                             # ~2000 samples/s at 4x

    def test_synthetic_signal_shape(self):
        from eeg_learning import synth
        x = synth.make("demo_focused", seed=1)
        self.assertEqual(x.size, sum(s for _, s in synth.SCRIPTS["demo_focused"][1]) * config.FS)
        self.assertTrue(np.isfinite(x).all())


class OnScreenEpochTests(unittest.TestCase):
    def test_analysis_leaves_out_epochs_with_a_card_on_screen(self):
        """M2: the study analysis uses reading time only (config.EXCLUDE_ON_SCREEN_EPOCHS)."""
        from eeg_learning import analysis
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            fill_study(repo, 1)
            sid = repo.table("sessions")[0]["session_id"]
            for on_screen, artifact in ((0, 0), (0, 0), (1, 1), (1, 1)):    # the noisy ones were during cards
                repo._exec("INSERT INTO eeg_epochs(session_id, timestamp, phase, artifact_flag, on_screen) "
                           "VALUES (?,?,?,?,?)", (sid, 1.0, "task", artifact, on_screen))
            self.assertEqual(analysis.collect(repo).set_index("session_id").loc[sid, "clean_epoch_pct"], 100)
            with mock.patch.object(config, "EXCLUDE_ON_SCREEN_EPOCHS", False):
                self.assertEqual(analysis.collect(repo).set_index("session_id").loc[sid, "clean_epoch_pct"], 50)
            repo.close()


class SharedBaselineTests(unittest.TestCase):
    def test_app_and_offline_use_one_baseline_list(self):
        """V3-14: demo replay and offline analysis calibrate from the same recordings."""
        import inspect

        from eeg_learning import app, offline
        self.assertEqual(app.CALIBRATION_REPLAY, [f"recordings/{f}" for _, f in config.BASELINE_RECORDINGS])
        self.assertIs(inspect.signature(offline.compute_baseline).parameters["files"].default, config.BASELINE_RECORDINGS)
        self.assertLessEqual({f for _, f in config.BASELINE_RECORDINGS}, {r for *_, r in offline.RECORDINGS})


class StateLogMigrationTests(unittest.TestCase):
    def test_old_state_check_is_rebuilt_and_rows_kept(self):
        """V3-3: a database made before UNKNOWN existed accepts the new states after opening."""
        import sqlite3

        from eeg_learning.db import SCHEMA, SessionRepository
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            path = Path(d) / "old.db"
            con = sqlite3.connect(path)
            con.executescript(SCHEMA.replace("'UNKNOWN','OPTIMAL','OVERLOAD','DISENGAGED','NOT_OPTIMAL','BREAK'",
                                             "'OPTIMAL','OVERLOAD','DISENGAGED','BREAK'"))
            con.execute("PRAGMA foreign_keys=OFF")
            con.execute("INSERT INTO state_log(session_id, timestamp, state) VALUES (1, 1.0, 'OPTIMAL')")
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("INSERT INTO state_log(session_id, timestamp, state) VALUES (1, 2.0, 'UNKNOWN')")
            con.commit(); con.close()
            repo = SessionRepository(path)
            repo.connection.execute("PRAGMA foreign_keys=OFF")
            repo.write_state(1, "UNKNOWN", None, None, "after migration")
            self.assertEqual([r["state"] for r in repo.read_new_states(1, 0)], ["OPTIMAL", "UNKNOWN"])
            repo.connection.close()



class TuningSplitTests(unittest.TestCase):
    def test_sets_are_disjoint_and_follow_the_split(self):
        from eeg_learning import offline
        tune, hold = (set(offline.SETS[k]["files"]) for k in ("tuning", "holdout"))
        self.assertFalse(tune & hold)
        self.assertEqual(tune | hold | {"eeg_recording.csv"}, {r for *_, r in offline.RECORDINGS})
        for k, files in (("tuning", tune), ("holdout", hold)):
            self.assertLessEqual({f for _, f in offline.SETS[k]["baseline"]}, files)   # own baseline pair

    def test_tune_reads_only_tuning_files(self):
        from unittest import mock

        from eeg_learning import offline, tune
        seen = []
        def fake_extract(rec_dir, files=None):
            seen.append(files)
            raise RuntimeError("stop")
        with mock.patch.object(offline, "extract_all", fake_extract), self.assertRaises(RuntimeError):
            tune.main(["--out", tempfile.mkdtemp()])
        self.assertEqual(seen, [offline.SETS["tuning"]["files"]])
        self.assertEqual(config.STATE_WINDOW_S, 30)              # config restored after the search


    def test_offline_analysis_runs_on_the_tuning_set(self):
        """Smoke test of the code path the report numbers come from (TUNING files only)."""
        import pandas as pd

        from eeg_learning import offline
        if not (config.RECORDINGS_DIR / "eyes_open.csv").exists():
            self.skipTest("recordings not present")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(offline.main(["--set", "tuning", "--out", d]), 0)
            amp = pd.read_csv(Path(d) / "overload_by_amplitude_quartile.csv")
            self.assertEqual(amp.amplitude_quartile.str.startswith("Spearman").sum(), 3)
            self.assertTrue((Path(d) / "fig_state_timelines.png").exists())


if __name__ == "__main__":
    unittest.main()


class PowerTests(unittest.TestCase):
    def test_sample_sizes_match_gpower_reference_values(self):
        """tools/power.py: G*Power gives 28 / 163 (RM-ANOVA, rho .5) and 34 / 199 (paired t)."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("power", Path(__file__).parent.parent / "tools" / "power.py")
        power = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(power)
        with contextlib.redirect_stdout(io.StringIO()):
            rows = {(r[0], r[1]): r[3:] for r in power.main([])}
        self.assertEqual(rows[("RM-ANOVA, 3 conditions", "medium f = 0.25")], (28, 30))
        self.assertEqual(rows[("RM-ANOVA, 3 conditions", "small f = 0.1")], (163, 168))
        self.assertEqual(rows[("paired t, one pair", "medium d_z = 0.5")], (34, 36))
        self.assertEqual(rows[("paired t, one pair", "small d_z = 0.2")], (199, 204))


class RealDataRegressionTests(unittest.TestCase):
    def test_tuning_recordings_reproduce_the_committed_tuning_result(self):
        """Item 13: the offline pipeline on the TUNING files, with the frozen config, gives the
        state proportions and amplitude correlation committed in outputs/tuning/tuning_grid.csv."""
        from eeg_learning import offline, tune
        tuning = offline.SETS["tuning"]
        df = offline.extract_all(config.RECORDINGS_DIR, tuning["files"])[0]
        now = tune.evaluate(df, offline.classify_tasks(df, offline.compute_baseline(df, tuning["baseline"])))
        grid = pd.read_csv(config.OUTPUTS_DIR / "tuning" / "tuning_grid.csv")
        for k in tune.GRID:
            grid = grid[grid[k] == getattr(config, k)]
        self.assertEqual(len(grid), 1, "the frozen config is not a row of the committed grid")
        committed = grid.iloc[0]
        self.assertEqual(now["closed_optimal_pct"], 0.0)                 # eyes closed never OPTIMAL
        self.assertAlmostEqual(now["rho_p2p_kept_tar"], committed["rho_p2p_kept_tar"], places=3)
        shares = {k: v for k, v in now.items() if ".csv:" in k}
        self.assertGreater(len(shares), 3)
        for k, v in {**shares, "max_changes_per_min": now["max_changes_per_min"],
                     "decided_pct": now["decided_pct"]}.items():
            self.assertAlmostEqual(v, committed[k], places=1, msg=k)
        states = [c for c in grid.columns if ".csv:" in c and not pd.isna(committed[c])]
        self.assertEqual(sorted(states), sorted(shares))                 # no state appeared or vanished


class SimulationTests(unittest.TestCase):
    """Item 3: tools/simulate.py runs the real producer + app decision code on a fake clock."""
    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location("simulate", Path(__file__).parent.parent / "tools" / "simulate.py")
        cls.sim = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.sim)
        rec = [r for r in cls.sim.task_recordings() if r[0] == "cognitive_tasks/disengagement/disengagement_1.csv"]
        cls.runs, cls.cards = cls.sim.simulate(seed=1, loop_to=900, recordings=rec)

    def test_conditions_differ_only_in_who_triggers_the_cards(self):
        runs = self.runs.set_index(["variant", "condition"])
        looped = runs.loc["looped_900s"]
        self.assertGreater(looped.loc["adaptive", "cards"], 0)
        self.assertEqual(looped.loc["control", "cards"], 0)
        self.assertEqual(looped.loc["adaptive", "n_random"], 0)
        self.assertEqual(looped.loc["random", "n_eeg_triggered"] + looped.loc["random", "n_timer"], 0)
        a = self.cards[(self.cards.variant == "looped_900s") & (self.cards.condition == "adaptive")]
        r = self.cards[(self.cards.variant == "looped_900s") & (self.cards.condition == "random")]
        self.assertEqual(list(a.type), list(r.type))                            # yoked: same cards, same order
        np.testing.assert_allclose(r.t_s.to_numpy(), a.t_s.to_numpy(), atol=self.sim.TICK_S)   # same times
        self.assertTrue(set(a.trigger) <= {"state", "lapse", "behaviour", "timer"})       # adaptive triggers only

    def test_timing_rules_hold_in_recording_seconds(self):
        """Fast replay: wall-clock rules (gap, cap) must hold on the recording's own time axis."""
        for (_, _), g in self.cards.groupby(["variant", "condition"]):
            gaps = np.diff(g.t_s.to_numpy())
            self.assertTrue((gaps >= config.MIN_GAP_S - self.sim.TICK_S).all(), gaps)
            self.assertLessEqual(len(g), config.MAX_INTERVENTIONS_PER_SESSION)
        native = self.runs[self.runs.variant == "native"].iloc[0]
        self.assertAlmostEqual(native.duration_s, native.native_s, delta=config.HOP_SECONDS * 2)
        looped = self.runs[self.runs.variant == "looped_900s"].iloc[0]
        self.assertAlmostEqual(looped.duration_s, 900, delta=config.EPOCH_SECONDS * 2)

    def test_same_seed_same_result(self):
        rec = [r for r in self.sim.task_recordings() if r[0] == "cognitive_tasks/disengagement/disengagement_1.csv"]
        runs2, cards2 = self.sim.simulate(seed=1, loop_to=900, recordings=rec)
        pd.testing.assert_frame_equal(self.runs, runs2)
        pd.testing.assert_frame_equal(self.cards, cards2)

    def test_outputs_are_written(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            self.sim.write(self.runs, self.cards, self.sim.summarise(self.runs), Path(d), 1)
            for f in ("runs.csv", "cards.csv", "summary.csv", "summary.md"):
                self.assertTrue((Path(d) / f).exists(), f)
            self.assertIn("| looped_900s | adaptive |", (Path(d) / "summary.md").read_text(encoding="utf-8"))

    def test_cards_are_split_by_trigger_source_and_looped_runs_are_labelled(self):
        """Hybrid 6.1: every card has one trigger source; looped runs are marked as system tests."""
        r = self.runs
        parts = (r.n_eeg_triggered + r[[c for c in r if c.startswith(("n_lapse_", "n_behaviour_"))]].sum(axis=1)
                 + r.n_timer + r.n_random)
        self.assertTrue((parts == r.cards).all())
        self.assertTrue(set(self.cards.trigger_source) <= {"eeg_state", "eeg_lapse", "behaviour", "timer", "random_schedule"})
        self.assertTrue((self.cards[self.cards.trigger.isin(["lapse", "behaviour"])].trigger_detail != "").all())
        self.assertEqual(set(r[r.variant == "native"].evidence), {"real length (evaluation)"})
        self.assertTrue(r[r.variant != "native"].evidence.str.contains("seam").all())
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            self.sim.write(self.runs, self.cards, self.sim.summarise(self.runs), Path(d), 1)
            md = (Path(d) / "summary.md").read_text(encoding="utf-8")
        self.assertLess(md.index("real length (1.5-5 min)"), md.index("system/timing test only"))


class FigureTests(unittest.TestCase):
    def test_figures_are_drawn_from_and_agree_with_the_committed_outputs(self):
        """Item 5: tools/figures.py; the data behind each figure matches the committed tables."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("figures", Path(__file__).parent.parent / "tools" / "figures.py")
        figures = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(figures)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d, contextlib.redirect_stdout(io.StringIO()):
            rho_raw, rho_cor = figures.main(["--out", d])
            names = sorted(p.name for p in Path(d).iterdir())
            props = pd.read_csv(Path(d) / "fig4_state_proportions.csv")
            lapses = pd.read_csv(Path(d) / "fig5_lapse_rates.csv")
            triggers = pd.read_csv(Path(d) / "fig6_card_triggers.csv")
            trend = pd.read_csv(Path(d) / "fig7_trend_examples.csv")
        self.assertEqual(len(names), 14)
        self.assertTrue(all(f"fig{i}" in " ".join(names) for i in range(1, 8)))
        # hybrid figures agree with the committed tables they are drawn from
        hold = pd.read_csv(config.OUTPUTS_DIR / "cues" / "holdout" / "lapse_rates.csv").set_index("recording")
        self.assertEqual(lapses.set_index(["set", "recording"]).loc[("holdout", "eyes_closed2"), "eyes_closed_pct"],
                         hold.loc["eyes_closed2.csv", "eyes_closed_pct"])
        runs = pd.read_csv(config.OUTPUTS_DIR / "simulation" / "runs.csv")
        ad = triggers[(triggers.length == "real length") & (triggers.condition == "adaptive")].iloc[0]
        self.assertAlmostEqual(ad.eeg_state, runs[(runs.variant == "native") & (runs.condition == "adaptive")].n_eeg_triggered.mean(), places=2)
        self.assertTrue((triggers[triggers.condition == "control"][["eeg_state", "eeg_lapse", "behaviour", "timer"]] == 0).all().all())
        self.assertTrue(trend.trend_flag.isna().all())                       # the frozen trend detector flagged nothing on hold-out
        amp = pd.read_csv(config.OUTPUTS_DIR / "holdout" / "overload_by_amplitude_quartile.csv").set_index("amplitude_quartile")
        self.assertEqual(rho_raw, amp.loc["Spearman(p2p kept segments, TAR)", "overload_candidate_pct"])
        self.assertEqual(rho_cor, amp.loc["Spearman(p2p kept segments, TAR as classified)", "overload_candidate_pct"])
        hold = props[(props.set == "HOLD-OUT") & (props.recording == "disengagement")].set_index("state").pct
        self.assertEqual((hold["OVERLOAD"], hold["OPTIMAL"]), (30.0, 44.3))
        tune = props[(props.set == "TUNING") & (props.recording == "eyes_closed")].set_index("state").pct
        self.assertEqual((tune["OPTIMAL"], tune["DISENGAGED"]), (0.0, 51.5))


class LLMEvalTests(unittest.TestCase):
    """Item 7: tools/llm_eval.py with a fake streaming Gemini SDK (no network)."""
    CARDS = {
        "question": {"generable": True, "reason": "", "target_idea": "t", "bloom_level": "apply",
                     "question": "Which bucket does key 12 land in when the table has 5 buckets?",
                     "answer_key": "It lands in bucket 2 because 12 mod 5 is 2.", "required_elements": ["bucket 2"],
                     "acceptable_variants": [], "difficulty": "easy", "feedback_if_missed": "f"},
        "front": {"generable": True, "reason": "", "concept": "c", "front": "What does a hash function return?",
                  "back": "An index into the table.", "expected_recall_seconds": 5, "difficulty": "easy"},
        "explanation": {"generable": True, "reason": "", "concept": "c", "concrete_instance": "x",
                        "explanation": " ".join(["word"] * 100), "new_terms_introduced": [], "word_count": 100},
        "rest_instruction": {"generable": True, "reason": "", "resumption_anchor": "Continue with chaining.",
                             "rest_instruction": "Stand up and stretch for a minute.", "suggested_seconds": 120},
    }

    def _load(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("llm_eval", Path(__file__).parent.parent / "tools" / "llm_eval.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _client(self, mod, fail_429=False):
        from types import SimpleNamespace

        from google.genai import errors
        cards = self.CARDS

        def stream(model, contents, config):
            if fail_429:
                raise errors.ClientError(429, {"error": {"code": 429, "message": "rate limit SECRETKEY", "status": "RESOURCE_EXHAUSTED"}})
            props = config.response_json_schema["properties"]
            text = json.dumps(next(c for k, c in cards.items() if k in props))
            usage = SimpleNamespace(prompt_token_count=900, candidates_token_count=80, thoughts_token_count=0)
            yield SimpleNamespace(text=text[:10], usage_metadata=None)
            yield SimpleNamespace(text=text[10:], usage_metadata=usage)
        client = mod.TimedGemini(secret="SECRETKEY")
        client._client = SimpleNamespace(models=SimpleNamespace(generate_content_stream=stream))
        return client

    def test_every_type_on_every_section_with_checks_and_summary(self):
        mod = self._load()
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "SECRETKEY"}), \
                tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            rows, stop = mod.run(self._client(mod), Path(d), repeats=1, delay=0, materials=["hashing"], sleep=lambda s: None)
            stats = mod.summarise(rows, stop, len(rows), ["m1", "m2"], Path(d))
            csv_rows = list(csv.DictReader(io.StringIO((Path(d) / "calls.csv").read_text(encoding="utf-8"))))
            md = (Path(d) / "summary.md").read_text(encoding="utf-8")
        self.assertEqual(stop, "")
        self.assertEqual(len(rows), 6 * 4)                                      # 6 sections x 4 types
        self.assertEqual(len(csv_rows), 24)
        self.assertTrue(all(r["ok"] and r["json_valid"] and not r["app_fallback"] for r in rows))
        self.assertTrue(all(r["template_ok"] and r["length_ok"] for r in rows))
        self.assertTrue(all(r["answer_key_ok"] is True for r in rows if r["type"] == "quiz"))
        self.assertEqual({r["prompt_tokens"] for r in rows}, {900})
        self.assertIsNotNone(stats["quiz"]["ttfb_median"])
        self.assertIn("### explanation", md)
        self.assertNotIn("SECRETKEY", md + json.dumps(csv_rows))

    def test_rate_limit_backs_off_then_stops_cleanly_without_the_key(self):
        mod = self._load()
        waits = []
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "SECRETKEY"}), \
                tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            client = self._client(mod, fail_429=True)
            rows, stop = mod.run(client, Path(d), repeats=1, delay=0, materials=["hashing"], sleep=waits.append)
            mod.summarise(rows, stop, 24, ["m1"], Path(d))
            md = (Path(d) / "summary.md").read_text(encoding="utf-8")
        self.assertEqual(rows, [])
        self.assertIn("still rate-limited", stop)
        self.assertEqual(waits, list(mod.BACKOFF_S))
        self.assertIn("stopped early", md)
        self.assertNotIn("SECRETKEY", json.dumps([a for a in client.attempts]) + md)

    def test_a_card_that_answers_an_outcome_item_is_flagged(self):
        from eeg_learning.learning import Material
        mod = self._load()
        m = Material("hashing")
        q = m.quizzes["immediate"][0]
        card = dict(self.CARDS["front"], front="Short question?", back=" ".join(q["required_elements"]))
        self.assertIn("immediate Q1", mod.checks("flashcard", card, m, mod.TimedGemini())[3])

    def test_committed_pregenerated_cards_load_from_the_cache_and_pass_the_checks(self):
        """Item 7: cards cached by pregenerate (data/materials/<id>/pregenerated.json) are served
        by the app's engine when USE_PREGENERATED_CACHE is on, and follow their templates."""
        from eeg_learning.interventions import InterventionEngine
        from eeg_learning.learning import ConceptLadder, ReviewScheduler
        mod = self._load()
        served = 0
        for mid in Material.available():
            m = Material(mid)
            if not m.pregenerated:
                continue
            ladder = ConceptLadder(m)
            engine = InterventionEngine(None, {"session_id": None, "condition": "adaptive"}, m, ladder,
                                        ReviewScheduler(ladder), mod.TimedGemini())
            with mock.patch.object(config, "USE_PREGENERATED_CACHE", True):
                for itype, cards in m.pregenerated.items():
                    for concept, card in cards.items():
                        g = engine.generate(itype, concept)
                        self.assertEqual((g.source, g.content), ("cache", card))
                        template, _length, _key, _leak, _n = mod.checks(itype, card, m, engine.claude)
                        self.assertTrue(template, f"{mid} {itype}/{concept}")
                        served += 1
        if not served:
            self.skipTest("no pregenerated cards committed")
