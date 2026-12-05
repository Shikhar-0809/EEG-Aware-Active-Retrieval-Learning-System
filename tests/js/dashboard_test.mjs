// Smoke test for eeg_learning/static/dashboard.html: its script draws live and replay data
// on a fake canvas without throwing.   node tests/js/dashboard_test.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import assert from "node:assert/strict";

const html = readFileSync(fileURLToPath(new URL("../../eeg_learning/static/dashboard.html", import.meta.url)), "utf8");
const src = html.slice(html.lastIndexOf("<script>") + 8, html.lastIndexOf("</script>"));
const charts = readFileSync(fileURLToPath(new URL("../../eeg_learning/static/charts.js", import.meta.url)), "utf8");
const drawn = { lines: 0, rects: 0, text: [] };
const ctx = new Proxy({}, { get: (_, k) => k === "fillText" ? (t) => drawn.text.push(String(t))
  : k === "lineTo" ? () => drawn.lines++ : k === "fillRect" ? () => drawn.rects++ : () => {}, set: () => true });
const els = {};
const el = (id) => (els[id] ??= { id, innerHTML: "", textContent: "", value: "", height: 120, width: 0, clientWidth: 600,
  dataset: {}, style: {}, getContext: () => ctx, addEventListener() {} });
const epochs = Array.from({ length: 40 }, (_, i) => ({ t: 4 + 2 * i, theta: 5 + i % 3, alpha: 3, beta: 1.5, tar: 1 + (i % 7) / 5,
  state: i < 10 ? "UNKNOWN" : i < 30 ? "OPTIMAL" : "OVERLOAD", artifact: i === 12, on_screen: i > 33,
  lapse: i >= 20 && i < 26 ? "eyes_closed" : null, eyes_closed_index: (i % 5) / 2, blink_rate: 12,
  esense_attention: i > 30 ? 55 : null, esense_meditation: i > 30 ? 40 : null }));
const data = { session_id: 3, participant: "DEMO-x", mode: "demo", condition: "adaptive", live: true, epochs,
  thresholds: { overload_tar: 1.8, optimal_tar: 1.2 }, raw: { fs: 128, uv: Array.from({ length: 512 }, (_, i) => Math.sin(i / 5) * 30) },
  interventions: [{ t: 66, type: "explanation", trigger: "state", source: "eeg_state", detail: null, state: "OVERLOAD", status: "answered" },
                  { t: 70, type: "break", trigger: "lapse", source: "eeg_lapse", detail: "eyes_closed", state: "OPTIMAL", status: "answered" }],
  dropouts: [{ t: 40, seconds: 2 }] };
const fetch = async (url) => ({ ok: true, status: 200, json: async () => url.startsWith("/api/monitor")
  ? { live: { active: true, session_id: 3 }, sessions: [{ session_id: 3, pseudonym: "DEMO-x", notes: "demo", condition: "adaptive" }] } : data });
const intervals = [];
const context = { document: { getElementById: el, body: {} }, window: { devicePixelRatio: 1, addEventListener() {} },
  getComputedStyle: () => ({ getPropertyValue: () => "#333" }), sessionStorage: { getItem: () => "123456", setItem() {} },
  prompt: () => null, fetch, setInterval: (f) => (intervals.push(f), intervals.length), clearInterval() {}, console };
vm.createContext(context);
vm.runInContext(charts, context);                                      // shared drawing code, loaded first
vm.runInContext(src, context);
await new Promise((r) => setTimeout(r, 20));
assert.ok(drawn.lines > 100, "live: lines drawn");
assert.ok(drawn.rects >= 40, "live: one state block per epoch");
assert.ok(drawn.text.some((t) => t.startsWith("▼E")), "card marker drawn");
assert.ok(drawn.text.some((t) => t.startsWith("▼L")), "lapse card marker drawn");
assert.match(el("summary").textContent, /state OVERLOAD .* eSense 55\/40 .* cards: 1 explanation, 1 break \(by trigger: 1 eeg_state, 1 eeg_lapse:eyes_closed\) .* dropouts: 1/);
await el("btn-replay").onclick();
intervals[intervals.length - 1]();                                     // one replay step
assert.match(el("summary").textContent, /replay at \d+ s/);
assert.equal(el("raw-note").textContent, "not stored for past sessions");
console.log("dashboard ok");
