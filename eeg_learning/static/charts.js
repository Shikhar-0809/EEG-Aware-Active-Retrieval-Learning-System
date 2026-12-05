// Shared canvas charts for the researcher views (/dashboard and the panel of the main page).
// Plain canvas, no library. Each draw function paints the canvas with the fixed id it names.
const Charts = (() => {
  const COLORS = { UNKNOWN: "#9aa0a6", OPTIMAL: "#1f8a4c", OVERLOAD: "#c2372f", DISENGAGED: "#c27a12", NOT_OPTIMAL: "#7b3fa0", BREAK: "#2f5bd3" };
  const TRIG = { state: "E", lapse: "L", behaviour: "B", timer: "T", random: "R" };
  const LAPSE = { eyes_closed: "#2f5bd3", movement: "#1f8a4c", blink_rate: "#c27a12", signal_lost: "#9aa0a6" };
  const CUE_LINES = [["eyes_closed_index", "#2f5bd3", 1, "eyes-closed index"], ["blink_rate", "#c27a12", 0.1, "blink rate"],
                     ["esense_attention", "#7b3fa0", 0.04, "eSense attention"], ["esense_meditation", "#1f8a4c", 0.04, "eSense meditation"]];
  const css = (v) => getComputedStyle(document.body).getPropertyValue(v).trim();

  function setup(id) {
    const c = document.getElementById(id), r = window.devicePixelRatio || 1, w = c.clientWidth, h = c.height;
    if (c.width !== w * r) { c.width = w * r; c.style.height = h + "px"; c.dataset.h = h; }
    const ctx = c.getContext("2d");
    ctx.setTransform(r, 0, 0, r, 0, 0);
    const H = +c.dataset.h || h;
    ctx.clearRect(0, 0, w, H);
    ctx.font = "11px system-ui"; ctx.fillStyle = css("--muted"); ctx.strokeStyle = css("--line");
    return { ctx, w, h: H };
  }
  function line(ctx, xs, ys, color, dash = []) {
    ctx.beginPath(); ctx.setLineDash(dash); ctx.strokeStyle = color; ctx.lineWidth = 1.3;
    let started = false;
    xs.forEach((x, i) => { if (ys[i] == null || !isFinite(ys[i])) { started = false; return; }
      started ? ctx.lineTo(x, ys[i]) : ctx.moveTo(x, ys[i]); started = true; });
    ctx.stroke(); ctx.setLineDash([]);
  }
  const PAD = 40;
  function axisX(t0, t1, w) { return (t) => PAD + (t - t0) / Math.max(t1 - t0, 1) * (w - PAD - 8); }

  function drawRaw(raw) {
    const { ctx, w, h } = setup("c-raw");
    if (!raw || !raw.uv.length) { ctx.fillText("Raw signal is shown for the live session only.", PAD, h / 2); return; }
    const v = raw.uv, lim = Math.max(50, ...v.map(Math.abs));
    const x = (i) => PAD + i / (v.length - 1) * (w - PAD - 8), y = (u) => h / 2 - u / lim * (h / 2 - 8);
    ctx.fillText(`±${Math.round(lim)} µV`, 2, 12);
    line(ctx, v.map((_, i) => x(i)), v.map(y), css("--accent"));
  }
  function drawBands(ep, t0, t1) {
    const { ctx, w, h } = setup("c-bands");
    const vals = ep.flatMap((e) => [e.theta, e.alpha, e.beta]).filter((v) => v > 0);
    if (!vals.length) return;
    const lo = Math.log10(Math.min(...vals)), hi = Math.log10(Math.max(...vals)), X = axisX(t0, t1, w);
    const y = (v) => v > 0 ? h - 14 - (Math.log10(v) - lo) / Math.max(hi - lo, 1e-6) * (h - 24) : null;
    for (const [k, c] of [["theta", "#2f5bd3"], ["alpha", "#1f8a4c"], ["beta", "#c27a12"]])
      line(ctx, ep.map((e) => X(e.t)), ep.map((e) => (e.artifact ? null : y(e[k]))), c);
    ctx.fillText(`${Math.round(t0)} s`, PAD, h - 2); ctx.fillText(`${Math.round(t1)} s`, w - 40, h - 2);
  }
  function drawTar(ep, th, cards, t0, t1) {
    const { ctx, w, h } = setup("c-tar");
    const clean = ep.filter((e) => !e.artifact);
    const top = Math.max(1, ...clean.map((e) => e.tar), th.overload_tar || 0) * 1.1, X = axisX(t0, t1, w);
    const y = (v) => h - 14 - v / top * (h - 24);
    for (let g = 0, step = top > 8 ? Math.ceil(top / 4) : top > 4 ? 1 : 0.5; g <= top; g += step) { ctx.fillText(g.toFixed(1), 4, y(g) + 4); }
    line(ctx, ep.map((e) => X(e.t)), ep.map((e) => (e.artifact ? null : y(e.tar))), css("--text"));
    if (th.overload_tar != null) { line(ctx, [PAD, w - 8], [y(th.overload_tar), y(th.overload_tar)], COLORS.OVERLOAD, [5, 4]); ctx.fillStyle = COLORS.OVERLOAD; ctx.fillText("OVERLOAD", w - 70, y(th.overload_tar) - 3); }
    if (th.optimal_tar != null) { line(ctx, [PAD, w - 8], [y(th.optimal_tar), y(th.optimal_tar)], COLORS.OPTIMAL, [2, 3]); ctx.fillStyle = COLORS.OPTIMAL; ctx.fillText("OPTIMAL limit", w - 85, y(th.optimal_tar) + 12); }
    ctx.strokeStyle = css("--muted");
    for (const c of cards) if (c.t != null && c.t <= t1) { ctx.beginPath(); ctx.setLineDash([1, 3]); ctx.moveTo(X(c.t), 4); ctx.lineTo(X(c.t), h - 14); ctx.stroke(); ctx.setLineDash([]); }
  }
  function drawCues(ep, t0, t1) {
    const { ctx, w, h } = setup("c-cues");
    const X = axisX(t0, t1, w), hop = ep.length > 1 ? ep[1].t - ep[0].t : 2, top = 12, y0 = h - 14;
    for (const e of ep) if (e.lapse) { ctx.fillStyle = LAPSE[e.lapse] || "#ccc"; ctx.fillRect(X(e.t - hop), 0, Math.max(1, X(e.t) - X(e.t - hop)), 8); }
    const y = (v) => (v == null || !isFinite(v) ? null : Math.max(top, Math.min(y0, y0 - (v + 2) / 6 * (y0 - top))));   // -2..4 scale
    ctx.fillStyle = css("--muted"); ctx.fillText("0", 4, y(0) + 4); ctx.fillText("+2", 4, y(2) + 4);
    line(ctx, [PAD, w - 8], [y(0), y(0)], css("--line"), [2, 3]);
    for (const [k, c, s] of CUE_LINES) line(ctx, ep.map((e) => X(e.t)), ep.map((e) => (e[k] == null ? null : y(e[k] * s))), c);
  }
  function drawStates(ep, cards, drops, t0, t1) {
    const { ctx, w, h } = setup("c-state");
    const X = axisX(t0, t1, w), hop = ep.length > 1 ? ep[1].t - ep[0].t : 2, top = 18, bh = h - top - 14;
    for (const e of ep) {
      ctx.fillStyle = e.artifact ? css("--line") : COLORS[e.state] || "#ccc";
      ctx.fillRect(X(e.t - hop), top, Math.max(1, X(e.t) - X(e.t - hop)), bh);
      if (e.on_screen) { ctx.fillStyle = "rgba(255,255,255,.45)"; ctx.fillRect(X(e.t - hop), top + bh / 2, Math.max(1, X(e.t) - X(e.t - hop)), bh / 2); }
    }
    ctx.fillStyle = css("--danger");
    for (const d of drops) if (d.t != null && d.t <= t1) ctx.fillRect(X(d.t), top + bh, Math.max(2, X(d.t + d.seconds) - X(d.t)), 4);
    ctx.fillStyle = css("--text");
    for (const c of cards) if (c.t != null && c.t <= t1) {
      ctx.fillText("▼" + (TRIG[c.trigger] || "?") + " " + c.type[0].toUpperCase(), X(c.t) - 4, 12);
    }
  }
  function legends() {
    const $ = (id) => document.getElementById(id);
    $("cue-legend").innerHTML = Object.entries(LAPSE).map(([k, c]) => `<span><i style="background:${c}"></i>lapse: ${k}</span>`).join("")
      + CUE_LINES.map(([, c, , n]) => `<span><i style="background:${c};height:.2rem"></i>${n}</span>`).join("");
    $("state-legend").innerHTML = Object.entries(COLORS).map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join("");
  }
  return { COLORS, TRIG, LAPSE, CUE_LINES, css, drawRaw, drawBands, drawTar, drawCues, drawStates, legends };
})();
