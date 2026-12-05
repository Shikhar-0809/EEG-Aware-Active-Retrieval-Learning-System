"""Connection robustness: reconnect with backoff, PAUSED during a dropout, buffering across
short gaps, dropout stats in the report. A scripted fake source drops out on a fake clock."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import numpy as np

from eeg_learning import config
from eeg_learning.acquisition import RecordingFinished, SourceError, reconnect_delay
from eeg_learning.bridge import HeadsetBridge
from eeg_learning.classifier import Baseline
from eeg_learning.db import SessionRepository
from eeg_learning.producer import EEGProducer
from eeg_learning.reporting import MetacognitiveReporter

CHUNK = 128                                   # samples per read = 0.25 s at 512 Hz
DT = CHUNK / config.FS


class Clock:
    def __init__(self):
        self.t = 1000.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s
    sleeps: list


class DroppingSource:
    """script: ('data', seconds) | ('silence', seconds) | ('error',) | ('connect_fails', n); then the end."""
    def __init__(self, clock, script):
        self.clock, self.script, self.fail_connects = clock, list(script), 0
        self.rng = np.random.default_rng(0)
        self._left = 0
        self.connects = 0

    def connect(self):
        self.connects += 1
        if self.fail_connects:
            self.fail_connects -= 1
            raise SourceError("semaphore timeout")

    def close(self):
        pass

    def describe(self):
        return "fake dropping source"

    def read_chunk(self):
        while self._left <= 0:
            if not self.script:
                raise RecordingFinished("Recording finished")
            step = self.script.pop(0)
            if step[0] == "error":
                raise SourceError("link lost")
            if step[0] == "connect_fails":
                self.fail_connects = step[1]
                continue
            self._kind, self._left = step[0], round(step[1] / DT)
        self._left -= 1
        self.clock.t += DT
        if self._kind == "silence":
            return np.empty(0), None
        return self.rng.normal(0, 30, CHUNK), 0


def run(script):
    clock = Clock()
    clock.sleeps = []
    d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    repo = SessionRepository(Path(d.name) / "t.db")
    sid = repo.create_session(repo.get_or_create_participant("DEMO-t"), "adaptive", "hashing", "replay")
    src = DroppingSource(clock, script)
    p = EEGProducer(sid, src, repo, baseline=Baseline({f: 1.0 for f in config.FEATURES},
                                                      {f: 0.1 for f in config.FEATURES}))
    p._clock, p._sleep = clock.now, clock.sleep
    seen = []
    original = p._set
    p._set = lambda state, detail=None, phase=None, remaining=None: (seen.append((state, phase)),
                                                                     original(state, detail, phase, remaining))
    resets = []
    original_gap = p.on_gap
    p.on_gap = lambda: (resets.append(clock.t), original_gap())
    with contextlib.redirect_stderr(io.StringIO()):
        p.run()
    return repo, sid, seen, clock, resets, d


class DropoutTests(unittest.TestCase):
    def test_short_gap_keeps_the_buffer_long_gap_resets_and_both_are_reported(self):
        repo, sid, seen, clock, resets, d = run([
            ("data", 20), ("silence", 2),                          # short: paused, buffer kept
            ("data", 10), ("connect_fails", 2), ("error",),         # link lost: 2 failed reconnects
            ("data", 6)])
        try:
            rows = repo.table("dropouts", sid)
            self.assertEqual([r["evidence_reset"] for r in rows], [0, 1])
            self.assertAlmostEqual(rows[0]["seconds"], 2.0, delta=DT * 2)
            self.assertGreater(rows[1]["seconds"], config.DROPOUT_MAX_GAP_S)   # 1 + 2 s of backoff
            self.assertEqual(clock.sleeps, [reconnect_delay(1), reconnect_delay(2)])
            self.assertEqual(len(resets), 1)                                   # only the long gap reset
            self.assertIn(("PAUSED", "dropout"), seen)
            after_pause = seen[seen.index(("PAUSED", "dropout")) + 1:]
            self.assertIn(("STREAMING", None), after_pause)                    # resumes after the gap
            stats = MetacognitiveReporter(sid, repo).generate()["dropouts"]
            self.assertEqual(stats["count"], 2)
            self.assertEqual(stats["evidence_resets"], 1)
            self.assertAlmostEqual(stats["total_s"], rows[0]["seconds"] + rows[1]["seconds"], places=1)
            self.assertAlmostEqual(stats["longest_s"], rows[1]["seconds"], places=1)
            # epochs keep coming after both gaps (36 s of data, 2 s hop, a fresh epoch after the reset)
            self.assertGreater(len([e for e in repo.table("eeg_epochs", sid) if e["phase"] == "task"]), 12)
        finally:
            repo.close()
            d.cleanup()

    def test_gives_up_after_the_last_attempt(self):
        repo, sid, seen, clock, resets, d = run([("data", 4), ("connect_fails", 99), ("error",)])
        try:
            self.assertEqual(len(clock.sleeps), config.RECONNECT_MAX_ATTEMPTS)
            self.assertEqual(max(clock.sleeps), config.RECONNECT_BACKOFF_MAX_S)
            self.assertIn("Reconnection failed", repo.get_system_state(sid)["detail"])
        finally:
            repo.close()
            d.cleanup()

    def test_backoff_doubles_to_a_cap(self):
        self.assertEqual([reconnect_delay(a) for a in range(1, 7)], [1, 2, 4, 8, 10, 10])

    def test_bridge_reconnects_with_the_same_backoff(self):
        clock = Clock()
        clock.sleeps = []
        src = DroppingSource(clock, [])
        src.fail_connects = 3
        bridge = HeadsetBridge(src)
        with contextlib.redirect_stdout(io.StringIO()):
            bridge._connect_headset(sleep=clock.sleep)
        self.assertEqual(clock.sleeps, [1, 2, 4])
        self.assertTrue(bridge.connected)


if __name__ == "__main__":
    unittest.main()
