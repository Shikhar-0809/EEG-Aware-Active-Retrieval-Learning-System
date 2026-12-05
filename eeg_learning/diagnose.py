"""Headset link check. Close OpenViBE and the app first (only one program can hold the port).

    python -m eeg_learning.diagnose                 # auto-detect port, 20 s per method
    python -m eeg_learning.diagnose --port COM4 --seconds 30

Reads the headset directly, once with pyserial and once with NeuroSky's
thinkgear64.dll, and reports raw samples per second for each. A healthy link
delivers about 512 samples/s with poorSignal 0.
"""
from __future__ import annotations

import argparse
import time

from .acquisition import (SourceError, ThinkGearDLLSource, ThinkGearSerialSource, find_mindwave_port,
                          find_thinkgear_dll)


def measure(source, seconds: float) -> dict:
    out = {"method": source.describe(), "opened": False, "samples": 0, "rate": 0.0, "poor": [], "longest_gap_s": None, "error": None}
    try:
        source.connect()
        out["opened"] = True
    except SourceError as exc:
        out["error"] = str(exc)
        return out
    t0 = last = time.monotonic()
    gap = 0.0
    try:
        while time.monotonic() - t0 < seconds:
            samples, poor = source.read_chunk()
            now = time.monotonic()
            if len(samples):
                gap = max(gap, now - last)
                last = now
                out["samples"] += len(samples)
            if poor is not None:
                out["poor"].append(poor)
    except SourceError as exc:
        out["error"] = str(exc)
    finally:
        source.close()
    elapsed = time.monotonic() - t0
    out["rate"] = out["samples"] / elapsed if elapsed else 0.0
    out["longest_gap_s"] = round(max(gap, time.monotonic() - last), 1)
    return out


def verdict(r: dict) -> str:
    if not r["opened"]:
        if "semaphore" in (r["error"] or "").lower() or "121" in (r["error"] or ""):
            return "Windows could not reach the headset: switch it on, fresh battery, keep it within 1-2 m."
        return ("Could not open the port: the headset is unreachable (off / out of range / weak battery) "
                "or OpenViBE or the app is still holding it.")
    if r["samples"] == 0:
        return "Port opened but no data: the headset is off, out of range, or this is the wrong port."
    if r["rate"] >= 480:
        return "Healthy link."
    if r["rate"] >= 250:
        return "Link is losing data: move closer, remove other Bluetooth devices, fresh battery."
    return "Link is badly degraded: fresh battery, Bluetooth power saving off, re-pair the headset."


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=None)
    ap.add_argument("--seconds", type=float, default=20)
    args = ap.parse_args(argv)

    port = args.port or find_mindwave_port()
    print(f"Headset data port: {port or 'NOT FOUND'}"
          + ("" if args.port or not port else " (auto-detected)"))
    if not port:
        print("Pair the MindWave in Windows Bluetooth settings first, then run this again.")
        return 1

    results = [measure(ThinkGearSerialSource(port), args.seconds)]
    if find_thinkgear_dll():
        time.sleep(1)
        results.append(measure(ThinkGearDLLSource(port), args.seconds))
    else:
        print("(thinkgear64.dll not found - skipping the DLL check)")

    print()
    for r in results:
        poor = f"{min(r['poor'])}-{max(r['poor'])}" if r["poor"] else "n/a"
        print(f"{r['method']:32s} samples/s {r['rate']:6.0f}   poorSignal {poor:7s}  longest gap {r['longest_gap_s']} s")
        if r["error"]:
            print(f"    error: {r['error']}")
        print(f"    -> {verdict(r)}")

    best = max(results, key=lambda r: r["rate"])
    print()
    if best["rate"] >= 480:
        kind = "dll" if "DLL" in best["method"] else "serial"
        print(f"Use the '{kind}' source in the app.")
    elif len(results) == 2 and results[1]["rate"] > 1.5 * max(results[0]["rate"], 1):
        print("The DLL reads much more than pyserial: choose the 'ThinkGear DLL' source in the app.")
    else:
        print("Both methods are slow or empty, so the problem is the Bluetooth link, not the software.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
