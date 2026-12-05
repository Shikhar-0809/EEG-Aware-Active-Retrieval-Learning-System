"""Producer process (§3.3): acquisition -> processing -> classification -> SQLite.

Never touches the network. Started by the web app for each session, or by hand:

    python -m eeg_learning.producer --session 1 --source serial --port COM3
    python -m eeg_learning.producer --session 1 --source replay --speed 4 \
        --files data/recordings/eyes_closed2.csv data/recordings/eyes_open2.csv data/recordings/retrieval_task.csv
"""
from __future__ import annotations

import argparse
import collections
import json
import logging
import sys
import time
from dataclasses import replace

from . import config
from .acquisition import reconnect_delay
from .acquisition import RecordingFinished, ReplaySource, SourceError, load_openvibe_csv, make_source
from .attention import LapseDetector, TrendDetector
from .classifier import BaselineCalibrator, CalibrationError, CognitiveStateClassifier, State
from .db import SessionRepository
from .processing import Epocher, FeatureExtractor

log = logging.getLogger("producer")
DASHBOARD_TAIL_S, DASHBOARD_DECIMATE = 4, 4       # raw tail for the dashboard: 4 s at 512/4 = 128 Hz

# the feature each state's rule is decided on (classifier.candidate), logged with the transition
TRIGGER_FEATURE = {State.OVERLOAD: "tar", State.DISENGAGED: "eng", State.OPTIMAL: "tar", State.BREAK: "tar",
                   State.NOT_OPTIMAL: "tar", State.UNKNOWN: "tar"}


class RawRecorder:
    """Appends raw samples (float32 device counts) to data/raw/session_<id>.f32 and, about once
    a second, a "wall_time,total_samples" line to the matching .csv, so validation recordings
    can be re-processed later with a different pipeline (open item #24: raw vs features)."""

    def __init__(self, session_id: int):
        config.RAW_DIR.mkdir(parents=True, exist_ok=True)
        self.bin = open(config.RAW_DIR / f"session_{session_id}.f32", "ab")
        self.idx = open(config.RAW_DIR / f"session_{session_id}.csv", "a", encoding="ascii")
        if self.idx.tell() == 0:
            self.idx.write(f"wall_time,total_samples  # fs={config.FS}\n")
        self.total, self._last = 0, 0.0

    def write(self, samples):
        import numpy as np
        np.asarray(samples, dtype=np.float32).tofile(self.bin)
        self.total += len(samples)
        now = time.time()
        if now - self._last >= 1.0:
            self.idx.write(f"{now:.3f},{self.total}\n")
            self.idx.flush()
            self.bin.flush()
            self._last = now

    def close(self):
        self.bin.close()
        self.idx.close()


def raw_segment(session_id: int, t0: float, t1: float):
    """Raw samples a RawRecorder stored between wall-clock times t0 and t1 (sample positions
    interpolated between the ~1 s index lines). Empty if nothing was recorded then."""
    import numpy as np
    idx_path = config.RAW_DIR / f"session_{session_id}.csv"
    if not idx_path.exists():
        return np.empty(0, dtype=np.float32)
    rows = [line.split(",") for line in idx_path.read_text(encoding="ascii").splitlines()[1:] if line.strip()]
    if len(rows) < 2:
        return np.empty(0, dtype=np.float32)
    times, totals = np.array([float(r[0]) for r in rows]), np.array([float(r[1]) for r in rows])
    data = np.fromfile(config.RAW_DIR / f"session_{session_id}.f32", dtype=np.float32)
    a, b = (int(np.interp(t, times, totals)) for t in (t0, t1))
    return data[max(a, 0):min(b, len(data))]


class EEGProducer:
    WAITING = ("Port open - waiting for EEG data. Check the headset is switched on (blue light solid), "
               "worn, and within 1-2 m of the laptop.")

    def __init__(self, session_id: int, source, repository: SessionRepository, phases=config.CALIBRATION_PHASES,
                 baseline=None, baseline_note=""):
        self.session_id = session_id
        self.client = source
        self.repository = repository
        self.epocher = Epocher()
        self.extractor = FeatureExtractor()
        self.calibrator = BaselineCalibrator(phases)
        self.classifier: CognitiveStateClassifier | None = None
        self.lapse: LapseDetector | None = None
        self.trend: TrendDetector | None = None
        # calibration windows in stream seconds: [(key, start, end, instruction)]
        self.phases, t = [], 0.0
        for key, secs, text in phases:
            self.phases.append((key, t, t + secs, text))
            t += secs
        self.calibration_end = t
        self.stream_time = 0.0
        self.last_quality = None
        self._bad_checksums = 0
        self.state = "IDLE"
        self._running = True
        self._rate_count, self._rate_t0 = 0, time.monotonic()
        self._sleep, self._clock = time.sleep, time.monotonic       # replaced in tests
        self._gap_start = None          # monotonic time the data stopped (dropout in progress)
        self._tail = collections.deque(maxlen=config.FS * DASHBOARD_TAIL_S)    # raw samples for the dashboard
        session = repository.get_session(session_id) or {}
        # M7: the first task epoch overlaps the switch from calibration (or the start of the
        # stream) to reading; it is stored as "calibration_transition" and not classified
        self._drop_first_task_epoch = True
        self.raw = RawRecorder(session_id) if session.get("notes") == "validation" else None
        if baseline is not None:          # later part of a visit: skip calibration (§6.6)
            self.classifier = CognitiveStateClassifier(baseline)
            self.lapse, self.trend = LapseDetector(baseline), TrendDetector(baseline)
            self.repository.write_baseline(self.session_id, baseline)
            self.repository.write_state(self.session_id, self.classifier.current_state.value, None, None,
                                        f"initial held state; baseline reused {baseline_note}".strip())

    # ------------------------------------------------------------ state machine
    def _set(self, state, detail=None, phase=None, remaining=None):
        self.state = state
        self.repository.set_system_state(self.session_id, state, detail, phase, remaining, self.last_quality)

    def _phase_at(self, t):
        for key, a, b, text in self.phases:
            if a <= t < b:
                return key, a, b, text
        return None

    def connect(self) -> bool:
        for attempt in range(1, config.RECONNECT_MAX_ATTEMPTS + 1):
            if self.repository.stop_requested(self.session_id):
                return False
            self._set("CONNECTING", f"{self.client.describe()} (attempt {attempt}/{config.RECONNECT_MAX_ATTEMPTS})")
            try:
                self.client.close()
                self.client.connect()
                return True
            except SourceError as exc:
                log.warning("connect failed: %s", exc)
                self._set("DISCONNECTED" if self._gap_start is None else "PAUSED", str(exc),
                          "dropout" if self._gap_start is not None else None)
                self._sleep(reconnect_delay(attempt))
        return False

    # ------------------------------------------------------------ main loop
    def run(self):
        if not self.connect():
            return self.shutdown("Could not connect to the headset.")
        self._set("CONNECTING", self.WAITING)
        last_packet = self._clock()
        last_status = 0.0
        got_first = False
        while self._running:
            if self.repository.stop_requested(self.session_id):
                return self.shutdown("Session ended by user.")
            read_failed = False
            try:
                samples, quality = self.client.read_chunk()
            except RecordingFinished as exc:
                return self.shutdown(f"{exc} - press Finish reading.")
            except SourceError as exc:
                samples, quality, read_failed = [], None, True
                log.warning("read error: %s", exc)
            now = self._clock()
            if quality is not None:
                self.last_quality = quality
            self._rate_count += len(samples)
            if now - self._rate_t0 >= 2.0:    # measured sample rate: 512/s means a healthy link
                self.repository.set_samples_per_s(self.session_id, round(self._rate_count / (now - self._rate_t0)))
                self._rate_count, self._rate_t0 = 0, now
            if len(samples):
                last_packet = now
                if self._gap_start is not None:
                    self.end_gap(now)
                if not got_first:
                    got_first = True
                    self._enter_calibration_or_stream()
                if self.raw:
                    self.raw.write(samples)
                self._tail.extend(samples)
                for epoch, start, q in self.epocher.push(samples, quality):
                    self.process_epoch(epoch, start, q)
            else:
                if not got_first:               # still waiting for the first data: not a dropout
                    if read_failed or now - last_packet > config.HEARTBEAT_TIMEOUT_S:
                        if not self.connect():
                            return self.shutdown(f"Reconnection failed after {config.RECONNECT_MAX_ATTEMPTS} attempts.")
                        last_packet = self._clock()
                        self._set("CONNECTING", self.WAITING)
                else:
                    if self._gap_start is None and (read_failed or now - last_packet > config.DROPOUT_PAUSE_AFTER_S):
                        self.start_gap(last_packet)
                    if read_failed or now - last_packet > config.HEARTBEAT_TIMEOUT_S:
                        if not self.connect():
                            return self.shutdown(f"Reconnection failed after {config.RECONNECT_MAX_ATTEMPTS} attempts.")
                        last_packet = self._clock()     # the gap itself still runs from _gap_start
                        self._set("PAUSED", "Reconnected - waiting for EEG data.", "dropout")
            if now - last_status > 0.5:
                last_status = now
                self._publish_status()

    def start_gap(self, data_stopped_at):
        """Dropout: show PAUSED (the app stops the reading timer and holds cards)."""
        self._gap_start = data_stopped_at
        log.warning("dropout: no EEG data - session paused")
        self._set("PAUSED", "Signal lost - reading paused while the headset reconnects.", "dropout")

    def end_gap(self, now):
        """Data is back: log the dropout; keep the buffered evidence only if the gap was short."""
        gap = now - self._gap_start
        reset = gap > config.DROPOUT_MAX_GAP_S
        if reset:
            self.on_gap()
        self.repository.write_dropout(self.session_id, time.time() - gap, gap, reset)
        log.info("dropout over after %.1f s (%s)", gap, "evidence reset" if reset else "buffer kept")
        self._gap_start = None
        if self.classifier is None:
            self._set("CALIBRATING", "")         # _publish_status fills in the phase text
        else:
            self._set("STREAMING", self.client.describe())

    def on_gap(self):
        """A dropout invalidates the partial epoch and the classifier's evidence so far (M9)."""
        self.epocher.reset()
        if self.classifier is not None:
            self.classifier.reset_evidence()
            self.lapse.reset()

    def _enter_calibration_or_stream(self):
        if self.classifier is None:
            self._set("CALIBRATING", self.phases[0][3], self.phases[0][0], self.phases[0][2])
        else:
            self._set("STREAMING")

    def _publish_status(self):
        if self._tail:                       # researcher dashboard: last 4 s, 128 Hz, in µV
            tail = list(self._tail)[::DASHBOARD_DECIMATE]
            self.repository.set_raw_tail(self.session_id, json.dumps([round(v * config.COUNTS_TO_UV, 1) for v in tail]))
        bad = getattr(self.client, "bad_checksums", None)      # serial source only
        if bad is not None and bad != self._bad_checksums:
            log.warning("%d packet(s) with a bad checksum dropped so far (weak Bluetooth link?)", bad)
            self._bad_checksums = bad
            self.repository.set_bad_checksums(self.session_id, bad)
        if self.state == "CALIBRATING":
            ph = self._phase_at(self.stream_time)
            if ph:
                key, a, b, text = ph
                self._set("CALIBRATING", text, key, round(b - self.stream_time, 1))
        elif self.state in ("STREAMING",):
            self._set("STREAMING", self.client.describe())

    def _esense(self):
        """The headset's latest eSense values (live sources only), if capture is on."""
        return dict(getattr(self.client, "esense", None) or {}) if config.ESENSE_CAPTURE else None

    def process_epoch(self, epoch, start, quality):
        fs = self.extractor.extract(epoch, start, quality)
        end = start + config.EPOCH_SECONDS
        self.stream_time = end
        if self.classifier is None:
            ph = self._phase_at(start)
            in_phase = ph is not None and end <= ph[2]
            phase = ph[0] if in_phase else "calibration_transition"
            if in_phase:
                self.calibrator.add(ph[0], fs)
            self.repository.write_epoch(self.session_id, fs, phase, esense=self._esense())
            if end >= self.calibration_end:
                self.finish_calibration()
            return
        if self._drop_first_task_epoch:
            self._drop_first_task_epoch = False
            self.repository.write_epoch(self.session_id, fs, "calibration_transition", esense=self._esense())
            return
        busy = self.repository.screen_busy(self.session_id)
        seen = fs
        if busy and config.EXCLUDE_ON_SCREEN_EPOCHS:    # M2: answering or resting, not reading
            seen = replace(fs, artifact=True, reject_reason="card or break on screen")
        step = self.classifier.update(seen)
        cues = self.lapse.update(fs, excluded=busy) if config.LAPSE_DETECTION else None
        columns = cues.columns() if cues else {"blink_count": fs.blink_count}
        trend = None
        if config.TREND_DETECTION:
            trend = self.trend.update(self.classifier.baseline.adjust(fs), start, excluded=busy)
            columns["trend_slope"] = trend[0] if trend[0] == trend[0] else None
        self.repository.write_epoch(
            self.session_id, fs, "task",
            None if step.candidate is None else step.candidate.value, step.state.value, on_screen=busy,
            esense=self._esense(), cues=columns,
        )
        if cues and cues.changed:
            self.repository.write_cue(self.session_id, "lapse", cues.lapse_cause, cues.detail, end)
        if trend and trend[2]:
            self.repository.write_cue(self.session_id, "trend", trend[1],
                                      f"{config.TREND_FEATURE} slope {trend[0]:+.2f} SD/min", end)
        if step.changed:
            feat = TRIGGER_FEATURE[step.state]
            self.repository.write_state(self.session_id, step.state.value, feat, getattr(fs, feat), step.reason)

    def finish_calibration(self):
        try:
            baseline = self.calibrator.compute_baseline()
        except CalibrationError as exc:
            self._running = False
            return self.shutdown(f"Calibration failed: {exc}")
        self.repository.write_baseline(self.session_id, baseline)
        self.classifier = CognitiveStateClassifier(baseline)
        self.lapse, self.trend = LapseDetector(baseline), TrendDetector(baseline)
        self.repository.write_state(self.session_id, self.classifier.current_state.value, None, None,
                                    "initial held state after calibration")
        self._set("STREAMING", f"Calibrated on {self.calibrator.clean_count()} clean epochs")

    def shutdown(self, reason=""):
        self._running = False
        if self.raw:
            self.raw.close()
            self.raw = None
        self._set("ENDING", reason)
        try:
            self.client.close()
        finally:
            self._set("IDLE", reason)
        log.info("producer stopped: %s", reason)


def replay_phases(files):
    """In replay mode each calibration phase lasts exactly as long as its recording."""
    phases = []
    for (key, _secs, text), f in zip(config.CALIBRATION_PHASES, files):
        n = len(load_openvibe_csv(f))
        secs = (n // (config.FS * config.HOP_SECONDS)) * config.HOP_SECONDS
        phases.append((key, secs, text))
    return tuple(phases)


def main(argv=None):
    ap = argparse.ArgumentParser(description="EEG producer process")
    ap.add_argument("--session", type=int, required=True)
    ap.add_argument("--source", choices=["serial", "dll", "socket", "replay"], default="serial")
    ap.add_argument("--baseline-session", type=int, help="reuse this session's baseline and skip calibration")
    ap.add_argument("--phase-seconds", type=int, help="length of each live calibration phase (short-block validation)")
    ap.add_argument("--port", default=config.SERIAL_PORT)
    ap.add_argument("--files", nargs="*", help="replay: calibration eyes-closed, calibration reading, then task file(s)")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--db", default=str(config.DB_PATH))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s producer %(levelname)s %(message)s")

    repo = SessionRepository(args.db)
    phases = config.CALIBRATION_PHASES
    if args.phase_seconds:
        phases = tuple((key, args.phase_seconds, text) for key, _s, text in phases)
    baseline = None
    if args.baseline_session:
        me = repo.get_session(args.session)
        ok, why = repo.baseline_reusable(args.baseline_session, me["participant_id"] if me else None)
        if ok:
            baseline = repo.load_baseline(args.baseline_session)
        else:
            log.warning("not reusing a baseline (%s): calibrating instead", why)
    if args.source == "replay":
        need = 1 if baseline else 3
        if not args.files or len(args.files) < need:
            ap.error("replay needs eyes-closed, easy-reading and task files (only the task file when reusing a baseline)")
        source = ReplaySource(args.files, speed=args.speed)
        if not baseline:
            phases = replay_phases(args.files[:2])
    else:
        source = make_source(args.source, port=args.port)
    EEGProducer(args.session, source, repo, phases, baseline, f"from session {args.baseline_session}").run()


if __name__ == "__main__":
    sys.exit(main())
