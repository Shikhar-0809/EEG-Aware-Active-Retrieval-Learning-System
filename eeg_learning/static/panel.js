// Researcher panel of the main page (right column). Uses $, esc, api and researcherPin from app.js
// and the drawing code in charts.js. Data: /api/monitor (live status as the researcher sees it)
// and /api/dashboard (epochs, cues, cards, dropouts), both behind the researcher PIN.
//  - Locked until the PIN is entered; the PIN stays in memory for this page load only.
//  - "Collapse" narrows the panel; "Learner only" (or Ctrl+Shift+L) hides it completely and
//    forgets the PIN, so a participant-facing screen cannot reopen it without the PIN.
const Panel = (() => {
  let collapsed = false;
  const learnerOnly = () => $("learner-only").checked;
  const unlocked = () => researcherPin !== null;

  function showLock(msg = "") {
    $("rp-lock").classList.toggle("hidden", unlocked());
    $("rp-body").classList.toggle("hidden", !unlocked());
    $("rp-error").textContent = msg;
  }
  async function unlock() {
    const pin = $("rp-pin").value;
    if (!pin) return showLock("Enter the PIN.");
    const res = await fetch("/api/monitor", { headers: { "X-Researcher-PIN": pin } });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      return showLock(res.status === 403 ? "Wrong PIN." : data.error || res.statusText);
    }
    researcherPin = pin;
    $("rp-pin").value = "";
    showLock();
    if (typeof showCondition === "function") showCondition();
    render(await res.json(), null);
    refresh();
  }

  async function refresh() {
    if (!unlocked() || learnerOnly() || collapsed) return;
    let mon, dash = null;
    try { mon = await api("/api/monitor", undefined, true); }
    catch (e) { if (/PIN/.test(e.message)) { researcherPin = null; showLock("PIN no longer accepted."); } return; }
    if (mon.live && mon.live.session_id) {
      try { dash = await api(`/api/dashboard?session_id=${mon.live.session_id}`, undefined, true); } catch { dash = null; }
    }
    render(mon, dash);
  }

  const mmss = (t) => t == null ? "-" : `${Math.floor(t / 60)}:${String(Math.round(t % 60)).padStart(2, "0")}`;
  function render(mon, dash) {
    const L = mon && mon.live;
    if (!L) { $("rp-live").innerHTML = `<p class="muted">No session running.</p>`; return; }
    const sys = L.system || {}, sig = L.signal || {};
    const row = (k, v) => `<dt>${k}</dt><dd>${v ?? "-"}</dd>`;
    $("rp-live").innerHTML = `<dl class="kv">
      ${row("Session", `#${L.session_id} · ${esc(L.participant)} · ${esc(L.mode)}${L.active ? "" : " (ended)"}`)}
      ${row("Condition", esc(L.condition))}
      ${row("System", esc(sys.state) + (sys.detail ? ` <span class="muted">${esc(sys.detail)}</span>` : ""))}
      ${row("Cognitive state", esc(L.cognitive_state))}
      ${row("Reading / section", `${esc(L.material_id)} · ${esc(L.section)}`)}
      ${row("Reading time left", L.reading_remaining_s == null ? "-" : mmss(L.reading_remaining_s))}
      ${row("Samples / s", sig.samples_per_s)}
      ${row("Clean epochs (30 s)", sig.recent_acceptance == null ? "-" : Math.round(sig.recent_acceptance * 100) + " %")}
      ${row("Contact (0 best)", sys.signal_quality)}
      ${row("Cards / cap", L.cards ? `${L.cards.shown} of ${L.cards.cap}` : "-")}
      ${row("On screen", L.intervention ? `${esc(L.intervention.type)}${L.intervention.ready ? "" : " (preparing)"}` : "none")}
    </dl>`;
    $("event-log").innerHTML = (L.events || []).slice().reverse()
      .map((e) => `<div>${new Date(e.t * 1000).toLocaleTimeString()} ${esc(e.msg)}</div>`).join("");
    if (!dash) return;
    const ep = dash.epochs, cards = dash.interventions, drops = dash.dropouts;
    const t1 = Math.max(ep.length ? ep[ep.length - 1].t : 0, (ep.length ? ep[0].t : 0) + 10), t0 = ep.length ? ep[0].t - 2 : 0;
    if ($("c-raw").clientWidth > 0) {                // nothing to draw into while the panel is hidden
      Charts.drawRaw(dash.live ? dash.raw : null);
      Charts.drawBands(ep, t0, t1);
      Charts.drawTar(ep, dash.thresholds || {}, cards, t0, t1);
      Charts.drawCues(ep, t0, t1);
      Charts.drawStates(ep, cards, drops, t0, t1);
    }
    $("rp-cards").innerHTML = cards.map((c) => `<tr><td>${mmss(c.t)}</td><td>${esc(c.type)}</td>
      <td>${esc(c.source)}${c.detail ? ":" + esc(c.detail) : ""}</td><td>${esc(c.response)}</td></tr>`).join("")
      || `<tr><td colspan="4" class="muted">None yet.</td></tr>`;
    const total = drops.reduce((a, d) => a + d.seconds, 0), longest = drops.reduce((a, d) => Math.max(a, d.seconds), 0);
    const breaks = cards.filter((c) => c.type === "break");
    $("rp-drops").textContent = `Dropouts: ${drops.length}` + (drops.length ? ` (${total.toFixed(1)} s in total, longest ${longest.toFixed(1)} s)` : "")
      + ` · Break cards: ${breaks.length}, taken ${breaks.filter((c) => c.response === "accepted").length}`
      + (sys.state === "PAUSED" ? ` · paused now (${esc(sys.phase || "")})` : "");
  }

  function setLearnerOnly(on) {
    $("learner-only").checked = on;
    document.body.classList.toggle("learner-only", on);
    if (on) { researcherPin = null; showLock(); }             // the participant cannot reopen it without the PIN
    if (typeof showCondition === "function") showCondition();
  }
  function toggleCollapse() {
    collapsed = !collapsed;
    $("workspace").classList.toggle("collapsed", collapsed);
    $("rp-collapse").textContent = collapsed ? "Expand" : "Collapse";
    if (!collapsed) refresh();
  }

  $("rp-unlock").onclick = unlock;
  $("rp-pin").onkeydown = (e) => { if (e.key === "Enter") unlock(); };
  $("rp-collapse").onclick = toggleCollapse;
  $("learner-only").onchange = () => setLearnerOnly($("learner-only").checked);
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.shiftKey && (e.key === "L" || e.key === "l")) { e.preventDefault(); setLearnerOnly(!learnerOnly()); }
  });
  Charts.legends();
  showLock();
  setInterval(refresh, 2000);                    // does nothing until unlocked (explicit Unlock only)
  return { unlocked, refresh, render, setLearnerOnly, toggleCollapse };
})();
