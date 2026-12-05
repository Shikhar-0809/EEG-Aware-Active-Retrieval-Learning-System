// Minimal tests for eeg_learning/static/app.js: plain node, no build system, no packages.
//   node tests/js/app_test.mjs        (also run by tests/test_js.py when node is installed)
// app.js runs in a vm context with a fake DOM and a scripted fetch.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import assert from "node:assert/strict";

const SRC = readFileSync(fileURLToPath(new URL("../../eeg_learning/static/app.js", import.meta.url)), "utf8");

function load(routes) {
  const els = {}, alerts = [], calls = [];
  const el = (id) => (els[id] ??= {
    id, innerHTML: "", textContent: "", value: "", disabled: false, dataset: {}, style: {},
    classList: { _s: new Set(), toggle(c, on) { on ? this._s.add(c) : this._s.delete(c); }, add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); }, contains(c) { return this._s.has(c); } },
    addEventListener() {}, focus() {}, querySelectorAll: () => [],
  });
  // routes: "METHOD path" -> list of [status, body], consumed in order (last one repeats)
  const fetch = async (path, opts = {}) => {
    const key = `${opts.method || "GET"} ${path}`;
    calls.push({ key, body: opts.body && JSON.parse(opts.body) });
    const queue = routes[key] || [[200, {}]];
    const [status, body] = queue.length > 1 ? queue.shift() : queue[0];
    return { ok: status < 400, status, statusText: String(status), json: async () => body };
  };
  const ctx = {
    document: { getElementById: el, querySelectorAll: () => [], addEventListener() {} },
    fetch, alert: (m) => alerts.push(m), confirm: () => true, prompt: () => null,
    window: { scrollTo() {} }, location: { reload() {} }, setInterval: () => 0, clearInterval() {}, setTimeout: () => 0,
    console,
  };
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx);
  return { el, alerts, calls };
}
const settle = () => new Promise((r) => setImmediate(r));
const hidden = (t, id) => t.el(id).classList.contains("hidden");

const tests = {
  async "TLX: a retry after the quiz request failed carries on past the 409"() {
    const t = load({
      "POST /api/tlx": [[200, { ok: true }], [409, { error: "NASA-TLX for this part has already been submitted" }]],
      "GET /api/quiz/immediate": [[500, { error: "boom" }], [200, { title: "Hashing", items: [{ id: 0, question: "Q1?" }] }]],
    });
    await t.el("btn-tlx").onclick(); await settle();
    assert.deepEqual(t.alerts, ["Could not save: boom"]);
    assert.equal(t.el("btn-tlx").disabled, false);                  // can try again
    await t.el("btn-tlx").onclick(); await settle();
    assert.equal(t.alerts.length, 1);                                // the 409 is not an error
    assert.equal(t.calls.filter((c) => c.key === "POST /api/tlx").length, 2);
    assert.match(t.el("quiz-items").innerHTML, /Q1\?/);
    assert.equal(hidden(t, "end-quiz"), false);
  },
  async "TLX: any other error is shown and the quiz is not loaded"() {
    const t = load({ "POST /api/tlx": [[400, { error: "mental must be 0-100" }]] });
    await t.el("btn-tlx").onclick(); await settle();
    assert.deepEqual(t.alerts, ["Could not save: mental must be 0-100"]);
    assert.equal(t.calls.some((c) => c.key === "GET /api/quiz/immediate"), false);
  },
  async "quiz submit: a failure keeps the answers on screen and the button usable"() {
    const visit = { participant: "P01", parts: [{ part: 1, title: "Hashing", done: true }], next: { part: 2 } };
    const t = load({ "POST /api/quiz/immediate": [[500, { error: "db locked" }], [200, { mode: "study", visit }]] });
    t.el("quiz-items").innerHTML = "<textarea>my answer</textarea>";
    await t.el("btn-quiz").onclick(); await settle();
    assert.deepEqual(t.alerts, ["Could not submit the quiz: db locked"]);
    assert.equal(t.el("btn-quiz").disabled, false);
    assert.match(t.el("quiz-items").innerHTML, /my answer/);          // nothing was cleared
    assert.equal(t.el("next-title").textContent, "");                // did not move on
    await t.el("btn-quiz").onclick(); await settle();                 // retry succeeds
    assert.equal(t.el("next-title").textContent, "Part 1 of 3 complete");
    assert.equal(hidden(t, "end-next"), false);
  },
};

let failed = 0;
for (const [name, fn] of Object.entries(tests)) {
  try { await fn(); console.log("ok   " + name); }
  catch (e) { failed++; console.log("FAIL " + name + "\n     " + e.message); }
}
console.log(`${Object.keys(tests).length - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
