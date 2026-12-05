// Tests for the researcher panel of the main page (eeg_learning/static/panel.js): PIN unlock,
// memory-only PIN, "Learner only" toggle and its keyboard shortcut, collapse, and the card log.
//   node tests/js/panel_test.mjs      (also run by tests/test_js.py when node is installed)
// charts.js, app.js and panel.js run in one vm context (as the page loads them) with a fake DOM.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import assert from "node:assert/strict";

const read = (f) => readFileSync(fileURLToPath(new URL(`../../eeg_learning/static/${f}`, import.meta.url)), "utf8");
const SOURCES = ["charts.js", "app.js", "panel.js"].map(read);
const PIN = "246810";

function load(routes = {}) {
  const els = {}, keys = [], calls = [], stored = [];
  const classList = () => ({ _s: new Set(), toggle(c, on) { (on ?? !this._s.has(c)) ? this._s.add(c) : this._s.delete(c); },
    add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); }, contains(c) { return this._s.has(c); } });
  const ctx2d = new Proxy({}, { get: () => () => {}, set: () => true });
  const el = (id) => (els[id] ??= { id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false, title: "",
    dataset: {}, style: {}, height: 100, width: 0, clientWidth: 300, scrollTop: 0, classList: classList(),
    getContext: () => ctx2d, addEventListener() {}, focus() {}, querySelectorAll: () => [] });
  // routes: "METHOD path" -> [status, body]; a function gets the request headers
  const fetch = async (path, opts = {}) => {
    const key = `${opts.method || "GET"} ${path.split("?")[0]}`, headers = opts.headers || {};
    calls.push({ key, pin: headers["X-Researcher-PIN"] });
    const r = routes[key] || [200, {}];
    const [status, body] = typeof r === "function" ? r(headers) : r;
    return { ok: status < 400, status, statusText: String(status), json: async () => body };
  };
  const spyStore = (name) => ({ getItem: () => null, setItem: (k) => stored.push(`${name}.${k}`), removeItem() {} });
  const ctx = {
    document: { getElementById: el, querySelectorAll: () => [], body: { classList: classList() },
      addEventListener: (type, fn) => { if (type === "keydown") keys.push(fn); } },
    fetch, alert() {}, confirm: () => true, prompt: () => null, getComputedStyle: () => ({ getPropertyValue: () => "#333" }),
    window: { scrollTo() {}, devicePixelRatio: 1 }, location: { reload() {} },
    setInterval: () => 0, clearInterval() {}, setTimeout: () => 0, clearTimeout() {},
    IntersectionObserver: class { observe() {} disconnect() {} },
    localStorage: spyStore("localStorage"), sessionStorage: spyStore("sessionStorage"), console,
  };
  vm.createContext(ctx);
  for (const src of SOURCES) vm.runInContext(src, ctx);
  const press = (key, mods = {}) => keys.forEach((f) => f({ key, ctrlKey: false, shiftKey: false, preventDefault() {}, ...mods }));
  return { el, calls, stored, ctx, press };
}
const settle = () => new Promise((r) => setImmediate(r));
const hidden = (t, id) => t.el(id).classList.contains("hidden");
const pinRoute = (body) => (h) => (h["X-Researcher-PIN"] === PIN ? [200, body] : [403, { error: "Researcher PIN required (X-Researcher-PIN header)" }]);

const LIVE = { live: { session_id: 4, participant: "DEMO-x", mode: "demo", active: true, condition: "adaptive",
  cognitive_state: "OPTIMAL", system: { state: "STREAMING" }, signal: { samples_per_s: 512, recent_acceptance: 0.9 },
  events: [{ t: 1, msg: "Card shown" }] }, sessions: [] };
const DASH = { live: true, epochs: [{ t: 4, theta: 3, alpha: 2, beta: 1, tar: 1.2, state: "OPTIMAL", artifact: false }],
  thresholds: { overload_tar: 1.8 }, raw: null, dropouts: [{ t: 10, seconds: 2.5 }, { t: 30, seconds: 1 }],
  interventions: [{ t: 66, type: "break", trigger: "lapse", source: "eeg_lapse", detail: "eyes_closed", response: "accepted" },
                  { t: 200, type: "quiz", trigger: "behaviour", source: "behaviour", detail: "fast_correct", response: "incorrect" }] };

const tests = {
  async "the panel starts locked and asks the server for nothing"() {
    const t = load();
    await settle();
    assert.equal(hidden(t, "rp-lock"), false);
    assert.equal(hidden(t, "rp-body"), true);
    assert.equal(t.calls.some((c) => c.key === "GET /api/monitor" || c.key === "GET /api/dashboard"), false);
  },
  async "a wrong PIN keeps it locked and is not kept"() {
    const t = load({ "GET /api/monitor": pinRoute(LIVE) });
    t.el("rp-pin").value = "000000";
    await t.el("rp-unlock").onclick(); await settle();
    assert.equal(t.el("rp-error").textContent, "Wrong PIN.");
    assert.equal(hidden(t, "rp-body"), true);
    assert.equal(vm.runInContext("Panel.unlocked()", t.ctx), false);
  },
  async "the right PIN unlocks once for the page, in memory only"() {
    const t = load({ "GET /api/monitor": pinRoute(LIVE), "GET /api/dashboard": pinRoute(DASH),
                     "GET /api/visit/P01": pinRoute({ participant: "P01", parts: [], next: null }) });
    t.el("rp-pin").value = PIN;
    await t.el("rp-unlock").onclick(); await settle();
    assert.equal(hidden(t, "rp-body"), false);
    assert.equal(hidden(t, "rp-lock"), true);
    assert.equal(t.el("rp-pin").value, "");                               // cleared from the field
    assert.match(t.el("rp-live").innerHTML, /adaptive/);
    t.el("participant").value = "P01";                                   // a setup request needs no second prompt
    await t.el("btn-check").onclick(); await settle();
    assert.equal(t.calls.filter((c) => c.key === "GET /api/visit/P01").at(-1).pin, PIN);
    assert.deepEqual(t.stored, []);                                       // never localStorage / sessionStorage
  },
  async "a PIN typed into a setup prompt is used once and never opens the panel"() {
    const t = load({ "GET /api/visit/P01": pinRoute({ participant: "P01", parts: [], next: null }) });
    t.ctx.prompt = () => PIN;
    t.el("participant").value = "P01";
    await t.el("btn-check").onclick(); await settle();
    const visits = t.calls.filter((c) => c.key === "GET /api/visit/P01");
    assert.deepEqual(visits.map((c) => c.pin), [undefined, PIN]);        // refused, then one retry with the PIN
    assert.equal(vm.runInContext("Panel.unlocked()", t.ctx), false);
    assert.equal(hidden(t, "rp-body"), true);
    await t.el("btn-check").onclick(); await settle();                   // asked again next time
    assert.equal(t.calls.filter((c) => c.key === "GET /api/visit/P01").at(-2).pin, undefined);
    assert.deepEqual(t.stored, []);
  },
  async "the card log shows trigger source, cause or rule, and the learner's response"() {
    const t = load({ "GET /api/monitor": pinRoute(LIVE), "GET /api/dashboard": pinRoute(DASH) });
    t.el("rp-pin").value = PIN;
    await t.el("rp-unlock").onclick(); await settle(); await settle();
    const log = t.el("rp-cards").innerHTML;
    assert.match(log, /1:06<\/td><td>break<\/td>\s*<td>eeg_lapse:eyes_closed<\/td><td>accepted/);
    assert.match(log, /behaviour:fast_correct<\/td><td>incorrect/);
    assert.match(t.el("rp-drops").textContent, /Dropouts: 2 \(3\.5 s in total, longest 2\.5 s\) · Break cards: 1, taken 1/);
  },
  async "Learner only hides the panel, forgets the PIN, and Ctrl+Shift+L toggles it"() {
    const t = load({ "GET /api/monitor": pinRoute(LIVE), "GET /api/dashboard": pinRoute(DASH) });
    t.el("rp-pin").value = PIN;
    await t.el("rp-unlock").onclick(); await settle();
    t.el("learner-only").checked = true;
    t.el("learner-only").onchange();
    assert.equal(t.ctx.document.body.classList.contains("learner-only"), true);
    assert.equal(vm.runInContext("Panel.unlocked()", t.ctx), false);                          // reopening needs the PIN again
    assert.equal(hidden(t, "rp-body"), true);
    t.press("L", { ctrlKey: true, shiftKey: true });
    assert.equal(t.ctx.document.body.classList.contains("learner-only"), false);
    assert.equal(t.el("learner-only").checked, false);
    t.press("l", { ctrlKey: true, shiftKey: true });
    assert.equal(t.ctx.document.body.classList.contains("learner-only"), true);
    t.press("L");                                                         // a plain key while typing does nothing
    assert.equal(t.ctx.document.body.classList.contains("learner-only"), true);
  },
  async "Collapse narrows the panel and Expand restores it"() {
    const t = load();
    t.el("rp-collapse").onclick();
    assert.equal(t.el("workspace").classList.contains("collapsed"), true);
    assert.equal(t.el("rp-collapse").textContent, "Expand");
    t.el("rp-collapse").onclick();
    assert.equal(t.el("workspace").classList.contains("collapsed"), false);
  },
  async "after the replay ends a Finish reading button leads to the workload form"() {
    const STATUS_DONE = { active: true, session_id: 7, system: { state: "IDLE", detail: "Recording finished (7.0 min replayed) - press Finish reading." },
      signal: { recent_acceptance: null, samples_per_s: null }, intervention: null };
    const t = load({ "POST /api/session/start": [200, { session_id: 7, mode: "demo", material: { title: "Hashing", sections: [] } }],
                     "GET /api/status": [200, STATUS_DONE], "POST /api/session/end": [200, { ok: true }] });
    t.el("tab-demo").onclick();
    await t.el("btn-start").onclick(); await settle(); await settle();
    assert.equal(t.el("tb-status").textContent, "finished");
    assert.match(t.el("status-msg").textContent, /Recording finished/);
    assert.equal(hidden(t, "btn-finish"), false);                        // the button the message asks for exists
    assert.equal(hidden(t, "btn-end"), false);
    assert.equal(t.el("btn-end").textContent, "Finish reading");
    await t.el("btn-finish").onclick(); await settle();
    assert.equal(t.calls.some((c) => c.key === "POST /api/session/end"), true);
    assert.equal(hidden(t, "end-tlx"), false);
    assert.equal(hidden(t, "btn-end"), true);                            // finished: nothing left to stop
  },
  async "the source list labels the headset, REAL recordings and SYNTHETIC files; Demo defaults to synthetic"() {
    const t = load({ "GET /api/options": [200, { conditions: ["adaptive"], materials: [{ id: "hashing", title: "Hashing" }],
      replays: [{ id: "synthetic_all_states", label: "SYNTHETIC demo: all four states", kind: "synthetic" },
                { id: "reading_task", label: "Real recording: reading task", kind: "real" }], default_port: "COM4" }] });
    await settle(); await settle();
    const html = t.el("source").innerHTML;
    assert.match(html, /value="socket">Headset via bridge/);
    assert.match(html, /value="replay:reading_task">REAL: reading task/);
    assert.match(html, /value="replay:synthetic_all_states">SYNTHETIC: all four states/);
    assert.equal(t.el("source").value, "socket");                         // study visit: the headset
    t.el("tab-demo").onclick();
    assert.equal(t.el("source").value, "replay:synthetic_all_states");
  },
};

let failed = 0;
for (const [name, fn] of Object.entries(tests)) {
  try { await fn(); console.log("ok   " + name); }
  catch (e) { failed++; console.log("FAIL " + name + "\n     " + e.message); }
}
console.log(`${Object.keys(tests).length - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
