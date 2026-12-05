"""Live LLM evaluation: every card type on every section of every reading, N times.

    python tools/llm_eval.py [--env-file PATH] [--repeats 3] [--delay 4.5] [--out outputs/llm_eval]

The key is read from --env-file (default: the project's .env) into this process only; it is
never printed, logged or written (error messages are scrubbed of it).

Each call goes through the app's own path - InterventionEngine.generate -> GeminiClient.generate
(same prompts, JSON schema, rule checks, retry, second model, 20 s deadline, pre-written
fallback) - with one change: the request is *streamed*, so time to first byte can be measured.

Per call (calls.csv): latency (first byte of the first attempt, total as the app saw it),
success, JSON validity, model that answered, model fallback (second model) and app fallback
(pre-written card shown), token counts, and automatic quality checks on the generated card:
  template   the app's rule check (GeminiClient._validate) passed
  length     within the prompt's limits (quiz question < 35 words, explanation 90-150 words,
             flashcard front < 15 words ending '?', back < 20, break < 60 words)
  answer_key quiz only: the answer key earns full marks from the app's own scorer
  leak       the card answers an outcome-test item in full (scorer) or its question is a
             near copy of one (token overlap >= 0.5) - the V3-11 check, on generated cards
Free-tier limits: --delay seconds between calls; on 429 it backs off (15/30/60/120 s) and
retries the item; a daily quota, or four back-offs in a row, stops the run cleanly and the
summary says how far it got. Rows are written as they come in.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eeg_learning import config  # noqa: E402
from eeg_learning.interventions import GeminiClient, InterventionEngine  # noqa: E402
from eeg_learning.learning import (  # noqa: E402
    ConceptLadder,
    Material,
    ReviewScheduler,
    score_answer,
)

TYPES = ("quiz", "flashcard", "explanation", "break")
BACKOFF_S = (15, 30, 60, 120)
FIELDS = ["repeat", "material", "section", "concept", "type", "ok", "source", "model", "reason", "ttfb_ms",
          "first_attempt_ms", "total_ms", "attempts", "json_valid", "model_fallback", "app_fallback",
          "prompt_tokens", "output_tokens", "thought_tokens", "template_ok", "length_ok", "answer_key_ok",
          "leak", "words", "card"]


class Quota(Exception):
    pass


class TimedGemini(GeminiClient):
    """GeminiClient whose requests are streamed and timed; one record per HTTP attempt."""

    def __init__(self, secret="", **kw):
        super().__init__(**kw)
        self.attempts, self._secret = [], secret

    def scrub(self, text):
        return str(text).replace(self._secret, "***") if self._secret else str(text)

    def _call(self, prompt, cfg, started):
        from google.genai import errors
        log, last = self.attempts, None             # capture: a late (past-deadline) thread writes to its own list
        for model in self.models:
            if last is not None and time.perf_counter() - started > config.LLM_START_ANOTHER_WITHIN_S:
                break
            rec, t0 = {"model": model}, time.perf_counter()
            try:
                parts, usage = [], None
                for ch in self._sdk().models.generate_content_stream(model=model, contents=prompt, config=cfg):
                    rec.setdefault("ttfb_ms", (time.perf_counter() - t0) * 1000)
                    parts.append(ch.text or "")
                    usage = getattr(ch, "usage_metadata", None) or usage
                text = "".join(parts)
                try:
                    json.loads(text)
                    rec["json_valid"] = True
                except ValueError:
                    rec["json_valid"] = False
                rec.update(ms=(time.perf_counter() - t0) * 1000, usage=usage)
                log.append(rec)
                self.last_model = model
                return SimpleNamespace(text=text)
            except errors.APIError as exc:
                code = getattr(exc, "code", None) or 0
                log.append({**rec, "ms": (time.perf_counter() - t0) * 1000, "code": code, "error": self.scrub(exc)[:300]})
                if code >= 500 or code in (404, 429):
                    last = exc
                    continue
                raise
            except Exception as exc:
                log.append({**rec, "ms": (time.perf_counter() - t0) * 1000, "code": -1, "error": self.scrub(exc)[:300]})
                raise
        raise last


def _toks(text):
    return {w[:6] for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}


def card_text(itype, c):
    return {"quiz": lambda: c["question"] + " " + c["answer_key"], "flashcard": lambda: c["front"] + " " + c["back"],
            "explanation": lambda: c["explanation"],
            "break": lambda: c["resumption_anchor"] + " " + c["rest_instruction"]}[itype]()


def words(text):
    return len(text.split())


def checks(itype, c, material, client):
    """(template_ok, length_ok, answer_key_ok, leak, word count) for one generated card."""
    try:
        client._validate(itype, c)
        template = True
    except Exception:
        template = False
    n = words(card_text(itype, c) if itype != "quiz" else c["question"])
    length = {"quiz": lambda: words(c["question"]) < 35,
              "explanation": lambda: 90 <= words(c["explanation"]) <= 150,
              "flashcard": lambda: words(c["front"]) < 15 and c["front"].strip().endswith("?") and words(c["back"]) < 20,
              "break": lambda: words(card_text("break", c)) < 60}[itype]()
    key = (score_answer(c["answer_key"], c["required_elements"], c.get("acceptable_variants", [])) >= 1.0
           if itype == "quiz" else None)
    leak = ""
    if itype != "break":
        text = card_text(itype, c)
        asked = c.get("question") or c.get("front") or ""
        for kind in ("immediate", "retention"):
            for i, q in enumerate(material.quizzes[kind]):
                full = score_answer(text, q["required_elements"], q.get("acceptable_variants", [])) >= 1.0
                a, b = _toks(q["question"]), _toks(asked)
                near = bool(asked) and len(a & b) / max(len(a | b), 1) >= 0.5
                if full or near:
                    leak += f"{kind} Q{i + 1} ({'answers' if full else 'near copy'}); "
    return template, length, key, leak.strip("; "), n


def one_call(engine, client, itype, concept):
    """Run one item through the app path. Returns the row fields (no quality checks yet)."""
    client.attempts = []
    g = engine.generate(itype, concept)
    att = list(client.attempts)
    ok = att and "error" not in att[-1] and g.source != "fallback"
    usage = next((a["usage"] for a in reversed(att) if a.get("usage") is not None), None)
    first = att[0] if att else {}
    return g, att, {
        "ok": bool(ok), "source": g.source, "model": att[-1]["model"] if att else "", "reason": g.reason_code or "",
        "ttfb_ms": round(first["ttfb_ms"]) if "ttfb_ms" in first else "",
        "first_attempt_ms": round(first["ms"]) if first else "",
        "total_ms": round(g.latency_ms) if g.latency_ms is not None else "", "attempts": len(att),
        "json_valid": all(a.get("json_valid", False) for a in att if "error" not in a) if any("error" not in a for a in att) else False,
        "model_fallback": any(a["model"] != client.models[0] for a in att if "error" not in a),
        "app_fallback": g.source == "fallback",
        "prompt_tokens": getattr(usage, "prompt_token_count", "") or "",
        "output_tokens": getattr(usage, "candidates_token_count", "") or "",
        "thought_tokens": getattr(usage, "thoughts_token_count", "") or "",
    }


def rate_limited(att):
    return bool(att) and all(a.get("code") == 429 for a in att)


def daily_quota(att):
    return any(a.get("code") == 429 and re.search(r"per ?day|PerDay|daily", a.get("error", ""), re.I) for a in att)


def run(client, out: Path, repeats=3, delay=4.5, materials=None, sleep=time.sleep, types=TYPES):
    """Run the grid; append each call to out/calls.csv. Returns (rows, stop_reason)."""
    out.mkdir(parents=True, exist_ok=True)
    rows, stop = [], ""
    with open(out / "calls.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        try:
            for rep in range(1, repeats + 1):
                for mid in materials or Material.available():
                    m = Material(mid)
                    m.pregenerated = {}
                    ladder = ConceptLadder(m)
                    ladder.mark_reached_up_to(ladder.order[-1])
                    engine = InterventionEngine(None, {"session_id": None, "condition": "adaptive"}, m, ladder,
                                                ReviewScheduler(ladder), client)
                    for sec in m.sections:
                        concept = sec["concepts"][0]
                        for itype in types:
                            for wait in (*BACKOFF_S, None):
                                g, att, row = one_call(engine, client, itype, concept)
                                if daily_quota(att):
                                    raise Quota("daily quota exhausted")
                                if not rate_limited(att):
                                    break
                                if wait is None:
                                    raise Quota(f"still rate-limited after {len(BACKOFF_S)} back-offs")
                                sleep(wait)
                            row.update({"repeat": rep, "material": mid, "section": sec["id"], "concept": concept, "type": itype})
                            if row["ok"]:
                                t, ln, key, leak, n = checks(itype, g.content, m, client)
                                row.update(template_ok=t, length_ok=ln, answer_key_ok="" if key is None else key,
                                           leak=leak, words=n, card=json.dumps(g.content, ensure_ascii=False))
                            w.writerow(row)
                            fh.flush()
                            rows.append(row)
                            sleep(delay)
        except Quota as exc:
            stop = str(exc)
    return rows, stop


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, max(0, round(q / 100 * (len(v) - 1))))] if v else None


def summarise(rows, stop, planned, models, out: Path):
    lines = ["# LLM evaluation (live Gemini calls)", "",
             f"Models (in fallback order): {', '.join(models)}. Calls made: {len(rows)} of {planned} planned"
             + (f" - **stopped early: {stop}**." if stop else "."),
             "Each call is one card through the app's own path (prompt, JSON schema, rule check, one retry, "
             f"second model, {config.LLM_DEADLINE_S:g} s deadline). Latency in ms. TTFB = first byte of the first "
             "request; total = what the app waited, retries included. A failure means the pre-written card was shown.",
             "", "| Card type | Calls | Failed | Failure rate | TTFB median | TTFB p95 | Total median | Total p95 | "
             "JSON valid | 2nd model used | Template ok | Length ok | Answer key ok | Leaks |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    stats = {}
    for t in TYPES:
        r = [x for x in rows if x["type"] == t]
        if not r:
            continue
        ok = [x for x in r if x["ok"]]
        ttfb = [x["ttfb_ms"] for x in r if x["ttfb_ms"] != ""]
        tot = [x["total_ms"] for x in ok if x["total_ms"] != ""]
        cnt = lambda k: sum(1 for x in ok if x.get(k) is True)
        st = {"calls": len(r), "failed": len(r) - len(ok), "ttfb_median": round(statistics.median(ttfb)) if ttfb else None,
              "ttfb_p95": pct(ttfb, 95), "total_median": round(statistics.median(tot)) if tot else None,
              "total_p95": pct(tot, 95)}
        stats[t] = st
        lines.append(f"| {t} | {len(r)} | {st['failed']} | {100 * st['failed'] / len(r):.0f} % | {st['ttfb_median']} | "
                     f"{st['ttfb_p95']} | {st['total_median']} | {st['total_p95']} | "
                     f"{sum(1 for x in r if x['json_valid'] is True)}/{len(r)} | {sum(1 for x in r if x['model_fallback'])} | "
                     f"{cnt('template_ok')}/{len(ok)} | {cnt('length_ok')}/{len(ok)} | "
                     f"{cnt('answer_key_ok') if t == 'quiz' else '-'}{'/' + str(len(ok)) if t == 'quiz' else ''} | "
                     f"{sum(1 for x in ok if x.get('leak'))} |")
    reasons = {}
    for x in rows:
        if not x["ok"]:
            reasons[x["reason"] or "?"] = reasons.get(x["reason"] or "?", 0) + 1
    if reasons:
        lines += ["", "Failure reasons: " + ", ".join(f"{k} x{v}" for k, v in sorted(reasons.items()))]
    leaks = [x for x in rows if x.get("leak")]
    if leaks:
        lines += ["", "## Possible leaks (check by hand)", ""]
        lines += [f"- {x['material']} {x['type']} ({x['concept']}, repeat {x['repeat']}): {x['leak']}" for x in leaks]
    lines += ["", "## Sample cards for human review (5 per type, spread over readings)", ""]
    for t in TYPES:
        ok = [x for x in rows if x["type"] == t and x["ok"]]
        step = max(1, len(ok) // 5)
        lines.append(f"### {t}")
        for x in ok[::step][:5]:
            c = json.loads(x["card"])
            body = {"quiz": lambda: f"Q: {c['question']}  \n  Key: {c['answer_key']}",
                    "flashcard": lambda: f"Front: {c['front']}  \n  Back: {c['back']}",
                    "explanation": lambda: c["explanation"],
                    "break": lambda: f"{c['rest_instruction']}  \n  Anchor: {c['resumption_anchor']}"}[t]()
            lines.append(f"- **{x['material']} / {x['concept']}** ({x['model']}, {x['total_ms']} ms)  \n  {body}")
        lines.append("")
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    (out / "latency_by_type.json").write_text(json.dumps({"calls": len(rows), "planned": planned, "stopped": stop,
                                                          "by_type": stats}, indent=1), encoding="utf-8")
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--env-file", default=str(config.PROJECT_DIR / ".env"))
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--delay", type=float, default=4.5, help="seconds between calls (free-tier rate limit)")
    ap.add_argument("--out", default=str(config.OUTPUTS_DIR / "llm_eval"))
    args = ap.parse_args(argv)
    key = config._dotenv(Path(args.env_file)).get("GEMINI_API_KEY", "") or os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise SystemExit("No GEMINI_API_KEY in the env file or environment.")
    os.environ["GEMINI_API_KEY"] = key
    client = TimedGemini(secret=key)
    mats = Material.available()
    planned = args.repeats * len(TYPES) * sum(len(Material(m).sections) for m in mats)
    out = Path(args.out)
    rows, stop = run(client, out, args.repeats, args.delay, mats)
    stats = summarise(rows, stop, planned, client.models, out)
    print(f"{len(rows)}/{planned} calls" + (f", stopped: {stop}" if stop else ""))
    for t, s in stats.items():
        print(f"  {t:12s} failed {s['failed']}/{s['calls']}  TTFB median {s['ttfb_median']} ms  total median "
              f"{s['total_median']} p95 {s['total_p95']} ms")


if __name__ == "__main__":
    main()
