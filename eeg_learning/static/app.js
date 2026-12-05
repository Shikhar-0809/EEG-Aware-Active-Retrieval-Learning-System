// The main page: top bar, learner view (left) and researcher panel (right, static/panel.js).
// Polls /api/status once a second (polling, not push).
const $ = (id) => document.getElementById(id);
// Researcher PIN (V3-18): kept in this variable for the page load only - never in localStorage or
// sessionStorage - and only after an explicit Unlock of the researcher panel; "Learner only"
// forgets it (static/panel.js). A PIN typed into the prompt below (e.g. "Show plan") is sent with
// that one retry and not kept, so it can never open the panel on a screen the participant sees.
let researcherPin = null;
const api = async (path, body, retried = false) => {
  const pin = typeof retried === "string" ? retried : researcherPin;
  const pinHeader = pin ? { "X-Researcher-PIN": pin } : {};
  const res = await fetch(path, body === undefined ? { headers: pinHeader } : {
    method: "POST", headers: { "Content-Type": "application/json", ...pinHeader }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 403 && /PIN/.test(data.error || "") && !retried) {
    const p = prompt("Researcher PIN");
    if (p) return api(path, body, p);                 // one retry with this PIN, not stored
  }
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
};
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const VIEWS = ["setup", "session", "end"];
// Start lives in the top bar but works only from the setup form (never past an unfinished quiz)
const show = (view) => { VIEWS.forEach((v) => $("view-" + v).classList.toggle("hidden", v !== view));
  $("btn-start").classList.toggle("hidden", view !== "setup"); };
const showEnd = (part) => ["end-tlx", "end-quiz", "end-next", "end-report"].forEach((id) => $(id).classList.toggle("hidden", id !== part));
const paras = (text) => text.split(/\n\s*\n/).map((p) => `<p>${esc(p)}</p>`).join("");

let mode = "study", options = null, session = null, pollTimer = null, renderedIv = null, calibrated = false;
let startedAt = null, clockTimer = null, lastStatus = "idle", ended = false;   // ended: ignore late polls

// ------------------------------------------------------------------ top bar
const STATUS = { CONNECTING: "calibrating", CALIBRATING: "calibrating", STREAMING: "running", INTERVENING: "running",
  PAUSED: "paused", DISCONNECTED: "paused", IDLE: "finished", ENDING: "finished" };
function setStatus(word, raw = "") {
  lastStatus = word;
  $("tb-status").textContent = word;
  $("tb-status").className = "status " + word;
  $("tb-status").title = raw;
  // a session that has not gone through Finish yet can always be finished, even after the EEG source stopped
  $("btn-end").classList.toggle("hidden", !session || ended || word === "idle");
}
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
function tickClock() { if (startedAt) $("tb-elapsed").textContent = clock((Date.now() - startedAt) / 1000); }
// The condition is shown in a demo, or to the researcher with the panel unlocked; never on a
// participant screen in a study visit (blinding) and never in "Learner only".
function showCondition() {
  const researcher = typeof Panel !== "undefined" && Panel.unlocked();
  const cond = !session ? "-" : session.mode === "demo" ? $("condition").value
    : session.mode === "study" ? `part ${session.part.part} of 3` + (researcher ? ` · ${session.part.condition}` : "")
    : "validation";
  $("tb-condition").textContent = cond;
}
const sourceLabel = () => { const o = $("source").selectedOptions && $("source").selectedOptions[0];
  return (o ? o.textContent : $("source").value).replace(/\s*[(,].*$/, ""); };          // "SYNTHETIC: all four states"

// ------------------------------------------------------------------ setup
async function loadOptions() {
  options = await api("/api/options");
  $("condition").innerHTML = options.conditions.map((c) => `<option>${c}</option>`).join("");
  $("material").innerHTML = options.materials.map((m) => `<option value="${m.id}">${esc(m.title)}</option>`).join("");
  // one list: the headset, then REAL recordings, then SYNTHETIC files (generated, not brain data)
  const short = (l) => l.replace(/^(SYNTHETIC demo|Real recording):\s*/i, "");
  const group = (kind, title) => `<optgroup label="${title}">` + options.replays.filter((r) => r.kind === kind)
    .map((r) => `<option value="replay:${r.id}">${kind.toUpperCase()}: ${esc(short(r.label))}</option>`).join("") + "</optgroup>";
  $("source").innerHTML = `<optgroup label="Headset">
      <option value="socket">Headset via bridge (recommended; run the bridge first)</option>
      <option value="dll">Headset direct, NeuroSky driver</option>
      <option value="serial">Headset direct, COM port</option></optgroup>`
    + group("real", "REAL recordings (replayed team EEG)") + group("synthetic", "SYNTHETIC files (generated, not brain data)");
  $("source").value = mode === "demo" ? "replay:synthetic_all_states" : "socket";
  $("source").onchange();
  $("port").value = options.default_port;
  $("api-note").textContent = options.llm_available
    ? `AI key found (${options.llm_provider}): interventions are generated live, with pre-written fallbacks on failure.`
    : "No AI API key set: interventions will use the pre-written fallback items only.";
}
function setMode(m) {
  mode = m;
  $("tab-study").classList.toggle("active", m === "study");
  $("tab-demo").classList.toggle("active", m === "demo");
  $("tab-validation").classList.toggle("active", m === "validation");
  $("pane-study").classList.toggle("hidden", m !== "study");
  $("pane-demo").classList.toggle("hidden", m !== "demo");
  $("pane-validation").classList.toggle("hidden", m !== "validation");
  $("btn-start").textContent = { study: "Start next part", demo: "Start demo", validation: "Start recording" }[m];
  if (options) { $("source").value = m === "demo" ? "replay:synthetic_all_states" : "socket"; $("source").onchange(); }
}
$("tab-study").onclick = () => setMode("study");
$("tab-demo").onclick = () => setMode("demo");
$("tab-validation").onclick = () => setMode("validation");
$("source").onchange = () => {
  const s = $("source").value;
  $("opt-port").classList.toggle("hidden", !["serial", "dll"].includes(s));
  $("opt-speed").classList.toggle("hidden", !s.startsWith("replay:"));
  $("bridge-note").classList.toggle("hidden", s !== "socket");
  $("synthetic-note").classList.toggle("hidden", !s.startsWith("replay:synthetic"));
};

// researcher view shows the condition of each part; the participant view never does
function planHtml(v, researcher = true) {
  return `<ol class="plan">${v.parts.map((p) => `<li class="${p.done ? "done" : v.next && v.next.part === p.part ? "next" : ""}">
    Part ${p.part}: <b>${esc(p.title)}</b> ${researcher ? `<span class="muted">(${p.condition})</span>` : ""} ${p.done ? "(done)" : ""}</li>`).join("")}</ol>`;
}
async function checkVisit() {
  $("setup-error").textContent = "";
  try {
    const v = await api(`/api/visit/${encodeURIComponent($("participant").value)}`);
    $("participant").value = v.participant;
    $("visit-plan").innerHTML = planHtml(v) + (v.next ? "" : `<p class="note">All three parts are done. The retention quiz is due 48 h after the visit.</p>`);
    return v;
  } catch (e) { $("visit-plan").innerHTML = ""; $("setup-error").textContent = e.message; return null; }
}
$("btn-check").onclick = checkVisit;
$("participant").onkeydown = (e) => { if (e.key === "Enter") checkVisit(); };

async function startSession() {
  $("setup-error").textContent = "";
  if (session && !["idle", "finished"].includes(lastStatus)) return;      // one session at a time
  const [source, replay] = $("source").value.split(":");
  const body = { mode, source, port: $("port").value, replay: replay || "", speed: $("speed").value };
  if (mode === "study") body.participant = $("participant").value;
  else if (mode === "validation") Object.assign(body, { participant: $("val-participant").value, short: $("val-short").checked });
  else Object.assign(body, { condition: $("condition").value, material_id: $("material").value });
  try { session = await api("/api/session/start", body); }
  catch (e) { $("setup-error").textContent = e.message; show("setup"); return; }
  calibrated = false; renderedIv = null; val = null; ended = false;
  $("btn-finish").classList.add("hidden");
  renderMaterial(session.material);
  $("tb-reading").textContent = session.mode === "validation" ? "-" : session.material.title;
  $("tb-source").textContent = sourceLabel();
  showCondition();
  startedAt = Date.now(); clearInterval(clockTimer); clockTimer = setInterval(tickClock, 1000); tickClock();
  setStatus("calibrating");
  // study parts end on a timer; the button is only a researcher abort there
  $("btn-end").textContent = { study: "Stop (end early)", validation: "Stop recording" }[session.mode] || "Stop";
  $("state-box").classList.toggle("hidden", !session.show_state_panel);
  $("calibration").classList.add("hidden");
  $("study").classList.add("hidden");
  $("validation").classList.add("hidden");
  $("learner").scrollTop = 0;
  show("session");
  clearInterval(pollTimer);
  pollTimer = setInterval(poll, 1000);
  poll();
}
$("btn-start").onclick = startSession;

// ------------------------------------------------------------------ study material
function renderMaterial(m) {
  $("material-title").textContent = m.title;
  $("material-body").innerHTML = m.sections.map((s) =>
    `<section data-id="${s.id}"><h3>${esc(s.heading)}</h3>${paras(s.text)}</section>`).join("");
  let current = null;
  const obs = new IntersectionObserver((entries) => {
    const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
    if (visible.length) {
      const id = visible[0].target.dataset.id;
      if (id !== current) { current = id; api("/api/progress", { section_id: id }).catch(() => {}); }
    }
  }, { rootMargin: "-30% 0px -50% 0px" });
  document.querySelectorAll("#material-body section").forEach((s) => obs.observe(s));
}

// Hybrid Part 2.1: any interaction while reading tells the app the learner is there (idle time).
// At most one ping every 10 s; the server stores the gap since the previous one.
let lastPing = 0;
["scroll", "wheel", "keydown", "pointerdown", "pointermove", "touchstart"].forEach((ev) => document.addEventListener(ev, () => {
  if (!session || finishing || val || Date.now() - lastPing < 10000) return;
  lastPing = Date.now();
  api("/api/activity", {}).catch(() => {});
}, { passive: true, capture: true }));

// ------------------------------------------------------------------ polling
async function poll() {
  let st;
  try { st = await api("/api/status"); } catch { return; }
  if (ended || (!st.active && st.session_id === undefined)) return;
  const sys = st.system || {};
  setStatus(st.active === false ? "finished" : STATUS[sys.state] || "running", sys.state || "");
  // the replay ran out or the source stopped: the reading can only be finished now (TLX -> quiz -> report)
  const stopped = st.active === false || sys.state === "IDLE" || sys.state === "ENDING";
  const isValidation = session && session.mode === "validation";
  $("btn-finish").classList.toggle("hidden", !stopped || isValidation);
  if (stopped && !isValidation) $("btn-end").textContent = "Finish reading";

  // signal quality: share of clean epochs in the last ~30 s, plus the measured sample rate
  const acc = st.signal.recent_acceptance, rate = st.signal.samples_per_s;
  $("signal-bar").style.width = acc == null ? "0" : Math.round(acc * 100) + "%";
  $("signal-bar").style.background = acc == null ? "" : acc > 0.6 ? "var(--ok)" : acc > 0.3 ? "var(--warn)" : "var(--danger)";
  const parts = [];
  if (acc != null) parts.push(`${Math.round(acc * 100)}% clean`);
  if (rate != null) parts.push(`${rate}/s` + (rate < 450 ? " (weak link)" : ""));
  if (sys.signal_quality) parts.push(`contact ${sys.signal_quality}`);
  $("signal-text").textContent = parts.join(" · ") || "-";

  if (st.show_state_panel) {
    const s = st.cognitive_state || "-";
    $("state-name").textContent = s;
    $("state-name").className = "st-" + s;
    $("state-feats").textContent = st.features ? `TAR ${st.features.tar.toFixed(2)}` : "";
  }

  const calibrating = sys.state === "CALIBRATING" || sys.state === "CONNECTING"
    || (sys.state === "PAUSED" && sys.phase === "dropout" && !calibrated);   // dropout during calibration
  $("calibration").classList.toggle("hidden", !calibrating);
  if (["STREAMING", "INTERVENING", "PAUSED"].includes(sys.state)) calibrated = true;
  // the reading appears once calibration has finished; a later dropout keeps it visible
  const readingVisible = !calibrating && calibrated && ["STREAMING", "INTERVENING", "PAUSED", "DISCONNECTED"].includes(sys.state);
  const isVal = session && session.mode === "validation";
  $("study").classList.toggle("hidden", isVal || !readingVisible);
  $("validation").classList.toggle("hidden", !isVal || !readingVisible);
  if (isVal && readingVisible && !val) startValidation();
  if (calibrating) {
    $("cal-instruction").textContent = sys.state === "CONNECTING" ? (sys.detail || "Connecting to the headset…") : sys.detail || "";
    $("cal-remaining").textContent = sys.phase_remaining_s != null ? `${Math.ceil(sys.phase_remaining_s)} s left in this step` : "";
    const reading = sys.phase === "easy_reading";
    $("cal-passage").classList.toggle("hidden", !reading);
    if (reading && !$("cal-passage").innerHTML) $("cal-passage").innerHTML = paras(options.calibration_text || "");
  }
  $("status-msg").textContent = sys.state === "DISCONNECTED" ? "Headset disconnected - reconnecting… " + (sys.detail || "")
    : sys.state === "PAUSED" && sys.phase === "dropout" ? "Paused: " + (sys.detail || "signal lost, reconnecting…")
    : (sys.state === "IDLE" || sys.state === "ENDING") && sys.detail
      ? (sys.detail.startsWith("Recording finished") ? sys.detail : sys.detail + " - press Finish reading, then start again") : "";

  renderIntervention(st);
  if (st.reading_done && renderedIv !== "feedback") finishReading(false);   // fixed reading time is up
}

// ------------------------------------------------------------------ interventions
function renderIntervention(st) {
  const iv = st.intervention;
  if (st.break_remaining_s != null && !iv) {
    $("overlay").classList.remove("hidden");
    const m = Math.floor(st.break_remaining_s / 60), s = String(st.break_remaining_s % 60).padStart(2, "0");
    $("iv-card").innerHTML = `<div class="kind">Pause</div><div class="countdown">${m}:${s}</div>
      <p class="muted">Rest without phone, messages or reading.</p><div class="actions"><button id="b-resume">Resume reading</button></div>`;
    $("b-resume").onclick = () => api("/api/break/end", {}).then(poll);
    renderedIv = "break-timer";
    return;
  }
  if (!iv) {
    if (renderedIv !== null && renderedIv !== "feedback") { $("overlay").classList.add("hidden"); renderedIv = null; }
    return;
  }
  const key = iv.id + (iv.ready ? "r" : "p");
  if (renderedIv === key || renderedIv === "feedback") return;
  renderedIv = key;
  $("overlay").classList.remove("hidden");
  const card = $("iv-card");
  if (!iv.ready) { card.innerHTML = `<div class="kind">Preparing…</div>`; return; }
  const c = iv.content || {};
  const respond = (payload) => api(`/api/intervention/${iv.id}/respond`, payload);
  if (iv.type === "quiz") {
    card.innerHTML = `<div class="kind">Retrieval question</div><p class="q">${esc(c.question)}</p>
      <textarea id="iv-answer" rows="4" placeholder="Answer from memory"></textarea>
      <div class="actions"><button class="primary" id="iv-submit">Submit</button></div><div id="iv-fb"></div>`;
    $("iv-submit").onclick = async () => {
      $("iv-submit").disabled = true;
      renderedIv = "feedback";
      let r;
      try { r = await respond({ answer: $("iv-answer").value }); }
      catch (e) {
        // card closed (timed out / already answered) or a network error: never leave the screen stuck
        $("iv-fb").innerHTML = `<div class="feedback">${esc(e.message)}</div>
          <div class="actions"><button id="iv-close">Back to reading</button></div>`;
        $("iv-close").onclick = () => { renderedIv = null; $("overlay").classList.add("hidden"); };
        return;
      }
      $("iv-fb").innerHTML = `<div class="feedback">${r.correct ? "Correct." : esc(r.feedback || "Not quite.")}
        <br><span class="muted">Model answer: ${esc(r.answer_key)}</span></div>
        <div class="actions"><button id="iv-close">Back to reading</button></div>`;
      $("iv-close").onclick = () => { renderedIv = null; $("overlay").classList.add("hidden"); };
    };
  } else if (iv.type === "flashcard") {
    card.innerHTML = `<div class="kind">Flashcard</div><p class="q">${esc(c.front)}</p>
      <div class="actions"><button class="primary" id="iv-reveal">Reveal answer</button></div><div id="iv-back"></div>`;
    $("iv-reveal").onclick = () => {
      $("iv-reveal").disabled = true;
      $("iv-back").innerHTML = `<div class="feedback">${esc(c.back)}</div>
        <div class="actions"><button class="primary" id="iv-got">I got it</button><button id="iv-miss">I missed it</button></div>`;
      $("iv-got").onclick = () => respond({ rating: "got_it" }).then(poll);
      $("iv-miss").onclick = () => respond({ rating: "missed" }).then(poll);
    };
  } else if (iv.type === "explanation") {
    card.innerHTML = `<div class="kind">Another way to put it</div><p>${esc(c.explanation)}</p>
      <div class="actions"><button class="primary" id="iv-ok">Got it</button></div>`;
    $("iv-ok").onclick = () => respond({}).then(poll);
  } else if (iv.type === "break") {
    card.innerHTML = `<div class="kind">Pause</div><p class="q">${esc(c.resumption_anchor)}</p><p>${esc(c.rest_instruction)}</p>
      <div class="actions"><button class="primary" id="iv-take">Take a ${Math.round((c.suggested_seconds || 180) / 60)}-minute pause</button><button id="iv-skip">Keep reading</button></div>`;
    $("iv-take").onclick = () => respond({ accepted: true }).then(poll);
    $("iv-skip").onclick = () => respond({ accepted: false }).then(poll);
  }
}

// ------------------------------------------------------------------ end of a part: TLX -> quiz -> next part / report
const TLX = [["mental", "Mental demand"], ["physical", "Physical demand"], ["temporal", "Temporal demand"],
  ["performance", "Performance"], ["effort", "Effort"], ["frustration", "Frustration"]];
let finishing = false;
async function finishReading(ask) {
  if (finishing || (ask && !confirm("Finish reading and go to the questions?"))) return;
  finishing = true;
  clearInterval(pollTimer);
  ended = true;
  await api("/api/session/end", {});
  setStatus("finished"); clearInterval(clockTimer);
  $("overlay").classList.add("hidden");
  $("tlx-scales").innerHTML = TLX.map(([k, l]) => `<div class="tlx-row"><span>${l}</span>
    <input type="range" min="0" max="100" step="5" value="50" id="tlx-${k}" oninput="this.nextElementSibling.textContent=this.value"><span>50</span></div>`).join("");
  showEnd("end-tlx");
  show("end");
  $("learner").scrollTop = 0;
  finishing = false;
}
$("btn-end").onclick = () => (session && session.mode === "validation" ? endValidation(true) : finishReading(true));
$("btn-finish").onclick = () => finishReading(false);            // nothing left to read: no confirm
$("btn-tlx").onclick = async () => {
  const scores = Object.fromEntries(TLX.map(([k]) => [k, Number($("tlx-" + k).value)]));
  $("btn-tlx").disabled = true;
  let q;
  try {
    // a retry after the TLX was saved (e.g. the quiz request failed) gets 409: already saved, carry on
    await api("/api/tlx", scores).catch((e) => { if (!/already been submitted/.test(e.message)) throw e; });
    q = await api("/api/quiz/immediate");
  }
  catch (e) { alert("Could not save: " + e.message); return; }
  finally { $("btn-tlx").disabled = false; }
  $("quiz-title").textContent = `Questions on "${q.title}"`;
  $("quiz-items").innerHTML = q.items.map((it) => `<div class="quiz-item"><p>${it.id + 1}. ${esc(it.question)}</p>
    <textarea rows="3" data-q="${it.id}"></textarea></div>`).join("");
  showEnd("end-quiz");
  $("learner").scrollTop = 0;
};
$("btn-quiz").onclick = async () => {
  const answers = {};
  document.querySelectorAll("#quiz-items textarea").forEach((t) => (answers[t.dataset.q] = t.value));
  $("btn-quiz").disabled = true;
  let r;
  try { r = await api("/api/quiz/immediate", { answers }); }
  catch (e) { alert("Could not submit the quiz: " + e.message); return; }
  finally { $("btn-quiz").disabled = false; }
  if (r.mode !== "study") return showReport();
  const v = r.visit;
  const done = v.parts.filter((p) => p.done).length;
  $("next-title").textContent = v.next ? `Part ${done} of 3 complete` : "Visit complete - thank you";
  $("next-body").innerHTML = planHtml(v, false) + (v.next
    ? `<p>Take a short rest. When the researcher is ready, start part ${v.next.part}.</p>
       <button class="primary" id="btn-next">Start part ${v.next.part}</button>`
    : `<p>Please come back in about 48 hours for a short final quiz.</p><button class="btn-home">Back to setup</button>`);
  if (v.next) $("btn-next").onclick = startSession;
  bindHome();
  showEnd("end-next");
};
async function showReport() {
  const r = await api("/api/report");
  const t = r.time_in_state_s, st = r.stability;
  const colors = { OPTIMAL: "var(--optimal)", OVERLOAD: "var(--overload)", DISENGAGED: "var(--disengaged)", BREAK: "var(--break)", UNKNOWN: "#9aa0a6", NOT_OPTIMAL: "#7b3fa0" };
  $("report").innerHTML = `
    <div class="report-grid">${Object.entries(t).filter(([k, v]) => v > 0 || k !== "DISENGAGED").map(([k, v]) => `<div>${k}<b>${Math.round(v / 6) / 10} min</b></div>`).join("")}</div>
    <p class="muted">State timeline</p>
    <div class="timeline">${r.timeline.map((e) => `<span style="background:${e.artifact ? "var(--line)" : colors[e.state]}"></span>`).join("")}</div>
    <div class="report-grid">
      <div>Clean epochs<b>${st.acceptance_rate == null ? "-" : Math.round(st.acceptance_rate * 100) + "%"}</b></div>
      <div>Transitions / min<b>${st.transitions_per_min ?? "-"}</b></div>
      <div>Indeterminate<b>${st.indeterminate_rate == null ? "-" : Math.round(st.indeterminate_rate * 100) + "%"}</b></div>
      <div>Median AI latency<b>${r.api_latency_ms.median ? Math.round(r.api_latency_ms.median) + " ms" : "-"}</b></div>
      <div>Dropouts<b>${r.dropouts ? `${r.dropouts.count} (${r.dropouts.total_s} s, longest ${r.dropouts.longest_s} s)` : "-"}</b></div>
    </div>
    <h3>Interventions</h3>
    <table><tr><th>Type</th><th>Trigger</th><th>Concept</th><th>Source</th><th>Result</th></tr>
    ${r.interventions.map((i) => `<tr><td>${i.type}</td><td>${i.trigger ?? "-"} (${i.kind})</td><td>${esc(i.concept)}</td><td>${i.source}</td>
      <td>${i.result}</td></tr>`).join("") || "<tr><td colspan=5>None</td></tr>"}</table>
    <h3>Concepts to revisit</h3><p>${r.weak_concepts.map((w) => esc(w.label)).join(", ") || "None flagged."}</p>`;
  showEnd("end-report");
}

// ------------------------------------------------------------------ validation recording: known-state blocks
// Each block runs for session.validation_block_s. Its start/end times and task performance go to
// /api/validation/block; python -m eeg_learning.validate later labels the EEG epochs by these times.
const VAL_INFO = {
  eyes_open: ["Eyes open, relaxed", "Sit comfortably with your eyes open and look at the cross in the middle of the screen. Blink normally. A tone will sound when the block is over."],
  rest_eyes_closed: ["Eyes closed, relaxed", "Sit comfortably, close your eyes and relax. Do not fall asleep. A tone will sound when the block is over."],
  easy_reading: ["Easy reading", "Read the short story at a comfortable pace. If you finish, start again from the top."],
  two_back: ["2-back memory task", "Letters appear one at a time. Press SPACE (or the button) when the letter is the same as the one TWO letters back. Otherwise do nothing. Try to be accurate."],
  frequent_blinking: ["Frequent blinking", "Look at the cross and blink on purpose, about once every second, for the whole block. Keep your head still. A tone will sound when the block is over."],
  fidgeting: ["Light movement", "Look at the cross and move lightly the whole time: shift in your seat, move your shoulders, tap your feet, now and then turn your head a little. No big movements, and do not touch the headset. A tone will sound when the block is over."],
  vigilance: ["Watching task", "Digits appear one at a time. Press SPACE (or the button) only when you see a 7. It will be rare - just keep watching."],
};
let val = null;   // {i, timer, task}
function beep() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)(), o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = 660; o.connect(g); g.connect(ctx.destination); g.gain.value = 0.2;
    o.start(); o.stop(ctx.currentTime + 0.6);
  } catch { /* no audio: the screen still changes */ }
}
function startValidation() {
  val = { i: 0, timer: null, task: null };
  blockIntro();
}
function blockIntro() {
  const blocks = session.validation_blocks, b = blocks[val.i];
  $("val-progress").textContent = `Block ${val.i + 1} of ${blocks.length} · ${Math.round(session.validation_block_s / 60)} min`;
  $("val-title").textContent = VAL_INFO[b][0];
  $("val-body").innerHTML = `<p class="big">${esc(VAL_INFO[b][1])}</p>
    <div class="actions"><button class="primary" id="val-go">Start block</button></div>`;
  $("val-go").onclick = () => runBlock(b);
}
async function runBlock(b) {
  try { await api("/api/validation/block", { position: val.i, block: b, action: "start" }); }
  catch (e) { $("val-body").insertAdjacentHTML("beforeend", `<p class="error">${esc(e.message)}</p>`); return; }
  const ends = Date.now() + session.validation_block_s * 1000;
  const left = () => Math.max(0, Math.ceil((ends - Date.now()) / 1000));
  const clock = `<p class="muted" id="val-clock"></p>`;
  if (b === "eyes_open" || b === "frequent_blinking" || b === "fidgeting") {
    $("val-body").innerHTML = `<p class="stim">+</p>${clock}`;
  } else if (b === "rest_eyes_closed") {
    $("val-body").innerHTML = `<p class="big">Close your eyes now and relax.</p>${clock}`;
  } else if (b === "easy_reading") {
    const t = (await api("/api/validation/passage").catch(() => ({ text: "" }))).text;
    $("val-body").innerHTML = `${clock}<article class="reading">${paras(t)}</article>`;
  } else {
    val.task = stimulusTask(b);
    $("val-body").innerHTML = `${clock}<div class="stim" id="val-stim"></div>
      <div class="actions"><button class="primary" id="val-press">Press (SPACE)</button></div>`;
    $("val-press").onclick = () => val.task && val.task.press();
    val.task.next();
  }
  val.timer = setInterval(() => {
    const c = $("val-clock");
    if (c) c.textContent = `${Math.floor(left() / 60)}:${String(left() % 60).padStart(2, "0")} left`;
    if (left() === 0) endBlock(b);
  }, 250);
}
// letters (2-back, ~30 % targets, 2.5 s each) or digits (vigilance, ~10 % sevens, 2 s each)
function stimulusTask(kind) {
  const nback = kind === "two_back", period = nback ? 2500 : 2000, shown = nback ? 1500 : 800;
  const letters = "BCDFGHJKLMNPQRSTVWXZ".split(""), seq = [];
  const p = { hits: 0, misses: 0, false_alarms: 0, correct_rejections: 0, rts: [] };
  let target = false, pressed = false, onset = 0, timer = null, hide = null;
  const score = () => {
    if (!seq.length) return;
    if (target) pressed ? p.hits++ : p.misses++;
    else pressed ? p.false_alarms++ : p.correct_rejections++;
  };
  const next = () => {
    score();
    let s;
    if (nback) {
      target = seq.length >= 2 && Math.random() < 0.3;
      s = target ? seq[seq.length - 2] : letters.filter((l) => seq.length < 2 || l !== seq[seq.length - 2])[Math.floor(Math.random() * 19)];
    } else {
      target = seq.length > 0 && Math.random() < 0.1;
      s = target ? "7" : String([0, 1, 2, 3, 4, 5, 6, 8, 9][Math.floor(Math.random() * 9)]);
    }
    seq.push(s); pressed = false; onset = performance.now();
    const el = $("val-stim"); if (el) el.textContent = s;
    clearTimeout(hide); hide = setTimeout(() => { const e = $("val-stim"); if (e) e.textContent = "+"; }, shown);
    timer = setTimeout(next, period);
  };
  return {
    next,
    press() {
      if (pressed || !seq.length) return;
      pressed = true;
      if (target) p.rts.push(performance.now() - onset);
      const el = $("val-stim"); if (el) { el.classList.add("pressed"); setTimeout(() => el.classList.remove("pressed"), 150); }
    },
    stop() {
      clearTimeout(timer); clearTimeout(hide); score();
      const n = p.hits + p.misses, f = p.false_alarms + p.correct_rejections;
      return { task: kind, stimuli: seq.length, hits: p.hits, misses: p.misses, false_alarms: p.false_alarms,
        correct_rejections: p.correct_rejections, hit_rate: n ? +(p.hits / n).toFixed(3) : null,
        false_alarm_rate: f ? +(p.false_alarms / f).toFixed(3) : null,
        mean_rt_ms: p.rts.length ? Math.round(p.rts.reduce((a, b) => a + b, 0) / p.rts.length) : null };
    },
  };
}
document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && val && val.task) { e.preventDefault(); val.task.press(); }
});
async function endBlock(b) {
  clearInterval(val.timer);
  const perf = val.task ? val.task.stop() : { task: b };
  val.task = null;
  beep();
  const r = await api("/api/validation/block", { position: val.i, block: b, action: "end", performance: perf }).catch(() => ({}));
  let note = "Well done. Open your eyes, relax for a moment.";
  if (r.saved === false) {               // short blocks: a dropout hit this block - do it again at the end
    session.validation_blocks.push(b);
    note = `The signal dropped during this block (${esc(r.reason || "")}), so it will be repeated at the end.`;
  }
  val.i++;
  if (val.i < session.validation_blocks.length) {
    $("val-title").textContent = "Block done";
    $("val-body").innerHTML = `<p class="big">${note}</p>
      <div class="actions"><button class="primary" id="val-next">Next block</button></div>`;
    $("val-next").onclick = blockIntro;
  } else endValidation(false);
}
async function endValidation(ask) {
  if (ask && !confirm("Stop the validation recording now?")) return;
  if (val) { clearInterval(val.timer); if (val.task) val.task.stop(); }
  clearInterval(pollTimer);
  ended = true;
  await api("/api/session/end", {}).catch(() => {});
  setStatus("finished"); clearInterval(clockTimer);
  $("overlay").classList.add("hidden");
  $("next-title").textContent = "Validation recording complete";
  $("next-body").innerHTML = `<p>Thank you. Recorded ${val ? val.i : 0} of ${session.validation_blocks.length} blocks.</p>
    <p class="muted">Researcher: after all volunteers, run <code>python -m eeg_learning.validate</code>.</p>
    <button class="btn-home">Back to setup</button>`;
  val = null;
  bindHome();
  showEnd("end-next");
  show("end");
}

function bindHome() {
  document.querySelectorAll(".btn-home").forEach((b) => (b.onclick = () => location.reload()));
}
bindHome();
setMode("study");
$("source").onchange();
loadOptions().catch((e) => ($("setup-error").textContent = "Server not reachable: " + e.message));
