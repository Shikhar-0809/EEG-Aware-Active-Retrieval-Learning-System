"""SYNTHETIC EEG for demos - not real brain data.

    python -m eeg_learning.synth          (writes data/synthetic/*.csv and checks them)

Builds single-channel signals that look like the MindWave's Fp1 recordings: a 1/f
background, band-limited theta / alpha / beta activity, slow drift, a little 50 Hz
mains, occasional eye blinks, and random variation from epoch to epoch. Each
recording is a script of segments (focused / overload / disengaged); band powers
per segment are set so the classifier's thresholds - computed from the REAL
calibration recordings that replay uses (eyes_closed2 + eyes_open2) - put each
segment in the intended state.

These files exist so a demo can show every state and intervention on cue. They
are kept in data/synthetic/ (outside the real recordings), labelled "synthetic" in the app, and are
never used by offline.py or any analysis of real data.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfiltfilt

from . import config

OUT_DIR = config.SYNTHETIC_DIR
FS = config.FS

# Target band powers per pattern, in the units the app's FeatureExtractor reports (_gain converts
# them to amplitudes), set against the real reading recording that calibrates a replay
# (eyes_open2: delta ~9.7, theta ~12.1, alpha ~11.8, beta ~6.4). Regenerated 4 Dec 2026 for the
# current classifier: TAR is now corrected for delta power (TAR_DELTA_REGRESSION), and the old
# files had almost no delta and ~1/30 of the real power, so every segment read as OVERLOAD.
# Every pattern carries real-looking delta, so the correction is close to neutral.
PATTERNS = {
    # chosen by a small grid search (4 Dec): share of epochs the classifier puts in the intended state
    "focused":    {"delta": 9.7, "theta": 6.0,  "alpha": 11.0, "beta": 9.0},   # OPTIMAL ~90 %
    "overload":   {"delta": 9.7, "theta": 30.0, "alpha": 9.0,  "beta": 7.0},   # OVERLOAD ~90 % (theta up, alpha down)
    # low beta against alpha + theta; this also raises alpha/beta, so the eyes-closed lapse cue
    # fires during it too (drowsy-looking EEG). Both limits together leave too thin a margin.
    "disengaged": {"delta": 9.7, "theta": 8.0,  "alpha": 13.0, "beta": 2.5},   # DISENGAGED ~95 %
}
BANDS = {"delta": (2.0, 4.0), "theta": (4.5, 7.5), "alpha": (8.5, 12.5), "beta": (14.0, 28.0)}
INTENDED_STATE = {"focused": "OPTIMAL", "overload": "OVERLOAD", "disengaged": "DISENGAGED"}

# name -> (description, [(pattern, seconds), ...])
SCRIPTS = {
    "demo_all_states": ("Focused, then overloaded until a break, then drifting off, then focused again",
                        [("focused", 75), ("overload", 185), ("focused", 60), ("disengaged", 90), ("focused", 90)]),
    "demo_focused": ("Mostly focused, one short spell of overload", [("focused", 150), ("overload", 60), ("focused", 150)]),
    "demo_struggling": ("Overloaded most of the time, reaches a break", [("focused", 45), ("overload", 200), ("focused", 40), ("overload", 120)]),
    "demo_drifting": ("Starts focused, gradually disengages", [("focused", 90), ("disengaged", 150), ("focused", 45), ("disengaged", 120)]),
}


def _band_noise(rng, n, lo, hi):
    sos = butter(4, [lo, hi], btype="bandpass", fs=FS, output="sos")
    x = sosfiltfilt(sos, rng.standard_normal(n))
    return x / x.std()


def _pink(rng, n):
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / FS)
    spec[1:] /= np.sqrt(f[1:])
    spec[0] = 0
    x = np.fft.irfft(spec, n)
    return x / x.std()


_GAINS = {}


def _gain(band: str) -> float:
    """Target power -> variance of the band noise (uV), measured once with the app's own FeatureExtractor
    on the signal as the app reads it back: raw counts (see write_openvibe_csv)."""
    if band not in _GAINS:
        from .processing import FeatureExtractor, epochs_from_signal
        x = _band_noise(np.random.default_rng(0), 60 * FS, *BANDS[band]) / config.COUNTS_TO_UV
        fx = FeatureExtractor()
        _GAINS[band] = 1.0 / float(np.median([getattr(fx.extract(e, s), band) for e, s in epochs_from_signal(x)]))
    return _GAINS[band]


def _envelope(segments, band, rng, n):
    """Per-sample amplitude for one band: target power per segment, +-25 % jitter every
    2 s, 4 s cross-fades between segments."""
    hop = 2 * FS
    target = np.concatenate([np.full(int(sec * FS), PATTERNS[p][band] * _gain(band)) for p, sec in segments])[:n]
    jitter = np.repeat(rng.lognormal(0, 0.22, n // hop + 1), hop)[:n]
    power = target * jitter
    k = 4 * FS
    power = np.convolve(power, np.ones(k) / k, mode="same")       # smooth transitions
    # band-power of a unit-variance band noise over that band, so amplitude = sqrt(power)
    return np.sqrt(np.maximum(power, 1e-6))


def make(name: str, seed: int = 0) -> np.ndarray:
    """Synthetic signal in microvolts."""
    rng = np.random.default_rng(seed)
    _, segments = SCRIPTS[name]
    n = int(sum(s for _, s in segments) * FS)
    x = np.zeros(n)
    for band, (lo, hi) in BANDS.items():
        x += _band_noise(rng, n, lo, hi) * _envelope(segments, band, rng, n)
    x += 1.6 * _pink(rng, n)                                       # broadband 1/f background
    t = np.arange(n) / FS
    x += 8 * np.sin(2 * np.pi * 0.15 * t + rng.uniform(0, 6))      # slow drift (removed by the band-pass)
    x += 1.5 * np.sin(2 * np.pi * 50 * t)                          # mains hum (removed by the notch)
    for start in rng.uniform(5, n / FS - 5, int(n / FS / 45)):     # an eye blink about every 45 s
        i, w = int(start * FS), int(0.35 * FS)
        x[i:i + w] += 140 * np.hanning(w)
    return x


def write_openvibe_csv(path: Path, uv: np.ndarray):
    counts = np.round(uv / config.COUNTS_TO_UV).astype(int)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write("Time:512Hz,Epoch,Electrode,Event Id,Event Date,Event Duration\n")
        for i, v in enumerate(counts):
            f.write(f"{i / FS:.10f},{i // 32},{v}.0000000000,,,\n")


def check(path: Path) -> dict:
    """Run the file through the real pipeline with the real replay calibration."""
    from collections import Counter

    from .acquisition import load_openvibe_csv
    from .classifier import BaselineCalibrator, CognitiveStateClassifier
    from .processing import FeatureExtractor, epochs_from_signal

    fx, cal = FeatureExtractor(), BaselineCalibrator()
    for key, f in config.BASELINE_RECORDINGS:
        for e, s in epochs_from_signal(load_openvibe_csv(config.RECORDINGS_DIR / f)):
            cal.add(key, fx.extract(e, s))
    clf = CognitiveStateClassifier(cal.compute_baseline())
    timeline, rejected = [], 0
    for e, s in epochs_from_signal(load_openvibe_csv(path)):
        fs = fx.extract(e, s)
        rejected += fs.artifact
        step = clf.update(fs)
        if step.changed:
            timeline.append((int(s), step.state.value))
    n = len(clf.epoch_history)
    share = Counter(st.state.value for st in clf.epoch_history)
    return {"timeline": timeline, "rejected_pct": round(100 * rejected / n),
            "share_pct": {k: round(100 * v / n) for k, v in share.items()}}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)
    for i, (name, (desc, segs)) in enumerate(SCRIPTS.items()):
        path = OUT_DIR / f"synthetic_{name}.csv"
        write_openvibe_csv(path, make(name, args.seed + i))
        r = check(path)
        plan = " -> ".join(f"{p} {s}s" for p, s in segs)
        print(f"\n{name}: {desc}\n  script:   {plan}\n  detected: "
              + ", ".join(f"{t}s {s}" for t, s in r["timeline"])
              + f"\n  time in state: {r['share_pct']}   rejected epochs: {r['rejected_pct']}%")
    (OUT_DIR / "README.txt").write_text(
        "SYNTHETIC EEG - generated by eeg_learning/synth.py for demos.\n"
        "Not real brain data. Never use these files as study data or in any analysis.\n", encoding="ascii")
    print(f"\nWritten to {OUT_DIR}")


if __name__ == "__main__":
    main()
