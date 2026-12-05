"""Run with:  python -m unittest discover tests -v"""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from eeg_learning import config
from eeg_learning.acquisition import ThinkGearPacketParser
from eeg_learning.classifier import Baseline, BaselineCalibrator, CognitiveStateClassifier, State
from eeg_learning.db import SessionRepository
from eeg_learning.learning import ConceptLadder, Material, ReviewScheduler, score_answer
from eeg_learning.processing import Epocher, FeatureExtractor, FeatureSet

FS = config.FS


def tone(freq, seconds=4, amp_uv=10.0):
    t = np.arange(int(FS * seconds)) / FS
    return amp_uv * np.sin(2 * np.pi * freq * t) / config.COUNTS_TO_UV   # in raw counts


def packet(payload: bytes) -> bytes:
    return bytes([0xAA, 0xAA, len(payload)]) + payload + bytes([(~sum(payload)) & 0xFF])


class AcquisitionTests(unittest.TestCase):
    def test_parser_raw_and_poor_signal(self):
        raw = packet(bytes([0x80, 0x02, 0xFF, 0x38]))          # -200
        poor = packet(bytes([0x02, 26, 0x04, 50, 0x05, 60]))
        p = ThinkGearPacketParser()
        r1, q1 = p.feed(raw[:3])                                 # split across reads
        r2, q2 = p.feed(raw[3:] + poor + raw)
        self.assertEqual(r1 + r2, [-200, -200])
        self.assertEqual(q2, 26)

    def test_parser_rejects_bad_checksum(self):
        bad = bytearray(packet(bytes([0x80, 0x02, 0x00, 0x10])))
        bad[-1] ^= 0xFF
        p = ThinkGearPacketParser()
        raws, _ = p.feed(bytes(bad) + packet(bytes([0x80, 0x02, 0x00, 0x05])))
        self.assertEqual(raws, [5])
        self.assertEqual(p.bad_checksums, 1)


class ProcessingTests(unittest.TestCase):
    def setUp(self):
        self.fx = FeatureExtractor()

    def test_band_power_lands_in_right_band(self):
        theta = self.fx.extract(tone(6))
        alpha = self.fx.extract(tone(10))
        beta = self.fx.extract(tone(20))
        self.assertGreater(theta.theta, 10 * max(theta.alpha, theta.beta))
        self.assertGreater(alpha.alpha, 10 * max(alpha.theta, alpha.beta))
        self.assertGreater(beta.beta, 10 * max(beta.theta, beta.alpha))
        self.assertGreater(theta.tar, 10)
        self.assertGreater(alpha.abr, 10)

    def test_filter_removes_dc_and_line_noise(self):
        sig = tone(10) + 5000 + tone(50, amp_uv=40)
        fs = self.fx.extract(sig)
        self.assertLess(fs.p2p_uv, 30)            # 10 uV tone survives, DC + 50 Hz gone

    def test_artifact_rejection(self):
        self.assertFalse(self.fx.extract(tone(10, amp_uv=20)).artifact)
        self.assertTrue(self.fx.extract(tone(10, amp_uv=200)).artifact)
        self.assertTrue(self.fx.extract(tone(10), signal_quality=200).artifact)

    def test_blink_is_cut_out_instead_of_rejecting_the_epoch(self):
        clean = tone(10)                                       # 10 uV alpha
        blink = np.zeros_like(clean)
        i = int(1.0 * FS); w = int(0.35 * FS)
        blink[i:i + w] = 120 * np.hanning(w) / config.COUNTS_TO_UV
        a, b = self.fx.extract(clean), self.fx.extract(clean + blink)
        self.assertFalse(b.artifact)
        self.assertLess(abs(b.tar - a.tar), 0.1)               # theta not inflated by the blink
        without_cut = FeatureExtractor()
        without_cut.segment_mask = lambda f, r: (np.ones(7, dtype=bool), 0)
        self.assertGreater(without_cut.extract(clean + blink).theta, 5 * b.theta)

    def test_amplitude_is_measured_on_the_kept_segments(self):
        """V3-1: the blink that was cut out of the spectrum must not set the epoch's amplitude."""
        clean = tone(10)
        blink = np.zeros_like(clean)
        i = int(1.0 * FS); w = int(0.35 * FS)
        blink[i:i + w] = 120 * np.hanning(w) / config.COUNTS_TO_UV
        fs = self.fx.extract(clean + blink)
        self.assertGreater(fs.p2p_uv, 60)                      # whole epoch: the blink dominates
        self.assertLess(fs.p2p_kept_uv, fs.p2p_uv / 2)         # kept segments: the blink is mostly gone
        self.assertGreater(fs.delta, 0)

    def test_blinks_everywhere_reject_the_epoch(self):
        sig = tone(10).copy()
        w = int(0.35 * FS)
        for start in np.arange(0, 4 * FS - w, int(0.6 * FS)):
            sig[start:start + w] += 120 * np.hanning(w) / config.COUNTS_TO_UV
        fs = self.fx.extract(sig)
        self.assertTrue(fs.artifact)
        self.assertIn("blink", fs.reject_reason)

    def test_epocher_quality_in_overlap(self):
        ep = Epocher()
        q = []
        for i in range(8):                                     # 8 s of data, poor contact only in second 2
            q += [w for *_, w in ep.push(np.zeros(FS), 200 if i == 2 else 0)]
        self.assertEqual(q, [200, 200, 0])                     # epochs 0-4 s and 2-6 s both contain second 2

    def test_epocher_overlap(self):
        ep = Epocher()
        starts = [s for chunk in np.array_split(np.zeros(FS * 10), 37) for _, s, _ in ep.push(chunk)]
        self.assertEqual(starts, [0.0, 2.0, 4.0, 6.0])


def fs_with(tar, tbr, abr, artifact=False, eng=1.0):
    return FeatureSet(0, 1, 1, 1, tar, tbr, abr, 10.0, None, artifact, "x" if artifact else "", eng)


class ClassifierTests(unittest.TestCase):
    """The original per-epoch hysteresis rules (STATE_DECISION = "hysteresis")."""

    def setUp(self):
        self.addCleanup(setattr, config, "STATE_DECISION", config.STATE_DECISION)
        self.addCleanup(setattr, config, "START_STATE", config.START_STATE)
        config.STATE_DECISION = "hysteresis"
        config.START_STATE = "OPTIMAL"           # these tests pin the original OPTIMAL start

    def make(self):
        b = Baseline({"tar": 1.0, "tbr": 1.0, "abr": 1.0, "eng": 1.0}, {"tar": 1.0, "tbr": 1.0, "abr": 1.0, "eng": 1.0})
        return CognitiveStateClassifier(b)

    def test_starts_optimal_and_needs_two_epochs_for_overload(self):
        c = self.make()
        self.assertEqual(c.current_state, State.OPTIMAL)
        self.assertIsNone(c.classify(fs_with(2.5, 1, 1)))
        self.assertEqual(c.classify(fs_with(2.5, 1, 1)), State.OVERLOAD)

    def test_transition_band_is_indeterminate(self):
        c = self.make()
        step = c.update(fs_with(1.7, 1, 1))        # between mu+0.5sd and mu+1sd
        self.assertIsNone(step.candidate)
        self.assertEqual(step.state, State.OPTIMAL)

    def test_break_after_sustained_overload(self):
        c = self.make()
        states = [c.update(fs_with(2.5, 1, 1)).state for _ in range(5)]
        self.assertEqual(states, [State.OPTIMAL, State.OVERLOAD, State.OVERLOAD, State.OVERLOAD, State.BREAK])

    def test_exit_needs_hysteresis(self):
        c = self.make()
        for _ in range(2):
            c.update(fs_with(2.5, 1, 1))
        # four OPTIMAL candidates; exit threshold (tar < 1.5) met from the first
        out = [c.update(fs_with(1.0, 1.0, 1.0)).state for _ in range(4)]
        self.assertEqual(out[-1], State.OPTIMAL)
        self.assertEqual(out[:3], [State.OVERLOAD] * 3)

    def test_rejected_epoch_is_skipped_not_a_reset(self):
        c = self.make()
        c.update(fs_with(2.5, 1, 1))
        c.update(fs_with(9, 9, 9, artifact=True))            # one noisy epoch in the middle
        self.assertEqual(c.update(fs_with(2.5, 1, 1)).state, State.OVERLOAD)

    def test_exit_gate_is_stricter_than_optimal_entry(self):
        c = self.make()
        for _ in range(2):
            c.update(fs_with(2.5, 1, 1))                       # OVERLOAD
        # TAR 1.4: an OPTIMAL candidate (< 1.5) but not below the exit level (1.25)
        states = [c.update(fs_with(1.4, 1, 1)).state for _ in range(10)]
        self.assertEqual(set(states), {State.OVERLOAD})
        states = [c.update(fs_with(1.0, 1, 1)).state for _ in range(4)]
        self.assertEqual(states[-1], State.OPTIMAL)

    def test_break_can_be_left_despite_noise(self):
        c = self.make()
        for _ in range(5):
            c.update(fs_with(2.5, 1, 1))
        self.assertEqual(c.current_state, State.BREAK)
        # optimal epochs interleaved with rejected ones still end the break
        for _ in range(4):
            c.update(fs_with(1.0, 1, 1)); c.update(fs_with(9, 9, 9, artifact=True))
        self.assertEqual(c.current_state, State.OPTIMAL)

    def test_break_times_out_when_signal_stays_noisy(self):
        c = self.make()
        for _ in range(5):
            c.update(fs_with(2.5, 1, 1))
        steps = [c.update(fs_with(9, 9, 9, artifact=True)) for _ in range(config.BREAK_MAX_S // config.HOP_SECONDS + 1)]
        self.assertEqual(c.current_state, State.OPTIMAL)
        self.assertIn("timeout", [s for s in steps if s.changed][0].reason)

    def test_high_alpha_is_not_optimal(self):
        c = self.make()                                        # e.g. eyes closed: ABR far above baseline
        step = c.update(fs_with(1.0, 1.0, 3.0))
        self.assertIsNone(step.candidate)

    def test_disengaged_low_engagement(self):
        c = self.make()                                    # eng threshold = 1.0 - 0.5 * 1.0 = 0.5
        self.assertIsNone(c.classify(fs_with(1.0, 1.0, 1.0, eng=0.3)))
        self.assertEqual(c.classify(fs_with(1.0, 1.0, 1.0, eng=0.3)), State.DISENGAGED)
        self.assertIn("engagement", c.last_step.reason)

    def test_overload_wins_over_low_engagement(self):
        c = self.make()                                    # high TAR is overload even if engagement is low
        c.update(fs_with(2.5, 1.0, 1.0, eng=0.3))
        self.assertEqual(c.update(fs_with(2.5, 1.0, 1.0, eng=0.3)).state, State.OVERLOAD)

    def test_disengaged_exit_needs_engagement_back_to_baseline(self):
        c = self.make()
        for _ in range(2):
            c.update(fs_with(1.0, 1.0, 1.0, eng=0.3))
        # optimal-range TAR/TBR but engagement only 0.8 (< exit level 1.25): stays DISENGAGED
        states = [c.update(fs_with(1.0, 1.0, 1.0, eng=0.8)).state for _ in range(5)]
        self.assertEqual(set(states), {State.DISENGAGED})
        states = [c.update(fs_with(1.0, 1.0, 1.0, eng=1.3)).state for _ in range(4)]
        self.assertEqual(states[-1], State.OPTIMAL)

    def test_three_state_fallback(self):
        self.addCleanup(setattr, config, "ENABLE_DISENGAGED", config.ENABLE_DISENGAGED)
        config.ENABLE_DISENGAGED = False
        c = self.make()
        c.update(fs_with(1.0, 1.0, 1.0, eng=0.3))
        self.assertEqual(c.update(fs_with(1.0, 1.0, 1.0, eng=0.3)).state, State.OPTIMAL)

    def test_old_baseline_without_engagement(self):
        c = CognitiveStateClassifier(Baseline({"tar": 1.0, "tbr": 1.0, "abr": 1.0}, {"tar": 1.0, "tbr": 1.0, "abr": 1.0}))
        c.update(fs_with(1.0, 1.0, 1.0, eng=0.0))
        self.assertEqual(c.update(fs_with(1.0, 1.0, 1.0, eng=0.0)).state, State.OPTIMAL)


class DeltaRegressionTests(unittest.TestCase):
    def test_slope_fitted_on_reference_phase_and_applied(self):
        """V3-1 option: TAR that only follows 1-4 Hz power is flattened by the fitted slope."""
        self.addCleanup(setattr, config, "TAR_DELTA_REGRESSION", config.TAR_DELTA_REGRESSION)
        config.TAR_DELTA_REGRESSION = True
        cal = BaselineCalibrator()
        rng = np.random.default_rng(0)
        for phase in cal.phase_durations:
            for d in np.exp(rng.normal(0, 0.5, 40)):            # TAR = 2 * delta ** 0.8 * small noise
                f = FeatureSet(0, 1, 1, 1, 2 * d ** 0.8 * np.exp(rng.normal(0, 0.05)), 1 + rng.random(), 1 + rng.random(),
                               10.0, None, False, "", 1 + rng.random(), d)
                cal.add(phase, f)
        b = cal.compute_baseline()
        self.assertAlmostEqual(b.delta_slope, 0.8, delta=0.05)
        lo = b.adjust(FeatureSet(0, 1, 1, 1, 2 * 0.5 ** 0.8, 1, 1, 10, delta=0.5)).tar
        hi = b.adjust(FeatureSet(0, 1, 1, 1, 2 * 4.0 ** 0.8, 1, 1, 10, delta=4.0)).tar
        self.assertAlmostEqual(lo, hi, delta=0.05)             # was 1.1 vs 6.1: delta-driven difference removed
        self.assertIs(Baseline({}, {}).adjust(f), f)          # off: unchanged

    def test_slope_survives_the_database(self):
        from eeg_learning.db import SessionRepository
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = SessionRepository(Path(d) / "t.db")
            repo.connection.execute("PRAGMA foreign_keys=OFF")
            repo.write_baseline(1, Baseline({"tar": 1.0}, {"tar": 0.5}, {"tar": 30}, 0.7, 1.2))
            b = repo.load_baseline(1)
            self.assertEqual((b.means, b.delta_slope, b.delta_ref), ({"tar": 1.0}, 0.7, 1.2))
            repo.connection.close()


class UnknownStartTests(unittest.TestCase):
    """V3-3: no state is assumed; OPTIMAL needs the same window evidence as any other state."""

    def setUp(self):
        for name in ("STATE_DECISION", "START_STATE", "TWO_STATE_MODE"):
            self.addCleanup(setattr, config, name, getattr(config, name))
        config.STATE_DECISION, config.START_STATE, config.TWO_STATE_MODE = "window", "UNKNOWN", False
        b = Baseline({"tar": 1.0, "tbr": 1.0, "abr": 1.0, "eng": 1.0}, {"tar": 1.0, "tbr": 1.0, "abr": 1.0, "eng": 1.0})
        self.c = CognitiveStateClassifier(b)

    def test_starts_unknown_and_optimal_needs_evidence(self):
        self.assertEqual(self.c.current_state, State.UNKNOWN)
        steps = [self.c.update(fs_with(1.0, 1.0, 1.0)) for _ in range(15)]
        self.assertEqual([i for i, s in enumerate(steps) if s.changed], [14])   # 30 s of OPTIMAL evidence
        self.assertEqual(self.c.current_state, State.OPTIMAL)

    def test_noise_keeps_unknown(self):
        for i in range(60):                    # 50/50 OPTIMAL/OVERLOAD: no majority, nothing confirmed
            self.c.update(fs_with(2.5 if i % 2 else 1.0, 1.0, 1.0))
        self.assertEqual(self.c.current_state, State.UNKNOWN)

    def test_break_timeout_returns_to_unknown(self):
        for _ in range(75):
            self.c.update(fs_with(2.5, 1.0, 1.0))
        self.assertEqual(self.c.current_state, State.BREAK)
        for _ in range(config.BREAK_MAX_S // config.HOP_SECONDS + 1):
            self.c.update(fs_with(9, 9, 9, artifact=True))
        self.assertEqual(self.c.current_state, State.UNKNOWN)

    def test_two_state_mode(self):
        config.TWO_STATE_MODE = True
        self.assertEqual(self.c.candidate(fs_with(1.7, 1.0, 1.0))[0], State.NOT_OPTIMAL)   # transition band too
        self.assertEqual(self.c.candidate(fs_with(1.0, 1.0, 1.0, eng=0.3))[0], State.OPTIMAL)  # no DISENGAGED
        for _ in range(15):
            self.c.update(fs_with(2.5, 1.0, 1.0))
        self.assertEqual(self.c.current_state, State.NOT_OPTIMAL)
        for _ in range(60):
            self.c.update(fs_with(2.5, 1.0, 1.0))
        self.assertEqual(self.c.current_state, State.BREAK)


class WindowDecisionTests(unittest.TestCase):
    """Default STATE_DECISION = "window": measured every 2 s, decided over 30 s."""

    def setUp(self):
        self.addCleanup(setattr, config, "STATE_DECISION", config.STATE_DECISION)
        self.addCleanup(setattr, config, "START_STATE", config.START_STATE)
        config.STATE_DECISION = "window"
        config.START_STATE = "OPTIMAL"           # see UnknownStartTests for the default
        b = Baseline({"tar": 1.0, "tbr": 1.0, "abr": 1.0, "eng": 1.0}, {"tar": 1.0, "tbr": 1.0, "abr": 1.0, "eng": 1.0})
        self.c = CognitiveStateClassifier(b)

    def run_epochs(self, fs, n):
        return [self.c.update(fs) for _ in range(n)]

    OVER = staticmethod(lambda: fs_with(2.5, 1.0, 1.0))
    OPT = staticmethod(lambda: fs_with(1.0, 1.0, 1.0))
    DIS = staticmethod(lambda: fs_with(1.0, 1.0, 1.0, eng=0.3))

    def test_window_and_majority_come_from_config(self):
        """Item 14: the documented 16 s / 50 % alternative confirms after 8 epochs, not 15."""
        for name in ("STATE_WINDOW_S", "STATE_MAJORITY", "MIN_DWELL_S"):
            self.addCleanup(setattr, config, name, getattr(config, name))
        config.STATE_WINDOW_S, config.STATE_MAJORITY, config.MIN_DWELL_S = 16, 0.5, 16
        c = CognitiveStateClassifier(self.c.baseline)
        steps = [c.update(self.OVER()) for _ in range(15)]
        self.assertEqual([i for i, s in enumerate(steps) if s.changed], [7])      # epoch 8 = 16 s

    def test_flickering_features_do_not_change_state(self):
        steps = [self.c.update(self.OVER() if i % 2 else self.OPT()) for i in range(60)]   # 2 minutes of 50/50 noise
        self.assertFalse(any(s.changed for s in steps))
        self.assertEqual(self.c.current_state, State.OPTIMAL)

    def test_sustained_overload_confirmed_after_30_s(self):
        steps = self.run_epochs(self.OVER(), 15)
        changes = [i for i, s in enumerate(steps) if s.changed]
        self.assertEqual(changes, [14])                       # epoch 15 = 30 s
        self.assertEqual(self.c.current_state, State.OVERLOAD)

    def test_break_after_two_minutes_and_only_optimal_ends_it(self):
        self.run_epochs(self.OVER(), 15)                      # OVERLOAD at 30 s
        steps = self.run_epochs(self.OVER(), 60)              # + 120 s
        self.assertEqual(self.c.current_state, State.BREAK)
        self.assertEqual(sum(s.changed for s in steps), 1)
        self.run_epochs(self.DIS(), 30)                       # disengaged does not end a break
        self.assertEqual(self.c.current_state, State.BREAK)
        self.run_epochs(self.OPT(), 15)
        self.assertEqual(self.c.current_state, State.OPTIMAL)

    def test_at_most_one_change_per_30_s(self):
        steps = self.run_epochs(self.OVER(), 15) + self.run_epochs(self.DIS(), 30) + self.run_epochs(self.OPT(), 30)
        change_epochs = [i for i, s in enumerate(steps) if s.changed]
        self.assertTrue(all(b - a >= 15 for a, b in zip(change_epochs, change_epochs[1:])), change_epochs)
        self.assertEqual([steps[i].state for i in change_epochs], [State.OVERLOAD, State.DISENGAGED, State.OPTIMAL])

    def test_window_break_times_out_when_signal_stays_noisy(self):
        self.run_epochs(self.OVER(), 75)                       # OVERLOAD then BREAK
        self.assertEqual(self.c.current_state, State.BREAK)
        self.run_epochs(fs_with(9, 9, 9, artifact=True), config.BREAK_MAX_S // config.HOP_SECONDS + 1)
        self.assertEqual(self.c.current_state, State.OPTIMAL)

    def test_mostly_rejected_window_holds_state(self):
        bad = fs_with(9, 9, 9, artifact=True)
        steps = [self.c.update(self.OVER() if i % 3 == 0 else bad) for i in range(45)]
        self.assertFalse(any(s.changed for s in steps))


class LearningTests(unittest.TestCase):
    def test_scoring(self):
        req = ["slot depends on m", "key moves to a different slot"]
        self.assertEqual(score_answer("because the slot depends on m so the key moves to a different slot", req), 1.0)
        self.assertEqual(score_answer("because the slot depends on m", req), 0.5)
        self.assertEqual(score_answer("no idea", req), 0.0)

    def test_material_and_ladder(self):
        m = Material("hashing")
        ladder = ConceptLadder(m)
        self.assertIn("collision", ladder.prerequisites_of("separate_chaining"))
        ladder.mark_reached_up_to("collision")
        sched = ReviewScheduler(ladder)
        sched.record_response("hash_function", True)
        self.assertEqual(sched.next_due(), "collision")       # box 1, most recent concept first
        sched.record_response("collision", False)
        self.assertEqual(ladder.weakest_prerequisite("separate_chaining"), "collision")
        for itype in ("quiz", "explanation", "flashcard"):
            self.assertEqual(set(m.fallback[itype]), set(ladder.nodes), itype)


class DbTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            repo = SessionRepository(Path(d) / "t.db")
            pid = repo.get_or_create_participant("P01")
            sid = repo.create_session(pid, "adaptive", "hashing", "replay")
            repo.write_state(sid, "OVERLOAD", "tar", 2.5, "test")
            self.assertEqual(repo.read_new_states(sid)[0]["state"], "OVERLOAD")
            iid = repo.write_intervention(sid, "OVERLOAD", "state", "explanation", "collision")
            repo.complete_intervention(iid, {"explanation": "x"}, "fallback", None, "no_api_key")
            self.assertEqual(repo.get_intervention(iid)["content"]["explanation"], "x")
            repo.close()


if __name__ == "__main__":
    unittest.main()
