"""Rule-based cognitive state classifier with baseline calibration and hysteresis (§6).

``INDETERMINATE`` is deliberately *not* a State member: a candidate of ``None``
means "features are in the transition band - hold the last confirmed state".
That keeps the enum (and the database column) to the four real states.
"""
from __future__ import annotations

import math
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Dict, List, Optional

import numpy as np

from . import config
from .processing import FeatureSet


class State(str, Enum):
    UNKNOWN = "UNKNOWN"            # nothing confirmed yet (config.START_STATE)
    OPTIMAL = "OPTIMAL"
    OVERLOAD = "OVERLOAD"
    DISENGAGED = "DISENGAGED"
    NOT_OPTIMAL = "NOT_OPTIMAL"    # two-state mode only (config.TWO_STATE_MODE)
    BREAK = "BREAK"


UNPRODUCTIVE = {State.OVERLOAD, State.DISENGAGED, State.NOT_OPTIMAL}


class CalibrationError(RuntimeError):
    pass


@dataclass
class Baseline:
    means: Dict[str, float]
    stds: Dict[str, float]
    counts: Dict[str, int] = field(default_factory=dict)
    delta_slope: Optional[float] = None    # TAR_DELTA_REGRESSION: d log TAR / d log delta
    delta_ref: float = 0.0                 # mean log delta power of the reference phase
    blink_rate: Optional[float] = None     # blinks/min in the reference phase (hybrid lapse cue)

    def adjust(self, fs: FeatureSet) -> FeatureSet:
        """TAR with the 1-4 Hz contribution regressed out (no-op without a fitted slope)."""
        if self.delta_slope is None or not fs.delta > 0:
            return fs
        return replace(fs, tar=fs.tar * math.exp(-self.delta_slope * (math.log(fs.delta) - self.delta_ref)))

    def z_score(self, feature: str, value: float) -> float:
        return (value - self.means[feature]) / self.stds[feature]

    def level(self, feature: str, k_sd: float) -> float:
        return self.means[feature] + k_sd * self.stds[feature]


class BaselineCalibrator:
    """Collects epochs per calibration phase and computes the personal baseline (§6.6).

    Every phase must yield at least MIN_CLEAN_EPOCHS_PER_PHASE clean epochs (otherwise the
    contact was too poor and calibration must be repeated). Mean and SD of every feature
    come from the reference phase (config.CALIBRATION_REFERENCE_PHASE, the easy-reading
    phase). This one class is used by the live producer and by the offline analysis.
    """

    def __init__(self, phases=config.CALIBRATION_PHASES, reference_phase=None):
        self.phase_durations = {key: secs for key, secs, _ in phases}
        self.reference_phase = reference_phase or config.CALIBRATION_REFERENCE_PHASE
        if self.reference_phase not in self.phase_durations:
            self.reference_phase = list(self.phase_durations)[-1]
        self.collected_features: Dict[str, List[FeatureSet]] = {key: [] for key in self.phase_durations}
        self.rejected: Dict[str, int] = {key: 0 for key in self.phase_durations}
        self.blink_counts: Dict[str, List[int]] = {key: [] for key in self.phase_durations}

    def add(self, phase: str, fs: FeatureSet) -> None:
        # blinks are counted on every epoch with contact - blinks are what get epochs rejected
        if not fs.reject_reason.startswith(("poor contact", "non-finite")):
            self.blink_counts[phase].append(fs.blink_count)
        if fs.artifact:
            self.rejected[phase] += 1
        else:
            self.collected_features[phase].append(fs)

    def clean_count(self) -> int:
        return sum(len(v) for v in self.collected_features.values())

    def compute_baseline(self) -> Baseline:
        need = config.MIN_CLEAN_EPOCHS_PER_PHASE
        short = {p: len(v) for p, v in self.collected_features.items() if len(v) < need}
        if short:
            detail = ", ".join(f"{p}: {n} clean of {n + self.rejected[p]}" for p, n in short.items())
            raise CalibrationError(f"Not enough clean calibration data ({detail}; need {need} per phase). "
                                   "Check electrode contact and the ear clip, then recalibrate.")
        ref = self.collected_features[self.reference_phase]
        slope, dref = None, 0.0
        if config.TAR_DELTA_REGRESSION:
            pts = np.array([(math.log(f.delta), math.log(f.tar)) for f in ref if f.delta > 0 and f.tar > 0])
            slope, dref = float(np.polyfit(pts[:, 0], pts[:, 1], 1)[0]), float(pts[:, 0].mean())
            ref = [Baseline({}, {}, delta_slope=slope, delta_ref=dref).adjust(f) for f in ref]
        means, stds, counts = {}, {}, {}
        for feat in config.FEATURES:
            vals = np.array([getattr(f, feat) for f in ref], dtype=float)
            vals = vals[np.isfinite(vals)]
            sd = float(np.std(vals, ddof=1))
            if sd <= 0:
                raise CalibrationError(f"Zero variance in {feat} during calibration.")
            means[feat], stds[feat], counts[feat] = float(np.mean(vals)), sd, int(vals.size)
        blinks = self.blink_counts[self.reference_phase]
        core_s = config.EPOCH_SECONDS - 2 * config.EDGE_S
        blink_rate = float(np.mean(blinks)) * 60.0 / core_s if blinks else None
        return Baseline(means, stds, counts, slope, dref, blink_rate)


@dataclass
class ClassifierStep:
    """What happened on one epoch - logged for stability analysis (§12.3)."""
    candidate: Optional[State]     # None = INDETERMINATE (or rejected epoch)
    state: State                   # confirmed state after this epoch
    changed: bool
    reason: str
    rejected: bool = False


class CognitiveStateClassifier:
    def __init__(self, baseline: Baseline):
        self.baseline = baseline
        b = baseline
        self.thresholds = {
            "overload_tar": b.level("tar", config.OVERLOAD_ENTRY_SD),
            "overload_exit_tar": b.level("tar", config.OVERLOAD_ENTRY_SD - config.EXIT_OFFSET_SD),
            # baselines saved before the engagement index existed have no "eng": no DISENGAGED for them
            "disengaged_eng": b.level("eng", -config.DISENGAGED_ENTRY_SD) if "eng" in b.means else None,
            "disengaged_exit_eng": (b.level("eng", -(config.DISENGAGED_ENTRY_SD - config.EXIT_OFFSET_SD))
                                    if "eng" in b.means else None),
            "optimal_tar": b.level("tar", config.OPTIMAL_ENTRY_SD),
            "optimal_tbr": b.level("tbr", config.OPTIMAL_ENTRY_SD),
            "optimal_abr": b.level("abr", config.OPTIMAL_ALPHA_SD),
        }
        self.current_state = State(config.START_STATE)   # held state before anything is confirmed (V3-3)
        self.epoch_history: List[ClassifierStep] = []
        self._pending: Optional[State] = None
        self._pending_count = 0
        self._exit_count = 0
        self._sustained = 0
        self.last_step: Optional[ClassifierStep] = None
        # window decision: last STATE_WINDOW_S of per-epoch candidates ("R" = rejected epoch)
        self._window = deque(maxlen=max(1, int(config.STATE_WINDOW_S // config.HOP_SECONDS)))
        self._epochs_in_state = 0          # time since the last confirmed change
        self._epochs_unproductive = 0      # time continuously in OVERLOAD/DISENGAGED (for BREAK)

    # ------------------------------------------------------------ rules
    def candidate(self, fs: FeatureSet):
        t = self.thresholds
        if config.TWO_STATE_MODE:
            if fs.tar < t["optimal_tar"] and fs.tbr < t["optimal_tbr"] and fs.abr < t["optimal_abr"]:
                return State.OPTIMAL, f"TAR, TBR and ABR below the OPTIMAL limits (TAR {fs.tar:.2f})"
            return State.NOT_OPTIMAL, (f"not OPTIMAL: TAR {fs.tar:.2f}/{t['optimal_tar']:.2f}, "
                                       f"TBR {fs.tbr:.2f}/{t['optimal_tbr']:.2f}, ABR {fs.abr:.2f}/{t['optimal_abr']:.2f}")
        if fs.tar > t["overload_tar"]:
            return State.OVERLOAD, f"TAR {fs.tar:.2f} > {t['overload_tar']:.2f}"
        if config.ENABLE_DISENGAGED and t["disengaged_eng"] is not None and fs.eng < t["disengaged_eng"]:
            return State.DISENGAGED, f"engagement {fs.eng:.3f} < {t['disengaged_eng']:.3f}"
        if fs.tar < t["optimal_tar"] and fs.tbr < t["optimal_tbr"] and fs.abr < t["optimal_abr"]:
            return State.OPTIMAL, (f"TAR {fs.tar:.2f} < {t['optimal_tar']:.2f}, TBR {fs.tbr:.2f} < {t['optimal_tbr']:.2f} "
                                   f"and ABR {fs.abr:.2f} < {t['optimal_abr']:.2f}")
        return None, "transition band (INDETERMINATE): hold state"

    def _exit_ok(self, state: State, fs: FeatureSet) -> bool:
        t = self.thresholds
        if state == State.OVERLOAD:
            return fs.tar < t["overload_exit_tar"]
        if state == State.DISENGAGED:
            return t["disengaged_exit_eng"] is None or fs.eng > t["disengaged_exit_eng"]
        return True

    @staticmethod
    def _required(state: State) -> int:
        return config.ENTER_OPTIMAL_EPOCHS if state == State.OPTIMAL else config.ENTER_UNPRODUCTIVE_EPOCHS

    def _reset_counters(self):
        self._pending, self._pending_count, self._exit_count, self._sustained = None, 0, 0, 0

    def reset_evidence(self):
        """After a headset dropout: the epochs before the gap must not combine with those after
        it, so the decision window and run counters start again (the confirmed state is kept)."""
        self._reset_counters()
        self._window.clear()
        self._epochs_unproductive = 0

    # ------------------------------------------------------------ main entry
    def update(self, fs: FeatureSet) -> ClassifierStep:
        fs = self.baseline.adjust(fs)
        if config.STATE_DECISION == "window":
            step = self._update_window(fs)
        else:
            self._epochs_in_state = 0 if self.current_state != getattr(self, "_last_state", None) else self._epochs_in_state + 1
            self._last_state = self.current_state
            step = self._update_hysteresis(fs)
        # a BREAK always ends: after BREAK_MAX_S the state returns to START_STATE (UNKNOWN by
        # default: nothing is known about the learner) even if the signal never became clean
        if (self.current_state == State.BREAK and not step.changed
                and self._epochs_in_state * config.HOP_SECONDS >= config.BREAK_MAX_S):
            self.current_state = State(config.START_STATE)
            self._epochs_in_state, self._epochs_unproductive = 0, 0
            self._reset_counters()
            self._window.clear()
            step = ClassifierStep(step.candidate, self.current_state, True, f"BREAK ended after {config.BREAK_MAX_S} s (timeout)",
                                  rejected=step.rejected)
            self.epoch_history[-1] = step
            self.last_step = step
        return step

    def _update_window(self, fs: FeatureSet) -> ClassifierStep:
        """Measure every epoch (2 s) but decide over the last STATE_WINDOW_S seconds.

        A state is confirmed only when it is the candidate in at least STATE_MAJORITY of
        the clean epochs in the window, and only after the current state has lasted
        MIN_DWELL_S. BREAK needs OVERLOAD/DISENGAGED to have lasted BREAK_AFTER_S, and
        BREAK is left only for OPTIMAL. Single noisy epochs cannot change anything.
        """
        hop = config.HOP_SECONDS
        if fs.artifact:
            cand, reason = "R", f"rejected: {fs.reject_reason}"
        else:
            cand, reason = self.candidate(fs)
        self._window.append(cand)
        self._epochs_in_state += 1
        cur = self.current_state
        self._epochs_unproductive = self._epochs_unproductive + 1 if cur in UNPRODUCTIVE else 0

        step_cand = None if cand == "R" else cand
        valid = [c for c in self._window if c != "R"]
        if len(valid) < self._window.maxlen // 2:
            return self._record(ClassifierStep(step_cand, cur, False, reason + " (not enough clean data in window)",
                                               rejected=cand == "R"))
        counts = Counter(c for c in valid if c is not None)
        share = {s: counts[s] / len(valid) for s in State}
        dwell_ok = self._epochs_in_state * hop >= config.MIN_DWELL_S

        new_state, why = None, ""
        unproductive_share = sum(share[s] for s in UNPRODUCTIVE)
        if (cur in UNPRODUCTIVE and self._epochs_unproductive * hop >= config.BREAK_AFTER_S
                and unproductive_share >= config.STATE_MAJORITY):
            new_state = State.BREAK
            why = f"{cur.value} for {self._epochs_unproductive * hop} s (unproductive in {unproductive_share:.0%} of window)"
        elif counts and dwell_ok:
            winner, n = counts.most_common(1)[0]
            if winner != cur and share[winner] >= config.STATE_MAJORITY and (cur != State.BREAK or winner == State.OPTIMAL):
                new_state = winner
                why = f"{winner.value} in {share[winner]:.0%} of clean epochs over the last {config.STATE_WINDOW_S} s"

        if new_state is not None:
            self.current_state = new_state
            self._epochs_in_state = 0
            if new_state not in UNPRODUCTIVE:
                self._epochs_unproductive = 0
            return self._record(ClassifierStep(step_cand, new_state, True, why))
        return self._record(ClassifierStep(step_cand, cur, False, reason, rejected=cand == "R"))

    def _update_hysteresis(self, fs: FeatureSet) -> ClassifierStep:
        """Original per-epoch hysteresis (§6.4). Kept for comparison: STATE_DECISION = "hysteresis"."""
        if fs.artifact:
            # a rejected epoch is skipped: it neither counts towards nor resets any run, so one
            # noisy epoch cannot trap the learner in BREAK or OVERLOAD
            step = ClassifierStep(None, self.current_state, False, f"rejected: {fs.reject_reason}", rejected=True)
            return self._record(step)

        cand, reason = self.candidate(fs)
        cur = self.current_state

        if cur in UNPRODUCTIVE:
            self._exit_count = self._exit_count + 1 if self._exit_ok(cur, fs) else 0
        if cand is None or cand == cur:
            self._pending, self._pending_count = None, 0
        elif cand == self._pending:
            self._pending_count += 1
        else:
            self._pending, self._pending_count = cand, 1
        self._sustained = self._sustained + 1 if (cur in UNPRODUCTIVE and cand in UNPRODUCTIVE) else 0

        new_state, why = None, reason
        if cur in UNPRODUCTIVE and self._sustained >= config.BREAK_EPOCHS:
            new_state, why = State.BREAK, f"{cur.value} sustained for {config.BREAK_EPOCHS} more epochs"
        elif self._pending is not None and self._pending_count >= self._required(self._pending):
            if cur == State.BREAK:
                allowed = self._pending == State.OPTIMAL
            elif cur in UNPRODUCTIVE:
                allowed = self._exit_count >= config.EXIT_UNPRODUCTIVE_EPOCHS
            else:
                allowed = True
            if allowed:
                new_state = self._pending

        if new_state is not None and new_state != cur:
            self.current_state = new_state
            self._reset_counters()
            return self._record(ClassifierStep(cand, new_state, True, why))
        return self._record(ClassifierStep(cand, self.current_state, False, reason))

    def classify(self, fs: FeatureSet) -> Optional[State]:
        """Spec-shaped API (§9.2): the new state on a confirmed transition, else None."""
        step = self.update(fs)
        return step.state if step.changed else None

    def _record(self, step: ClassifierStep) -> ClassifierStep:
        self.epoch_history.append(step)
        self.last_step = step
        return step
