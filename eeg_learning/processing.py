"""Signal processing (§5): filter, artifact rejection, Welch PSD, band features.

The exact same functions run live (producer) and offline (analysis), so numbers
in the report come from the code that runs in the study.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional

import numpy as np
from scipy.integrate import trapezoid
from scipy.signal import butter, iirnotch, sosfiltfilt, spectrogram, tf2sos

from . import config

EPS = 1e-12


@dataclass
class FeatureSet:
    """One epoch's features (§9.2). Powers in uV^2; ratios unitless."""
    timestamp: float
    theta: float
    alpha: float
    beta: float
    tar: float
    tbr: float
    abr: float
    p2p_uv: float
    signal_quality: Optional[int] = None
    artifact: bool = False
    reject_reason: str = ""
    eng: float = float("nan")      # engagement index beta / (alpha + theta), Pope et al. 1995
    delta: float = float("nan")    # 1-4 Hz power, for config.TAR_DELTA_REGRESSION
    p2p_kept_uv: float = float("nan")  # peak-to-peak over the analysed (kept) segments only (V3-1)
    blink_count: int = 0           # blinks (short slow excursions, config.BLINK_MAX_S) in the epoch core
    move_frac: float = float("nan")    # share of 1 s segments lost to movement / EMG (not blinks)

    def as_dict(self):
        return asdict(self)


class SignalFilter:
    """Zero-phase Butterworth band-pass applied to a whole epoch.

    Filtering each 4 s epoch independently (rather than the continuous stream)
    keeps the live and offline paths identical and avoids filter state across
    gaps; sosfiltfilt's edge padding handles the epoch boundaries.
    """

    def __init__(self, low=config.BANDPASS[0], high=config.BANDPASS[1], order=config.FILTER_ORDER, fs=config.FS):
        self.low_cut, self.high_cut, self.order, self.fs = low, high, order, fs
        self.coefficients = butter(order, [low, high], btype="bandpass", fs=fs, output="sos")
        if config.LINE_FREQ:
            # the 40 Hz low-pass alone only attenuates 50 Hz mains by ~70 %
            notch = tf2sos(*iirnotch(config.LINE_FREQ, Q=30, fs=fs))
            self.coefficients = np.vstack([self.coefficients, notch])

    def apply(self, epoch: np.ndarray) -> np.ndarray:
        epoch = np.asarray(epoch, dtype=float)
        x = epoch - epoch.mean()
        return sosfiltfilt(self.coefficients, x, padtype="even", padlen=min(x.size - 1, self.fs * 2))


class ArtifactRejector:
    """Rejection thresholds; FeatureExtractor applies them per 1 s segment and per epoch."""

    def __init__(self, amplitude_threshold=config.ARTIFACT_P2P_UV, quality_threshold=config.POOR_SIGNAL_THRESHOLD):
        self.amplitude_threshold = amplitude_threshold
        self.quality_threshold = quality_threshold


class FeatureExtractor:
    """Epoch -> band powers, with blink / movement segments cut out of the spectrum.

    The 4 s epoch is band-passed, then split into 1 s Hann segments (50 % overlap). A
    segment is left out if it touches the filter edges, a large slow deflection (blink,
    eye or head movement - see config.SLOW_ARTIFACT_UV) or a peak-to-peak amplitude
    above config.ARTIFACT_P2P_UV. The PSD is the mean of the remaining segments (Welch's
    method over clean segments only). The epoch is rejected if fewer than
    config.MIN_CLEAN_SEGMENTS remain, or if the headset reports poor contact.
    """

    def __init__(self, fs=config.FS, nperseg=config.WELCH_NPERSEG, noverlap=config.WELCH_NOVERLAP, bands=None):
        self.fs, self.nperseg, self.noverlap = fs, nperseg, noverlap
        self.window = "hann"
        self.bands = dict(bands or config.BANDS)
        self.filter = SignalFilter(fs=fs)
        self.rejector = ArtifactRejector()
        self.slow = butter(4, [0.5, 6.0], btype="bandpass", fs=fs, output="sos")

    def compute_psd(self, filtered: np.ndarray, keep=None):
        """Welch PSD; ``keep`` (bool per segment) selects which segments are averaged."""
        freqs, _t, sxx = spectrogram(filtered, fs=self.fs, window=self.window, nperseg=self.nperseg,
                                     noverlap=self.noverlap, scaling="density", mode="psd")
        if keep is not None:
            sxx = sxx[:, keep]
        return freqs, sxx.mean(axis=1)

    def slow_mask(self, raw_uv: np.ndarray) -> np.ndarray:
        """Samples inside a large slow deflection (blink, eye/head movement), widened by the pad."""
        slow = sosfiltfilt(self.slow, raw_uv - np.median(raw_uv), padtype="even",
                           padlen=min(raw_uv.size - 1, self.fs * 2))
        bad = np.abs(slow) > config.SLOW_ARTIFACT_UV
        if bad.any():
            pad = int(config.SLOW_ARTIFACT_PAD_S * self.fs)
            bad = np.convolve(bad.astype(float), np.ones(2 * pad + 1), mode="same") > 0
        return bad

    def segment_mask(self, filtered_uv: np.ndarray, raw_uv: np.ndarray, bad=None):
        """(keep, n_slow_artifact_segments) - which 1 s segments are clean."""
        step = self.nperseg - self.noverlap
        starts = np.arange(0, filtered_uv.size - self.nperseg + 1, step)
        edge = int(config.EDGE_S * self.fs)
        bad = self.slow_mask(raw_uv) if bad is None else bad
        keep, n_slow = [], 0
        for s0 in starts:
            s1 = s0 + self.nperseg
            if s0 < edge or s1 > filtered_uv.size - edge:
                keep.append(False)
                continue
            if bad[s0:s1].any():
                n_slow += 1
                keep.append(False)
                continue
            keep.append(float(np.ptp(filtered_uv[s0:s1])) <= self.rejector.amplitude_threshold)
        return np.array(keep, dtype=bool), n_slow

    @staticmethod
    def band_power(freqs, psd, band) -> float:
        lo, hi = band
        mask = (freqs >= lo) & (freqs < hi)
        return float(trapezoid(psd[mask], freqs[mask]))

    def extract(self, epoch_counts: np.ndarray, timestamp: float = 0.0, signal_quality: Optional[int] = None) -> FeatureSet:
        """Raw-count epoch -> FeatureSet (artifact flag set, features always computed)."""
        uv = np.asarray(epoch_counts, dtype=float) * config.COUNTS_TO_UV
        filtered = self.filter.apply(uv)
        edge = int(config.EDGE_S * self.fs)
        core = filtered[edge:-edge] if filtered.size > 4 * edge else filtered
        keep, n_slow = self.segment_mask(filtered, uv)
        blinks, move_frac = self.attention_cues(filtered, self.slow_mask(uv))
        reason = ""
        if signal_quality is not None and signal_quality > self.rejector.quality_threshold:
            reason = f"poor contact (poorSignal={signal_quality})"
        elif not np.isfinite(core).all():
            reason = "non-finite samples"
        elif keep.sum() < config.MIN_CLEAN_SEGMENTS:
            reason = (f"blink/movement or amplitude artifacts in {int((~keep).sum())} of {keep.size} "
                      f"1 s segments ({n_slow} slow-artifact)")
        freqs, psd = self.compute_psd(filtered, keep if keep.any() else None)
        th = self.band_power(freqs, psd, self.bands["theta"])
        al = self.band_power(freqs, psd, self.bands["alpha"])
        be = self.band_power(freqs, psd, self.bands["beta"])
        step = self.nperseg - self.noverlap
        kept = np.zeros(filtered.size, dtype=bool)
        for s0, k in zip(range(0, filtered.size - self.nperseg + 1, step), keep):
            kept[s0:s0 + self.nperseg] |= bool(k)
        return FeatureSet(
            timestamp=float(timestamp), theta=th, alpha=al, beta=be,
            tar=th / (al + EPS), tbr=th / (be + EPS), abr=al / (be + EPS), eng=be / (al + th + EPS),
            p2p_uv=float(np.ptp(core)), signal_quality=signal_quality,
            artifact=bool(reason), reject_reason=reason,
            delta=self.band_power(freqs, psd, config.DELTA_BAND),
            p2p_kept_uv=float(np.ptp(filtered[kept])) if kept.any() else float("nan"),
            blink_count=blinks, move_frac=move_frac,
        )

    def attention_cues(self, filtered_uv: np.ndarray, bad: np.ndarray):
        """(blink_count, move_frac) from the blink/slow-artefact mask (hybrid Part 1.1).

        Each run of the padded slow mask is one event; its length minus the two pads is its
        duration. Events up to config.BLINK_MAX_S that centre inside the epoch core (filter
        edges excluded) are blinks. move_frac is the share of the core's 1 s segments that
        touch a longer slow event or exceed the peak-to-peak limit (movement / muscle).
        """
        n, edge = filtered_uv.size, int(config.EDGE_S * self.fs)
        pad = int(config.SLOW_ARTIFACT_PAD_S * self.fs)
        d = np.diff(np.r_[0, bad.astype(np.int8), 0])
        runs = list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))
        short = [(a, b) for a, b in runs if (b - a - 2 * pad) / self.fs <= config.BLINK_MAX_S]
        blinks = sum(edge <= (a + b) // 2 < n - edge for a, b in short)
        long_ = np.zeros(n, dtype=bool)
        for a, b in runs:
            if (a, b) not in short:
                long_[a:b] = True
        step = self.nperseg - self.noverlap
        segs = [(s0, s0 + self.nperseg) for s0 in range(0, n - self.nperseg + 1, step)
                if s0 >= edge and s0 + self.nperseg <= n - edge]
        moved = [long_[a:b].any() or float(np.ptp(filtered_uv[a:b])) > self.rejector.amplitude_threshold
                 for a, b in segs]
        return int(blinks), (float(np.mean(moved)) if moved else float("nan"))


class Epocher:
    """Turns a sample stream into overlapping epochs (4 s window, 2 s hop).

    Signal quality (ThinkGear poorSignal, ~1 per second) is tracked per sample: each
    value applies to the samples that arrive with and after it until the next value.
    An epoch's quality is the worst value over its own samples, so poor contact in the
    second half of one epoch is not lost in the overlapping next epoch.
    """

    def __init__(self, fs=config.FS, epoch_s=config.EPOCH_SECONDS, hop_s=config.HOP_SECONDS):
        self.n = int(fs * epoch_s)
        self.hop = int(fs * hop_s)
        self.fs = fs
        self._buf = np.empty(0)
        self._qbuf = np.empty(0)        # quality per sample; -1 = unknown
        self._consumed = 0              # samples dropped from the front so far
        self._last_quality = -1

    def reset(self):
        self._consumed += self._buf.size
        self._buf = np.empty(0)
        self._qbuf = np.empty(0)

    def push(self, samples, quality: Optional[int] = None):
        """Yields (epoch_counts, start_time_s, worst_quality_in_epoch or None)."""
        if quality is not None:
            self._last_quality = int(quality)
        if len(samples):
            samples = np.asarray(samples, dtype=float)
            self._buf = np.concatenate([self._buf, samples])
            self._qbuf = np.concatenate([self._qbuf, np.full(samples.size, self._last_quality, dtype=float)])
        while self._buf.size >= self.n:
            epoch = self._buf[: self.n]
            q = float(self._qbuf[: self.n].max())
            start = self._consumed / self.fs
            yield epoch, start, (None if q < 0 else int(q))
            self._buf = self._buf[self.hop:]
            self._qbuf = self._qbuf[self.hop:]
            self._consumed += self.hop


def epochs_from_signal(signal_counts: np.ndarray):
    """Offline helper: yields (epoch, start_s) over a whole recording."""
    ep = Epocher()
    for epoch, start, _ in ep.push(signal_counts):
        yield epoch, start
