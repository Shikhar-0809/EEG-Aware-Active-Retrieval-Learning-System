"""Web app tests: Flask test client, temporary database, no real producer process, no AI calls."""
import contextlib
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from eeg_learning import app as app_module
from eeg_learning import config


class FakeProducer:
    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


class OfflineClient:
    provider = "test"
    available = False          # forces the pre-written fallback cards


PIN = {"X-Researcher-PIN": "432109"}


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        patches = [
            mock.patch.object(app_module.subprocess, "Popen", lambda *a, **k: FakeProducer()),
            mock.patch.object(app_module, "make_llm_client", lambda: OfflineClient()),
            mock.patch.object(app_module.SessionRuntime, "_poll_loop", lambda self: None),   # ticks driven by the test
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, config, "RESEARCHER_PIN", config.RESEARCHER_PIN)
        config.RESEARCHER_PIN = "432109"
        self.app = app_module.create_app(Path(self.tmp.name) / "t.db")
        self.c = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    # helpers
    def post(self, url, body):
        return self.c.post(url, data=json.dumps(body), content_type="application/json")

    def runtime(self):
        # the active SessionRuntime lives in the app's closure; reach it through a view function's closure
        for cell in self.app.view_functions["status"].__closure__:
            v = cell.cell_contents
            if isinstance(v, dict) and "rt" in v:
                return v["rt"]
        raise AssertionError("runtime not found")

    def streaming(self, rt):
        rt.repo.set_system_state(rt.session_id, "STREAMING")
        rt.repo.write_state(rt.session_id, "OPTIMAL", None, None, "initial held state")
        rt._tick()

    def wait_shown(self, rt, iid):
        for _ in range(100):
            if rt.repo.get_intervention(iid)["status"] == "shown":
                return
            time.sleep(0.05)
        self.fail("card never shown")

    def finish_part(self, rt=None):
        self.post("/api/session/end", {})
        self.assertEqual(self.post("/api/tlx", {k: 50 for k in ("mental", "physical", "temporal", "performance",
                                                                 "effort", "frustration")}).status_code, 200)
        return self.post("/api/quiz/immediate", {"answers": {"0": "an answer"}})


class EnvFileTests(unittest.TestCase):
    def test_env_file_is_loaded_without_overriding_and_returns_names_only(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"ALREADY_SET": "keep"}, clear=False):
            import os
            env = Path(d) / ".env"
            env.write_text("GEMINI_API_KEY=not-a-real-key-123\nALREADY_SET=other\n# comment\nEMPTY=\n", encoding="utf-8")
            os.environ.pop("GEMINI_API_KEY", None)
            names = app_module.load_env(env)
            self.assertEqual(names, ["GEMINI_API_KEY"])                      # names, not values
            self.assertEqual(os.environ["GEMINI_API_KEY"], "not-a-real-key-123")
            self.assertEqual(os.environ["ALREADY_SET"], "keep")              # the environment wins
            self.assertEqual(app_module.load_env(Path(d) / "missing.env"), [])


class OptionsAndValidationTests(AppTestCase):
    def test_researcher_endpoints_need_the_pin(self):
        """V3-18: conditions, live state and study reports are behind the researcher PIN."""
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        sid = self.runtime().session_id
        for url in ("/api/visit/P01", "/api/monitor", f"/api/report?session_id={sid}&researcher=1"):
            for headers in ({}, {"X-Researcher-PIN": "0000"}):
                self.assertEqual(self.c.get(url, headers=headers).status_code, 403, (url, headers))
            self.assertEqual(self.c.get(url, headers=PIN).status_code, 200, url)
        self.assertNotIn("432109", open(app_module.__file__, encoding="utf-8").read())

    def test_wrong_pins_lock_out_and_short_pins_are_ignored(self):
        """V3-18 follow-up: brute-force guard and minimum length."""
        for _ in range(config.PIN_MAX_FAILURES):
            self.assertEqual(self.c.get("/api/monitor", headers={"X-Researcher-PIN": "000000"}).status_code, 403)
        self.assertEqual(self.c.get("/api/monitor", headers=PIN).status_code, 429)     # even the right one
        with mock.patch.object(app_module.time, "time", lambda: 1e12):
            self.assertEqual(self.c.get("/api/monitor", headers=PIN).status_code, 200)  # lock expires
        with mock.patch.object(config, "RESEARCHER_PIN", "12"), contextlib.redirect_stdout(io.StringIO()) as out:
            c = app_module.create_app(Path(self.tmp.name) / "v.db").test_client()
        self.assertIn("ignored", out.getvalue())
        self.assertEqual(c.get("/api/monitor", headers={"X-Researcher-PIN": "12"}).status_code, 403)

    def test_pin_comes_from_env_file_or_is_random(self):
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / ".env"
            env.write_text('# comment\nEEG_RESEARCHER_PIN="2468"\n', encoding="utf-8")
            self.assertEqual(config._dotenv(env)["EEG_RESEARCHER_PIN"], "2468")
            self.assertEqual(config._dotenv(Path(d) / "missing"), {})
        with mock.patch.object(config, "RESEARCHER_PIN", ""), contextlib.redirect_stdout(io.StringIO()) as out:
            c = app_module.create_app(Path(self.tmp.name) / "u.db").test_client()
        printed = out.getvalue().split()[-1]
        self.assertEqual(c.get("/api/monitor", headers={"X-Researcher-PIN": printed}).status_code, 200)
        self.assertEqual(c.get("/api/monitor").status_code, 403)

    def test_options(self):
        o = self.c.get("/api/options").get_json()
        self.assertEqual(len(o["materials"]), 3)
        self.assertTrue(o["replays"][0]["id"].startswith("synthetic"))
        kinds = {r["id"]: r["kind"] for r in o["replays"]}                  # the source list labels REAL vs SYNTHETIC
        self.assertEqual(kinds["synthetic_all_states"], "synthetic")
        self.assertEqual(kinds["reading_task"], "real")
        self.assertEqual({k for k, v in app_module.DEMO_REPLAYS.items() if v[1].startswith("recordings/")},
                         {k for k, v in kinds.items() if v == "real"})

    def test_invalid_requests_return_json_errors(self):
        cases = [({"mode": "x"}, "mode"), ({"mode": "demo", "source": "usb"}, "source"),
                 ({"mode": "demo", "source": "replay", "speed": "fast"}, "speed"),
                 ({"mode": "demo", "source": "replay", "speed": 99}, "speed"),
                 ({"mode": "demo", "source": "replay", "replay": "nope"}, "recording"),
                 ({"mode": "demo", "condition": "magic"}, "condition"),
                 ({"mode": "study", "participant": "abc"}, "Participant")]
        for body, word in cases:
            r = self.post("/api/session/start", body)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn(word.lower(), r.get_json()["error"].lower())
        r = self.c.post("/api/session/start", data="not json", content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.c.post("/api/session/end").status_code, 409)       # no session yet


class StudyVisitTests(AppTestCase):
    def test_adaptive_part_end_to_end(self):
        r = self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"}).get_json()
        self.assertEqual(r["part"]["condition"], "adaptive")                    # plan(1) starts adaptive
        self.assertFalse(r["show_state_panel"])
        rt = self.runtime()
        self.streaming(rt)
        rt.repo.write_state(rt.session_id, "OVERLOAD", "tar", 4.0, "test")
        rt._tick()
        st = self.c.get("/api/status").get_json()
        self.assertIsNone(st["condition"])
        self.assertNotIn("cognitive_state", st)                                 # never shown in a study
        for _ in range(50):                                                     # card generated on a thread
            iv = self.c.get("/api/status").get_json()["intervention"]
            if iv and iv["ready"]:
                break
            time.sleep(0.05)
        self.assertEqual(iv["type"], "explanation")
        self.assertEqual(self.post(f"/api/intervention/{iv['id']}/respond", {}).status_code, 200)
        again = self.post(f"/api/intervention/{iv['id']}/respond", {})
        self.assertEqual(again.status_code, 409)                                # one answer per card
        # V3-7: the outcome quiz cannot be read or submitted before the reading ends
        self.assertEqual(self.c.get("/api/quiz/immediate").status_code, 409)
        self.assertEqual(self.post("/api/quiz/immediate", {"answers": {"0": "x"}}).status_code, 409)
        self.assertFalse(rt.repo.has_quiz(rt.session_id, "immediate"))
        # TLX validation, then quiz once only
        self.post("/api/session/end", {})
        self.assertEqual(self.c.get("/api/quiz/immediate").status_code, 200)
        self.assertIsNotNone(rt.repo.get_session(rt.session_id)["reading_s"])        # N12: time on task saved
        self.assertEqual(self.post("/api/tlx", {"mental": 50}).status_code, 400)
        self.assertEqual(self.post("/api/tlx", {k: 150 for k in ("mental", "physical", "temporal", "performance",
                                                                 "effort", "frustration")}).status_code, 400)
        q = self.finish_part()
        self.assertEqual(q.status_code, 200)
        self.assertEqual(self.post("/api/tlx", {k: 10 for k in ("mental", "physical", "temporal", "performance",
                                                                "effort", "frustration")}).status_code, 409)   # V3-8
        self.assertEqual(len(rt.repo.table("nasa_tlx", rt.session_id)), 1)
        self.assertEqual(q.get_json()["visit"]["next"]["part"], 2)
        self.assertEqual(self.post("/api/quiz/immediate", {"answers": {"0": "x"}}).status_code, 409)
        self.assertEqual(self.c.get(f"/api/report?session_id={rt.session_id}").status_code, 403)
        self.assertEqual(self.c.get(f"/api/report?session_id={rt.session_id}&researcher=1", headers=PIN).status_code, 200)

    def test_card_closed_after_timeout_rejects_answer(self):
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        rt = self.runtime()
        self.streaming(rt)
        iid = rt.engine.start("quiz", "OPTIMAL", "state", rt._section_concepts())
        for _ in range(50):
            if rt.repo.get_intervention(iid)["status"] == "shown":
                break
            time.sleep(0.05)
        rt.engine.close(iid, "timed_out")
        r = self.post(f"/api/intervention/{iid}/respond", {"answer": "late"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("timed out", r.get_json()["error"])

    def test_simultaneous_answers_accept_exactly_one(self):
        """V3-5: five concurrent posts to one card -> one 200, four 409, one response, one box move."""
        import threading
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        rt = self.runtime()
        self.streaming(rt)
        iid = rt.engine.start("quiz", "OPTIMAL", "state", rt._section_concepts())
        self.wait_shown(rt, iid)
        concept = rt.repo.get_intervention(iid)["concept_id"]
        reps_before = rt.ladder.states[concept].repetitions
        barrier, codes = threading.Barrier(5), []

        def answer():
            client = self.app.test_client()
            barrier.wait()
            codes.append(client.post(f"/api/intervention/{iid}/respond", data=json.dumps({"answer": "slot 7"}),
                                      content_type="application/json").status_code)
        threads = [threading.Thread(target=answer) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(codes), [200, 409, 409, 409, 409])
        self.assertEqual(len([r for r in rt.repo.responses_for(rt.session_id) if r["intervention_id"] == iid]), 1)
        self.assertEqual(rt.ladder.states[concept].repetitions, reps_before + 1)
        self.assertEqual(rt.repo.get_intervention(iid)["status"], "answered")

    def test_status_does_not_leak_the_answer_key(self):
        """V3-13: the participant's status poll carries the question but no answer fields."""
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        rt = self.runtime()
        self.streaming(rt)
        iid = rt.engine.start("quiz", "OPTIMAL", "state", rt._section_concepts())
        self.wait_shown(rt, iid)
        self.assertIn("answer_key", rt.repo.get_intervention(iid)["content"])          # stored in full
        content = self.c.get("/api/status").get_json()["intervention"]["content"]
        self.assertTrue(content["question"])
        self.assertFalse(app_module.ANSWER_FIELDS & set(content))
        self.assertIn("answer_key", self.c.get("/api/monitor", headers=PIN).get_json()["live"]["intervention"]["content"])
        r = self.post(f"/api/intervention/{iid}/respond", {"answer": "x"}).get_json()
        self.assertIn("answer_key", r)                                                  # shown after answering

    def test_malformed_answer_does_not_use_up_the_card(self):
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        rt = self.runtime()
        self.streaming(rt)
        iid = rt.engine.start("quiz", "OPTIMAL", "state", rt._section_concepts())
        self.wait_shown(rt, iid)
        self.assertEqual(self.post(f"/api/intervention/{iid}/respond", {"answer": 7}).status_code, 400)
        self.assertEqual(self.post(f"/api/intervention/{iid}/respond", {"answer": "seven"}).status_code, 200)

    def test_quiz_timer_fires_without_state_change(self):
        with mock.patch.object(config, "QUIZ_EVERY_S", 0), mock.patch.object(config, "MIN_GAP_S", 0), \
                mock.patch.object(config, "HARD_MIN_GAP_S", 0):
            self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
            rt = self.runtime()
            self.streaming(rt)
            ivs = rt.repo.interventions_for(rt.session_id)
            self.assertEqual([(i["intervention_type"], i["trigger_kind"]) for i in ivs], [("quiz", "timer")])

    def test_unknown_to_optimal_is_not_a_quiz_trigger(self):
        """V3-3: confirming OPTIMAL out of UNKNOWN is not a state change of the learner; UNKNOWN
        (e.g. after a BREAK timeout) has no card; the quiz timer still runs in UNKNOWN."""
        with mock.patch.object(config, "MIN_GAP_S", 0), mock.patch.object(config, "HARD_MIN_GAP_S", 0),                 mock.patch.object(config, "POST_INTERVENTION_SUPPRESS_S", 0):
            self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
            rt = self.runtime()
            rt.repo.set_system_state(rt.session_id, "STREAMING")
            rt.repo.write_state(rt.session_id, "UNKNOWN", None, None, "initial held state")
            with mock.patch.object(config, "QUIZ_EVERY_S", 0):
                rt._tick()                                        # timer runs in UNKNOWN
            rt.engine.close(rt.engine.active_id, "answered")
            for st in ("OPTIMAL", "BREAK", "UNKNOWN"):
                rt.repo.write_state(rt.session_id, st, None, None, "test")
                rt._tick()
                for _ in range(100):                             # cards are generated on a thread
                    if not rt.engine.generating:
                        break
                    time.sleep(0.02)
            kinds = [(i["intervention_type"], i["trigger_kind"]) for i in rt.repo.interventions_for(rt.session_id)]
            self.assertEqual(kinds, [("quiz", "timer"), ("break", "state")])   # no quiz for UNKNOWN -> OPTIMAL
            self.assertIsNone(rt.unserved_state)                                # no card for UNKNOWN

    def test_dropout_pauses_the_reading_timer_and_holds_cards(self):
        """Item 1: while the producer reports PAUSED (dropout), no card starts and reading time stops."""
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        rt = self.runtime()
        self.streaming(rt)
        with mock.patch.object(config, "QUIZ_EVERY_S", 0):                       # a quiz is due from now on
            rt.repo.set_system_state(rt.session_id, "PAUSED", "Signal lost", "dropout")
            elapsed = rt.reading_elapsed_s
            for _ in range(3):
                time.sleep(0.02)
                rt._tick()
            self.assertEqual(rt.reading_elapsed_s, elapsed)
            self.assertEqual(rt.repo.interventions_for(rt.session_id), [])
            status = self.c.get("/api/status").get_json()["system"]
            self.assertEqual((status["state"], status["phase"]), ("PAUSED", "dropout"))
            rt.repo.set_system_state(rt.session_id, "STREAMING")              # data is back
            time.sleep(0.02)
            rt._tick()
            self.assertGreater(rt.reading_elapsed_s, elapsed)
            self.assertEqual([i["trigger_kind"] for i in rt.repo.interventions_for(rt.session_id)], ["timer"])

    def test_later_part_reuses_only_a_recent_baseline(self):
        """v2 N7: part 2 reuses part 1's baseline only while it is recent; otherwise it recalibrates."""
        from eeg_learning.classifier import Baseline
        cmds = []
        with mock.patch.object(app_module.subprocess, "Popen", lambda cmd, *a, **k: cmds.append(cmd) or FakeProducer()):
            for who, age_h in (("P01", 0), ("P02", 3)):
                self.post("/api/session/start", {"mode": "study", "participant": who, "source": "replay"})
                rt = self.runtime()
                rt.repo.write_baseline(rt.session_id, Baseline({f: 1.0 for f in config.FEATURES}, {f: 0.1 for f in config.FEATURES}))
                rt.repo._exec("UPDATE sessions SET started_at=started_at-? WHERE session_id=?", (age_h * 3600, rt.session_id))
                self.streaming(rt)
                self.finish_part()
                self.post("/api/session/start", {"mode": "study", "participant": who, "source": "replay"})
                self.post("/api/session/end", {})
        self.assertIn("--baseline-session", cmds[1])             # P01 part 2: fresh baseline reused
        self.assertNotIn("--baseline-session", cmds[3])          # P02 part 2: 3 h old -> recalibrate
        calib = str(config.DATA_DIR / app_module.CALIBRATION_REPLAY[0])
        self.assertNotIn(calib, cmds[1])                          # reused: task file only
        self.assertIn(calib, cmds[3])                             # recalibrates: calibration recordings again

    def test_random_condition_is_yoked_to_another_participants_adaptive_part(self):
        # P01 completes an adaptive part with two cards
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        rt = self.runtime()
        self.streaming(rt)
        for kind in ("explanation", "quiz"):
            rt.repo.write_intervention(rt.session_id, "OVERLOAD", "state", kind, "collision")
        self.finish_part()
        # V3-17: P03's fixed partner is P01 (same reading, hashing). P03 does control and its own
        # (card-free) adaptive part first; its random part must replay P01's cards, not its own.
        for _ in range(2):
            self.post("/api/session/start", {"mode": "study", "participant": "P03", "source": "replay"})
            self.streaming(self.runtime())
            self.finish_part()
        r = self.post("/api/session/start", {"mode": "study", "participant": "P03", "source": "replay"}).get_json()
        self.assertEqual(r["part"]["condition"], "random")
        rt3 = self.runtime()
        self.streaming(rt3)
        self.assertIn("partner P01", rt3.random_plan_note)
        shown = [(i["intervention_type"], i["trigger_kind"]) for i in rt3.repo.interventions_for(rt3.session_id)]
        pending = [k for _, k in rt3.random_plan]
        self.assertEqual([k for k, _ in shown] + pending, ["explanation", "quiz"])   # same cards, same order
        self.assertTrue(all(kind == "random" for _, kind in shown))
        self.post("/api/session/end", {})
        # P02 has no partner in the plan: seeded fallback, not P01's part, and the note says why
        r = self.post("/api/session/start", {"mode": "study", "participant": "P02", "source": "replay"}).get_json()
        self.assertEqual(r["part"]["condition"], "random")
        rt2 = self.runtime()
        self.streaming(rt2)
        self.assertIn("seeded schedule", rt2.random_plan_note)
        self.assertIn("no partner", rt2.random_plan_note)
        shown = [i["trigger_kind"] for i in rt2.repo.interventions_for(rt2.session_id)]
        self.assertTrue(all(kind == "random" for kind in shown))


class RetentionTests(AppTestCase):
    def finished_part(self, pid="P01"):
        self.post("/api/session/start", {"mode": "study", "participant": pid, "source": "replay"})
        self.streaming(self.runtime())
        self.finish_part()

    def age(self, hours):
        self.runtime().repo._exec("UPDATE sessions SET started_at=started_at-?", (hours * 3600,))

    def retention_rows(self):
        return [r for r in self.runtime().repo.table("quiz_results") if r["quiz_type"] == "retention"]

    def test_retention_has_its_own_page(self):
        page = self.c.get("/retention")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'id="ret-participant"', page.data)
        self.assertIn(b"/static/retention.js", page.data)
        page.close()
        index = self.c.get("/")
        self.assertIn(b'href="/retention"', index.data)
        index.close()

    def test_retention_requires_existing_participant_and_saves_once(self):
        self.assertEqual(self.c.get("/api/retention/P07").status_code, 404)
        self.assertEqual(self.post("/api/retention/P07", {"answers": {}}).status_code, 404)
        self.finished_part()
        self.age(48)
        r = self.c.get("/api/retention/P01").get_json()
        self.assertEqual(len(r["blocks"]), 1)
        self.assertIsNone(r["warning"])
        self.assertEqual(r["blocks"][0]["opens_in_h"], 0)
        mid = r["blocks"][0]["material_id"]
        self.assertEqual(self.post("/api/retention/P01", {"answers": {mid: {"0": "x"}}}).get_json()["saved"], 1)
        self.assertAlmostEqual(self.retention_rows()[0]["hours_since"], 48, delta=0.1)   # hours stored
        self.assertEqual(self.post("/api/retention/P01", {"answers": {mid: {"0": "x"}}}).get_json()["saved"], 0)
        self.assertEqual(self.post("/api/retention/P01", {"answers": "bad"}).status_code, 400)

    def test_early_retention_is_refused_and_does_not_block_the_48h_quiz(self):
        """V3-4 (COMPARISON_REPORT B:app.py:688-701): before 40 h -> 409, nothing saved; at 48 h it saves."""
        self.finished_part()
        r = self.c.get("/api/retention/P01").get_json()
        self.assertIn("opens 40 h after", r["warning"])
        self.assertGreater(r["blocks"][0]["opens_in_h"], 39)
        mid = r["blocks"][0]["material_id"]
        early = self.post("/api/retention/P01", {"answers": {mid: {"0": "early"}}})
        self.assertEqual(early.status_code, 409)
        self.assertIn("Too early for the retention quiz", early.get_json()["error"])
        self.assertIn("Nothing was saved", early.get_json()["error"])
        self.assertEqual(self.retention_rows(), [])
        self.age(39.5)                                                           # ~39.5 h: still refused
        self.assertEqual(self.post("/api/retention/P01", {"answers": {mid: {"0": "early"}}}).status_code, 409)
        self.age(8.5)                                                            # ~48 h: the real quiz
        self.assertFalse(self.c.get("/api/retention/P01").get_json()["blocks"][0]["already_taken"])
        ok = self.post("/api/retention/P01", {"answers": {mid: {"0": "real"}}})
        self.assertEqual((ok.status_code, ok.get_json()["saved"]), (200, 1))
        rows = self.retention_rows()
        self.assertEqual(len(rows), 1)
        self.assertGreaterEqual(rows[0]["hours_since"], 48)
        self.assertIn("real", rows[0]["answers_json"])


class ValidationModeTests(AppTestCase):
    def test_validation_session_blocks(self):
        self.assertEqual(self.post("/api/session/start", {"mode": "validation", "source": "replay",
                                                           "participant": "P01"}).status_code, 400)   # V-codes only
        r = self.post("/api/session/start", {"mode": "validation", "source": "replay", "participant": "v3"}).get_json()
        self.assertEqual(r["participant"], "V03")
        self.assertEqual(sorted(r["validation_blocks"]), sorted(config.VALIDATION_BLOCKS))
        self.assertEqual(r["validation_blocks"], app_module.validation_order("V03"))     # reproducible order
        self.assertFalse(r["show_state_panel"])
        rt = self.runtime()
        self.assertEqual(rt.session["condition"], "control")
        self.assertIsNone(rt.reading_limit_s)                                            # no 15-min timer
        st = self.c.get("/api/status").get_json()
        self.assertFalse(st["show_state_panel"])                                         # blind to own state
        self.assertTrue(self.c.get("/api/validation/passage").get_json()["text"].startswith("Every Sunday"))
        b = r["validation_blocks"][0]
        self.assertEqual(self.post("/api/validation/block", {"position": 0, "block": "nap", "action": "start"}).status_code, 400)
        self.assertEqual(self.post("/api/validation/block", {"position": 0, "block": b, "action": "start"}).status_code, 200)
        self.assertEqual(self.post("/api/validation/block", {"position": 0, "block": b, "action": "end",
                                                             "performance": {"hits": 3}}).status_code, 200)
        rows = rt.repo.validation_blocks(rt.session_id)
        self.assertEqual(len(rows), 1)
        self.assertIsNotNone(rows[0]["ended_at"])
        self.assertIn('"hits": 3', rows[0]["performance_json"])

    def test_block_order_is_balanced_over_four_people(self):
        orders = [app_module.validation_order(f"V{n:02d}") for n in range(1, 5)]
        for pos in range(4):
            self.assertEqual(sorted(o[pos] for o in orders), sorted(config.VALIDATION_BLOCKS))
        pairs = {(o[i], o[i + 1]) for o in orders for i in range(3)}
        self.assertEqual(len(pairs), 12)                     # every block follows every other once

    def test_block_route_refused_outside_validation(self):
        self.post("/api/session/start", {"mode": "demo", "source": "replay"})
        self.assertEqual(self.post("/api/validation/block", {"position": 0, "block": "two_back",
                                                             "action": "start"}).status_code, 409)


if __name__ == "__main__":
    unittest.main()


class FuzzTests(AppTestCase):
    """Item 12: bad input must give a 4xx with a message, never a 500."""
    BAD_VALUES = (None, "x", -1, 10 ** 30, 1e308, [], [1, 2], {}, {"a": {"b": 1}}, True, "\x00" * 5, "9" * 5000)
    POSTS = ("/api/session/start", "/api/progress", "/api/intervention/1/respond", "/api/intervention/999999/respond",
             "/api/intervention/99999999999999999999999/respond",
             "/api/break/end", "/api/session/end", "/api/tlx", "/api/quiz/immediate", "/api/retention/P01",
             "/api/retention/xx", "/api/validation/block")
    FIELDS = ("mode", "participant", "source", "condition", "material", "replay", "port", "speed", "minutes",
              "section", "scroll", "position", "answer", "answers", "status", "correct", "mental", "physical",
              "temporal", "performance", "effort", "frustration", "block", "state", "kind", "action", "seconds")
    GETS = ("/api/visit/xx", "/api/visit/P0", "/api/visit/P99999999999999999999", "/api/retention/xx",
            "/api/retention/P99999999999999999999", "/api/report?session_id=abc", "/api/report?session_id=-5",
            "/api/report?session_id=99999999999999999999999", "/api/validation/passage?index=abc",
            "/api/quiz/immediate", "/api/status", "/api/options")

    def bodies(self):
        yield "not json"
        for raw in ([], None, "text", 5):
            yield raw
        for f in self.FIELDS:
            for v in self.BAD_VALUES:
                yield {f: v}
        yield {"mode": "demo", "source": "replay", "speed": "fast", "minutes": -3}
        yield {"mode": "study", "participant": "P01", "source": "serial", "port": ["COM1"]}
        yield {"answers": {"0": ["a"], "1": 5, "x": None}}
        yield {"answers": ["a", "b"]}

    def send(self, url, body):
        if body == "not json":
            return self.c.post(url, data="{oops", content_type="application/json")
        return self.post(url, body)

    def check_all(self, where):
        bad = []
        for url in self.GETS:
            r = self.c.get(url, headers=PIN)
            if r.status_code >= 500:
                bad.append(f"{where} GET {url} -> {r.status_code}")
        for url in self.POSTS:
            for body in self.bodies():
                if url == "/api/session/start" and isinstance(body, dict) and body.get("mode") in ("demo", "study") \
                        and "participant" not in body and body.get("source") == "replay":
                    continue                                 # a valid demo start; covered elsewhere
                r = self.send(url, body)
                if r.status_code >= 500:
                    bad.append(f"{where} POST {url} {str(body)[:80]} -> {r.status_code}")
                elif r.status_code >= 400:
                    self.assertIn("error", r.get_json() or {}, f"{url} {body}: no error message")
        return bad

    def test_no_endpoint_returns_500_on_bad_input(self):
        bad = self.check_all("no session")
        self.post("/api/session/start", {"mode": "demo", "source": "replay"})
        self.streaming(self.runtime())
        bad += self.check_all("demo session")
        self.assertEqual(bad, [], "\n".join(bad[:40]))


class ShortBlockValidationTests(AppTestCase):
    """Item 2: short blocks, each saved as its own labelled recording; a dropout loses one block."""
    def setUp(self):
        super().setUp()
        for name in ("RAW_DIR", "VALIDATION_BLOCKS_DIR"):
            p = mock.patch.object(config, name, Path(self.tmp.name) / name)
            p.start()
            self.addCleanup(p.stop)

    def fake_raw(self, sid, seconds=400):
        """What the producer's RawRecorder writes: float32 samples + a wall_time,total index."""
        import numpy as np
        config.RAW_DIR.mkdir(parents=True, exist_ok=True)
        t_end = time.time() + 5
        np.arange(seconds * config.FS, dtype=np.float32).tofile(config.RAW_DIR / f"session_{sid}.f32")
        lines = [f"{t_end - seconds + k:.3f},{k * config.FS}" for k in range(seconds + 1)]
        (config.RAW_DIR / f"session_{sid}.csv").write_text("wall_time,total_samples\n" + "\n".join(lines) + "\n")

    def block(self, rt, pos, name, ago=150):
        self.post("/api/validation/block", {"position": pos, "block": name, "action": "start"})
        rt.repo._exec("UPDATE validation_blocks SET started_at=started_at-? WHERE session_id=? AND position=?",
                      (ago, rt.session_id, pos))
        return self.post("/api/validation/block", {"position": pos, "block": name, "action": "end"}).get_json()

    def test_blocks_are_saved_separately_and_a_dropout_block_is_repeated(self):
        from eeg_learning.acquisition import load_openvibe_csv
        cmds = []
        with mock.patch.object(app_module.subprocess, "Popen", lambda cmd, *a, **k: cmds.append(cmd) or FakeProducer()):
            r = self.post("/api/session/start", {"mode": "validation", "source": "replay", "participant": "V02",
                                                 "short": True}).get_json()
        self.assertEqual(r["validation_block_s"], config.VALIDATION_SHORT_BLOCK_S)
        self.assertEqual(r["validation_blocks"][0], "eyes_open")
        self.assertEqual(sorted(r["validation_blocks"]), sorted(config.VALIDATION_SHORT_BLOCKS))
        self.assertIn("--phase-seconds", cmds[0])
        rt = self.runtime()
        self.streaming(rt)
        self.fake_raw(rt.session_id)
        first, second = r["validation_blocks"][:2]
        saved = self.block(rt, 0, first)
        self.assertTrue(saved["saved"])
        self.assertAlmostEqual(saved["seconds"], 150, delta=2)
        sig = load_openvibe_csv(config.VALIDATION_BLOCKS_DIR / "V02" / saved["file"])
        self.assertAlmostEqual(len(sig) / config.FS, 150, delta=2)                 # readable like any recording
        rt.repo.write_dropout(rt.session_id, time.time() - 60, 4.0, True)        # dropout inside the next block
        lost = self.block(rt, 1, second)
        self.assertEqual((lost["saved"], lost["reason"]), (False, "dropout"))
        self.assertEqual(len(list((config.VALIDATION_BLOCKS_DIR / "V02").glob("*.csv"))), 1)
        self.post("/api/session/end", {})
        again = self.post("/api/session/start", {"mode": "validation", "source": "replay", "participant": "V02",
                                                 "short": True}).get_json()
        self.assertNotIn(first, again["validation_blocks"])                       # only what is still missing
        self.assertIn(second, again["validation_blocks"])
        self.assertEqual(len(again["validation_blocks"]), len(config.VALIDATION_SHORT_BLOCKS) - 1)

    def test_long_validation_is_unchanged(self):
        r = self.post("/api/session/start", {"mode": "validation", "source": "replay", "participant": "V01"}).get_json()
        self.assertEqual(sorted(r["validation_blocks"]), sorted(config.VALIDATION_BLOCKS))
        self.assertEqual(r["validation_block_s"], config.VALIDATION_BLOCK_S)
        self.assertNotIn("saved", self.block(self.runtime(), 0, r["validation_blocks"][0]))


class UnifiedPageTests(AppTestCase):
    """The single page at /: learner view + researcher panel; the panel's data stays behind the PIN."""
    def test_one_page_holds_learner_view_and_panel_and_old_pages_still_work(self):
        page = self.c.get("/")
        for marker in (b'id="view-setup"', b'id="iv-card"', b'id="rpanel"', b'id="rp-pin"', b'id="learner-only"',
                       b'id="c-state"', b'id="rp-cards"', b"/static/panel.js", b"/static/charts.js"):
            self.assertIn(marker, page.data, marker)
        page.close()
        for path in ("/monitor", "/dashboard", "/retention", "/static/panel.js", "/static/charts.js"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)
            r.close()

    def test_panel_data_needs_the_pin_and_the_learner_status_leaks_nothing(self):
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        rt = self.runtime()
        self.streaming(rt)
        for path in ("/api/monitor", f"/api/dashboard?session_id={rt.session_id}"):
            self.assertEqual(self.c.get(path).status_code, 403, path)
            self.assertEqual(self.c.get(path, headers={"X-Researcher-PIN": "wrong-pin"}).status_code, 403, path)
            self.assertEqual(self.c.get(path, headers=PIN).status_code, 200, path)
        st = self.c.get("/api/status").get_json()                         # what the learner view polls
        self.assertIsNone(st["condition"])
        self.assertFalse(st["show_state_panel"])
        self.assertEqual(st["events"], [])
        self.assertNotIn("cognitive_state", st)


class AnswerResultTests(AppTestCase):
    """Mridul's demo: wrong typed answers showed as 'missed'. Correct / incorrect / missed (unanswered)
    must be told apart in the report, the card log and the dashboard."""
    def show(self, rt, itype):
        iid = rt.engine.start(itype, "OPTIMAL", "timer", rt._section_concepts())
        self.wait_shown(rt, iid)
        return iid

    def test_correct_incorrect_and_missed_everywhere(self):
        self.post("/api/session/start", {"mode": "demo", "source": "replay", "condition": "adaptive"})
        rt = self.runtime()
        self.streaming(rt)
        q1 = self.show(rt, "quiz")
        self.assertFalse(self.post(f"/api/intervention/{q1}/respond", {"answer": "no idea at all"}).get_json()["correct"])
        q2 = self.show(rt, "quiz")
        key = rt.repo.get_intervention(q2)["content"]["answer_key"]
        self.assertTrue(self.post(f"/api/intervention/{q2}/respond", {"answer": key}).get_json()["correct"])
        q3 = self.show(rt, "quiz")                                    # left on screen until it times out
        rt.repo._exec("UPDATE interventions SET shown_at=? WHERE intervention_id=?", (time.time() - 10_000, q3))
        rt._tick()
        f1 = self.show(rt, "flashcard")
        self.assertEqual(self.post(f"/api/intervention/{f1}/respond", {"rating": "missed"}).status_code, 200)
        e1 = self.show(rt, "explanation")
        self.post(f"/api/intervention/{e1}/respond", {})
        q4 = self.show(rt, "quiz")                                    # still on screen
        expected = ["incorrect", "correct", "missed", "incorrect", "acknowledged", "shown"]
        d = self.c.get("/api/dashboard", headers=PIN).get_json()
        self.assertEqual([c["response"] for c in d["interventions"]], expected)
        r = self.c.get(f"/api/report?session_id={rt.session_id}&researcher=1", headers=PIN).get_json()
        self.assertEqual([i["result"] for i in r["interventions"]], expected)
        self.assertEqual(rt.repo.get_intervention(q3)["status"], "timed_out")
        self.assertEqual([x["intervention_id"] for x in rt.repo.responses_for(rt.session_id)], [q1, q2, f1, e1])
        self.assertIsNotNone(q4)

    def test_weak_concepts_count_incorrect_and_missed_answers(self):
        """Mridul's session 1: two unanswered quizzes, yet 'Weak concepts: none'."""
        self.post("/api/session/start", {"mode": "demo", "source": "replay", "condition": "adaptive"})
        rt = self.runtime()
        self.streaming(rt)
        timed_out = []
        for _ in range(2):
            q = self.show(rt, "quiz")
            rt.repo._exec("UPDATE interventions SET shown_at=? WHERE intervention_id=?", (time.time() - 10_000, q))
            rt._tick()
            timed_out.append(rt.repo.get_intervention(q)["concept_id"])
        wrong = self.show(rt, "quiz")
        self.post(f"/api/intervention/{wrong}/respond", {"answer": "no idea at all"})
        right = self.show(rt, "flashcard")
        self.post(f"/api/intervention/{right}/respond", {"rating": "got_it"})
        weak = self.c.get(f"/api/report?session_id={rt.session_id}&researcher=1", headers=PIN).get_json()["weak_concepts"]
        counted = {w["id"]: (w["incorrect"], w["missed"]) for w in weak}
        wrong_concept = rt.repo.get_intervention(wrong)["concept_id"]
        for c in set(timed_out) | {wrong_concept}:
            self.assertIn(c, counted)
        self.assertEqual(sum(m for _, m in counted.values()), 2)
        self.assertEqual(sum(i for i, _ in counted.values()), 1)
        self.assertTrue(all(w["label"] for w in weak))
        for page in ("app.js", "monitor.html"):                     # both report tables print that word
            src = (Path(app_module.__file__).parent / "static" / page).read_text(encoding="utf-8")
            self.assertIn("${i.result}", src, page)


class BehaviourLiveTests(AppTestCase):
    """Mridul's demo: wrong answers typed on purpose never brought a behaviour card. Drive the live
    runtime like a learner (timer quizzes from _tick, answers through the API) and check that the
    next card is triggered by behaviour."""
    def setUp(self):
        super().setUp()
        for name in ("MIN_GAP_S", "HARD_MIN_GAP_S", "QUIZ_EVERY_S", "POST_INTERVENTION_SUPPRESS_S"):
            p = mock.patch.object(config, name, 0)                 # like --fast-timing, without waiting
            p.start()
            self.addCleanup(p.stop)

    def next_card(self, rt):
        if rt.engine.active_id is None:                            # (streaming() already ticked once)
            before = rt.engine.count
            rt._tick()
            self.assertEqual(rt.engine.count, before + 1, "no card was started")
        iid = rt.engine.active_id
        self.wait_shown(rt, iid)
        return rt.repo.get_intervention(iid)

    def run_learner(self, rt, concepts=None):
        cards = []
        for k in range(2):
            q = self.next_card(rt)
            self.assertEqual((q["intervention_type"], q["trigger_kind"]), ("quiz", "timer"))
            if concepts:                                           # force the quiz's concept
                rt.repo.set_intervention_concept(q["intervention_id"], concepts[k])
            r = self.post(f"/api/intervention/{q['intervention_id']}/respond", {"answer": "no idea, something unrelated"})
            self.assertFalse(r.get_json()["correct"])
            cards.append(q)
        return cards, self.next_card(rt)

    def start(self):
        self.post("/api/session/start", {"mode": "demo", "source": "replay", "condition": "adaptive"})
        rt = self.runtime()
        self.streaming(rt)
        return rt

    def test_two_wrong_answers_in_a_row_bring_a_behaviour_card(self):
        rt = self.start()
        first, second = rt.ladder.order[0], rt.ladder.order[1]
        _, card = self.run_learner(rt, [first, second])             # two different concepts
        self.assertEqual(card["trigger_kind"], "behaviour")
        self.assertEqual(card["intervention_type"], "explanation")
        self.assertEqual(card["trigger_detail"], "wrong_streak")
        self.assertEqual(card["concept_id"], second)
        d = self.c.get("/api/dashboard", headers=PIN).get_json()
        self.assertEqual(d["interventions"][-1]["source"], "behaviour")

    def test_two_wrong_answers_on_one_concept_bring_a_flashcard_on_it(self):
        rt = self.start()
        c = rt.ladder.order[0]
        _, card = self.run_learner(rt, [c, c])
        self.assertEqual((card["trigger_kind"], card["intervention_type"], card["trigger_detail"]),
                         ("behaviour", "flashcard", "repeated_misses"))
        self.assertEqual(card["concept_id"], c)


class CardCapTests(AppTestCase):
    def test_demo_has_a_higher_card_cap_and_reports_it_study_keeps_its_own(self):
        self.post("/api/session/start", {"mode": "demo", "source": "replay", "condition": "adaptive"})
        rt = self.runtime()
        self.assertEqual(rt.engine.cap, config.DEMO_MAX_INTERVENTIONS)
        self.assertGreater(config.DEMO_MAX_INTERVENTIONS, config.MAX_INTERVENTIONS_PER_SESSION)
        live = self.c.get("/api/monitor", headers=PIN).get_json()["live"]
        self.assertEqual(live["cards"], {"shown": 0, "cap": config.DEMO_MAX_INTERVENTIONS})
        self.assertIn(f"Card cap: {config.DEMO_MAX_INTERVENTIONS} per session (demo)", [e["msg"] for e in live["events"]])
        rt.engine.count = config.MAX_INTERVENTIONS_PER_SESSION
        self.assertTrue(rt.engine.should_intervene("break", time.time() + 10_000)[0])     # past the study cap
        rt.engine.count = config.DEMO_MAX_INTERVENTIONS
        self.assertEqual(rt.engine.should_intervene("break", time.time() + 10_000), (False, "session intervention cap reached"))
        self.post("/api/session/end", {})
        self.post("/api/session/start", {"mode": "study", "participant": "P01", "source": "replay"})
        rt = self.runtime()
        self.assertEqual(rt.engine.cap, config.MAX_INTERVENTIONS_PER_SESSION)
        self.assertEqual(config.MAX_INTERVENTIONS_PER_SESSION, 6)                          # study value unchanged
        self.assertEqual(self.c.get("/api/monitor", headers=PIN).get_json()["live"]["cards"]["cap"], 6)


class EndFlowTests(AppTestCase):
    """Mridul's demo, 4 Dec: the replay ran out and the session could not be finished from the page."""
    def test_after_the_replay_ran_out_finish_tlx_quiz_and_report_all_work(self):
        self.post("/api/session/start", {"mode": "demo", "source": "replay", "replay": "synthetic_all_states",
                                         "condition": "adaptive"})
        rt = self.runtime()
        self.streaming(rt)
        rt.producer.poll = lambda: 0                                     # the producer process has exited
        rt.repo.set_system_state(rt.session_id, "IDLE", detail="Recording finished (7.0 min replayed) - press Finish reading.")
        rt._tick()
        st = self.c.get("/api/status").get_json()
        self.assertEqual(st["system"]["state"], "IDLE")
        self.assertTrue(st["system"]["detail"].startswith("Recording finished"))
        self.assertEqual(self.post("/api/session/end", {}).status_code, 200)
        self.assertEqual(self.post("/api/tlx", {k: 40 for k in ("mental", "physical", "temporal", "performance",
                                                                 "effort", "frustration")}).status_code, 200)
        self.assertEqual(self.c.get("/api/quiz/immediate").status_code, 200)
        self.assertEqual(self.post("/api/quiz/immediate", {"answers": {"0": "an answer"}}).status_code, 200)
        r = self.c.get("/api/report").get_json()                           # demo: the learner sees the report
        self.assertIsNotNone(r["session"]["ended_at"])


class DashboardTests(AppTestCase):
    """Item 4: researcher dashboard data (behind the PIN)."""
    def test_dashboard_needs_the_pin_and_returns_the_session_signal(self):
        import numpy as np
        from eeg_learning.classifier import Baseline
        from eeg_learning.producer import EEGProducer
        page = self.c.get("/dashboard")
        self.assertIn(b"c-tar", page.data)
        page.close()
        self.assertEqual(self.c.get("/api/dashboard?session_id=1").status_code, 403)
        self.assertEqual(self.c.get("/api/dashboard?session_id=999", headers=PIN).status_code, 404)
        self.post("/api/session/start", {"mode": "demo", "source": "replay"})
        rt = self.runtime()
        self.streaming(rt)
        base = Baseline({f: 1.0 for f in config.FEATURES}, {f: 0.2 for f in config.FEATURES})
        p = EEGProducer(rt.session_id, None, rt.repo, baseline=base)
        rng = np.random.default_rng(0)
        for k in range(6):
            p.process_epoch(rng.normal(0, 400, config.FS * config.EPOCH_SECONDS), 2.0 * k, 0)
            rt.repo._exec("UPDATE eeg_epochs SET timestamp=? WHERE epoch_id=(SELECT MAX(epoch_id) FROM eeg_epochs)",
                          (1000.0 + 2 * k,))
        iid = rt.repo.write_intervention(rt.session_id, "OVERLOAD", "state", "explanation", None)
        rt.repo._exec("UPDATE interventions SET timestamp=? WHERE intervention_id=?", (1005.0, iid))   # between epochs
        rt.repo.write_dropout(rt.session_id, 1007.0, 1.5, False)
        p._tail.extend(rng.normal(0, 400, config.FS * 4))
        p._publish_status()
        d = self.c.get("/api/dashboard", headers=PIN).get_json()
        self.assertTrue(d["live"])
        self.assertEqual(len(d["epochs"]), 5)                                   # first task epoch dropped (M7)
        self.assertEqual(set(d["epochs"][0]), {"t", "theta", "alpha", "beta", "tar", "state", "artifact", "on_screen",
                                               # hybrid: lapse cues and eSense on the timeline
                                               "lapse", "eyes_closed_index", "blink_rate", "artefact_burst_rate",
                                               "esense_attention", "esense_meditation"})
        self.assertAlmostEqual(d["thresholds"]["overload_tar"], 1.0 + config.OVERLOAD_ENTRY_SD * 0.2)
        e = d["epochs"]
        walls = [1002.0 + 2 * k for k in range(5)]
        self.assertAlmostEqual(d["interventions"][0]["t"], float(np.interp(1005.0, walls, [x["t"] for x in e])), places=1)
        self.assertEqual(d["interventions"][0]["trigger"], "state")
        self.assertEqual(d["interventions"][0]["source"], "eeg_state")
        self.assertEqual(d["interventions"][0]["response"], "pending")              # not answered yet
        rt.repo.write_response(iid, "accepted", None, None, 900.0)
        quiz = rt.repo.write_intervention(rt.session_id, "OPTIMAL", "timer", "quiz", None)
        rt.repo.write_response(quiz, "an answer", False, 0.0, 900.0)
        d = self.c.get("/api/dashboard", headers=PIN).get_json()
        self.assertEqual([c["response"] for c in d["interventions"]], ["accepted", "incorrect"])
        self.assertEqual(len(d["dropouts"]), 1)
        self.assertEqual((d["raw"]["fs"], len(d["raw"]["uv"])), (config.FS // 4, config.FS))     # 4 s at 128 Hz
