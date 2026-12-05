"""Consumer / UI process (§3.3, §10): a local Flask web app + plain HTML/JS front end.

Run:  python -m eeg_learning.app      then open http://127.0.0.1:5000

The app owns the consumer side: it spawns the producer as a separate OS
process, polls SQLite for confirmed state transitions, runs the intervention
engine, calls the LLM (Gemini by default, or Claude; config.LLM_PROVIDER) off the request thread, and records responses, NASA-TLX
and quizzes.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from flask import Flask, abort, jsonify, request, send_from_directory

from . import config, protocol
from .classifier import State
from .acquisition import find_mindwave_port
from .behaviour import BehaviourPolicy
from .db import SessionRepository
from .interventions import TRIGGER_SOURCE, InterventionEngine, make_llm_client, random_schedule
from .producer import raw_segment
from .learning import ConceptLadder, Material, ReviewScheduler, score_answer
from .reporting import MetacognitiveReporter, card_result

log = logging.getLogger("app")
STATIC = Path(__file__).parent / "static"

# replay choices: id -> (label shown in the app, file under data/)
DEMO_REPLAYS = {
    "synthetic_all_states": ("SYNTHETIC demo: all four states, ~7 min (best for showing the system)",
                             "synthetic/synthetic_demo_all_states.csv"),
    "synthetic_struggling": ("SYNTHETIC demo: overloaded, reaches a break", "synthetic/synthetic_demo_struggling.csv"),
    "synthetic_drifting": ("SYNTHETIC demo: disengaging", "synthetic/synthetic_demo_drifting.csv"),
    "synthetic_focused": ("SYNTHETIC demo: mostly focused", "synthetic/synthetic_demo_focused.csv"),
    "retrieval_task": ("Real recording: retrieval task", "recordings/retrieval_task.csv"),
    "reading_task": ("Real recording: reading task", "recordings/reading_task2.csv"),
    "difficult_learning": ("Real recording: difficult learning", "recordings/cognitive_tasks/difficult_learning/difficult_learning_1.csv"),
    "easy_learning": ("Real recording: easy learning", "recordings/cognitive_tasks/easy_learning/easy_learning_1.csv"),
    "disengagement": ("Real recording: disengagement task", "recordings/cognitive_tasks/disengagement/disengagement_1.csv"),
}
# quiz-card fields that give the answer away: never sent to the participant before they answer (V3-13)
ANSWER_FIELDS = {"answer_key", "required_elements", "acceptable_variants", "feedback_if_missed", "target_idea"}
# states in which the quiz timer runs and that do not count as unproductive (V3-3)
NEUTRAL_STATES = (None, "OPTIMAL", "UNKNOWN")
CALIBRATION_REPLAY = [f"recordings/{f}" for _, f in config.BASELINE_RECORDINGS]   # real EEG


class SessionRuntime:
    """Everything the consumer keeps in memory for the one active session."""

    def __init__(self, repo: SessionRepository, session_id: int, producer_cmd: list):
        self.repo = repo
        self.session_id = session_id
        self.session = repo.get_session(session_id)
        self.material = Material(self.session["material_id"])
        states = repo.load_concept_states(self.session["participant_id"], self.material.material_id)
        self.ladder = ConceptLadder(self.material, states)
        repo.sync_concepts(self.ladder)
        self.scheduler = ReviewScheduler(self.ladder)
        self.engine = InterventionEngine(repo, self.session, self.material, self.ladder, self.scheduler, make_llm_client())
        self.current_section = self.material.sections[0]["id"]
        self.ladder.mark_reached_up_to(self._section_concepts()[-1])
        self.last_state_id = 0
        self.confirmed_state: Optional[str] = None
        self.unserved_state: Optional[str] = None
        self.last_cue_id = 0
        self.current_lapse: Optional[str] = None      # lapse cause the producer reports now (cue_log)
        self.unserved_lapse: Optional[str] = None
        # Part 2.1: learner behaviour - interactions (idle gaps) and time on each section
        self.last_activity: Optional[float] = None
        self.activity_gaps: list = []
        self.section_since: Optional[float] = None
        self.behaviour = BehaviourPolicy()
        self._last_block = None
        self.paused_until = 0.0
        self.random_plan: Optional[list] = None       # Random condition: [(offset_s, type)], built at streaming start
        self.random_plan_note = ""
        self.streaming_since: Optional[float] = None
        # Fixed time-on-task for study parts: counts streaming time including interventions
        # on screen, excludes accepted pauses and headset dropouts.
        self.reading_limit_s = config.READING_MINUTES * 60 if self.session.get("notes") == "study" else None
        self.reading_elapsed_s = 0.0
        self.reading_done = False
        self._last_tick = None
        self.finished = False
        self._producer_exit_logged = False
        self.events: list = []
        self.producer = subprocess.Popen(producer_cmd, cwd=str(config.PROJECT_DIR))
        self._stop = threading.Event()
        threading.Thread(target=self._poll_loop, daemon=True).start()

    # -------------------------------------------------------------- helpers
    def _section_concepts(self) -> list:
        return list(self.material.section(self.current_section).get("concepts") or [self.ladder.order[0]])

    def system_state(self) -> dict:
        s = self.repo.get_system_state(self.session_id) or {}
        state = s.get("state", "IDLE")
        if state == "STREAMING":
            if self.engine.active_id is not None:
                state = "INTERVENING"
            elif time.time() < self.paused_until:
                state = "PAUSED"
        return {**s, "state": state}

    def _log(self, msg):
        self.events.append({"t": time.time(), "msg": msg})
        self.events = self.events[-50:]
        log.info(msg)

    # -------------------------------------------------------------- poll loop (consumer)
    def _poll_loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:
                log.exception("poll loop error")
            time.sleep(0.5)

    def _tick(self):
        now = time.time()
        sys_state = self.repo.get_system_state(self.session_id) or {}
        if sys_state.get("state") == "STREAMING" and self.streaming_since is None:
            self.streaming_since = self.section_since = now
            if self.engine.condition == "random":
                reading_s = self.reading_limit_s or config.READING_MINUTES * 60
                self.random_plan, self.random_plan_note = random_schedule(
                    self.repo, self.session["pseudonym"], self.material.material_id, reading_s)
                self._log(f"Random condition: {self.random_plan_note}")
        dt, self._last_tick = (now - self._last_tick if self._last_tick else 0.0), now
        if sys_state.get("state") == "STREAMING" and now >= self.paused_until:
            self.reading_elapsed_s += dt
            if self.reading_limit_s and not self.reading_done and self.reading_elapsed_s >= self.reading_limit_s:
                self.reading_done = True
                self._log(f"Reading time of {config.READING_MINUTES} min reached")
        if self.producer.poll() is not None and not self.finished and not self._producer_exit_logged:
            self._producer_exit_logged = True
            self._log(f"Producer exited: {sys_state.get('detail')} - end this session and start a new one to retry.")

        # timeout of an unanswered intervention (INTERVENING -> STREAMING)
        active = self.engine.active_id
        if active is not None:
            iv = self.repo.get_intervention(active)
            if iv and iv["shown_at"] and now - iv["shown_at"] > config.INTERVENTION_TIMEOUT_S:
                self.engine.close(active, "timed_out")
                self._log(f"Intervention {active} timed out")

        for row in self.repo.read_new_states(self.session_id, self.last_state_id):
            self.last_state_id = row["state_id"]
            previous, self.confirmed_state = self.confirmed_state, row["state"]
            if previous is None:            # the initial held state is not a transition
                continue
            self._log(f"Confirmed transition {previous} -> {row['state']} ({row['reason']})")
            if row["state"] not in NEUTRAL_STATES:
                self.engine.last_unproductive_time = now
            # The newest unserved transition. If it can't be served now (screen busy,
            # rate limit) it is retried while the state still holds, rather than lost.
            # UNKNOWN (BREAK timeout) has no card, and confirming OPTIMAL out of UNKNOWN is
            # not a change of the learner's state, so it triggers no quiz (V3-3).
            served = row["state"] != "UNKNOWN" and not (previous == "UNKNOWN" and row["state"] == "OPTIMAL")
            self.unserved_state = row["state"] if served else None

        for row in self.repo.read_new_cues(self.session_id, self.last_cue_id):
            self.last_cue_id = row["cue_id"]
            if row["kind"] == "lapse":
                self.current_lapse = self.unserved_lapse = row["cause"]
            self._log(f"{row['kind']} cue: {row['cause'] or 'ended'} {row['detail'] or ''}".strip())

        if self.confirmed_state not in NEUTRAL_STATES:
            self.engine.last_unproductive_time = now
        if self.reading_done or not self.streaming_since or now < self.paused_until:
            return
        if sys_state.get("state") != "STREAMING":       # dropout (PAUSED) or reconnecting: no cards
            return
        if self.engine.condition == "adaptive":
            # poor contact (a signal_lost lapse) holds back EEG-based cards; they stay pending
            eeg_ok = not (config.LAPSE_CARDS and self.current_lapse == "signal_lost")
            lapse = self.unserved_lapse if (config.LAPSE_CARDS and self.unserved_lapse == self.current_lapse
                                            and self.unserved_lapse in config.LAPSE_CARD_CAUSES) else None
            suggestion = (self.behaviour.suggest(self.repo.responses_for(self.session_id), now, self.last_activity,
                                                 self.activity_gaps) if config.BEHAVIOUR_POLICY else None)
            # 1. a confirmed EEG state change picks the card type
            if self.unserved_state and eeg_ok:
                if self.unserved_state != self.confirmed_state:
                    self.unserved_state = None
                else:
                    itype = self.engine.select_type(State(self.unserved_state))
                    ok, why = self.engine.should_intervene(itype, now)
                    if ok:
                        iid = self.engine.start(itype, self.unserved_state, "state", self._section_concepts())
                        self._log(f"Intervention {iid}: {itype} for {self.unserved_state}")
                        self.unserved_state = None
                    elif why != self._last_block:
                        self._log(f"Holding {self.unserved_state}: {why}")
                    self._last_block = why
            # 2. an attention lapse (eyes closed, movement): a break / check-in or a short prompt
            elif lapse and eeg_ok:
                itype = config.LAPSE_TO_TYPE[lapse]
                ok, why = self.engine.should_intervene(itype, now)
                if ok:
                    iid = self.engine.start(itype, self.confirmed_state, "lapse", self._section_concepts(), detail=lapse)
                    self._log(f"Intervention {iid}: {itype} for a {lapse} lapse")
                    self.unserved_lapse = None
                elif why != self._last_block:
                    self._log(f"Holding the {lapse} lapse card: {why}")
                self._last_block = why
            # 3. a behaviour rule (slow and wrong, repeated misses, fast and correct, idle)
            elif suggestion:
                s = suggestion
                ok, why = self.engine.should_intervene(s.itype, now)
                if ok:
                    iid = self.engine.start(s.itype, self.confirmed_state, "behaviour", self._section_concepts(),
                                            detail=s.rule, concept=s.concept, difficulty=s.difficulty)
                    self.behaviour.mark_served(s)
                    self._log(f"Intervention {iid}: {s.itype} by behaviour rule {s.rule}")
                elif why != self._last_block:
                    self._log(f"Holding the {s.rule} card: {why}")
                self._last_block = why
            # 4. quiz timer: a learner who stays focused still gets retrieval practice
            elif self.confirmed_state in NEUTRAL_STATES and self.engine.quiz_due(now, self.streaming_since):
                ok, _why = self.engine.should_intervene("quiz", now)
                if ok:
                    iid = self.engine.start("quiz", self.confirmed_state, "timer", self._section_concepts())
                    self._log(f"Intervention {iid}: quiz (timer, every {config.QUIZ_EVERY_S} s)")
        elif self.engine.condition == "random" and self.random_plan:
            offset, itype = self.random_plan[0]
            if now - self.streaming_since >= offset:
                ok, why = self.engine.should_intervene(itype, now)
                if ok:
                    self.random_plan.pop(0)
                    iid = self.engine.start(itype, self.confirmed_state, "random", self._section_concepts(),
                                            detail=self.random_plan_note)
                    self._log(f"Random intervention {iid}: {itype} (planned at {offset:.0f} s)")
                elif why in ("session intervention cap reached",):
                    self.random_plan.clear()

    # -------------------------------------------------------------- actions
    def set_section(self, section_id):
        new = self.material.section(section_id)["id"]
        now = time.time()
        if new != self.current_section and self.section_since is not None:
            self.repo.write_learner_event(self.session_id, "section", self.current_section, round(now - self.section_since, 1))
            self.section_since = now
        self.current_section = new
        self.ladder.mark_reached_up_to(self._section_concepts()[-1])
        self.activity(now)

    def activity(self, now=None):
        """The learner interacted (scroll, key, click, an answer). Stores the idle gap before it."""
        now = time.time() if now is None else now
        if self.finished or (self.last_activity is not None and now - self.last_activity < 5):   # page pings <= 1/10 s
            return
        gap = None if self.last_activity is None else round(now - self.last_activity, 1)
        if gap is not None:
            self.activity_gaps.append(gap)
        self.last_activity = now
        self.repo.write_learner_event(self.session_id, "activity", self.current_section, gap)

    def respond(self, iid: int, payload: dict) -> dict:
        iv = self.repo.get_intervention(iid)
        if not iv or iv["session_id"] != self.session_id:
            abort(404, "No such intervention in this session")
        if iv["status"] == "pending":
            abort(409, "This card is still being prepared")
        if iv["status"] != "shown":
            # each card accepts one answer; after the display timeout it accepts none
            abort(409, f"This card is closed ({iv['status'].replace('_', ' ')})")
        content = iv.get("content") or {}
        itype, concept = iv["intervention_type"], iv["concept_id"]
        # validate first, so a malformed request does not use up the card's one answer
        answer, rating = payload.get("answer", ""), payload.get("rating")
        if itype == "quiz" and not isinstance(answer, str):
            abort(400, "answer must be text")
        if itype == "flashcard" and rating not in ("got_it", "missed"):     # "got_it" | "missed"
            abort(400, "rating must be 'got_it' or 'missed'")
        # check-and-set in one statement: of simultaneous answers (double click) exactly one wins
        if not self.repo.claim_intervention(iid):
            abort(409, "This card is closed (answered)")
        latency = (time.time() - iv["shown_at"]) * 1000 if iv["shown_at"] else None
        result = {}
        if itype == "quiz":
            score = score_answer(answer, content.get("required_elements", []), content.get("acceptable_variants", []))
            correct = score >= 0.5
            self.repo.write_response(iid, answer, correct, score, latency)
            self.scheduler.record_response(concept, correct)
            result = {"score": score, "correct": correct, "answer_key": content.get("answer_key"),
                      "feedback": None if correct else content.get("feedback_if_missed")}
        elif itype == "flashcard":
            correct = rating == "got_it"
            self.repo.write_response(iid, rating, correct, 1.0 if correct else 0.0, latency)
            self.scheduler.record_response(concept, correct)
        elif itype == "break":
            accepted = bool(payload.get("accepted"))
            self.repo.write_response(iid, "accepted" if accepted else "declined", None, None, latency)
            if accepted:
                self.paused_until = time.time() + content.get("suggested_seconds", config.BREAK_SECONDS)
                self.repo.set_paused_until(self.session_id, self.paused_until)
        else:                                        # explanation: "Got it"
            self.repo.write_response(iid, "acknowledged", None, None, latency)
        if concept in self.ladder.states:
            self.repo.save_concept_state(self.session["participant_id"], self.material.material_id, self.ladder.states[concept])
        self.engine.close(iid, "answered")
        self.activity()
        return result

    def end(self):
        self.repo.request_stop(self.session_id)
        try:
            self.producer.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.producer.kill()
        if self.engine.active_id is not None:
            self.engine.close(self.engine.active_id, "timed_out")
        self.repo.end_session(self.session_id, round(self.reading_elapsed_s, 1))
        self.finished = True
        self._stop.set()


def validation_order(pseudonym: str) -> list:
    """The four validation blocks in a balanced order: a 4x4 Williams Latin square indexed by
    the V number, so over every 4 people each block appears once in each position and
    follows every other block once (no block is always last, where fatigue would mix in)."""
    square = [[0, 1, 3, 2], [1, 2, 0, 3], [2, 3, 1, 0], [3, 0, 2, 1]]
    blocks = list(config.VALIDATION_BLOCKS)
    m = re.search(r"(\d+)", pseudonym)
    row = square[(int(m.group(1)) - 1) % 4] if m else square[0]
    return [blocks[i] for i in row]


def saved_short_blocks(pseudonym: str) -> set:
    """Short validation blocks already saved as recordings for this person."""
    folder = config.VALIDATION_BLOCKS_DIR / pseudonym
    return {f.name.split("__")[0] for f in folder.glob("*.csv")} if folder.exists() else set()


def create_app(db_path=config.DB_PATH) -> Flask:
    app = Flask(__name__, static_folder=None)
    repo = SessionRepository(db_path)
    holder = {"rt": None}
    pin = config.RESEARCHER_PIN
    if pin and len(pin) < config.RESEARCHER_PIN_MIN_LEN:
        print(f"EEG_RESEARCHER_PIN is shorter than {config.RESEARCHER_PIN_MIN_LEN} characters and is ignored.")
        pin = ""
    if not pin:
        pin = secrets.token_hex(4)               # 8 hex characters, new on every start
        print(f"No usable EEG_RESEARCHER_PIN set: researcher PIN for this run is {pin}")
    failures = {"n": 0, "locked_until": 0.0}

    def require_researcher():
        """V3-18: conditions, live states and study reports are for the researcher only.
        Repeated wrong PINs lock every PIN check for a while (brute-force guard)."""
        if time.time() < failures["locked_until"]:
            abort(429, "Too many wrong researcher PINs: try again in a few minutes")
        given = request.headers.get("X-Researcher-PIN", "")
        if not hmac.compare_digest(given.encode(), pin.encode()):
            if given:                            # a missing PIN is not a guess
                failures["n"] += 1
                if failures["n"] >= config.PIN_MAX_FAILURES:
                    failures.update(n=0, locked_until=time.time() + config.PIN_LOCKOUT_S)
                    log.warning("researcher PIN locked for %s s after repeated wrong PINs", config.PIN_LOCKOUT_S)
            abort(403, "Researcher PIN required (X-Researcher-PIN header)")
        failures["n"] = 0

    def runtime() -> SessionRuntime:
        rt = holder["rt"]
        if rt is None:
            abort(409, "No active session")
        return rt

    def is_study(session) -> bool:
        return (session or {}).get("notes") == "study"

    # ------------------------------------------------------------ input validation
    def json_body() -> dict:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            abort(400, "Request body must be a JSON object")
        return body

    def answers_of(body, key="answers") -> dict:
        answers = body.get(key, {})
        if not isinstance(answers, dict) or not all(isinstance(v, (str, dict)) for v in answers.values()):
            abort(400, f"'{key}' must be an object mapping question numbers to text answers")
        return answers

    def visit_status(pseudonym: str) -> dict:
        """The participant's three parts, which are done, and which comes next."""
        n = protocol.participant_number(pseudonym)
        sessions = repo.study_sessions(protocol.pseudonym_for(n))
        parts = []
        for pos, (condition, material_id) in enumerate(protocol.plan(n)):
            done = [s for s in sessions if s["condition"] == condition and s["material_id"] == material_id
                    and repo.has_quiz(s["session_id"], "immediate")]
            parts.append({"part": pos + 1, "condition": condition, "material_id": material_id,
                          "title": Material(material_id).title, "done": bool(done),
                          "session_id": done[-1]["session_id"] if done else None})
        nxt = next((p for p in parts if not p["done"]), None)
        return {"participant": protocol.pseudonym_for(n), "parts": parts, "next": nxt}

    # ------------------------------------------------------------ pages
    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/retention")
    def retention_page():                   # participants open this 48 h after the visit
        return send_from_directory(STATIC, "retention.html")

    @app.get("/monitor")
    def monitor_page():
        return send_from_directory(STATIC, "monitor.html")

    @app.get("/static/<path:name>")
    def static_files(name):
        return send_from_directory(STATIC, name)

    # ------------------------------------------------------------ setup
    @app.get("/api/options")
    def options():
        llm = make_llm_client()
        return jsonify({
            "materials": [{"id": m, "title": Material(m).title} for m in Material.available()],
            "conditions": list(protocol.CONDITIONS),
            "replays": [{"id": k, "label": v[0], "kind": "synthetic" if v[1].startswith("synthetic/") else "real"}
                        for k, v in DEMO_REPLAYS.items()],
            "default_port": find_mindwave_port() or config.SERIAL_PORT,
            "llm_available": llm.available,
            "llm_provider": llm.provider,
            "calibration_text": (config.MATERIALS_DIR / "calibration_passage.txt").read_text(encoding="utf-8")
            if (config.MATERIALS_DIR / "calibration_passage.txt").exists() else "",
        })

    @app.get("/api/visit/<pid>")
    def visit(pid):
        require_researcher()
        try:
            return jsonify(visit_status(pid))
        except ValueError as exc:
            abort(400, str(exc))

    @app.post("/api/session/start")
    def start():
        if holder["rt"] and not holder["rt"].finished:
            abort(409, "A session is already running - end it first.")
        body = json_body()
        mode = body.get("mode", "demo")
        source = body.get("source", "replay")
        if mode not in ("study", "demo", "validation"):
            abort(400, "mode must be 'study', 'demo' or 'validation'")
        if source not in ("serial", "dll", "socket", "replay"):
            abort(400, f"unknown source {source!r}")
        if source == "replay":
            try:
                speed = float(body.get("speed", 1))
            except (TypeError, ValueError):
                abort(400, "speed must be a number")
            if not 0.1 <= speed <= 16:
                abort(400, "speed must be between 0.1 and 16")
            if body.get("replay") is not None and body.get("replay") not in DEMO_REPLAYS:
                abort(400, f"unknown recording {body.get('replay')!r}")
        baseline_session = None
        part = None
        if mode == "study":
            try:
                status = visit_status(body.get("participant", ""))
            except ValueError as exc:
                abort(400, str(exc))
            part = status["next"]
            if part is None:
                abort(409, f"{status['participant']} has completed all three parts.")
            pseudonym, condition, material_id = status["participant"], part["condition"], part["material_id"]
            if config.REUSE_BASELINE_WITHIN_VISIT and part["part"] > 1:
                prior = [s for s in repo.study_sessions(pseudonym) if repo.load_baseline(s["session_id"])]
                if prior:
                    ok, why = repo.baseline_reusable(prior[-1]["session_id"], prior[-1]["participant_id"])
                    if ok:
                        baseline_session = prior[-1]["session_id"]
                    else:
                        log.info("%s: recalibrating, not reusing a baseline: %s", pseudonym, why)
        elif mode == "validation":
            # guided known-state blocks; no interventions (condition control); ID V01, V02, ...
            m = re.fullmatch(r"\s*[Vv]?\s*0*(\d+)\s*", str(body.get("participant", "")))
            if not m or int(m.group(1)) < 1:
                abort(400, "Validation participant ID must look like V01, V02, ...")
            pseudonym, condition, material_id = f"V{int(m.group(1)):02d}", "control", Material.available()[0]
        else:
            pseudonym = "DEMO-" + ((body.get("pseudonym") or "").strip() or "user")
            condition, material_id = body.get("condition", "adaptive"), body.get("material_id") or Material.available()[0]
            if condition not in protocol.CONDITIONS or material_id not in Material.available():
                abort(400, "unknown condition or reading")
        pid = repo.get_or_create_participant(pseudonym)
        sid = repo.create_session(pid, condition, material_id, source, mode)
        cmd = [sys.executable, "-m", "eeg_learning.producer", "--session", str(sid), "--db", str(db_path), "--source", source]
        if baseline_session:
            cmd += ["--baseline-session", str(baseline_session)]
        short = mode == "validation" and bool(body.get("short"))
        blocks = validation_order(pseudonym) if mode == "validation" else None
        if short:
            done = saved_short_blocks(pseudonym)
            # eyes_open first (baseline), then the balanced blocks, then the lapse-cue blocks in a fixed
            # order (fidgeting last: movement can disturb the contact for whatever follows)
            extra = [b for b in config.VALIDATION_SHORT_BLOCKS[1:] if b not in config.VALIDATION_BLOCKS]
            blocks = [b for b in list(config.VALIDATION_SHORT_BLOCKS)[:1] + [b for b in blocks if b in config.VALIDATION_SHORT_BLOCKS]
                      + extra if b not in done]
            if not blocks:
                abort(409, f"{pseudonym} has all short validation blocks saved")
            cmd += ["--phase-seconds", str(config.VALIDATION_SHORT_CALIBRATION_S)]
        if source in ("serial", "dll"):
            cmd += ["--port", body.get("port") or find_mindwave_port() or config.SERIAL_PORT]
        elif source == "replay":
            task = DEMO_REPLAYS.get(body.get("replay"), DEMO_REPLAYS["synthetic_all_states"])[1]
            files = ([] if baseline_session else CALIBRATION_REPLAY) + [task]
            cmd += ["--speed", str(speed), "--files", *[str(config.DATA_DIR / f) for f in files]]
        holder["rt"] = SessionRuntime(repo, sid, cmd)
        holder["rt"].short_blocks = short
        if mode == "demo":                 # Demo tab only: a higher card cap (study visits keep theirs)
            holder["rt"].engine.max_cards = config.DEMO_MAX_INTERVENTIONS
        holder["rt"]._log(f"Card cap: {holder['rt'].engine.cap} per session ({mode})")
        return jsonify({"session_id": sid, "mode": mode, "part": part, "participant": pseudonym,
                        "validation_blocks": blocks, "short_blocks": short,
                        "validation_block_s": config.VALIDATION_SHORT_BLOCK_S if short else config.VALIDATION_BLOCK_S,
                        "material": holder["rt"].material.public(),
                        "show_state_panel": mode == "demo" and config.SHOW_STATE_PANEL_IN_DEMO})

    # ------------------------------------------------------------ live status
    def status_payload(rt: SessionRuntime, researcher: bool) -> dict:
        sys_state = rt.system_state()
        latest = repo.latest_epochs(rt.session_id, 1)
        recent = repo.latest_epochs(rt.session_id, 15)
        clean = [e for e in recent if not e["artifact_flag"]]
        show = researcher or (rt.session.get("notes") == "demo" and config.SHOW_STATE_PANEL_IN_DEMO)
        out = {
            "active": not rt.finished, "session_id": rt.session_id, "mode": rt.session.get("notes"),
            "condition": rt.session["condition"] if show else None,
            "system": sys_state, "show_state_panel": show,
            "signal": {
                "poor_signal": sys_state.get("signal_quality"),
                "samples_per_s": sys_state.get("samples_per_s"),
                "recent_acceptance": round(len(clean) / len(recent), 2) if recent else None,
                "last_p2p_uv": latest[0]["p2p_uv"] if latest else None,
            },
            "intervention": None, "events": rt.events[-12:] if show else [],
        }
        if show:
            out["cognitive_state"] = rt.confirmed_state
            out["features"] = {k: latest[0][k] for k in ("tar", "tbr", "abr")} if latest else None
            out["participant"] = rt.session.get("pseudonym")
            out["material_id"] = rt.session["material_id"]
            out["section"] = rt.current_section
            out["cards"] = {"shown": rt.engine.count, "cap": rt.engine.cap}
        if rt.engine.active_id is not None:
            iv = repo.get_intervention(rt.engine.active_id)
            content = iv.get("content")
            if content and not researcher:      # the key reaches the learner only in the answer's response
                content = {k: v for k, v in content.items() if k not in ANSWER_FIELDS}
            out["intervention"] = {"id": iv["intervention_id"], "type": iv["intervention_type"],
                                   "ready": iv["status"] != "pending", "content": content,
                                   "source": iv["source"] if show else None}
        if time.time() < rt.paused_until:
            out["break_remaining_s"] = round(rt.paused_until - time.time())
        # the participant only learns that time is up; the researcher sees the countdown
        out["reading_done"] = rt.reading_done and rt.engine.active_id is None
        if researcher and rt.reading_limit_s:
            out["reading_remaining_s"] = max(0, round(rt.reading_limit_s - rt.reading_elapsed_s))
        return out

    @app.get("/api/status")
    def status():
        rt = holder["rt"]
        if rt is None:
            return jsonify({"active": False})
        return jsonify(status_payload(rt, researcher=False))

    @app.get("/dashboard")
    def dashboard_page():
        return send_from_directory(STATIC, "dashboard.html")

    @app.get("/api/dashboard")
    def dashboard():
        """Researcher dashboard data for one session (live or stored): epochs with band powers,
        TAR as classified against the OVERLOAD/OPTIMAL limits, states, cards, dropouts, raw tail.
        Hybrid: per epoch the lapse cues and cause, eSense (if the headset sent it), and per card
        its trigger source and detail (lapse cause / behaviour rule)."""
        require_researcher()
        rt = holder["rt"]
        sid = request.args.get("session_id", type=int) or (rt.session_id if rt else None)
        session = repo.get_session(sid) if sid else None
        if session is None:
            abort(404, "No such session")
        baseline = repo.load_baseline(sid)
        from .classifier import CognitiveStateClassifier
        from .processing import FeatureSet
        thresholds = CognitiveStateClassifier(baseline).thresholds if baseline else {}
        epochs = []
        for e in repo.table("eeg_epochs", sid):
            if e["phase"] != "task" or e["tar"] is None:
                continue
            tar = e["tar"]
            if baseline is not None and (e.get("delta") or 0) > 0:        # TAR as the classifier saw it
                tar = baseline.adjust(FeatureSet(0, 0, 0, 0, tar, 0, 0, 0, delta=e["delta"])).tar
            epochs.append({"t": e["stream_time_s"], "wall": e["timestamp"], "theta": e["theta_power"], "alpha": e["alpha_power"],
                           "beta": e["beta_power"], "tar": tar, "state": e["confirmed_state"],
                           "artifact": bool(e["artifact_flag"]), "on_screen": bool(e.get("on_screen")),
                           "lapse": e.get("lapse_cause"), "eyes_closed_index": e.get("eyes_closed_index"),
                           "blink_rate": e.get("blink_rate"), "artefact_burst_rate": e.get("artefact_burst_rate"),
                           "esense_attention": e.get("esense_attention"), "esense_meditation": e.get("esense_meditation")})
        walls, ts = [e["wall"] for e in epochs], [e["t"] for e in epochs]

        def to_stream(wall):                     # wall-clock event -> recording seconds (between epochs)
            if not walls:
                return None
            if wall <= walls[0] or wall >= walls[-1]:
                w, t = (walls[0], ts[0]) if wall <= walls[0] else (walls[-1], ts[-1])
                return round(t + wall - w, 1)
            import numpy as np
            return round(float(np.interp(wall, walls, ts)), 1)
        answered = {r["intervention_id"]: r for r in repo.responses_for(sid)}

        cards = [{"t": to_stream(i["timestamp"]), "type": i["intervention_type"], "trigger": i["trigger_kind"],
                  "source": TRIGGER_SOURCE.get(i["trigger_kind"], i["trigger_kind"]), "detail": i.get("trigger_detail"),
                  "state": i["trigger_state"], "status": i["status"], "response": card_result(i, answered.get(i["intervention_id"]))}
                 for i in repo.interventions_for(sid)]
        drops = [{"t": to_stream(d["started_at"]), "seconds": d["seconds"]} for d in repo.table("dropouts", sid)]
        sys_state = repo.get_system_state(sid) or {}
        live = bool(rt and rt.session_id == sid and not rt.finished)
        return jsonify({"session_id": sid, "participant": session["pseudonym"], "mode": session["notes"],
                        "condition": session["condition"], "live": live,
                        "system": {k: sys_state.get(k) for k in ("state", "detail", "phase", "samples_per_s")},
                        "thresholds": {k: thresholds.get(k) for k in ("overload_tar", "optimal_tar")},
                        "epochs": [{k: v for k, v in e.items() if k != "wall"} for e in epochs],
                        "interventions": cards, "dropouts": drops,
                        "raw": {"fs": config.FS // 4, "uv": json.loads(sys_state["raw_tail"])}
                        if live and sys_state.get("raw_tail") else None})

    @app.get("/api/monitor")
    def monitor():
        require_researcher()
        rt = holder["rt"]
        return jsonify({"live": status_payload(rt, researcher=True) if rt else None,
                        "sessions": repo.list_sessions()[:40]})

    # ------------------------------------------------------------ during the session
    @app.post("/api/progress")
    def progress():
        section_id = json_body().get("section_id")
        if not isinstance(section_id, str):
            abort(400, "section_id (string) required")
        runtime().set_section(section_id)
        return jsonify({"ok": True})

    @app.post("/api/activity")
    def activity():
        runtime().activity()
        return jsonify({"ok": True})

    @app.post("/api/intervention/<int:iid>/respond")
    def respond(iid):
        return jsonify(runtime().respond(iid, json_body()))

    @app.post("/api/break/end")
    def end_break():
        rt = runtime()
        rt.paused_until = 0
        repo.set_paused_until(rt.session_id, 0)
        return jsonify({"ok": True})

    @app.post("/api/session/end")
    def end():
        rt = runtime()
        rt.end()
        return jsonify({"ok": True, "session_id": rt.session_id, "mode": rt.session.get("notes"),
                        "material_id": rt.session["material_id"]})

    # ------------------------------------------------------------ after the session
    @app.post("/api/tlx")
    def tlx():
        rt = runtime()
        if repo.has_tlx(rt.session_id):
            abort(409, "NASA-TLX for this part has already been submitted")
        body = json_body()
        scores = {}
        for k in ("mental", "physical", "temporal", "performance", "effort", "frustration"):
            try:
                scores[k] = float(body[k])
            except (KeyError, TypeError, ValueError):
                abort(400, f"NASA-TLX needs a number 0-100 for '{k}'")
            if not 0 <= scores[k] <= 100:
                abort(400, f"NASA-TLX '{k}' must be between 0 and 100")
        raw = repo.write_tlx(rt.session_id, rt.session["condition"], scores)
        if raw is None:                            # a concurrent submit saved first
            abort(409, "NASA-TLX for this part has already been submitted")
        return jsonify({"raw_tlx": raw})

    def score_items(items, answers):
        scored, total = [], 0.0
        for i, q in enumerate(items):
            a = answers.get(str(i), "")
            s = score_answer(a, q["required_elements"], q.get("acceptable_variants", []))
            total += s
            scored.append({"question": q["question"], "answer": a, "score": s})
        return scored, total

    def finished_runtime() -> SessionRuntime:
        """The outcome quiz is only for after the reading: no peeking or answering mid-session."""
        rt = runtime()
        if not rt.finished:
            abort(409, "The quiz opens after the reading has finished")
        return rt

    @app.get("/api/quiz/immediate")
    def immediate_quiz():
        m = Material(finished_runtime().session["material_id"])
        return jsonify({"title": m.title,
                        "items": [{"id": i, "question": q["question"]} for i, q in enumerate(m.quizzes["immediate"])]})

    @app.post("/api/quiz/immediate")
    def submit_immediate():
        rt = finished_runtime()
        m = Material(rt.session["material_id"])
        if repo.has_quiz(rt.session_id, "immediate"):
            abort(409, "The quiz for this part has already been submitted")
        scored, total = score_items(m.quizzes["immediate"], answers_of(json_body()))
        if repo.write_quiz(rt.session_id, rt.session["participant_id"], m.material_id, "immediate", total, len(scored),
                           scored) is None:        # a concurrent submit saved first
            abort(409, "The quiz for this part has already been submitted")
        out = {"saved": True, "mode": rt.session.get("notes")}
        if is_study(rt.session):
            out["visit"] = visit_status(rt.session["pseudonym"])
        return jsonify(out)

    @app.get("/api/retention/<pid>")
    def retention(pid):
        try:
            st = visit_status(pid)
        except ValueError as exc:
            abort(400, str(exc))
        blocks = []
        for p in st["parts"]:
            if not p["done"]:
                continue
            sess = repo.get_session(p["session_id"])
            hours = (time.time() - sess["started_at"]) / 3600
            m = Material(p["material_id"])
            blocks.append({"material_id": m.material_id, "title": m.title, "session_id": p["session_id"],
                           "hours_since": round(hours, 1), "already_taken": repo.has_quiz(p["session_id"], "retention"),
                           "opens_in_h": round(max(0.0, config.MIN_RETENTION_DELAY_H - hours), 1),
                           "items": [{"id": i, "question": q["question"]} for i, q in enumerate(m.quizzes["retention"])]})
        if not blocks:
            abort(404, f"{st['participant']} has no completed study parts.")
        too_soon = [f"{b['title']} (opens in {b['opens_in_h']:g} h)" for b in blocks if b["opens_in_h"] > 0]
        warning = (f"The retention quiz opens {config.MIN_RETENTION_DELAY_H} h after each reading. Not open yet: "
                   f"{', '.join(too_soon)}" if too_soon else None)
        return jsonify({"participant": st["participant"], "blocks": blocks, "warning": warning,
                        "min_delay_h": config.MIN_RETENTION_DELAY_H})

    @app.post("/api/retention/<pid>")
    def submit_retention(pid):
        try:
            st = visit_status(pid)
        except ValueError as exc:
            abort(400, str(exc))
        body = answers_of(json_body())
        participant_id = repo.participant_id(st["participant"])
        if participant_id is None or not any(p["done"] for p in st["parts"]):
            abort(404, f"{st['participant']} has no completed study parts - check the participant ID")
        todo = [p for p in st["parts"] if p["done"] and p["material_id"] in body
                and not repo.has_quiz(p["session_id"], "retention")]
        hours_of = {p["session_id"]: (time.time() - repo.get_session(p["session_id"])["started_at"]) / 3600 for p in todo}
        # V3-4: refuse before saving anything - an early quiz must never take the slot of the real 48 h one
        early = [f"{Material(p['material_id']).title} ({hours_of[p['session_id']]:.1f} h after the reading)"
                 for p in todo if hours_of[p["session_id"]] < config.MIN_RETENTION_DELAY_H]
        if early:
            abort(409, f"Too early for the retention quiz: it opens {config.MIN_RETENTION_DELAY_H} h after each "
                       f"reading. Nothing was saved. Not open yet: {', '.join(early)}.")
        saved = 0
        for p in todo:
            m = Material(p["material_id"])
            hours = hours_of[p["session_id"]]
            scored, total = score_items(m.quizzes["retention"], body[p["material_id"]])
            if repo.write_quiz(p["session_id"], participant_id, m.material_id, "retention", total, len(scored), scored,
                               hours_since=hours) is None:
                continue                           # a concurrent submit saved this one first
            saved += 1
        return jsonify({"saved": saved})

    @app.get("/api/validation/passage")
    def validation_passage():
        path = config.MATERIALS_DIR / "validation_easy_passage.txt"
        return jsonify({"text": path.read_text(encoding="utf-8") if path.exists() else ""})

    @app.post("/api/validation/block")
    def validation_block():
        rt = runtime()
        if rt.session.get("notes") != "validation":
            abort(409, "Not a validation session")
        body = json_body()
        position, block, action = body.get("position"), body.get("block"), body.get("action")
        names = list(dict.fromkeys([*config.VALIDATION_BLOCKS, *config.VALIDATION_SHORT_BLOCKS]))
        if not isinstance(position, int) or block not in names or action not in ("start", "end"):
            abort(400, "need position (int), block (one of %s) and action ('start' or 'end')" % names)
        if action == "start":
            repo.start_validation_block(rt.session_id, position, block)
            rt._log(f"Validation block {position}: {block} started")
        else:
            perf = body.get("performance") or {}
            if not isinstance(perf, dict):
                abort(400, "performance must be an object")
            repo.end_validation_block(rt.session_id, position, perf)
            rt._log(f"Validation block {position}: {block} ended {perf}")
            if getattr(rt, "short_blocks", False):
                return jsonify({"ok": True, **save_short_block(rt, position, block)})
        return jsonify({"ok": True})

    def save_short_block(rt, position, block) -> dict:
        """Short-block mode: the block becomes its own labelled recording, unless a dropout hit it."""
        b = next(x for x in repo.validation_blocks(rt.session_id) if x["position"] == position)
        t0, t1 = b["started_at"], b["ended_at"]
        hit = repo._one("SELECT COUNT(*) AS n FROM dropouts WHERE session_id=? AND started_at < ? AND started_at + seconds > ?",
                        (rt.session_id, t1, t0))["n"]
        if hit or rt.system_state().get("state") not in ("STREAMING", "INTERVENING"):
            rt._log(f"Validation block {block} lost to a dropout - it will be repeated")
            return {"saved": False, "reason": "dropout"}
        samples = raw_segment(rt.session_id, t0, t1)
        if len(samples) < config.FS * config.EPOCH_SECONDS:
            return {"saved": False, "reason": "no EEG recorded in this block"}
        folder = config.VALIDATION_BLOCKS_DIR / rt.session["pseudonym"]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{block}__session{rt.session_id}_pos{position}.csv"
        with open(path, "w", encoding="ascii", newline="") as f:      # OpenViBE CSV Writer layout
            f.write(f"Time:{config.FS}Hz,Epoch,Electrode\n")
            f.writelines(f"{i / config.FS:.6f},0,{v:.1f}\n" for i, v in enumerate(samples))
        rt._log(f"Validation block {block} saved: {path.name} ({len(samples) / config.FS:.0f} s)")
        return {"saved": True, "file": path.name, "seconds": round(len(samples) / config.FS, 1)}

    @app.get("/api/report")
    def report():
        """Session report. For study sessions only the researcher monitor may ask for it,
        because seeing your own states mid-visit would contaminate the next condition."""
        rt = holder["rt"]
        sid = request.args.get("session_id", type=int) or (rt.session_id if rt else None)
        if sid is None:
            abort(404)
        if request.args.get("researcher"):
            require_researcher()
        elif is_study(repo.get_session(sid)):
            abort(403, "Study session reports are shown on the researcher monitor only.")
        ladder = rt.ladder if rt and rt.session_id == sid else None
        return jsonify(MetacognitiveReporter(sid, repo, ladder).generate())

    @app.errorhandler(Exception)
    def unexpected(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return jsonify({"error": e.description}), e.code
        if isinstance(e, OverflowError):           # e.g. an id beyond SQLite's 64-bit integers
            return jsonify({"error": f"A number in the request is out of range: {e}"}), 400
        log.exception("unhandled error")
        return jsonify({"error": f"Internal error: {type(e).__name__}: {e}"}), 500

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(409)
    def err(e):
        return jsonify({"error": e.description}), e.code

    return app


def load_env(path: Path = config.PROJECT_DIR / ".env") -> list:
    """Put the project's .env (GEMINI_API_KEY, EEG_RESEARCHER_PIN, ...) into the environment;
    values already set in the environment win. Returns the names loaded, never the values."""
    from dotenv import dotenv_values, load_dotenv
    if not path.exists():
        return []
    names = [k for k, v in dotenv_values(path).items() if v and k not in os.environ]
    load_dotenv(path, override=False)
    return names


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="EEG learning app")
    ap.add_argument("--db", default=str(config.DB_PATH))
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--reading-minutes", type=float, help="override READING_MINUTES (testing)")
    ap.add_argument("--fast-timing", type=float, metavar="SECONDS",
                    help="testing only: shrink card gaps and the quiz timer to SECONDS")
    ap.add_argument("--block-seconds", type=int, metavar="SECONDS",
                    help="testing only: length of each validation block (default %d)" % config.VALIDATION_BLOCK_S)
    args = ap.parse_args(argv)
    if args.block_seconds:
        config.VALIDATION_BLOCK_S = args.block_seconds
    if args.reading_minutes is not None:
        config.READING_MINUTES = args.reading_minutes
    if args.fast_timing is not None:
        for name in ("MIN_GAP_S", "HARD_MIN_GAP_S", "QUIZ_EVERY_S", "POST_INTERVENTION_SUPPRESS_S"):
            setattr(config, name, min(getattr(config, name), args.fast_timing))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    loaded = load_env()            # before create_app: the LLM client and the PIN read the environment
    if loaded:
        print(f"Loaded from .env: {', '.join(loaded)}")          # names only, never values
    app = create_app(args.db)
    print(f"EEG learning app on http://127.0.0.1:{args.port}   (researcher view: /monitor)")
    app.run(host="127.0.0.1", port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
