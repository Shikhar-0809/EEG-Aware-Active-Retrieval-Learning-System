"""SQLite (WAL) persistence - also the IPC boundary between the two processes (§3.3, §9.1).

Each process opens its own SessionRepository on the same file. The producer
writes epochs/states/system state; the consumer reads them and writes
interventions/responses/quizzes/TLX.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path

from . import config

DELTA_ROW = "tar_delta_slope"   # baselines row holding the TAR_DELTA_REGRESSION slope (mean) and ref (std)
BLINK_ROW = "blink_rate_ref"    # baselines row holding the reading-phase blink rate per minute (hybrid lapse cue)

SCHEMA = """
CREATE TABLE IF NOT EXISTS participants (
    participant_id INTEGER PRIMARY KEY AUTOINCREMENT,
    pseudonym TEXT UNIQUE NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id INTEGER NOT NULL REFERENCES participants(participant_id),
    condition TEXT NOT NULL CHECK (condition IN ('adaptive','random','control')),
    material_id TEXT NOT NULL,
    source TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL,
    notes TEXT
);
-- written by the producer, read by the UI: the system state machine (§6.7)
CREATE TABLE IF NOT EXISTS system_state (
    session_id INTEGER PRIMARY KEY REFERENCES sessions(session_id),
    state TEXT NOT NULL,
    detail TEXT,
    phase TEXT,
    phase_remaining_s REAL,
    signal_quality INTEGER,
    updated_at REAL NOT NULL,
    stop_requested INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS baselines (
    baseline_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    feature_name TEXT NOT NULL,
    mean_value REAL NOT NULL,
    std_value REAL NOT NULL,
    n_epochs INTEGER
);
CREATE TABLE IF NOT EXISTS eeg_epochs (
    epoch_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    timestamp REAL NOT NULL,
    stream_time_s REAL,
    phase TEXT,
    theta_power REAL, alpha_power REAL, beta_power REAL,
    tar REAL, tbr REAL, abr REAL,
    p2p_uv REAL,
    signal_quality INTEGER,
    artifact_flag INTEGER NOT NULL,
    candidate_state TEXT,          -- NULL = INDETERMINATE or rejected
    confirmed_state TEXT
);
CREATE TABLE IF NOT EXISTS state_log (
    state_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    timestamp REAL NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('UNKNOWN','OPTIMAL','OVERLOAD','DISENGAGED','NOT_OPTIMAL','BREAK')),
    triggering_feature TEXT,
    feature_value REAL,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS interventions (
    intervention_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    timestamp REAL NOT NULL,
    trigger_state TEXT,
    trigger_kind TEXT,              -- 'state' | 'lapse' | 'behaviour' | 'timer' (adaptive) or 'random'
    intervention_type TEXT NOT NULL,
    concept_id TEXT,
    status TEXT NOT NULL,           -- pending | shown | answered | timed_out
    source TEXT,                    -- gemini:<model> | claude:<model> | fallback | cache
    reason_code TEXT,               -- why fallback was used, if it was
    generated_content TEXT,
    api_latency_ms REAL,
    shown_at REAL,
    closed_at REAL
);
CREATE TABLE IF NOT EXISTS responses (
    response_id INTEGER PRIMARY KEY AUTOINCREMENT,
    intervention_id INTEGER NOT NULL REFERENCES interventions(intervention_id),
    timestamp REAL NOT NULL,
    learner_answer TEXT,
    correct INTEGER,
    score REAL,
    response_latency_ms REAL
);
CREATE TABLE IF NOT EXISTS concepts (
    concept_id TEXT NOT NULL,
    material_id TEXT NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (material_id, concept_id)
);
CREATE TABLE IF NOT EXISTS concept_edges (
    material_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    prerequisite_id TEXT NOT NULL,
    PRIMARY KEY (material_id, concept_id, prerequisite_id)
);
CREATE TABLE IF NOT EXISTS concept_state (
    participant_id INTEGER NOT NULL,
    material_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    box INTEGER NOT NULL DEFAULT 1,
    repetitions INTEGER NOT NULL DEFAULT 0,
    correct_count INTEGER NOT NULL DEFAULT 0,
    last_reviewed REAL,
    PRIMARY KEY (participant_id, material_id, concept_id)
);
CREATE TABLE IF NOT EXISTS quiz_results (
    quiz_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER REFERENCES sessions(session_id),
    participant_id INTEGER NOT NULL,
    material_id TEXT NOT NULL,
    quiz_type TEXT NOT NULL CHECK (quiz_type IN ('immediate','retention')),
    score REAL, max_score REAL,
    answers_json TEXT,
    administered_at REAL NOT NULL
);
-- validation sessions: one row per guided block (python -m eeg_learning.validate)
CREATE TABLE IF NOT EXISTS validation_blocks (
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    position INTEGER NOT NULL,
    block TEXT NOT NULL,
    started_at REAL NOT NULL,
    ended_at REAL,
    performance_json TEXT,
    PRIMARY KEY (session_id, position)
);
-- connection dropouts (no samples), for the session report
CREATE TABLE IF NOT EXISTS dropouts (
    dropout_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    started_at REAL NOT NULL,
    seconds REAL NOT NULL,
    evidence_reset INTEGER NOT NULL
);
-- hybrid layer: start / end of attention lapses (cause) and trend flags, written by the producer
CREATE TABLE IF NOT EXISTS cue_log (
    cue_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    timestamp REAL NOT NULL,
    stream_time_s REAL,
    kind TEXT NOT NULL,             -- 'lapse' | 'trend'
    cause TEXT,                     -- lapse cause / trend direction; NULL = the cue ended
    detail TEXT
);
-- hybrid Part 2.1: learner behaviour beside the responses table (accuracy, response time and
-- break acceptance are already there): 'activity' = an interaction, seconds = the idle gap before
-- it; 'section' = the learner left section_id after seconds on it
CREATE TABLE IF NOT EXISTS learner_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    timestamp REAL NOT NULL,
    kind TEXT NOT NULL,
    section_id TEXT,
    seconds REAL
);
-- blind human marks for quiz answers (python -m eeg_learning.marking); 0..1 per item
CREATE TABLE IF NOT EXISTS human_marks (
    quiz_id INTEGER NOT NULL REFERENCES quiz_results(quiz_id),
    item_index INTEGER NOT NULL,
    mark REAL NOT NULL CHECK (mark >= 0 AND mark <= 1),
    marker TEXT NOT NULL,
    marked_at REAL NOT NULL,
    PRIMARY KEY (quiz_id, item_index, marker)
);
CREATE TABLE IF NOT EXISTS nasa_tlx (
    tlx_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(session_id),
    condition TEXT,
    mental REAL, physical REAL, temporal REAL, performance REAL,
    effort REAL, frustration REAL, raw_tlx REAL,
    administered_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_epochs_session ON eeg_epochs(session_id, epoch_id);
CREATE INDEX IF NOT EXISTS ix_state_session ON state_log(session_id, state_id);
"""


class SessionRepository:
    def __init__(self, db_path: Path | str = config.DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.db_path), timeout=10, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self._lock = threading.RLock()   # one connection shared by the web threads
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript(SCHEMA)
        self._migrate_state_check()
        for table, col, decl in (("system_state", "raw_tail", "TEXT"), ("system_state", "samples_per_s", "REAL"), ("system_state", "bad_checksums", "INTEGER"),
                                 ("eeg_epochs", "eng", "REAL"), ("eeg_epochs", "delta", "REAL"),
                                 ("eeg_epochs", "on_screen", "INTEGER"), ("system_state", "paused_until", "REAL"),
                                 ("interventions", "trigger_detail", "TEXT"),
                                 ("eeg_epochs", "esense_attention", "INTEGER"), ("eeg_epochs", "esense_meditation", "INTEGER"),
                                 ("eeg_epochs", "blink_count", "INTEGER"), ("eeg_epochs", "blink_rate", "REAL"),
                                 ("eeg_epochs", "eyes_closed_index", "REAL"), ("eeg_epochs", "artefact_burst_rate", "REAL"),
                                 ("eeg_epochs", "signal_lost", "INTEGER"), ("eeg_epochs", "lapse_cause", "TEXT"),
                                 ("eeg_epochs", "trend_slope", "REAL"),
                                 ("quiz_results", "hours_since", "REAL"), ("sessions", "reading_s", "REAL")):
            cols = {r[1] for r in self.connection.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self.connection.commit()

    def _migrate_state_check(self):
        """state_log's CHECK lists the allowed states; SQLite cannot alter a CHECK, so a database
        made before UNKNOWN / NOT_OPTIMAL existed gets its state_log rebuilt, rows kept (V3-3)."""
        old = self.connection.execute("SELECT sql FROM sqlite_master WHERE name='state_log'").fetchone()[0]
        if "'UNKNOWN'" in old:
            return
        ddl = re.search(r"CREATE TABLE IF NOT EXISTS state_log \(.*?\n\);", SCHEMA, re.S).group(0)
        self.connection.executescript(
            "PRAGMA foreign_keys=OFF; BEGIN;"
            + ddl.replace("IF NOT EXISTS state_log", "state_log_new")
            + "INSERT INTO state_log_new SELECT * FROM state_log; DROP TABLE state_log;"
              "ALTER TABLE state_log_new RENAME TO state_log;"
              "CREATE INDEX IF NOT EXISTS ix_state_session ON state_log(session_id, state_id);"
              "COMMIT; PRAGMA foreign_keys=ON;")

    # ------------------------------------------------------------ helpers
    def _exec(self, sql, params=()):
        with self._lock:
            cur = self.connection.execute(sql, params)
            self.connection.commit()
            return cur

    def _one(self, sql, params=()):
        with self._lock:
            row = self.connection.execute(sql, params).fetchone()
        return dict(row) if row else None

    def _all(self, sql, params=()):
        with self._lock:
            return [dict(r) for r in self.connection.execute(sql, params).fetchall()]

    def close(self):
        self.connection.close()

    # ------------------------------------------------------------ sessions
    def get_or_create_participant(self, pseudonym: str) -> int:
        row = self._one("SELECT participant_id FROM participants WHERE pseudonym=?", (pseudonym,))
        if row:
            return row["participant_id"]
        return self._exec("INSERT INTO participants(pseudonym, created_at) VALUES (?,?)", (pseudonym, time.time())).lastrowid

    def create_session(self, participant_id, condition, material_id, source, mode="demo") -> int:
        """mode is stored in sessions.notes: 'study' (counts in the analysis) or 'demo'."""
        sid = self._exec(
            "INSERT INTO sessions(participant_id, condition, material_id, source, started_at, notes) VALUES (?,?,?,?,?,?)",
            (participant_id, condition, material_id, source, time.time(), mode),
        ).lastrowid
        self._exec("INSERT INTO system_state(session_id, state, updated_at) VALUES (?,?,?)", (sid, "IDLE", time.time()))
        return sid

    def get_session(self, session_id):
        return self._one(
            "SELECT s.*, p.pseudonym FROM sessions s JOIN participants p USING(participant_id) WHERE session_id=?",
            (session_id,),
        )

    def end_session(self, session_id, reading_s=None):
        """reading_s: wall-clock time on task (streaming, cards included; accepted pauses and
        headset dropouts excluded) as measured by the app."""
        self._exec("UPDATE sessions SET ended_at=?, reading_s=? WHERE session_id=? AND ended_at IS NULL",
                   (time.time(), reading_s, session_id))

    def list_sessions(self):
        return self._all(
            "SELECT s.session_id, p.pseudonym, s.condition, s.material_id, s.source, s.started_at, s.ended_at, s.notes "
            "FROM sessions s JOIN participants p USING(participant_id) ORDER BY s.session_id DESC"
        )

    # ------------------------------------------------------------ system state (producer -> UI)
    def set_system_state(self, session_id, state, detail=None, phase=None, phase_remaining_s=None, signal_quality=None):
        self._exec(
            "UPDATE system_state SET state=?, detail=?, phase=?, phase_remaining_s=?, signal_quality=?, updated_at=? WHERE session_id=?",
            (state, detail, phase, phase_remaining_s, signal_quality, time.time(), session_id),
        )

    def set_raw_tail(self, session_id, tail_json):
        """The last few seconds of raw EEG (downsampled, µV) for the researcher dashboard."""
        self._exec("UPDATE system_state SET raw_tail=? WHERE session_id=?", (tail_json, session_id))

    def set_samples_per_s(self, session_id, rate):
        self._exec("UPDATE system_state SET samples_per_s=? WHERE session_id=?", (rate, session_id))

    def write_dropout(self, session_id, started_at, seconds, evidence_reset):
        self._exec("INSERT INTO dropouts(session_id, started_at, seconds, evidence_reset) VALUES (?,?,?,?)",
                   (session_id, started_at, seconds, int(evidence_reset)))

    def dropout_stats(self, session_id) -> dict:
        r = self._one("SELECT COUNT(*) AS n, COALESCE(SUM(seconds), 0) AS total, COALESCE(MAX(seconds), 0) AS longest, "
                      "COALESCE(SUM(evidence_reset), 0) AS resets FROM dropouts WHERE session_id=?", (session_id,))
        return {"count": r["n"], "total_s": round(r["total"], 1), "longest_s": round(r["longest"], 1),
                "evidence_resets": r["resets"]}

    def set_paused_until(self, session_id, t):
        """Wall-clock end of an accepted break (0 = no break), so the producer can see it (M2)."""
        self._exec("UPDATE system_state SET paused_until=? WHERE session_id=?", (t, session_id))

    def screen_busy(self, session_id, now=None) -> bool:
        """A card is on screen, or an accepted break is running (M2)."""
        now = time.time() if now is None else now
        row = self._one(
            "SELECT EXISTS(SELECT 1 FROM interventions WHERE session_id=? AND status='shown') "
            "OR COALESCE((SELECT paused_until FROM system_state WHERE session_id=?), 0) > ? AS busy",
            (session_id, session_id, now))
        return bool(row["busy"])

    def set_bad_checksums(self, session_id, n):
        self._exec("UPDATE system_state SET bad_checksums=? WHERE session_id=?", (n, session_id))

    def study_sessions(self, pseudonym):
        """Completed or running study parts for one participant, oldest first."""
        return self._all(
            "SELECT s.* FROM sessions s JOIN participants p USING(participant_id) "
            "WHERE p.pseudonym=? AND s.notes='study' ORDER BY s.session_id", (pseudonym,))

    def load_baseline(self, session_id):
        from .classifier import Baseline
        rows = self._all("SELECT * FROM baselines WHERE session_id=?", (session_id,))
        if not rows:
            return None
        delta = [r for r in rows if r["feature_name"] == DELTA_ROW]
        blink = [r["mean_value"] for r in rows if r["feature_name"] == BLINK_ROW]
        rows = [r for r in rows if r["feature_name"] not in (DELTA_ROW, BLINK_ROW)]
        b = Baseline({r["feature_name"]: r["mean_value"] for r in rows},
                     {r["feature_name"]: r["std_value"] for r in rows},
                     {r["feature_name"]: r["n_epochs"] for r in rows},
                     *((delta[0]["mean_value"], delta[0]["std_value"]) if delta else ()))
        b.blink_rate = blink[0] if blink else None
        return b

    def baseline_reusable(self, baseline_session_id, participant_id, now=None):
        """(ok, reason): v2 N7 - reuse only the same participant's baseline, and only a recent one."""
        b = self.get_session(baseline_session_id)
        if b is None or self.load_baseline(baseline_session_id) is None:
            return False, f"session {baseline_session_id} has no baseline"
        if b["participant_id"] != participant_id:
            return False, f"the baseline of session {baseline_session_id} belongs to another participant"
        age_min = ((time.time() if now is None else now) - b["started_at"]) / 60
        if age_min > config.BASELINE_MAX_AGE_MIN:
            return False, (f"the baseline of session {baseline_session_id} is {age_min:.0f} min old "
                           f"(limit {config.BASELINE_MAX_AGE_MIN} min)")
        return True, "ok"

    def has_quiz(self, session_id, quiz_type):
        return self._one("SELECT 1 AS x FROM quiz_results WHERE session_id=? AND quiz_type=?", (session_id, quiz_type)) is not None

    def has_tlx(self, session_id):
        return self._one("SELECT 1 AS x FROM nasa_tlx WHERE session_id=?", (session_id,)) is not None

    def get_system_state(self, session_id):
        return self._one("SELECT * FROM system_state WHERE session_id=?", (session_id,))

    def request_stop(self, session_id):
        self._exec("UPDATE system_state SET stop_requested=1 WHERE session_id=?", (session_id,))

    def stop_requested(self, session_id) -> bool:
        row = self._one("SELECT stop_requested FROM system_state WHERE session_id=?", (session_id,))
        return bool(row and row["stop_requested"])

    # ------------------------------------------------------------ EEG
    def write_baseline(self, session_id, baseline):
        for feat in baseline.means:
            self._exec(
                "INSERT INTO baselines(session_id, feature_name, mean_value, std_value, n_epochs) VALUES (?,?,?,?,?)",
                (session_id, feat, baseline.means[feat], baseline.stds[feat], baseline.counts.get(feat)),
            )
        if baseline.delta_slope is not None:     # kept with the baseline so a reused one keeps it
            self._exec("INSERT INTO baselines(session_id, feature_name, mean_value, std_value) VALUES (?,?,?,?)",
                       (session_id, DELTA_ROW, baseline.delta_slope, baseline.delta_ref))
        if baseline.blink_rate is not None:
            self._exec("INSERT INTO baselines(session_id, feature_name, mean_value, std_value) VALUES (?,?,?,0)",
                       (session_id, BLINK_ROW, baseline.blink_rate))

    CUE_COLUMNS = ("blink_count", "blink_rate", "eyes_closed_index", "artefact_burst_rate", "signal_lost", "lapse_cause",
                   "trend_slope")

    def write_epoch(self, session_id, fs, phase, candidate=None, confirmed=None, on_screen=False, esense=None, cues=None):
        """esense: the headset's latest eSense values ({"attention", "meditation"}) or None.
        cues: attention cues (attention.Cues.columns()); without them only the blink count is stored."""
        esense = esense or {}
        cues = cues or {"blink_count": fs.blink_count}
        self._exec(
            "INSERT INTO eeg_epochs(session_id, timestamp, stream_time_s, phase, theta_power, alpha_power, beta_power, "
            "tar, tbr, abr, eng, delta, p2p_uv, signal_quality, artifact_flag, candidate_state, confirmed_state, on_screen, "
            "esense_attention, esense_meditation, " + ", ".join(self.CUE_COLUMNS) + ") "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (session_id, time.time(), fs.timestamp, phase, fs.theta, fs.alpha, fs.beta, fs.tar, fs.tbr, fs.abr, fs.eng,
             fs.delta, fs.p2p_uv, fs.signal_quality, int(fs.artifact), candidate, confirmed, int(on_screen),
             esense.get("attention"), esense.get("meditation"), *(cues.get(c) for c in self.CUE_COLUMNS)),
        )

    def write_cue(self, session_id, kind, cause, detail="", stream_time_s=None):
        """A lapse or trend cue started (cause) or ended (cause None)."""
        return self._exec("INSERT INTO cue_log(session_id, timestamp, stream_time_s, kind, cause, detail) VALUES (?,?,?,?,?,?)",
                          (session_id, time.time(), stream_time_s, kind, cause, detail)).lastrowid

    def write_learner_event(self, session_id, kind, section_id=None, seconds=None):
        self._exec("INSERT INTO learner_events(session_id, timestamp, kind, section_id, seconds) VALUES (?,?,?,?,?)",
                   (session_id, time.time(), kind, section_id, seconds))

    def read_new_cues(self, session_id, since_id=0):
        return self._all("SELECT * FROM cue_log WHERE session_id=? AND cue_id>? ORDER BY cue_id", (session_id, since_id))

    def write_state(self, session_id, state, triggering_feature=None, feature_value=None, reason=None):
        return self._exec(
            "INSERT INTO state_log(session_id, timestamp, state, triggering_feature, feature_value, reason) VALUES (?,?,?,?,?,?)",
            (session_id, time.time(), state, triggering_feature, feature_value, reason),
        ).lastrowid

    def read_new_states(self, session_id, since_id=0):
        return self._all("SELECT * FROM state_log WHERE session_id=? AND state_id>? ORDER BY state_id", (session_id, since_id))

    def latest_epochs(self, session_id, n=30):
        rows = self._all("SELECT * FROM eeg_epochs WHERE session_id=? ORDER BY epoch_id DESC LIMIT ?", (session_id, n))
        return rows[::-1]

    # ------------------------------------------------------------ interventions
    def write_intervention(self, session_id, trigger_state, trigger_kind, itype, concept_id, detail=None):
        """trigger_kind: 'state' (EEG transition), 'timer' (quiz timer) or 'random' (Random condition)."""
        return self._exec(
            "INSERT INTO interventions(session_id, timestamp, trigger_state, trigger_kind, intervention_type, concept_id, "
            "status, trigger_detail) VALUES (?,?,?,?,?,?, 'pending', ?)",
            (session_id, time.time(), trigger_state, trigger_kind, itype, concept_id, detail),
        ).lastrowid

    def set_intervention_concept(self, intervention_id, concept_id):
        self._exec("UPDATE interventions SET concept_id=? WHERE intervention_id=?", (concept_id, intervention_id))

    def start_validation_block(self, session_id, position, block):
        self._exec("INSERT OR REPLACE INTO validation_blocks(session_id, position, block, started_at) VALUES (?,?,?,?)",
                   (session_id, position, block, time.time()))

    def end_validation_block(self, session_id, position, performance: dict):
        self._exec("UPDATE validation_blocks SET ended_at=?, performance_json=? WHERE session_id=? AND position=?",
                   (time.time(), json.dumps(performance), session_id, position))

    def validation_blocks(self, session_id):
        return self._all("SELECT * FROM validation_blocks WHERE session_id=? ORDER BY position", (session_id,))

    def participant_id(self, pseudonym):
        row = self._one("SELECT participant_id FROM participants WHERE pseudonym=?", (pseudonym,))
        return row["participant_id"] if row else None

    def adaptive_schedule_of(self, pseudonym):
        """(session_id, [(seconds after reading started, type)]) of this participant's completed
        Adaptive study part, or None."""
        rows = self._all(
            "SELECT s.session_id FROM sessions s JOIN participants p USING(participant_id) "
            "WHERE s.notes='study' AND s.condition='adaptive' AND p.pseudonym=? AND s.ended_at IS NOT NULL "
            "AND EXISTS (SELECT 1 FROM quiz_results q WHERE q.session_id=s.session_id AND q.quiz_type='immediate') "
            "ORDER BY s.session_id DESC LIMIT 1", (pseudonym,))
        if not rows:
            return None
        sid = rows[0]["session_id"]
        start = self._one("SELECT MIN(timestamp) AS t FROM state_log WHERE session_id=?", (sid,))["t"]
        if start is None:
            return None
        ivs = self._all("SELECT timestamp, intervention_type FROM interventions WHERE session_id=? "
                        "AND trigger_kind IN ('state','lapse','behaviour','timer') ORDER BY timestamp", (sid,))
        return sid, [(r["timestamp"] - start, r["intervention_type"]) for r in ivs]

    def complete_intervention(self, intervention_id, content: dict, source, latency_ms, reason_code=None):
        self._exec(
            "UPDATE interventions SET generated_content=?, source=?, api_latency_ms=?, reason_code=?, status='shown', shown_at=? "
            "WHERE intervention_id=?",
            (json.dumps(content), source, latency_ms, reason_code, time.time(), intervention_id),
        )

    def claim_intervention(self, intervention_id) -> bool:
        """Atomically mark a shown card answered. False if another request got there first."""
        return self._exec("UPDATE interventions SET status='answered', closed_at=? WHERE intervention_id=? AND status='shown'",
                          (time.time(), intervention_id)).rowcount == 1

    def close_intervention(self, intervention_id, status):
        # never overwrite a final status (a timeout must not replace an answer that just won)
        self._exec("UPDATE interventions SET status=?, closed_at=? WHERE intervention_id=? AND status IN ('pending','shown')",
                   (status, time.time(), intervention_id))

    def get_intervention(self, intervention_id):
        row = self._one("SELECT * FROM interventions WHERE intervention_id=?", (intervention_id,))
        if row and row["generated_content"]:
            row["content"] = json.loads(row["generated_content"])
        return row

    def interventions_for(self, session_id):
        rows = self._all("SELECT * FROM interventions WHERE session_id=? ORDER BY intervention_id", (session_id,))
        for r in rows:
            r["content"] = json.loads(r["generated_content"]) if r["generated_content"] else None
        return rows

    def write_response(self, intervention_id, answer, correct, score, latency_ms):
        return self._exec(
            "INSERT INTO responses(intervention_id, timestamp, learner_answer, correct, score, response_latency_ms) VALUES (?,?,?,?,?,?)",
            (intervention_id, time.time(), answer, None if correct is None else int(correct), score, latency_ms),
        ).lastrowid

    def responses_for(self, session_id):
        return self._all(
            "SELECT r.*, i.intervention_type, i.concept_id FROM responses r JOIN interventions i USING(intervention_id) "
            "WHERE i.session_id=? ORDER BY r.response_id",
            (session_id,),
        )

    # ------------------------------------------------------------ learning
    def sync_concepts(self, ladder):
        for cid, node in ladder.nodes.items():
            self._exec("INSERT OR REPLACE INTO concepts(concept_id, material_id, label) VALUES (?,?,?)", (cid, ladder.material_id, node["label"]))
            for pre in node.get("prerequisites", []):
                self._exec("INSERT OR IGNORE INTO concept_edges(material_id, concept_id, prerequisite_id) VALUES (?,?,?)", (ladder.material_id, cid, pre))

    def load_concept_states(self, participant_id, material_id):
        return {r["concept_id"]: r for r in self._all(
            "SELECT * FROM concept_state WHERE participant_id=? AND material_id=?", (participant_id, material_id))}

    def save_concept_state(self, participant_id, material_id, cs):
        self._exec(
            "INSERT OR REPLACE INTO concept_state(participant_id, material_id, concept_id, box, repetitions, correct_count, last_reviewed) "
            "VALUES (?,?,?,?,?,?,?)",
            (participant_id, material_id, cs.concept_id, cs.box, cs.repetitions, cs.correct_count, cs.last_reviewed),
        )

    # ------------------------------------------------------------ measures
    def write_tlx(self, session_id, condition, scores: dict):
        keys = ["mental", "physical", "temporal", "performance", "effort", "frustration"]
        vals = [float(scores[k]) for k in keys]
        raw = sum(vals) / len(vals)
        # one TLX per part: check and insert in one statement, so two submits at once cannot both save
        cur = self._exec(
            "INSERT INTO nasa_tlx(session_id, condition, mental, physical, temporal, performance, effort, frustration, raw_tlx, administered_at) "
            "SELECT ?,?,?,?,?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM nasa_tlx WHERE session_id=?)",
            (session_id, condition, *vals, raw, time.time(), session_id),
        )
        return raw if cur.rowcount else None

    def write_quiz(self, session_id, participant_id, material_id, quiz_type, score, max_score, answers, hours_since=None):
        """hours_since: for retention quizzes, hours between the study part's start and this quiz.
        One quiz of each type per part: returns None (and saves nothing) if one is already saved;
        the check and the insert are one statement, so concurrent submits cannot both save."""
        cur = self._exec(
            "INSERT INTO quiz_results(session_id, participant_id, material_id, quiz_type, score, max_score, answers_json, "
            "administered_at, hours_since) SELECT ?,?,?,?,?,?,?,?,? "
            "WHERE NOT EXISTS (SELECT 1 FROM quiz_results WHERE session_id=? AND quiz_type=?)",
            (session_id, participant_id, material_id, quiz_type, score, max_score, json.dumps(answers), time.time(), hours_since,
             session_id, quiz_type),
        )
        return cur.lastrowid if cur.rowcount else None

    def table(self, name, session_id=None):
        if session_id is None or name in ("participants", "concepts", "concept_edges", "concept_state"):
            return self._all(f"SELECT * FROM {name}")
        if name == "responses":
            return self._all("SELECT r.* FROM responses r JOIN interventions i USING(intervention_id) WHERE i.session_id=?", (session_id,))
        return self._all(f"SELECT * FROM {name} WHERE session_id=?", (session_id,))


TABLES = ["cue_log", "learner_events", "validation_blocks", "human_marks", "dropouts", "participants", "sessions", "baselines", "eeg_epochs", "state_log", "interventions", "responses",
          "concepts", "concept_edges", "concept_state", "quiz_results", "nasa_tlx"]
