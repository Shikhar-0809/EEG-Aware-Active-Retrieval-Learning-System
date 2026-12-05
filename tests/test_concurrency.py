"""Item 14: several sessions writing to one database at once (the app, the producer and
the browser each hold their own connection in a real run)."""
import tempfile
import threading
import unittest
from pathlib import Path

from eeg_learning.db import SessionRepository
from eeg_learning.processing import FeatureSet

N_SESSIONS, N_EPOCHS, N_SUBMITS = 6, 60, 8


class ConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = Path(self.tmp.name) / "c.db"
        setup = SessionRepository(self.db)
        self.sessions = [setup.create_session(setup.get_or_create_participant(f"P{n:02d}"), "adaptive", "hashing",
                                              "replay", "study") for n in range(1, N_SESSIONS + 1)]
        setup.close()
        self.addCleanup(self.tmp.cleanup)

    def run_threads(self, targets):
        errors = []

        def guard(fn):
            try:
                fn()
            except Exception as exc:                     # surfaced below, not lost in the thread
                errors.append(exc)
        threads = [threading.Thread(target=guard, args=(t,)) for t in targets]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])

    def test_parallel_sessions_keep_every_row_and_save_each_answer_once(self):
        barrier = threading.Barrier(N_SESSIONS * 2 + N_SUBMITS)
        repos = []

        def producer(sid):                               # one connection per writer, like separate processes
            repo = SessionRepository(self.db)
            repos.append(repo)
            barrier.wait()
            for i in range(N_EPOCHS):
                fs = FeatureSet(i, 3, 1, 1, 3.0, 3.0, 1.0, 20, eng=1.0)
                repo.write_epoch(sid, fs, "task", "OPTIMAL", "OPTIMAL")
                if i % 10 == 0:
                    repo.write_state(sid, "OPTIMAL", None, None, f"tick {i}")

        def browser(sid):                                # the participant answers while EEG keeps arriving
            repo = SessionRepository(self.db)
            repos.append(repo)
            pid = repo.get_session(sid)["participant_id"]
            barrier.wait()
            repo.write_tlx(sid, "adaptive", {k: 50 for k in ("mental", "physical", "temporal", "performance",
                                                              "effort", "frustration")})
            repo.write_quiz(sid, pid, "hashing", "immediate", 1.0, 3, [{"answer": f"s{sid}"}])

        shared = SessionRepository(self.db)              # double-clicked submit: many threads, one connection
        repos.append(shared)
        target = self.sessions[0]
        pid0 = shared.get_session(target)["participant_id"]
        ids = []

        def double_submit():
            barrier.wait()
            ids.append(shared.write_quiz(target, pid0, "hashing", "retention", 1.0, 3, [{"answer": "dup"}],
                                         hours_since=48.0))

        self.run_threads([lambda s=s: producer(s) for s in self.sessions] + [lambda s=s: browser(s) for s in self.sessions]
                         + [double_submit] * N_SUBMITS)
        check = SessionRepository(self.db)
        try:
            for sid in self.sessions:
                self.assertEqual(len(check.table("eeg_epochs", sid)), N_EPOCHS)
                self.assertEqual(len(check.table("state_log", sid)), N_EPOCHS // 10)
                self.assertEqual(len(check.table("nasa_tlx", sid)), 1)
                quizzes = [q for q in check.table("quiz_results", sid) if q["quiz_type"] == "immediate"]
                self.assertEqual([q["answers_json"] for q in quizzes], [f'[{{"answer": "s{sid}"}}]'])   # no mix-ups
            retention = [q for q in check.table("quiz_results", target) if q["quiz_type"] == "retention"]
            self.assertEqual(len(retention), 1)                                      # no duplicate answers
            self.assertEqual(sum(i is not None for i in ids), 1)                     # the others were refused
            self.assertEqual(check._one("PRAGMA integrity_check")["integrity_check"], "ok")
            # a second submit later is refused the same way
            self.assertIsNone(check.write_tlx(target, "adaptive", {k: 1 for k in ("mental", "physical", "temporal",
                                                                                  "performance", "effort", "frustration")}))
        finally:
            check.close()
            for r in repos:
                r.close()


if __name__ == "__main__":
    unittest.main()
