"""Attention cues one frontal electrode can pick up, and the attention-lapse detector (hybrid Part 1).

The workload states (OPTIMAL / OVERLOAD / DISENGAGED) did not separate the task recordings
(docs/RESULTS_DRAFT.md). These cues use what an Fp1 sensor sees most reliably:

* eyes closed / drowsy - alpha relative to beta rises well above the person's reading baseline
  (``eyes_closed_index`` = z-score of ABR against the reading reference phase);
* blinks - short slow excursions (processing.FeatureExtractor.attention_cues), as a rate per
  minute over the rolling window, compared with the person's own reading-phase blink rate;
* movement / muscle - the share of 1 s segments lost to long slow excursions or large
  amplitudes (``artefact_burst_rate``) over the rolling window;
* signal lost - the headset reports poor contact (or the samples are not finite).

A LAPSE is declared over the last LAPSE_WINDOW_S seconds, like the state window: a cause needs
enough usable epochs in the window and must hold for most of them. Causes are checked in the
order signal_lost, eyes_closed, movement, blink_rate; the first that holds is the cause.
signal_lost never triggers a card (the producer's dropout pause handles a lost link, and EEG
cards wait while contact is poor). Epochs with a card or break on screen are not used.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import config

CAUSES = ("signal_lost", "eyes_closed", "movement", "blink_rate")   # checked in this order
CORE_S = config.EPOCH_SECONDS - 2 * config.EDGE_S                   # seconds of an epoch blinks are counted in


def is_signal_lost(fs) -> bool:
    return fs.reject_reason.startswith(("poor contact", "non-finite"))


def blink_rate(fs) -> float:
    """Blinks per minute in one epoch (its core, filter edges excluded)."""
    return fs.blink_count * 60.0 / CORE_S


def eyes_closed_index(fs, baseline) -> float:
    """z-score of alpha/beta against the reading baseline; NaN without a usable spectrum."""
    if "abr" not in baseline.means or not math.isfinite(fs.p2p_kept_uv) or is_signal_lost(fs):
        return float("nan")                     # no kept segment: the spectrum is all artefact
    return baseline.z_score("abr", fs.abr)


@dataclass
class Cues:
    """One epoch's cues and the detector's verdict (stored with the epoch)."""
    blink_count: int
    blink_rate: float                  # rolling window, per minute
    eyes_closed_index: float           # this epoch
    artefact_burst_rate: float         # rolling window, share of 1 s segments lost to movement
    signal_lost: bool
    lapse_cause: Optional[str]         # current lapse cause, None = no lapse
    changed: bool = False              # the cause differs from the previous epoch's
    detail: str = ""

    def columns(self) -> dict:
        return {"blink_count": self.blink_count, "blink_rate": _num(self.blink_rate),
                "eyes_closed_index": _num(self.eyes_closed_index), "artefact_burst_rate": _num(self.artefact_burst_rate),
                "signal_lost": int(self.signal_lost), "lapse_cause": self.lapse_cause}


def _num(x):
    return None if x is None or not math.isfinite(x) else round(float(x), 4)


def _mean(xs):
    xs = [x for x in xs if math.isfinite(x)]
    return float(np.mean(xs)) if xs else float("nan")


class LapseDetector:
    def __init__(self, baseline, eyes_closed_z=None, blink_factor=None, movement_share=None):
        self.baseline = baseline
        self.eyes_closed_z = config.LAPSE_EYES_CLOSED_Z if eyes_closed_z is None else eyes_closed_z
        self.blink_factor = config.LAPSE_BLINK_FACTOR if blink_factor is None else blink_factor
        self.movement_share = config.LAPSE_MOVEMENT_SHARE if movement_share is None else movement_share
        self._win = deque(maxlen=max(1, int(config.LAPSE_WINDOW_S // config.HOP_SECONDS)))
        self.cause: Optional[str] = None

    def reset(self):
        """After a dropout the window starts again (as the classifier's does, M9)."""
        self._win.clear()

    def update(self, fs, excluded: bool = False) -> Cues:
        """Add one epoch (``excluded``: a card or break was on screen) and decide the lapse cause."""
        lost = is_signal_lost(fs)
        eci = eyes_closed_index(fs, self.baseline)
        self._win.append(None if excluded else (lost, eci, blink_rate(fs), fs.move_frac))
        cause, detail = self._decide()
        changed, self.cause = cause != self.cause, cause
        used = [e for e in self._win if e is not None and not e[0]]
        return Cues(fs.blink_count, _mean([e[2] for e in used]), eci, _mean([e[3] for e in used]), lost,
                    cause, changed, detail)

    def _decide(self):
        need, maj = self._win.maxlen // 2, config.LAPSE_MAJORITY
        seen = [e for e in self._win if e is not None]
        if len(seen) < need:
            return None, "not enough data in the window"
        lost = sum(e[0] for e in seen) / len(seen)
        if lost >= maj:
            return "signal_lost", f"poor contact in {lost:.0%} of the window"
        used = [e for e in seen if not e[0]]
        if len(used) < need:
            return None, "not enough usable epochs in the window"
        eci = [e[1] for e in used if math.isfinite(e[1])]
        if len(eci) >= need:
            share = sum(x > self.eyes_closed_z for x in eci) / len(eci)
            if share >= maj:
                return "eyes_closed", f"alpha/beta z > {self.eyes_closed_z:g} in {share:.0%} of the window"
        move = _mean([e[3] for e in used])
        if move >= self.movement_share:
            return "movement", f"{move:.0%} of segments lost to movement (limit {self.movement_share:.0%})"
        ref = self.baseline.blink_rate
        if ref is not None:
            rate, limit = _mean([e[2] for e in used]), self.blink_factor * max(ref, 1.0)   # 1/min floor: a 0 baseline
            if rate > limit:
                return "blink_rate", f"{rate:.0f} blinks/min > {self.blink_factor:g} x baseline {ref:.0f}/min"
        return None, ""


class TrendDetector:
    """Sustained change relative to the learner's own first minutes of reading (Part 4).

    ``update`` takes the epoch as the classifier sees it (TAR delta-corrected) and its stream
    time. Rejected and on-screen epochs are skipped. Returns (slope in reference SD per minute
    or NaN, flag "rising" / "falling" / None, changed)."""

    def __init__(self, baseline, threshold=None, feature=None):
        self.baseline = baseline
        self.threshold = config.TREND_SLOPE_SD_PER_MIN if threshold is None else threshold
        self.feature = feature or config.TREND_FEATURE
        self._t0 = None
        self._ref: list = []
        self._ref_stats = None
        self._pts: deque = deque()
        self._over_since = None
        self.flag: Optional[str] = None

    def _value(self, fs):
        if self.feature == "eci":
            return eyes_closed_index(fs, self.baseline)
        return math.log(fs.tar) if fs.tar > 0 else float("nan")

    def update(self, fs, t: float, excluded: bool = False):
        slope = float("nan")
        v = float("nan") if (excluded or fs.artifact) else self._value(fs)
        if self._t0 is None:
            self._t0 = t
        if math.isfinite(v):
            if t - self._t0 < config.TREND_REF_S:
                self._ref.append(v)
            else:
                if self._ref_stats is None and len(self._ref) >= 5:
                    sd = float(np.std(self._ref, ddof=1))
                    self._ref_stats = (float(np.mean(self._ref)), sd) if sd > 0 else None
                if self._ref_stats is not None:
                    self._pts.append((t, (v - self._ref_stats[0]) / self._ref_stats[1]))
        while self._pts and t - self._pts[0][0] > config.TREND_WINDOW_S:
            self._pts.popleft()
        if len(self._pts) >= 10 and self._pts[-1][0] - self._pts[0][0] >= config.TREND_MIN_SPAN_S:
            ts, vs = np.array(self._pts).T
            slope = float(np.polyfit(ts / 60.0, vs, 1)[0])
        over = math.isfinite(slope) and abs(slope) > self.threshold
        self._over_since = (self._over_since if self._over_since is not None else t) if over else None
        flag = None
        if over and t - self._over_since >= config.TREND_MIN_S:
            flag = "rising" if slope > 0 else "falling"
        changed, self.flag = flag != self.flag, flag
        return slope, flag, changed


def lapse_timeline(fss, baseline, **thresholds):
    """Offline: run the detector over one recording's FeatureSets; one Cues per epoch."""
    det = LapseDetector(baseline, **thresholds)
    return [det.update(fs) for fs in fss]


def trend_timeline(fss, baseline, threshold=None, feature=None):
    """Offline: the trend detector over one recording (TAR delta-corrected as when classified)."""
    det = TrendDetector(baseline, threshold, feature)
    return [det.update(baseline.adjust(fs), fs.timestamp)[:2] for fs in fss]
