"""Intervention engine, producer, marking and statistics tests (no AI calls, temp databases)."""
import contextlib
import csv
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from eeg_learning import config
from eeg_learning.acquisition import RecordingFinished, ReplaySource
from eeg_learning.analysis import quiz_pct, rm_anova
from eeg_learning.db import SessionRepository
from eeg_learning.interventions import InterventionEngine, random_schedule
from eeg_learning.learning import ConceptLadder, Material, ReviewScheduler, score_answer
from eeg_learning.producer import EEGProducer, replay_phases


class CaptureClient:
    provider = "test"
    available = True

    def __init__(self):
        self.slots = None

    def generate(self, itype, **slots):
        self.slots = slots
        return {"generable": True, "reason": "", "concept": "load factor", "front": "Q?", "back": "A."}


def engine(condition="adaptive", material="hashing", client=None, repo=None):
    m = Material(material)
    ladder = ConceptLadder(m)
    ladder.mark_reached_up_to(ladder.order[-1])
    return InterventionEngine(repo, {"condition": condition, "session_id": 1}, m, ladder, ReviewScheduler(ladder),
                              client or CaptureClient())


class EngineTests(unittest.TestCase):
    def test_rate_limits(self):
        e = engine()
        self.assertTrue(e.should_intervene("quiz", 1000)[0])
        e.last_intervention_time = 1000
        self.assertFalse(e.should_intervene("break", 1000 + config.MIN_GAP_S - 1)[0])   # no faster exception
        self.assertTrue(e.should_intervene("break", 1000 + config.MIN_GAP_S + 1)[0])
        e.count = config.MAX_INTERVENTIONS_PER_SESSION
        self.assertIn("cap", e.should_intervene("quiz", 10 ** 6)[1])
        self.assertFalse(engine("control").should_intervene("quiz", 10 ** 6)[0])

    def test_quiz_clock_is_not_reset_by_other_cards(self):
        e = engine()
        e.last_quiz_time = 0
        e.last_intervention_time = config.QUIZ_EVERY_S - 10               # an explanation just now
        self.assertTrue(e.quiz_due(config.QUIZ_EVERY_S, reading_started=0))

    def test_slow_llm_falls_back_at_the_overall_deadline(self):
        """M10: however many retries the client makes, the learner waits at most LLM_DEADLINE_S."""
        class SlowClient(CaptureClient):
            def generate(self, itype, **slots):
                time.sleep(1.0)                                  # e.g. a retry after a timeout
                return super().generate(itype, **slots)
        e = engine(client=SlowClient())
        with mock.patch.object(config, "LLM_DEADLINE_S", 0.2):
            t0 = time.perf_counter()
            g = e.generate("flashcard", "load_factor")
            waited = time.perf_counter() - t0
        self.assertLess(waited, 0.8)
        self.assertEqual(g.source, "fallback")
        self.assertTrue(g.reason_code.startswith("deadline"))
        self.assertEqual(g.content, e.fallback("flashcard", "load_factor"))   # the authored card
        self.assertEqual(engine().generate("flashcard", "load_factor").source, "test")   # fast client unaffected

    def test_quiz_is_easier_right_after_overload(self):
        e = engine()
        self.assertEqual(e.quiz_difficulty("collision", now=1000), "standard")
        e.last_unproductive_time = 990
        self.assertEqual(e.quiz_difficulty("collision", now=1000), "easier")

    def test_every_concept_of_a_section_can_be_targeted(self):
        e = engine()
        picked = []
        for _ in range(4):
            c = e.choose_concept("flashcard", ["load_factor", "rehashing"])
            e.targeted[c] += 1
            picked.append(c)
        self.assertEqual(set(picked), {"load_factor", "rehashing"})

    def test_flashcard_recorded_against_concept_shown(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            pid = repo.get_or_create_participant("P01")
            sid = repo.create_session(pid, "adaptive", "hashing", "replay", "study")
            e = engine(repo=repo)
            e.session = {"session_id": sid, "condition": "adaptive"}
            iid = e.start("flashcard", "DISENGAGED", "state", ["collision"])
            for _ in range(100):
                if repo.get_intervention(iid)["status"] == "shown":
                    break
                import time; time.sleep(0.02)
            self.assertEqual(repo.get_intervention(iid)["concept_id"], "load_factor")   # model wrote about load factor
            repo.close()

    def test_test_questions_are_on_the_do_not_use_list(self):
        client = CaptureClient()
        e = engine(client=client)
        e.generate("quiz", "collision")
        reserved = Material("hashing").quizzes["retention"][0]["question"]
        self.assertIn(reserved, client.slots["previously_asked"])

    def test_source_records_provider_and_model(self):
        client = CaptureClient()
        client.last_model = "model-x"
        self.assertEqual(engine(client=client).generate("quiz", "collision").source, "test:model-x")

    def test_concept_from_label(self):
        e = engine()
        self.assertEqual(e.concept_from_label("Load Factor"), "load_factor")
        self.assertEqual(e.concept_from_label("open addressing with linear probing"), "linear_probing")
        self.assertIsNone(e.concept_from_label("photosynthesis"))

    def test_seeded_random_schedule(self):
        class NoYoke:
            def adaptive_schedule_of(self, p):
                return None
        a, note = random_schedule(NoYoke(), "P05", "hashing", 900)
        b, _ = random_schedule(NoYoke(), "P05", "hashing", 900)
        self.assertEqual(a, b)                                              # reproducible
        self.assertIn("seeded", note)
        self.assertEqual(len(a), config.RANDOM_DEFAULT_COUNT)
        demo, note = random_schedule(NoYoke(), "DEMO-user", "hashing", 900)       # not a study ID: seeded, no crash
        self.assertIn("no partner", note)
        self.assertEqual(len(demo), config.RANDOM_DEFAULT_COUNT)
        times = [t for t, _ in a]
        self.assertTrue(all(t2 - t1 >= config.MIN_GAP_S for t1, t2 in zip(times, times[1:])))


class LLMClientTests(unittest.TestCase):
    def test_claude_request_has_no_fallbacks_and_a_large_cap(self):
        """V3-9: Haiku 5.5 takes no server-side fallbacks; max_tokens leaves room for its thinking."""
        from types import SimpleNamespace
        from eeg_learning.interventions import ClaudeClient
        sent = {}
        card = {"generable": True, "reason": "", "concept": "c", "front": "Which slot?", "back": "Slot 7.",
                "expected_recall_seconds": 5, "difficulty": "easy"}

        class Messages:
            def create(self, **kw):
                sent.update(kw)
                return SimpleNamespace(stop_reason="end_turn",
                                       content=[SimpleNamespace(type="text", text=json.dumps(card))])
        client = ClaudeClient()
        client._client = SimpleNamespace(messages=Messages())
        slots = dict(concept_label="x", concepts_covered="x", previously_asked="(none)", material_excerpt="text")
        self.assertEqual(client.generate("flashcard", **slots)["back"], "Slot 7.")
        self.assertEqual(sent["model"], config.CLAUDE_MODEL)
        self.assertNotIn("fallbacks", sent)
        self.assertNotIn("betas", sent)
        self.assertGreaterEqual(sent["max_tokens"], 16000)

    def test_no_retired_gemini_model_is_configured(self):
        self.assertNotIn("gemini-3.5-flash", config.GEMINI_MODELS)


class PregenerateTests(unittest.TestCase):
    def test_pregenerate_fills_every_slot_and_passes_previously_asked(self):
        """V3-6: pregenerate goes through InterventionEngine.generate - every template slot is
        filled (quizzes used to fail on the missing 'difficulty') and the do-not-use list holds
        the reserved outcome questions and every question generated before."""
        from eeg_learning import pregenerate
        from eeg_learning.interventions import TEMPLATES
        m = Material("hashing")
        calls = []

        class FakeClient:
            provider, model, available = "fake", "fake-1", True

            def generate(self, itype, **slots):
                TEMPLATES[itype].format(**slots)               # KeyError if a slot is missing
                calls.append((itype, slots))
                if itype == "break":
                    return {"generable": True, "resumption_anchor": "a", "rest_instruction": "b", "suggested_seconds": 180}
                card = dict(m.fallback[itype][next(iter(m.fallback[itype]))])
                if itype == "quiz":
                    card["question"] = f"Generated question {len(calls)}?"
                return card
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d,                 mock.patch.object(pregenerate, "make_llm_client", lambda: FakeClient()),                 mock.patch("builtins.print"):
            out = pregenerate.main(["--material", "hashing", "--out", str(Path(d) / "p.json")])
            saved = json.loads((Path(d) / "p.json").read_text(encoding="utf-8"))
        concepts = ConceptLadder(m).order
        for itype in ("quiz", "explanation", "flashcard", "break"):
            self.assertEqual(set(saved[itype]), set(concepts), itype)
        self.assertEqual(out, saved)
        quiz_calls = [sl for t, sl in calls if t == "quiz"]
        self.assertTrue(all(sl["difficulty"] == "standard" for sl in quiz_calls))
        reserved = m.quizzes["immediate"][0]["question"]
        self.assertTrue(all(reserved in sl["previously_asked"] for sl in quiz_calls))
        self.assertIn("Generated question 1?", quiz_calls[1]["previously_asked"])    # earlier output listed


class ProducerTests(unittest.TestCase):
    def test_replay_session_calibrates_classifies_and_stops_at_the_end(self):
        files = [config.RECORDINGS_DIR / "eyes_closed2.csv", config.RECORDINGS_DIR / "eyes_open2.csv",
                 config.SYNTHETIC_DIR / "synthetic_demo_struggling.csv"]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            sid = repo.create_session(repo.get_or_create_participant("DEMO-test"), "adaptive", "hashing", "replay")
            EEGProducer(sid, ReplaySource(files, speed=400), repo, replay_phases(files[:2])).run()
            rows = [r["feature_name"] for r in repo.table("baselines", sid)]
            self.assertEqual(rows, [*config.FEATURES] + ["tar_delta_slope"] * config.TAR_DELTA_REGRESSION
                             + ["blink_rate_ref"])                           # + slope row + reading blink rate (hybrid)
            states = [r["state"] for r in repo.read_new_states(sid)]
            self.assertIn("OVERLOAD", states)
            self.assertIn("BREAK", states)
            self.assertIn("Recording finished", repo.get_system_state(sid)["detail"])
            epochs = repo.table("eeg_epochs", sid)
            self.assertGreater(len([e for e in epochs if e["phase"] == "task"]), 150)
            repo.close()

    def test_epochs_while_a_card_or_break_is_on_screen_are_flagged_and_not_used(self):
        """M2: answering a card or resting is not reading; those epochs do not confirm a state."""
        import time as _time
        import numpy as np
        from eeg_learning.classifier import Baseline
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            sid = repo.create_session(repo.get_or_create_participant("DEMO-test"), "adaptive", "hashing", "replay")
            repo.set_system_state(sid, "STREAMING")
            means = {f: 1.0 for f in config.FEATURES}
            p = EEGProducer(sid, ReplaySource([config.RECORDINGS_DIR / "eyes_open2.csv"]), repo,
                            baseline=Baseline(means, {f: 0.1 for f in config.FEATURES}))
            epoch = np.random.default_rng(0).normal(0, 40, config.FS * config.EPOCH_SECONDS)
            self.assertFalse(repo.screen_busy(sid))
            p.process_epoch(epoch, -2.0, 0)                                  # M7: dropped, not classified
            self.assertEqual(len(p.classifier._window), 0)
            p.process_epoch(epoch, 0.0, 0)                                   # nothing on screen
            iid = repo.write_intervention(sid, "OPTIMAL", "timer", "quiz", "c")
            repo._exec("UPDATE interventions SET status='shown', shown_at=? WHERE intervention_id=?", (_time.time(), iid))
            self.assertTrue(repo.screen_busy(sid))
            p.process_epoch(epoch, 2.0, 0)                                   # card on screen
            repo.close_intervention(iid, "answered")
            repo.set_paused_until(sid, _time.time() + 60)
            self.assertTrue(repo.screen_busy(sid))                         # accepted break running
            p.process_epoch(epoch, 4.0, 0)
            repo.set_paused_until(sid, 0)
            self.assertFalse(repo.screen_busy(sid))
            rows = [e for e in repo.table("eeg_epochs", sid) if e["phase"] == "task"]
            self.assertEqual([e["on_screen"] for e in rows], [0, 1, 1])
            self.assertEqual(list(p.classifier._window)[1:], ["R", "R"])     # counted as rejected
            self.assertEqual(len(p.classifier._window), 3)                   # time still runs
            first = repo.table("eeg_epochs", sid)[0]                         # M7: the first one was dropped
            self.assertEqual((first["phase"], first["confirmed_state"]), ("calibration_transition", None))
            repo.close()

    def test_baseline_reuse_needs_same_participant_and_recent_session(self):
        """v2 N7: another participant's or a stale baseline is refused (the part recalibrates)."""
        from eeg_learning import producer
        from eeg_learning.classifier import Baseline
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            db = Path(d) / "t.db"
            repo = SessionRepository(db)
            p1, p2 = repo.get_or_create_participant("P01"), repo.get_or_create_participant("P02")
            old = repo.create_session(p1, "adaptive", "hashing", "replay", "study")
            repo.write_baseline(old, Baseline({f: 1.0 for f in config.FEATURES}, {f: 0.1 for f in config.FEATURES}))
            self.assertEqual(repo.baseline_reusable(old, p1)[0], True)
            self.assertIn("another participant", repo.baseline_reusable(old, p2)[1])
            self.assertIn("min old", repo.baseline_reusable(old, p1, now=time.time() + 3 * 3600)[1])
            self.assertIn("no baseline", repo.baseline_reusable(999, p1)[1])
            other = repo.create_session(p2, "random", "amortised", "replay", "study")
            repo.close()
            # producer: P02's part asked to reuse P01's baseline with only a task file -> refused
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                producer.main(["--session", str(other), "--db", str(db), "--source", "replay", "--baseline-session",
                               str(old), "--files", str(config.SYNTHETIC_DIR / "synthetic_demo_struggling.csv")])

    def test_disconnect_resets_classifier_evidence(self):
        """M9: after a dropout the decision window and run counters start again."""
        from eeg_learning.classifier import Baseline
        from eeg_learning.processing import FeatureSet
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            sid = repo.create_session(repo.get_or_create_participant("DEMO-test"), "adaptive", "hashing", "replay")
            means = {f: 1.0 for f in config.FEATURES}
            p = EEGProducer(sid, ReplaySource([config.RECORDINGS_DIR / "eyes_open2.csv"]), repo,
                            baseline=Baseline(means, {f: 0.1 for f in config.FEATURES}))
            high = FeatureSet(0, 3, 1, 1, 3.0, 3.0, 1.0, 20, eng=1.0)       # TAR far above baseline
            for _ in range(5):
                p.classifier.update(high)
            self.assertEqual(len(p.classifier._window), 5)
            p.on_gap()
            self.assertEqual(len(p.classifier._window), 0)
            self.assertEqual((p.classifier._pending_count, p.classifier._epochs_unproductive), (0, 0))
            repo.close()

    def test_bad_checksums_are_logged_and_reported(self):
        """M8: the parser's bad-checksum count reaches the database and the session report."""
        from eeg_learning.acquisition import ThinkGearPacketParser
        from eeg_learning.reporting import MetacognitiveReporter
        parser = ThinkGearPacketParser()
        good = bytes([0xAA, 0xAA, 0x04, 0x80, 0x02, 0x00, 0x10])
        good += bytes([(~sum(good[3:])) & 0xFF])
        bad = good[:-1] + bytes([(good[-1] + 1) & 0xFF])
        raws, _ = parser.feed(good + bad + good)
        self.assertEqual((len(raws), parser.bad_checksums), (2, 1))

        class Client:
            bad_checksums = 3
            def describe(self):
                return "fake serial"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            sid = repo.create_session(repo.get_or_create_participant("DEMO-test"), "adaptive", "hashing", "serial")
            p = EEGProducer(sid, Client(), repo)
            with self.assertLogs("producer", "WARNING"):
                p._publish_status()
            self.assertEqual(repo.get_system_state(sid)["bad_checksums"], 3)
            self.assertEqual(MetacognitiveReporter(sid, repo).generate()["bad_checksums"], 3)
            repo.close()

    def test_disengaged_transition_logs_the_engagement_index(self):
        """v2 N11: DISENGAGED is decided on eng = beta / (alpha + theta), so that is what is logged."""
        from eeg_learning.classifier import State
        from eeg_learning.producer import TRIGGER_FEATURE
        self.assertEqual(TRIGGER_FEATURE[State.DISENGAGED], "eng")

    def test_replay_source_ends(self):
        import time
        src = ReplaySource([config.RECORDINGS_DIR / "eyes_open2.csv"], speed=1000)
        src.connect()
        deadline = time.monotonic() + 10
        with self.assertRaises(RecordingFinished):
            while time.monotonic() < deadline:                      # 134 s of data at 1000x: ~0.13 s
                src.read_chunk()


class MarkingAndStatsTests(unittest.TestCase):
    def test_negation(self):
        req = ["must not be used with negative weights"]
        self.assertEqual(score_answer("Dijkstra must not be used with negative weights", req), 1.0)
        self.assertEqual(score_answer("Dijkstra must be used with negative weights", req), 0.0)
        self.assertEqual(score_answer("it can't be used when weights are negative", req), 1.0)

    def test_rm_anova_matches_hand_computation(self):
        wide = pd.DataFrame({"a": [1, 2, 3, 4], "b": [2, 3, 5, 5], "c": [3, 5, 6, 8]})
        r = rm_anova(wide)
        # by hand: grand mean 3.917; SS_cond = 18.167 (df 2); SS_subjects = 22.917;
        # SS_total = 42.917 -> SS_error = 1.833 (df 6); F = 9.083 / 0.3056 = 29.73
        self.assertAlmostEqual(r["rm_anova_F"], 29.73, places=1)
        self.assertAlmostEqual(r["partial_eta_sq"], 18.167 / (18.167 + 1.833), places=2)
        self.assertLess(r["rm_anova_p"], 0.001)
        self.assertTrue(0.5 <= r["gg_epsilon"] <= 1.0)

    def test_blind_marking_roundtrip(self):
        from eeg_learning import marking
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            pid = repo.get_or_create_participant("P01")
            sid = repo.create_session(pid, "adaptive", "hashing", "replay", "study")
            q = Material("hashing").quizzes["immediate"]
            answers = [{"question": it["question"], "answer": "x", "score": 0.0} for it in q]
            qid = repo.write_quiz(sid, pid, "hashing", "immediate", 0.0, len(q), answers)
            out = Path(d) / "bm"
            self.assertEqual(marking.export(repo, out, seed=1), len(q))
            rows = list(csv.DictReader(open(out / "answers_to_mark.csv", encoding="utf-8")))
            self.assertNotIn("P01", json.dumps(rows))                       # blind: no participant
            self.assertTrue(any("Rubric:" in r["required_ideas"] for r in rows))  # rubric line reaches markers
            for r in rows:
                r["mark"] = "1"
            with open(out / "marked.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
            self.assertEqual(marking.import_marks(repo, out / "marked.csv", "M1", out / "KEY_do_not_give_to_markers.csv"), len(q))
            quiz = [x for x in repo.table("quiz_results") if x["quiz_id"] == qid][0]
            self.assertEqual(quiz_pct(quiz, pd.DataFrame(repo.table("human_marks"))), 100.0)
            repo.close()


if __name__ == "__main__":
    unittest.main()
