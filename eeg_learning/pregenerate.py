"""Optional: pre-generate every (concept x intervention type) item for a reading.

    python -m eeg_learning.pregenerate --material hashing

Writes data/materials/<id>/pregenerated.json. Set USE_PREGENERATED_CACHE = True in
config.py to serve from it (in-loop latency ~0). If you do, the report must say
generation is targeted but *not* real-time (PROMPT_TEMPLATES.md, final section).
Also useful for measuring API latency per type before the pilot.

Uses InterventionEngine.generate, so the prompts get exactly the slots the live app
sends, and every question already generated plus the reserved outcome-test questions
go on the do-not-use list (V3-6).
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from .interventions import InterventionEngine, make_llm_client, static_break
from .learning import ConceptLadder, Material, ReviewScheduler


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--material", required=True)
    ap.add_argument("--out", help="output file (default data/materials/<id>/pregenerated.json)")
    args = ap.parse_args(argv)
    m = Material(args.material)
    m.pregenerated = {}                      # always generate afresh, never serve the old cache
    ladder = ConceptLadder(m)
    ladder.mark_reached_up_to(ladder.order[-1])  # the whole reading counts as covered
    client = make_llm_client()
    if not client.available:
        raise SystemExit("Set GEMINI_API_KEY (or ANTHROPIC_API_KEY if LLM_PROVIDER=claude) first.")
    engine = InterventionEngine(None, {"session_id": None, "condition": "adaptive"}, m, ladder,
                                ReviewScheduler(ladder), client)
    out, latencies = {}, {}
    for itype in ("quiz", "explanation", "flashcard", "break"):
        out[itype] = {}
        for cid in ladder.order:
            g = engine.generate(itype, cid)
            if g.source == "fallback":        # the engine fell back: do not cache a pre-written card
                print(f"  {itype}/{cid}: failed ({g.reason_code}); skipped")
                if itype == "break":
                    out[itype][cid] = static_break()
                continue
            out[itype][cid] = g.content
            latencies.setdefault(itype, []).append(g.latency_ms)
            print(f"  {itype}/{cid}: {g.latency_ms:.0f} ms ({g.source})")
    path = Path(args.out) if args.out else m.dir / "pregenerated.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\nRound-trip latency by type (ms):")
    for k, v in latencies.items():
        print(f"  {k:12s} median {statistics.median(v):.0f}  max {max(v):.0f}  n={len(v)}")
    return out


if __name__ == "__main__":
    main()
