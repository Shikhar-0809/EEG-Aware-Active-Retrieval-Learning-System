// 48-hour retention quiz (all readings of the visit in one pass). Its own page: participants
// open /retention two days after the visit. No researcher PIN is needed or asked for here.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const api = async (path, body) => {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
};
let retention = null;
$("btn-ret-load").onclick = async () => {
  $("ret-msg").textContent = "";
  try { retention = await api(`/api/retention/${encodeURIComponent($("ret-participant").value)}`); }
  catch (e) { $("ret-msg").textContent = e.message; return; }
  $("ret-warning").textContent = retention.warning || "";
  $("ret-warning").classList.toggle("hidden", !retention.warning);
  const closed = (b) => b.already_taken || b.opens_in_h > 0;
  $("ret-items").innerHTML = retention.blocks.map((b) => `<h3>${esc(b.title)}</h3>` + (b.already_taken
    ? `<p class="muted">Already completed.</p>`
    : b.opens_in_h > 0 ? `<p class="muted">Opens in ${b.opens_in_h} h (${retention.min_delay_h} h after the reading).</p>`
    : b.items.map((it) => `<div class="quiz-item"><p>${it.id + 1}. ${esc(it.question)}</p>
        <textarea rows="2" data-m="${b.material_id}" data-q="${it.id}"></textarea></div>`).join(""))).join("");
  $("btn-ret-submit").classList.toggle("hidden", retention.blocks.every(closed));
};
$("ret-participant").onkeydown = (e) => { if (e.key === "Enter") $("btn-ret-load").onclick(); };
$("btn-ret-submit").onclick = async () => {
  const answers = {};
  document.querySelectorAll("#ret-items textarea").forEach((t) => {
    (answers[t.dataset.m] = answers[t.dataset.m] || {})[t.dataset.q] = t.value;
  });
  $("btn-ret-submit").disabled = true;
  let r;
  try { r = await api(`/api/retention/${encodeURIComponent(retention.participant)}`, { answers }); }
  catch (e) { $("ret-msg").textContent = "Could not save: " + e.message; return; }
  finally { $("btn-ret-submit").disabled = false; }
  $("ret-items").innerHTML = "";
  $("btn-ret-submit").classList.add("hidden");
  $("ret-msg").textContent = `Saved ${r.saved} quiz${r.saved === 1 ? "" : "zes"}. Thank you - the study is complete.`;
};
