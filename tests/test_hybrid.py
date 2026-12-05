"""Hybrid batch (docs/HYBRID_LOG.md): eSense capture, attention cues and lapses, the trend
detector, behaviour-driven cards. No headset, no network, no API key, temporary databases."""
import contextlib
import io
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from eeg_learning import config
from eeg_learning.acquisition import ReplaySource, ThinkGearPacketParser, ThinkGearSerialSource, ThinkGearSocketSource
from eeg_learning.classifier import Baseline
from eeg_learning.db import SessionRepository
from eeg_learning.producer import EEGProducer

sys.path.insert(0, str(Path(__file__).parent))
from test_app import PIN, AppTestCase  # noqa: E402
from test_sources_llm import FakeDLL, FakeSerialPort, fake_serial_module, packet  # noqa: E402


def flat_baseline():
    return Baseline({f: 1.0 for f in config.FEATURES}, {f: 0.1 for f in config.FEATURES})


def raw_packets(n, value=100):
    return b"".join(packet(bytes([0x80, 0x02, 0x00, value])) for _ in range(n))


class ESenseTests(unittest.TestCase):
    """Part 3: eSense Attention (0x04) and Meditation (0x05) are captured and stored per epoch."""

    def test_parser_keeps_the_latest_esense_values(self):
        p = ThinkGearPacketParser()
        raws, poor = p.feed(packet(bytes([0x02, 0, 0x04, 55, 0x05, 70])) + raw_packets(2))
        self.assertEqual((raws, poor), ([100, 100], 0))                    # read_chunk's shape is unchanged
        self.assertEqual(p.esense, {"attention": 55, "meditation": 70})
        p.feed(packet(bytes([0x04, 61])))
        self.assertEqual(p.esense, {"attention": 61, "meditation": 70})

    def test_socket_and_dll_sources_read_esense(self):
        src = ThinkGearSocketSource()
        src._sock = mock.Mock()
        src._sock.recv.return_value = b'{"rawEeg": 5}\r{"eSense": {"attention": 40, "meditation": 30}}\r'
        raws, _ = src.read_chunk()
        self.assertEqual((list(raws), src.esense), ([5.0], {"attention": 40, "meditation": 30}))
        from eeg_learning.acquisition import ThinkGearDLLSource
        values = {ThinkGearDLLSource.DATA_ATTENTION: 80.0, ThinkGearDLLSource.DATA_MEDITATION: 20.0}
        dll = FakeDLL(reads=[1])
        dll.TG_GetValue = lambda conn, kind: values.get(kind, 7.0)
        d = ThinkGearDLLSource("COM5", dll_path="x.dll")
        d._dll, d._conn = dll, 7
        d.read_chunk()
        self.assertEqual(d.esense, {"attention": 80, "meditation": 20})

    def test_bridge_relays_esense_to_the_app(self):
        from eeg_learning.bridge import HeadsetBridge
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        src = ReplaySource([config.RECORDINGS_DIR / "eyes_open2.csv"], speed=4, loop_last=True)
        src.esense = {"attention": 42, "meditation": 58}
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
            t0 = time.monotonic()
            while not client.esense and time.monotonic() - t0 < 3.0:
                client.read_chunk()
            client.close()
            bridge.running = False
        self.assertEqual(client.esense, {"attention": 42, "meditation": 58})

    def test_fake_headset_stream_stores_esense_with_each_epoch(self):
        """A fake serial stream (raw samples + 1 Hz eSense packets) through the producer into the DB."""
        n = config.FS * config.EPOCH_SECONDS
        chunks = [packet(bytes([0x02, 0, 0x04, 50, 0x05, 60])) + raw_packets(n),
                  packet(bytes([0x02, 0, 0x04, 65, 0x05, 35])) + raw_packets(config.FS * config.HOP_SECONDS)]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d, \
                mock.patch.dict(sys.modules, {"serial": fake_serial_module([FakeSerialPort(chunks)])}):
            repo = SessionRepository(Path(d) / "t.db")
            sid = repo.create_session(repo.get_or_create_participant("DEMO-t"), "adaptive", "hashing", "serial")
            src = ThinkGearSerialSource("COM9")
            src.connect()
            p = EEGProducer(sid, src, repo, baseline=flat_baseline())
            for _ in chunks:
                samples, q = src.read_chunk()
                for epoch, start, qq in p.epocher.push(samples, q):
                    p.process_epoch(epoch, start, qq)
            rows = repo.table("eeg_epochs", sid)
            self.assertEqual([(r["esense_attention"], r["esense_meditation"]) for r in rows], [(50, 60), (65, 35)])
            with mock.patch.object(config, "ESENSE_CAPTURE", False):
                p.process_epoch(np.zeros(n), 4.0, 0)
            self.assertIsNone(repo.table("eeg_epochs", sid)[-1]["esense_attention"])
            # a replayed recording has no eSense: the columns stay empty
            p2 = EEGProducer(sid, ReplaySource([config.RECORDINGS_DIR / "eyes_open2.csv"]), repo, baseline=flat_baseline())
            p2.process_epoch(np.zeros(n), 0.0, 0)
            self.assertIsNone(repo.table("eeg_epochs", sid)[-1]["esense_meditation"])
            repo.close()


def fs_(abr=1.0, blinks=0, move=0.0, lost=False, kept=True, artifact=False):
    """A FeatureSet with only the cue inputs set (flat_baseline: ABR z = (abr - 1) / 0.1)."""
    from eeg_learning.processing import FeatureSet
    reason = "poor contact (poorSignal=200)" if lost else ("blink/movement" if artifact else "")
    return FeatureSet(0.0, 1, 1, 1, 1.0, 1.0, abr, 50.0, None, lost or artifact, reason, 1.0, float("nan"),
                      30.0 if kept else float("nan"), blinks, move)


WIN = int(config.LAPSE_WINDOW_S // config.HOP_SECONDS)


def run_detector(stream, blink_ref=10.0, **thr):
    from eeg_learning.attention import LapseDetector
    b = flat_baseline()
    b.blink_rate = blink_ref
    det = LapseDetector(b, **{"eyes_closed_z": 1.0, "blink_factor": 2.0, "movement_share": 0.4, **thr})
    return [det.update(f) for f in stream], det


class AttentionCueTests(unittest.TestCase):
    """Part 1.1: blink count and movement share from the blink/slow-artefact detector."""

    def test_short_bumps_are_blinks_and_long_ones_are_movement(self):
        from eeg_learning.processing import FeatureExtractor
        fx, n = FeatureExtractor(), config.FS * config.EPOCH_SECONDS
        t = np.arange(n) / config.FS
        base = 10 * np.sin(2 * np.pi * 10 * t)
        def bump(centre_s, width_s, amp=150.0):
            x = np.zeros(n)
            m = np.abs(t - centre_s) < width_s / 2
            x[m] = amp * np.sin(np.pi * (t[m] - centre_s + width_s / 2) / width_s)
            return x
        to_counts = lambda uv: uv / config.COUNTS_TO_UV
        clean = fx.extract(to_counts(base))
        self.assertEqual((clean.blink_count, clean.move_frac), (0, 0.0))
        blinks = fx.extract(to_counts(base + bump(1.0, 0.25) + bump(2.0, 0.25) + bump(3.0, 0.25)))
        self.assertEqual(blinks.blink_count, 3)
        edge = fx.extract(to_counts(base + bump(0.1, 0.2)))                  # in the filter edge: not counted
        self.assertEqual(edge.blink_count, 0)
        # a 1.5 s burst of 2 Hz head/jaw movement: one long slow event -> movement, not blinks.
        # (A smooth drift slower than the 0.5 Hz high-pass leaves only short edge transients and
        # is counted as blinks: a known limit of a one-channel blink count, see attention.py.)
        shake = np.where(np.abs(t - 2.0) < 0.75, 100 * np.sin(2 * np.pi * 2 * t), 0)
        slow = fx.extract(to_counts(base + shake))
        self.assertEqual(slow.blink_count, 0)
        self.assertGreater(slow.move_frac, 0.5)
        emg = fx.extract(to_counts(base + np.where(t > 2.5, 120 * np.sin(2 * np.pi * 35 * t), 0)))
        self.assertEqual(emg.blink_count, 0)
        self.assertGreater(emg.move_frac, 0.0)                                # large fast amplitude

    def test_reading_phase_blink_rate_is_kept_with_the_baseline(self):
        from eeg_learning.classifier import BaselineCalibrator
        cal = BaselineCalibrator()
        rng = np.random.default_rng(0)
        for phase in ("eyes_closed", "easy_reading"):
            for i in range(config.MIN_CLEAN_EPOCHS_PER_PHASE + 5):
                f = fs_(abr=1 + rng.normal(0, .1), blinks=1 if phase == "easy_reading" else 0, artifact=i % 4 == 0)
                f.tar, f.tbr, f.eng, f.delta = 1 + rng.normal(0, .1), 1 + rng.normal(0, .1), 1 + rng.normal(0, .1), 1 + rng.random()
                cal.add(phase, f)
            cal.add(phase, fs_(blinks=9, lost=True))                          # no contact: not counted
        b = cal.compute_baseline()
        self.assertAlmostEqual(b.blink_rate, 60 / (config.EPOCH_SECONDS - 2 * config.EDGE_S))   # rejected epochs count too
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            sid = repo.create_session(repo.get_or_create_participant("DEMO-t"), "adaptive", "hashing", "replay")
            repo.write_baseline(sid, b)
            again = repo.load_baseline(sid)
            self.assertAlmostEqual(again.blink_rate, b.blink_rate)
            self.assertEqual(again.means, b.means)                               # the classifier's baseline is unchanged
            repo.close()


class LapseDetectorTests(unittest.TestCase):
    """Part 1.2 / 1.5: synthetic feature streams for each cause, and the exact boundaries."""

    def test_each_cause_from_a_synthetic_stream(self):
        cases = {"eyes_closed": fs_(abr=1.3), "blink_rate": fs_(blinks=2),   # 2 blinks / 3.5 s = 34/min > 2 x 10
                 "movement": fs_(move=0.6), "signal_lost": fs_(lost=True), None: fs_()}
        for cause, f in cases.items():
            cues, _ = run_detector([f] * WIN)
            self.assertEqual(cues[-1].lapse_cause, cause, cause)
            self.assertIsNone(cues[WIN // 2 - 2].lapse_cause)                  # not before half a window

    def test_boundaries(self):
        z = (1.25 - 1.0) / 0.1                                                # the z of ABR 1.25, exactly
        self.assertIsNone(run_detector([fs_(abr=1.25)] * WIN, eyes_closed_z=z)[0][-1].lapse_cause)   # == limit: no
        self.assertEqual(run_detector([fs_(abr=1.2500001)] * WIN, eyes_closed_z=z)[0][-1].lapse_cause, "eyes_closed")
        k = int(np.ceil(config.LAPSE_MAJORITY * WIN))                        # just enough of the window
        mix = [fs_()] * (WIN - k) + [fs_(abr=1.5)] * k
        self.assertEqual(run_detector(mix)[0][-1].lapse_cause, "eyes_closed")
        mix = [fs_()] * (WIN - k + 1) + [fs_(abr=1.5)] * (k - 1)
        self.assertIsNone(run_detector(mix)[0][-1].lapse_cause)
        self.assertEqual(run_detector([fs_(move=0.4)] * WIN)[0][-1].lapse_cause, "movement")      # >= share
        self.assertIsNone(run_detector([fs_(move=0.39)] * WIN)[0][-1].lapse_cause)
        per_blink = 60 / (config.EPOCH_SECONDS - 2 * config.EDGE_S)
        exactly = [fs_(blinks=1)] * WIN                                       # 17.1/min vs limit 2 x 8.57
        self.assertIsNone(run_detector(exactly, blink_ref=per_blink / 2)[0][-1].lapse_cause)
        self.assertEqual(run_detector(exactly, blink_ref=per_blink / 2 - 0.01)[0][-1].lapse_cause, "blink_rate")
        self.assertIsNone(run_detector([fs_(blinks=3)] * WIN, blink_ref=None)[0][-1].lapse_cause)  # old baseline

    def test_precedence_exclusion_and_reset(self):
        both = [fs_(abr=1.5, move=0.9, blinks=3)] * WIN
        self.assertEqual(run_detector(both)[0][-1].lapse_cause, "eyes_closed")
        lost = [fs_(lost=True)] * WIN
        self.assertEqual(run_detector(both[:5] + lost)[0][-1].lapse_cause, "signal_lost")
        # epochs with a card on screen are not used: a lapse cannot start while answering
        from eeg_learning.attention import LapseDetector
        det = LapseDetector(flat_baseline(), eyes_closed_z=1.0)
        cues = [det.update(fs_(abr=1.5), excluded=True) for _ in range(WIN)]
        self.assertIsNone(cues[-1].lapse_cause)
        cues = [det.update(fs_(abr=1.5)) for _ in range(WIN)]
        self.assertEqual(cues[-1].lapse_cause, "eyes_closed")
        self.assertEqual(sum(c.changed for c in cues), 1)                     # one start event
        det.reset()                                                           # dropout: window starts again
        self.assertIsNone(det.update(fs_(abr=1.5)).lapse_cause)

    def test_producer_logs_lapse_start_and_end_and_stores_cues(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            sid = repo.create_session(repo.get_or_create_participant("DEMO-t"), "adaptive", "hashing", "replay")
            p = EEGProducer(sid, ReplaySource([config.RECORDINGS_DIR / "eyes_open2.csv"]), repo, baseline=flat_baseline())
            stream = [fs_(abr=1.5)] * WIN + [fs_()] * WIN
            with mock.patch.object(p.extractor, "extract", side_effect=stream + [fs_()]), \
                    mock.patch.object(config, "LAPSE_EYES_CLOSED_Z", 1.0):
                p.lapse = __import__("eeg_learning.attention", fromlist=["x"]).LapseDetector(p.classifier.baseline)
                for i in range(len(stream) + 1):
                    p.process_epoch(None, 2.0 * i, 0)
            cues = repo.read_new_cues(sid)
            self.assertEqual([(c["kind"], c["cause"]) for c in cues], [("lapse", "eyes_closed"), ("lapse", None)])
            task = [e for e in repo.table("eeg_epochs", sid) if e["phase"] == "task"]
            self.assertIn("eyes_closed", [e["lapse_cause"] for e in task])
            self.assertTrue(all(e["eyes_closed_index"] is not None for e in task))
            repo.close()


def tar_stream(values):
    from dataclasses import replace
    return [replace(fs_(), tar=float(v), timestamp=2.0 * i) for i, v in enumerate(values)]


class TrendDetectorTests(unittest.TestCase):
    """Part 4.3: synthetic ramps and flat signals (log TAR, standardised by the first minute)."""

    def run_trend(self, values, threshold=1.0, **kw):
        from eeg_learning.attention import trend_timeline
        return trend_timeline(tar_stream(values), flat_baseline(), threshold, **kw)

    def test_flat_signal_is_never_flagged(self):
        noise = np.exp(np.random.default_rng(1).normal(0, 0.2, 300))       # 10 min of flat noise
        out = self.run_trend(noise)
        self.assertTrue(all(flag is None for _, flag in out))
        slopes = np.array([s for s, _ in out if s == s])
        self.assertLess(np.abs(slopes).max(), 1.0)

    def test_rising_and_falling_ramps_are_flagged_after_the_minimum_duration(self):
        rng = np.random.default_rng(2)
        n_ref = config.TREND_REF_S // config.HOP_SECONDS
        for sign, want in ((1, "rising"), (-1, "falling")):
            ref = np.exp(rng.normal(0, 0.1, n_ref))                         # first minute: SD of log TAR ~0.1
            ramp = np.exp(sign * 0.1 * np.arange(1, 151) * config.HOP_SECONDS / 60 * 3 + rng.normal(0, 0.05, 150))
            out = self.run_trend(np.r_[ref, ramp])                           # ~3 SD per minute after the reference
            flags = [f for _, f in out]
            first = flags.index(want)
            t_first = first * config.HOP_SECONDS
            self.assertGreaterEqual(t_first, config.TREND_REF_S + config.TREND_MIN_SPAN_S + config.TREND_MIN_S)
            self.assertNotIn("rising" if want == "falling" else "falling", flags)

    def test_short_recording_gives_no_slope(self):
        n = (config.TREND_REF_S + config.TREND_MIN_SPAN_S) // config.HOP_SECONDS - 2   # just too short
        out = self.run_trend(np.exp(np.linspace(0, 5, n)))
        self.assertTrue(all(s != s and f is None for s, f in out))

    def test_threshold_boundary_and_rejected_epochs(self):
        ramp = np.r_[np.exp(np.random.default_rng(3).normal(0, 0.1, 30)), np.exp(0.1 * np.arange(1, 121) / 10)]
        slopes = [s for s, _ in self.run_trend(ramp) if s == s]
        top = max(slopes)
        self.assertTrue(all(f is None for _, f in self.run_trend(ramp, threshold=top)))   # never above: no flag
        from eeg_learning.attention import TrendDetector
        det = TrendDetector(flat_baseline(), 0.1)
        for i, f in enumerate(tar_stream(ramp)):
            from dataclasses import replace
            det.update(replace(f, artifact=True), f.timestamp)                # every epoch rejected
        self.assertEqual((len(det._ref), len(det._pts), det.flag), (0, 0, None))

    def test_producer_flags_a_trend_only_when_switched_on(self):
        ramp = np.r_[np.exp(np.random.default_rng(4).normal(0, 0.1, 30)), np.exp(0.3 * np.arange(1, 121) / 10)]
        for on in (False, True):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d,                     mock.patch.object(config, "TREND_DETECTION", on):
                repo = SessionRepository(Path(d) / "t.db")
                sid = repo.create_session(repo.get_or_create_participant("DEMO-t"), "adaptive", "hashing", "replay")
                p = EEGProducer(sid, ReplaySource([config.RECORDINGS_DIR / "eyes_open2.csv"]), repo, baseline=flat_baseline())
                stream = tar_stream(ramp)
                with mock.patch.object(p.extractor, "extract", side_effect=[stream[0]] + stream):
                    for i in range(len(stream) + 1):
                        p.process_epoch(None, 2.0 * i - 2.0, 0)
                trend = [c for c in repo.read_new_cues(sid) if c["kind"] == "trend"]
                slopes = [e["trend_slope"] for e in repo.table("eeg_epochs", sid) if e["phase"] == "task"]
                if on:
                    self.assertEqual(trend[0]["cause"], "rising")
                    self.assertTrue(any(v is not None for v in slopes))
                else:
                    self.assertEqual((trend, set(slopes)), ([], {None}))
                repo.close()


class CueTuningTests(unittest.TestCase):
    """Parts 1.3 / 4.2: the threshold search reads TUNING files only and follows the committed rule."""

    def test_search_reads_only_tuning_files_and_picks_by_the_rule(self):
        from eeg_learning import offline, tune_cues
        seen, real = [], offline.extract_all

        def spy(rec_dir, files=None):
            seen.extend(files or ["<all>"])
            return real(rec_dir, files)
        with mock.patch.object(offline, "extract_all", spy):
            chosen, grid, tgrid = tune_cues.search()
        self.assertEqual(sorted(set(seen)), sorted(offline.SETS["tuning"]["files"]))
        for key, values in (("LAPSE_EYES_CLOSED_Z", tune_cues.EYES_Z), ("LAPSE_MOVEMENT_SHARE", tune_cues.MOVE),
                            ("LAPSE_BLINK_FACTOR", tune_cues.BLINK)):
            step = grid[grid.step == key].drop_duplicates("value")
            feasible = list(step[step.feasible].value)
            self.assertEqual(chosen[key], min(feasible) if feasible else max(values))
        self.assertEqual(set(tgrid.recording), set(offline.SETS["tuning"]["files"]))

    def test_pick_falls_back_to_the_most_conservative_value(self):
        from eeg_learning.tune_cues import _pick
        self.assertEqual(_pick([1, 2, 3], [False, True, True]), (2, True))
        self.assertEqual(_pick([1, 2, 3], [False, False, False]), (3, False))


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class HybridAppCase(AppTestCase):
    """The app's decision loop on a fake clock (no producer process, pre-written cards)."""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        for p in (mock.patch("time.time", self.clock),
                  mock.patch.object(config, "QUIZ_EVERY_S", 10 ** 6)):           # the quiz timer is tested elsewhere
            p.start()
            self.addCleanup(p.stop)

    def start(self, condition="adaptive"):
        self.assertEqual(self.post("/api/session/start", {"mode": "demo", "source": "replay", "condition": condition}).status_code, 200)
        rt = self.runtime()
        self.streaming(rt)
        return rt

    def tick(self, rt, seconds=0.5):
        self.clock.t += seconds
        rt._tick()
        for _ in range(200):
            if not rt.engine.generating:
                return
            time.sleep(0.005)

    def cue(self, rt, cause, kind="lapse"):
        rt.repo.write_cue(rt.session_id, kind, cause, "test")

    def cards(self, rt):
        return [(i["intervention_type"], i["trigger_kind"], i["trigger_detail"]) for i in rt.repo.interventions_for(rt.session_id)]

    def close_active(self, rt, payload=None):
        iid = rt.engine.active_id
        itype = rt.repo.get_intervention(iid)["intervention_type"]
        rt.respond(iid, payload or {"quiz": {"answer": "x"}, "flashcard": {"rating": "got_it"},
                                    "break": {"accepted": False}}.get(itype, {}))


class CardLogCompletenessTests(HybridAppCase):
    """Mridul's demo: a flashcard was on screen but in no card log. Every card the learner page receives
    (/api/status) must be in the card log (/api/dashboard) and the report, with its trigger - for
    every path: EEG state (explanation, flashcard, break), lapse, behaviour, quiz timer."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(config, "LAPSE_CARDS", True), mock.patch.object(config, "BEHAVIOUR_POLICY", True)):
            p.start()
            self.addCleanup(p.stop)

    def test_every_card_on_screen_is_logged_with_its_trigger(self):
        rt = self.start()
        seen = {}

        def step(seconds=config.MIN_GAP_S):
            self.tick(rt, seconds)
            iv = self.c.get("/api/status").get_json()["intervention"]          # what the learner page shows
            if iv and iv.get("ready"):
                seen[iv["id"]] = iv["type"]
                payload = {"quiz": {"answer": "no idea"}, "flashcard": {"rating": "missed"},
                           "break": {"accepted": False}}.get(iv["type"], {})
                self.assertEqual(self.post(f"/api/intervention/{iv['id']}/respond", payload).status_code, 200)

        for state in ("OVERLOAD", "DISENGAGED", "BREAK"):                      # explanation, flashcard, break
            rt.repo.write_state(rt.session_id, state, "tar", 1.0, "test")
            step()
        rt.repo.write_state(rt.session_id, "OPTIMAL", "tar", 1.0, "test")
        step()
        self.cue(rt, "eyes_closed")                                            # lapse -> break
        step()
        self.cue(rt, None)
        c = rt.ladder.order[0]
        for _ in range(2):                                                     # two misses on one concept
            iid = rt.engine.start("flashcard", "OPTIMAL", "timer", rt._section_concepts(), concept=c)
            step(0.5)
            self.clock.t += config.MIN_GAP_S
        step()                                                                 # behaviour -> flashcard
        with mock.patch.object(config, "QUIZ_EVERY_S", 0):
            step()                                                             # quiz timer
        log = {d_id: card for d_id, card in zip(
            [i["intervention_id"] for i in rt.repo.interventions_for(rt.session_id)],
            self.c.get("/api/dashboard", headers=PIN).get_json()["interventions"])}
        report = self.c.get(f"/api/report?session_id={rt.session_id}&researcher=1", headers=PIN).get_json()["interventions"]
        self.assertEqual(set(seen), set(log))                                  # nothing on screen is missing
        self.assertEqual(len(report), len(log))
        for iid, itype in seen.items():
            self.assertEqual(log[iid]["type"], itype)
            self.assertTrue(log[iid]["trigger"] and log[iid]["source"], log[iid])
        got = {(card["type"], card["trigger"]) for card in log.values()}
        for pair in (("explanation", "state"), ("flashcard", "state"), ("break", "state"), ("break", "lapse"),
                     ("flashcard", "behaviour"), ("quiz", "timer")):
            self.assertIn(pair, got)
        self.assertIsNotNone(iid)


class LapseCardTests(HybridAppCase):
    """Part 1.4 / 1.5: lapse -> card mapping, cooldowns, and signal loss."""

    def test_eyes_closed_brings_a_break_and_movement_a_flashcard(self):
        rt = self.start()
        self.cue(rt, "eyes_closed")
        self.tick(rt)
        self.assertEqual(self.cards(rt), [("break", "lapse", "eyes_closed")])
        self.close_active(rt)
        self.cue(rt, "movement")
        self.tick(rt, config.MIN_GAP_S)
        self.assertEqual(self.cards(rt)[-1], ("flashcard", "lapse", "movement"))

    def test_a_lapse_waits_for_the_gap_and_is_dropped_when_it_ends(self):
        rt = self.start()
        rt.engine.start("quiz", "OPTIMAL", "timer", rt._section_concepts())
        self.tick(rt)
        self.close_active(rt)
        self.cue(rt, "eyes_closed")
        self.tick(rt, 30)
        self.assertEqual(len(self.cards(rt)), 1)                              # held: 2-min gap since the quiz
        self.tick(rt, config.MIN_GAP_S - 30)
        self.assertEqual(self.cards(rt)[-1], ("break", "lapse", "eyes_closed"))   # served once the gap is over
        self.close_active(rt)
        self.cue(rt, "movement")
        self.tick(rt, 10)
        self.cue(rt, None)                                                    # the lapse ends before the gap
        self.tick(rt, config.MIN_GAP_S)
        self.assertEqual(len(self.cards(rt)), 2)
        self.assertIsNone(rt.unserved_lapse)

    def test_blink_rate_and_signal_loss_bring_no_card(self):
        rt = self.start()
        for cause in ("blink_rate", "signal_lost"):
            self.cue(rt, cause)
            self.tick(rt, config.MIN_GAP_S)
        self.assertEqual(self.cards(rt), [])

    def test_poor_signal_holds_eeg_cards_back_and_a_dropout_pauses(self):
        rt = self.start()
        self.cue(rt, "signal_lost")
        rt.repo.write_state(rt.session_id, "OVERLOAD", "tar", 3.0, "test")
        self.tick(rt)
        self.assertEqual(self.cards(rt), [])                                  # EEG card waits ...
        self.assertEqual(rt.unserved_state, "OVERLOAD")
        self.cue(rt, None)
        self.tick(rt)
        self.assertEqual(self.cards(rt), [("explanation", "state", None)])    # ... and comes when contact is back
        self.close_active(rt)
        # a dropout (PAUSED) holds every card and stops the reading clock, as before
        rt.repo.set_system_state(rt.session_id, "PAUSED", "Signal lost", "dropout")
        self.cue(rt, "eyes_closed")
        elapsed = rt.reading_elapsed_s
        self.tick(rt, config.MIN_GAP_S)
        self.assertEqual((len(self.cards(rt)), rt.reading_elapsed_s), (1, elapsed))

    def test_flag_off_and_other_conditions_get_no_lapse_card(self):
        with mock.patch.object(config, "LAPSE_CARDS", False):
            rt = self.start()
            self.cue(rt, "eyes_closed")
            self.tick(rt)
            self.assertEqual(self.cards(rt), [])
            self.post("/api/session/end", {})
        for condition in ("control", "random"):
            rt = self.start(condition)
            rt.random_plan = []
            self.cue(rt, "eyes_closed")
            self.tick(rt)
            self.assertEqual(self.cards(rt), [], condition)
            self.post("/api/session/end", {})


class BehaviourTrackingTests(HybridAppCase):
    """Part 2.1: interactions (idle gaps) and time on section are stored; accuracy, response time
    and break acceptance are in the responses table already."""

    def test_activity_gaps_and_time_on_section_are_stored(self):
        rt = self.start()
        sections = [s["id"] for s in rt.material.sections]
        for dt in (0, 3, 20, 45):                                           # the 3 s ping is too soon: ignored
            self.clock.t += dt
            self.assertEqual(self.post("/api/activity", {}).status_code, 200)
        self.clock.t += 30
        self.assertEqual(self.post("/api/progress", {"section_id": sections[1]}).status_code, 200)
        ev = rt.repo.table("learner_events", rt.session_id)
        self.assertEqual([(e["kind"], e["seconds"]) for e in ev],
                         [("activity", None), ("activity", 23.0), ("activity", 45.0), ("section", 98.0), ("activity", 30.0)])
        self.assertEqual(ev[3]["section_id"], sections[0])
        self.assertEqual(rt.activity_gaps, [23.0, 45.0, 30.0])
        iid = rt.engine.start("flashcard", "OPTIMAL", "timer", rt._section_concepts())
        self.tick(rt)
        self.clock.t += 60
        self.post(f"/api/intervention/{iid}/respond", {"rating": "missed"})
        self.assertEqual(rt.activity_gaps[-1], 60.5)                          # answering is an interaction
        self.post("/api/session/end", {})
        n = len(rt.repo.table("learner_events", rt.session_id))
        self.clock.t += 60
        self.assertEqual(self.post("/api/activity", {}).status_code, 200)
        self.assertEqual(len(rt.repo.table("learner_events", rt.session_id)), n)   # nothing stored after the end


class BehaviourPolicyTests(HybridAppCase):
    """Part 2.6: a scripted learner covering each rule, precedence between triggers, cooldowns."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(config, "LAPSE_CARDS", True), mock.patch.object(config, "BEHAVIOUR_POLICY", True)):
            p.start()
            self.addCleanup(p.stop)

    def answer(self, rt, itype, seconds, correct, concept=None):
        """The scripted learner: a card is shown, answered after `seconds`, right or wrong."""
        iid = rt.engine.start(itype, "OPTIMAL", "timer", rt._section_concepts(), concept=concept)
        self.tick(rt)
        self.clock.t += seconds
        content = rt.repo.get_intervention(iid)["content"]
        payload = ({"answer": content["answer_key"] if correct else "no idea"} if itype == "quiz"
                   else {"rating": "got_it" if correct else "missed"})
        rt.respond(iid, payload)
        self.clock.t += config.MIN_GAP_S                                      # the next card is allowed
        return iid

    def behaviour_cards(self, rt):
        return [(t, d) for t, k, d in self.cards(rt) if k == "behaviour"]

    def test_slow_and_wrong_brings_an_explanation_of_that_concept(self):
        rt = self.start()
        self.answer(rt, "quiz", 20, True)
        self.answer(rt, "quiz", 30, True)
        iid = self.answer(rt, "quiz", 90, False)                             # slower than this learner's median, wrong
        concept = rt.repo.get_intervention(iid)["concept_id"]
        self.tick(rt)
        last = rt.repo.interventions_for(rt.session_id)[-1]
        self.assertEqual((last["intervention_type"], last["trigger_kind"], last["trigger_detail"], last["concept_id"]),
                         ("explanation", "behaviour", "slow_wrong", concept))

    def test_cut_offs_are_relative_to_the_learner(self):
        rt = self.start()                                                     # a slow learner: 90 s is their normal
        self.answer(rt, "quiz", 100, True)
        self.answer(rt, "quiz", 120, True)
        self.answer(rt, "quiz", 90, False)
        self.tick(rt)
        self.assertNotIn(("explanation", "slow_wrong"), self.behaviour_cards(rt))
        self.assertEqual(rt.behaviour.idle_cutoff([10, 10]), config.BEHAVIOUR_IDLE_MIN_S)
        self.assertEqual(rt.behaviour.idle_cutoff([60, 80, 100]), 3 * 80)

    def test_fast_and_correct_twice_brings_a_harder_quiz(self):
        rt = self.start()
        asked = []
        real = rt.engine.generate
        rt.engine.generate = lambda itype, concept, difficulty="standard": asked.append(difficulty) or real(itype, concept, difficulty)
        self.answer(rt, "quiz", 60, True)
        self.answer(rt, "quiz", 50, False)
        self.answer(rt, "quiz", 20, True)
        self.tick(rt)
        self.assertEqual(self.behaviour_cards(rt), [])                       # only once so far
        self.answer(rt, "quiz", 15, True)
        self.tick(rt)
        self.assertEqual(self.behaviour_cards(rt), [("quiz", "fast_correct")])
        self.assertEqual(asked[-1], "harder")

    def test_repeated_misses_bring_a_flashcard_on_that_concept(self):
        rt = self.start()
        c = rt.ladder.order[1]
        self.answer(rt, "flashcard", 5, False, concept=c)
        self.tick(rt)
        self.assertEqual(self.behaviour_cards(rt), [])
        self.answer(rt, "flashcard", 5, False, concept=c)
        self.tick(rt)
        last = rt.repo.interventions_for(rt.session_id)[-1]
        self.assertEqual((last["intervention_type"], last["trigger_detail"], last["concept_id"]), ("flashcard", "repeated_misses", c))
        rt.respond(last["intervention_id"], {"rating": "got_it"})
        self.tick(rt, config.MIN_GAP_S)
        self.assertEqual(len(self.behaviour_cards(rt)), 1)                   # served once, not again

    def test_two_wrong_answers_in_a_row_bring_an_explanation_once(self):
        rt = self.start()
        a, b, c = rt.ladder.order[:3]                                         # a different concept each time
        self.answer(rt, "quiz", 20, False, concept=a)
        self.answer(rt, "quiz", 20, True, concept=b)
        self.answer(rt, "quiz", 20, False, concept=c)
        self.tick(rt)
        self.assertEqual(self.behaviour_cards(rt), [])                       # wrong, right, wrong: no streak
        self.answer(rt, "quiz", 20, False, concept=b)                         # same speed: not "slow"
        self.tick(rt)
        last = rt.repo.interventions_for(rt.session_id)[-1]
        self.assertEqual((last["intervention_type"], last["trigger_detail"], last["concept_id"]), ("explanation", "wrong_streak", b))
        rt.respond(last["intervention_id"], {})
        self.tick(rt, config.MIN_GAP_S)
        self.assertEqual(self.behaviour_cards(rt), [("explanation", "wrong_streak")])   # served once
        self.post("/api/session/end", {})
        with mock.patch.object(config, "BEHAVIOUR_POLICY", False):            # behind the existing switch
            rt2 = self.start()
            self.answer(rt2, "quiz", 20, False, concept=a)
            self.answer(rt2, "quiz", 20, False, concept=b)
            self.tick(rt2)
            self.assertEqual(self.behaviour_cards(rt2), [])

    def test_long_idle_brings_a_check_in_and_needs_a_history(self):
        rt = self.start()
        rt.activity()
        self.tick(rt, 400)
        self.assertEqual(self.cards(rt), [])                                  # no history of gaps yet: no idle rule
        for _ in range(3):
            self.clock.t += 20
            rt.activity()
        self.tick(rt, config.BEHAVIOUR_IDLE_MIN_S)                            # exactly the cut-off: not yet
        self.assertEqual(self.cards(rt), [])
        self.tick(rt, 1)
        self.assertEqual(self.behaviour_cards(rt), [("break", "idle")])

    def test_precedence_state_then_lapse_then_behaviour_then_timer(self):
        rt = self.start()
        self.answer(rt, "flashcard", 5, False, concept=rt.ladder.order[0])
        self.answer(rt, "flashcard", 5, False, concept=rt.ladder.order[0])   # a behaviour card is now due
        self.cue(rt, "eyes_closed")                                           # a lapse too
        rt.repo.write_state(rt.session_id, "OVERLOAD", "tar", 3.0, "test")    # and a state change
        with mock.patch.object(config, "QUIZ_EVERY_S", 0):                    # and the quiz timer
            for _ in range(4):
                self.tick(rt, config.MIN_GAP_S)
                if rt.engine.active_id:
                    self.close_active(rt)
        order = [(k, d) for _, k, d in self.cards(rt)][2:]
        # no timer quiz afterwards: the quiz timer does not run during OVERLOAD (unchanged rule)
        self.assertEqual(order, [("state", None), ("lapse", "eyes_closed"), ("behaviour", "repeated_misses")])

    def test_a_due_behaviour_card_comes_before_the_quiz_timer(self):
        rt = self.start()
        self.answer(rt, "flashcard", 5, False, concept=rt.ladder.order[0])
        self.answer(rt, "flashcard", 5, False, concept=rt.ladder.order[0])
        with mock.patch.object(config, "QUIZ_EVERY_S", 0):
            self.tick(rt)
            self.close_active(rt)
            self.tick(rt, config.MIN_GAP_S)
        self.assertEqual([(k, d) for _, k, d in self.cards(rt)][2:], [("behaviour", "repeated_misses"), ("timer", None)])

    def test_behaviour_waits_for_the_gap_and_poor_signal_does_not_hold_it(self):
        rt = self.start()
        self.cue(rt, "signal_lost")
        rt.repo.write_state(rt.session_id, "OVERLOAD", "tar", 3.0, "test")    # EEG card: held while contact is poor
        self.answer(rt, "flashcard", 5, False, concept=rt.ladder.order[0])
        iid = rt.engine.start("flashcard", "OPTIMAL", "timer", rt._section_concepts(), concept=rt.ladder.order[0])
        self.tick(rt)
        rt.respond(iid, {"rating": "missed"})
        self.tick(rt, 30)
        self.assertEqual(self.behaviour_cards(rt), [])                       # 2-min gap since the last card
        self.tick(rt, config.MIN_GAP_S)
        self.assertEqual(self.behaviour_cards(rt), [("flashcard", "repeated_misses")])
        self.assertNotIn("state", [k for _, k, _ in self.cards(rt)])
        self.assertEqual(rt.unserved_state, "OVERLOAD")

    def test_random_and_control_get_no_behaviour_cards(self):
        for condition in ("control", "random"):
            rt = self.start(condition)
            rt.random_plan = []
            for _ in range(3):
                self.clock.t += 20
                rt.activity()
            self.tick(rt, 1000)
            self.assertEqual(self.behaviour_cards(rt), [], condition)
            self.post("/api/session/end", {})


class LapseValidationBlockTests(AppTestCase):
    def test_short_validation_offers_the_lapse_blocks_last(self):
        """Part 5.1: eyes_open first, the balanced blocks, then frequent blinking and fidgeting."""
        with mock.patch.object(config, "VALIDATION_BLOCKS_DIR", Path(self.tmp.name) / "vb"):
            r = self.post("/api/session/start", {"mode": "validation", "source": "replay", "participant": "V03",
                                                 "short": True}).get_json()
        self.assertEqual(r["validation_blocks"][0], "eyes_open")
        self.assertEqual(r["validation_blocks"][-2:], ["frequent_blinking", "fidgeting"])
        self.assertEqual(len(r["validation_blocks"]), 6)


class YokingTests(unittest.TestCase):
    def test_random_part_copies_lapse_and_behaviour_cards_too(self):
        """Part 2.4: a yoked Random part gets every Adaptive card, whatever triggered it."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            pid = repo.get_or_create_participant("P01")
            sid = repo.create_session(pid, "adaptive", "hashing", "replay", "study")
            repo.write_state(sid, "OPTIMAL", None, None, "start")
            for kind, itype in (("state", "explanation"), ("lapse", "break"), ("behaviour", "flashcard"),
                                ("timer", "quiz"), ("random", "quiz")):
                repo.write_intervention(sid, "OPTIMAL", kind, itype, "c", None)
            repo.write_quiz(sid, pid, "hashing", "immediate", 1, 2, {})
            repo.end_session(sid)
            _, items = repo.adaptive_schedule_of("P01")
            self.assertEqual([t for _, t in items], ["explanation", "break", "flashcard", "quiz"])
            repo.close()


if __name__ == "__main__":
    unittest.main()
