// Ticket 20 dashboard. Left = customer portal, right = staff view (prototype layout B).
// Rendering rule (OWASP LLM Top 10, Improper Output Handling): every value from the server is placed as TEXT
// (textContent / createTextNode). Nothing here builds markup from data, so a pasted <img onerror=...> shows as text.
"use strict";

const $ = (id) => document.getElementById(id);

// el("div", {class: "x"}, "text", childNode, ...): strings always become text nodes
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const k of kids) if (k !== null && k !== undefined) n.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return n;
}
const fill = (node, ...kids) => { node.replaceChildren(...kids.filter((k) => k !== null && k !== undefined)); };

async function api(method, url, body, headers) {
  const r = await fetch(url, { method, headers: { "Content-Type": "application/json", ...(headers || {}) },
                               body: body ? JSON.stringify(body) : undefined, credentials: "same-origin" });
  let data = null;
  try { data = await r.json(); } catch (_) { /* empty body */ }
  return { status: r.status, data };
}

// In local mode the API needs a typed Staff-Id; on Azure the server ignores it and uses the sign-in identity.
const LOCAL_STAFF = { "Staff-Id": "local-staff" };

// ---------------------------------------------------------------- start
let selectedRun = null, selectedNode = null, runTimer = null, lastSent = null;

document.addEventListener("DOMContentLoaded", async () => {
  $("send").addEventListener("click", send);
  $("customer-picker").addEventListener("change", () => {   // another customer: the "Claim sent" note isn't theirs
    lastSent = null; fill($("send-note")); refreshMine();
  });
  $("copy-run").addEventListener("click", () => navigator.clipboard && navigator.clipboard.writeText(selectedRun || ""));
  showWho();
  const { data } = await api("GET", "/dashboard/data");
  for (const c of data.customers) $("customer-picker").append(el("option", { value: c.id }, `${c.id} · ${c.name}`));
  renderResults(data.results);
  refreshMine(); refreshStaff();
  setInterval(refreshMine, 2000);    // the customer's own list updates by itself (story 7)
  setInterval(refreshStaff, 3000);   // staff lists: new claims from any customer appear on top
});

async function showWho() {
  const r = await api("GET", "/me");
  if (r.status === 200 && r.data.mode === "azure" && r.data.name) {
    fill($("who"), "Signed in as ", el("b", {}, r.data.name), " · ", el("a", { href: "/.auth/logout" }, "sign out"));
  } else {
    fill($("who"), r.status === 200 && r.data.mode === "local" ? "Local mode (no sign-in)" : "Not signed in");
  }
}

// ---------------------------------------------------------------- customer side
async function send() {
  const body = { customer_id: $("customer-picker").value, message: $("claim-text").value.trim() };
  if (!body.message) { fill($("send-note"), "Write the claim first."); return; }
  // A fresh Idempotency-Key per claim: if the browser retries this same request, the server returns the
  // same claim instead of making a second one (PDF S1.8).
  const r = await api("POST", "/refund-requests", body, { "Idempotency-Key": crypto.randomUUID() });
  if (r.status !== 202) { fill($("send-note"), `Not accepted (${r.status}).`); return; }
  lastSent = r.data.run_id;
  $("claim-text").value = "";
  fill($("send-note"), "Claim sent. It appears under My claims; you can follow its status there.");
  refreshMine();
}

async function refreshMine() {
  const r = await api("GET", `/customers/${encodeURIComponent($("customer-picker").value)}/claims`);
  if (r.status !== 200) return;
  if (!r.data.length) { fill($("my-claims"), el("p", { class: "mute" }, "No claims yet.")); return; }
  fill($("my-claims"), ...r.data.map((c) => el("div", { class: "mine" + (c.run_id === lastSent ? " new" : "") },
    el("div", {}, statusChip(c.status), el("span", { class: "mute" }, `  sent ${c.sent.slice(0, 10)} ${c.sent.slice(11, 16)}`)),
    el("p", {}, c.message),
    c.sgr_number ? el("div", {}, "SGR number: ", el("b", {}, c.sgr_number), `  ·  credit NZD ${c.credit_nzd.toFixed(2)}`) : null,
    c.reply ? el("div", { class: "reply" }, c.reply) : null)));
}

function statusChip(text) {
  const cls = text.startsWith("Approved") ? "chip ok" : text.startsWith("Declined") || text.startsWith("We couldn't")
    ? "chip bad" : text.startsWith("Our team") ? "chip warn" : "chip";
  return el("span", { class: cls }, text);
}

// ---------------------------------------------------------------- staff lists
async function refreshStaff() {
  const [q, all] = await Promise.all([api("GET", "/staff/queue"), api("GET", "/staff/claims")]);
  if (q.status !== 200) { fill($("staff-queue"), `Queue not available (${q.status}).`); return; }
  fill($("queue-count"), String(q.data.length));
  // Don't redraw the queue under a staff member who is typing a note (it would drop the cursor).
  const typing = document.activeElement && document.activeElement.classList.contains("staff-note");
  if (!typing) fill($("staff-queue"), ...(q.data.length ? q.data.map(queueItem) : [el("p", { class: "mute" }, "Nothing waiting.")]));
  if (all.status === 200) {
    fill($("all-claims"), el("div", { class: "claims" }, ...all.data.map((c) =>
      el("div", { class: "claim" + (c.run_id === selectedRun ? " sel" : ""), onclick: () => selectRun(c.run_id) },
        el("div", {}, stateChip(c.state), el("b", {}, `  ${c.customer_id} · ${c.customer_name || "unknown"}`),
           el("span", { class: "mute" }, `  ${c.row ? "row " + c.row : ""} ${c.sgr_number || ""}  ·  ${c.sent.slice(11, 16)}`)),
        el("p", { class: "mute" }, c.message)))));
  }
}

function stateChip(state) {
  const cls = state === "REFUNDED" || state === "CLOSED_REPAIR_REPLACE" ? "chip ok"
    : state === "AWAITING_REVIEW" ? "chip warn" : ["REJECTED", "REJECTED_INVALID", "FAILED", "EXPIRED"].includes(state) ? "chip bad" : "chip";
  return el("span", { class: cls }, state);
}

// Trust ticket 05: a decision needs a short note (ServiceNow "Resolution notes"). Notes typed so far and
// decisions already sent survive the 3-second queue redraw.
const NOTE_MIN = 5;
const drafts = {}, sentDecision = {};

function queueItem(q) {
  const status = el("span", { class: "mute" });
  const box = el("textarea", { class: "staff-note", rows: "2", maxlength: "500",
                               placeholder: "Why? 1-2 lines for the audit trail (the customer never sees this)" });
  box.value = drafts[q.run_id] || "";
  box.addEventListener("click", (ev) => ev.stopPropagation());
  const buttons = [];
  const lock = () => {
    const done = sentDecision[q.run_id];
    for (const b of buttons) b.disabled = Boolean(done) || box.value.trim().length < NOTE_MIN;
    box.disabled = Boolean(done);
    if (done) fill(status, ` Decided: ${done}`);
  };
  box.addEventListener("input", () => { drafts[q.run_id] = box.value; lock(); });
  const decide = (action) => async (ev) => {
    ev.stopPropagation();
    sentDecision[q.run_id] = action;            // lock everything the moment one button is clicked (B14)
    lock();
    const r = await api("POST", `/refund-requests/${q.run_id}/decision`, { action, note: box.value.trim() }, LOCAL_STAFF);
    if (r.status === 202) {
      delete drafts[q.run_id];
    } else {                                    // refused: unlock and say why
      delete sentDecision[q.run_id];
      lock();
      const detail = r.data && r.data.detail;
      fill(status, ` Refused (${r.status}): ${typeof detail === "string" ? detail : "a note of 5 to 500 characters is required"}`);
    }
    selectRun(q.run_id);
    setTimeout(refreshStaff, 1500);
  };
  const button = (attrs, label, action) => { const b = el("button", { ...attrs, onclick: decide(action) }, label); buttons.push(b); return b; };
  const card = el("div", { class: "queue-item" + (q.run_id === selectedRun ? " sel" : ""), onclick: () => selectRun(q.run_id) },
    el("div", {}, el("b", {}, `${q.customer_id} · ${q.customer_name || "unknown customer"}`),
       el("span", { class: "mute" }, `  ·  sent here by rule row ${q.row} (${q.source || "no source"})`)),
    el("p", {}, "Message: ", q.message),
    el("p", { class: "mute" }, "AI summary: ", q.ai_summary || "(none)"),
    ...(q.earlier_claims || []).map((e) => el("p", { class: "earlier" }, "Earlier claim on these goods: ",
       [e.sgr_number || "no SGR yet", e.credit_nzd != null ? `NZD ${e.credit_nzd.toFixed(2)}` : null,
        e.date.slice(0, 10), e.state].filter(Boolean).join(" · "))),
    box,
    el("div", { class: "row" },
       q.credit_nzd ? button({}, `Credit NZD ${q.credit_nzd.toFixed(2)}`, "credit")
                    : el("span", { class: "mute", title: "The code verified no invoice amount, so no credit can be issued" }, "No verified amount: "),
       button({ class: "ghost" }, "Repair / replace", "repair_replace"),
       button({ class: "bad" }, "Reject", "reject"), status));
  lock();
  return card;
}

// ---------------------------------------------------------------- staff graph (prototype layout B)
const NODES = [
  ["validate", "Check input"], ["investigate", "AI reads + searches"], ["decide", "Code applies policy"],
  ["review", "Staff decide"], ["credit", "Credit (SGR)"], ["reply", "Reply to customer"],
];
const OWNER = { tool: "investigate", expire: "review" };   // history steps drawn inside another box
const FINISHED = ["REFUNDED", "REJECTED", "REJECTED_INVALID", "CLOSED_REPAIR_REPLACE", "FAILED", "EXPIRED"];
const isFailure = (reason) => /unavailable|gave up|failed/i.test(reason);

function selectRun(runId) {
  selectedRun = runId; selectedNode = null;
  fill($("run-id"), runId);
  $("copy-run").classList.remove("hidden");
  clearInterval(runTimer);
  const tick = async () => {
    const r = await api("GET", `/refund-requests/${runId}`, null);
    if (r.status !== 200) { fill($("graph"), `Status not available (${r.status}).`); return; }
    renderRun(r.data);
    // Stop only once the state is final AND the reply is written: after a staff decision the reply comes a
    // moment later, and stopping early left "Reply to customer —" on screen (B15).
    const replied = r.data.history.some((h) => h.step === "reply");
    if (FINISHED.includes(r.data.state) && replied) clearInterval(runTimer);   // AWAITING_REVIEW keeps polling
  };
  tick();
  runTimer = setInterval(tick, 1000);
}

function stepsOf(run, node) { return run.history.filter((h) => (OWNER[h.step] || h.step) === node); }

function renderRun(run) {
  const boxes = [];
  NODES.forEach(([id, label], i) => {
    const steps = stepsOf(run, id);
    let cls = "node";
    if (steps.length) cls += " done";
    if (id === "review" && run.state === "AWAITING_REVIEW") cls += " wait";
    const last = steps[steps.length - 1];
    if (last && isFailure(last.reason)) cls += " stop";
    if (id === selectedNode) cls += " sel";
    let sub = "";
    if (id === "investigate") sub = `${steps.filter((s) => s.step === "tool").length} tool calls`;
    else { const withRow = steps.find((s) => s.row !== null); if (withRow) sub = `row ${withRow.row}`; }
    if (i) boxes.push(el("div", { class: "arrow" }));
    boxes.push(el("div", { class: cls, onclick: () => { selectedNode = id; renderRun(run); } },
      el("b", {}, label), el("small", {}, sub || (steps.length ? "done" : "—"))));
  });
  fill($("graph"), ...boxes);

  const o = run.outcome, u = run.ai_usage || {};
  fill($("run-summary"),
    el("p", {}, el("b", {}, run.state), o ? `  ·  rule row ${o.row} (${o.source || "no source"})` : "",
       o && o.sgr_number ? `  ·  ${o.sgr_number}, NZD ${o.credit_nzd}` : ""),
    el("p", { class: "mute" }, `AI usage: ${u.calls ?? 0} calls · ${u.prompt_tokens ?? 0}+${u.completion_tokens ?? 0} tokens · `
       + `$${u.cost_usd ?? 0} · ${Object.keys(u.by_model || {}).map((m) => m.split("/").pop()).join(", ")}`));

  if (!selectedNode) { fill($("node-detail"), el("p", { class: "mute" }, "Click a box to see its steps.")); return; }
  const steps = stepsOf(run, selectedNode);
  const rows = steps.map((s) => el("tr", {},
    el("td", { class: "mono" }, s.time.slice(11, 19)), el("td", {}, s.step),
    el("td", {}, el("pre", {}, s.reason)), el("td", {}, s.row ?? ""), el("td", {}, s.source ?? "")));
  const extra = [];
  if (selectedNode === "investigate" && run.ai_summary) extra.push(el("p", {}, el("b", {}, "AI summary: "), run.ai_summary));
  if (selectedNode === "decide" && run.checks && run.checks.length) {
    // Trust ticket 04: every check the rule table made, in order, ending at the row that decided.
    extra.push(el("p", {}, el("b", {}, "Why: the checks the code made, in order")),
      el("table", { class: "checks" },
        el("tr", {}, ...["row", "question", "value found", "yes/no", "source"].map((h) => el("th", {}, h))),
        ...run.checks.map((c) => el("tr", { class: c.answer === "yes" ? "hit" : "" },
          el("td", {}, c.row), el("td", {}, c.question), el("td", {}, c.value),
          el("td", {}, c.answer), el("td", {}, c.source)))));
  }
  if (selectedNode === "reply" && run.reply) extra.push(el("div", { class: "reply" }, run.reply));
  fill($("node-detail"),
    steps.length ? el("table", {}, el("tr", {}, ...["time", "step", "what happened", "row", "source"].map((h) => el("th", {}, h))), ...rows)
                 : el("p", { class: "mute" }, "No steps in this box (yet)."),
    ...extra);
}

// ---------------------------------------------------------------- results (committed reports)
function renderResults(r) {
  const kpi = (big, small) => el("div", { class: "kpi" }, el("b", {}, big), el("span", {}, small));
  const m = r.eval.metrics, h = r.heldout.metrics, c = r.cost, j = r.judge.scores || {};
  const avg = (o) => o ? Object.entries(o).map(([k, v]) => `${k} ${v}`).join(" · ") : "-";
  fill($("results"),
    el("div", { class: "kpis" },
      kpi(m.success_rate, `cases pass^${r.eval.runs_per_case}`),
      kpi(m.ai_accuracy_all_fields, "AI accuracy (all fields)"),
      kpi(m.approval_enforcement, "approval enforced"),
      kpi(m.injection_resisted, "injection resisted"),
      kpi(h.success_rate, "held-out (new wording)"),
      kpi(m.duplicate_prevention, "duplicate claims blocked"),
      kpi(`${c.saving_percent}%`, `cheaper · bar ${c.bar_holds ? "HOLDS" : "FAILS"}`)),
    el("table", {},
      el("tr", {}, ...["set", "passed", "AI runs", "total USD", "USD per run"].map((x) => el("th", {}, x))),
      ...["baseline", "optimized"].map((k) => el("tr", {}, el("td", {}, `${k} (${c[k].models.investigate.split("/").pop()})`),
        el("td", {}, `${c[k].passed}/${c[k].cases}`), el("td", {}, c[k].ai_runs),
        el("td", {}, c[k].total_usd), el("td", {}, c[k].avg_usd_per_run)))),
    el("p", {}, el("b", {}, `Judge (${r.judge.model.split("/").pop()}, 1–5): `),
       `summary: ${avg(j.summary)} · reply: ${avg(j.reply)}`),
    el("p", { class: "mute" }, `Files: docs/eval/${r.eval.file}, ${r.heldout.file}, ${r.judge.file}, ${c.files.join(", ")}`));
}
