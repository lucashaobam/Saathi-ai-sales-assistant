/* Saathi console. Plain JavaScript, no build step. */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const inr = (n) => "₹" + Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const initials = (name) => (name || "?").split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}

function banner(msg) {
  const b = $("#banner");
  if (!msg) return b.classList.add("hidden");
  b.textContent = msg;
  b.classList.remove("hidden");
}

/* ------------------------------------------------------------------ tabs */
function showTab(name) {
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "tab-" + name));
  if (name === "planner") loadPlanner();
  if (name === "orders") loadOrders();
  if (name === "command") loadCommand();
  if (name === "bench") loadBench();
}
$$(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
document.addEventListener("click", (e) => {
  const g = e.target.closest("[data-goto]");
  if (g) showTab(g.dataset.goto);
});

/* ------------------------------------------------------------------ health */
let HEALTH = null;
async function loadHealth() {
  HEALTH = await api("/api/health");
  const s = $("#status");
  s.innerHTML = `
    <span class="pill ${HEALTH.llm_configured ? "good" : "bad"}" title="${esc(HEALTH.base_url)}">${HEALTH.llm_configured ? "AI: " + esc(HEALTH.model) : "AI key missing"}</span>
    <span class="pill" title="Data file">${esc(HEALTH.data_file)}</span>
    ${HEALTH.as_of ? `<span class="pill" title="Purchase history and stock are as of this date">Data as of ${esc(HEALTH.as_of)}</span>` : ""}`;
  if (!HEALTH.llm_configured) banner("No AI key found. Add GEMINI_API_KEY to the .env file and restart the server. Planner and dashboard still work.");
  if (!$("#plannerTime").value) $("#plannerTime").value = HEALTH.server_time_ist;
  if (!SR) $("#micBtn").title = "Voice input needs Google Chrome. You can still type.";
}

/* ------------------------------------------------------------------ planner */
let PLAN = [], planFilter = "Call now", selectedOutlet = null;
const STATUS_PILL = { "Call now": "accent", Callback: "warn", Scheduled: "", "Not due": "", "Do not call": "bad" };

async function loadPlanner() {
  const t = $("#plannerTime").value;
  const data = await api("/api/planner" + (t ? "?time=" + encodeURIComponent(t) : ""));
  PLAN = data.rows;
  const order = ["Call now", "Callback", "Scheduled", "Not due", "Do not call"];
  $("#plannerSummary").innerHTML =
    `<span class="chip ${planFilter === "All" ? "on" : ""}" data-f="All">All <b>${PLAN.length}</b></span>` +
    order.filter((k) => data.summary[k]).map((k) =>
      `<span class="chip ${planFilter === k ? "on" : ""}" data-f="${k}">${k} <b>${data.summary[k]}</b></span>`).join("");
  $$("#plannerSummary .chip").forEach((c) => c.onclick = () => { planFilter = c.dataset.f; loadPlanner(); });
  renderPlanner();
}

function renderPlanner() {
  const rows = PLAN.filter((r) => planFilter === "All" || r.status === planFilter);
  $("#plannerTable tbody").innerHTML = rows.map((r, i) => {
    const pct = Math.min(100, Math.round((r.due_ratio / 1.5) * 100));
    return `<tr data-id="${r.retailer_id}" class="${selectedOutlet === r.retailer_id ? "sel" : ""}">
      <td class="muted">${i + 1}</td>
      <td><div class="o-name">${esc(r.name)}</div><div class="muted small">${r.owner ? esc(r.owner) + " · " : ""}${esc(r.city)} · ${r.retailer_id}</div></td>
      <td>${esc(r.language)}</td>
      <td><span class="bar ${r.due_ratio >= 1.2 ? "hot" : ""}"><i style="width:${pct}%"></i></span><span class="small">${r.due_ratio.toFixed(2)}×</span></td>
      <td class="num">${inr(r.typical_order_value)}</td>
      <td class="small">${esc(r.call_window || "")}</td>
      <td><span class="pill ${STATUS_PILL[r.status] || ""}" title="${esc(r.reason)}">${r.status}</span></td>
      <td>${r.dnc ? "" : `<button class="btn small" data-call="${r.retailer_id}">Call</button>`}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="8" class="muted">No outlets in this group.</td></tr>`;
  $$("#plannerTable tbody tr[data-id]").forEach((tr) => tr.onclick = (e) => {
    if (e.target.closest("[data-call]")) return startCall(e.target.closest("[data-call]").dataset.call);
    selectedOutlet = tr.dataset.id;
    renderPlanner();
    loadOutlet(tr.dataset.id);
  });
}
$("#plannerTime").addEventListener("change", loadPlanner);

async function loadOutlet(rid) {
  const d = await api("/api/retailers/" + rid);
  const r = d.retailer, p = PLAN.find((x) => x.retailer_id === rid) || {};
  $("#outletDetail").innerHTML = `
    <h2>${esc(r.retailer_name)}</h2>
    <div class="muted small">${r.owner_name ? esc(r.owner_name) + " · " : ""}${esc(r.city)}, ${esc(r.state)} · ${esc(r.outlet_type)} · Segment ${esc(r.segment)}${r.phone ? " · " + esc(r.phone) : ""}</div>
    <div class="callout"><b>${esc(p.status || "")}</b> ${esc(p.reason || "")}</div>
    <dl class="kv">
      <dt>Language</dt><dd>${esc(r.language)}</dd>
      <dt>Calling window</dt><dd>${esc(r.call_window || "not set")}</dd>
      <dt>Orders</dt><dd>${/^\d+(\.\d+)?$/.test(String(r.frequency)) ? "Every " + Math.round(r.frequency) + " days" : esc(r.frequency || "")}, typically ${inr(r.typical_order_value)}</dd>
      <dt>Shop size</dt><dd>${r.monthly_sales ? inr(r.monthly_sales) + " sales a month (estimated)" : "not recorded"}</dd>
      <dt>Preferred brands</dt><dd>${esc(r.preferred_brands || "not recorded")}</dd>
      <dt>Cross-sell</dt><dd>${esc(r.cross_sell || "none recorded")}</dd>
      <dt>Distributor</dt><dd>${esc(r.distributor_id)}</dd>
      <dt>Priority score</dt><dd>${(p.priority || 0).toLocaleString("en-IN")} <span class="muted small">= due × value × reachability</span></dd>
    </dl>
    <div class="card-title">What Saathi will suggest</div>
    <table class="mini"><tr><th>SKU</th><th class="num">Last</th><th class="num">Suggest</th><th>Stock</th></tr>
      ${d.recommendations.slice(0, 8).map((x) => `<tr title="${esc(x.reason)}"><td>${esc(x.product)}</td><td class="num">${x.last_qty}</td>
        <td class="num"><b>${x.suggested_qty}</b></td><td>${!x.in_stock ? `<span class="pill bad">Out</span>` : x.low_stock ? `<span class="pill warn" title="Low stock">${x.available} low</span>` : `<span class="pill good">${x.available}</span>`}</td></tr>`).join("")}
    </table>
    <div class="muted small">Last order dates: ${[...new Set(d.recommendations.map((x) => x.last_order_date).filter(Boolean))].sort().slice(-1)[0] || "n/a"} (latest) · hover a row for the reasoning</div>
    ${d.cross_sell ? `<div class="callout"><b>Cross-sell:</b> ${esc(d.cross_sell.product)}<br><span class="small">${esc(d.cross_sell.reason)}</span></div>` : ""}
    <div class="row gap" style="margin-top:10px">
      ${r.dnc ? `<span class="pill bad">Do not call</span>` : `<button class="btn" data-call2="${rid}">Call now</button>
      <button class="btn ghost" data-noans="${rid}" title="Log an unanswered attempt; lowers reachability">Log no answer</button>`}
    </div>`;
  const c = $("[data-call2]"); if (c) c.onclick = () => startCall(rid);
  const n = $("[data-noans]"); if (n) n.onclick = async () => { await api("/api/calls/no-answer", { method: "POST", body: { retailer_id: rid } }); loadPlanner(); loadOutlet(rid); };
}

/* ------------------------------------------------------------------ voice */
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
let rec = null, listening = false, speaking = false, busy = false;
let CALL = null, agentLang = "hi-IN", timerInt = null;
let VOICES = [];
function loadVoices() { VOICES = window.speechSynthesis ? speechSynthesis.getVoices() : []; }
if (window.speechSynthesis) { loadVoices(); speechSynthesis.onvoiceschanged = loadVoices; }

function pickVoice(lang) {
  const base = lang.split("-")[0];
  const exact = VOICES.filter((v) => v.lang.replace("_", "-") === lang);
  const prefer = (list) => list.find((v) => /google|natural|neural/i.test(v.name)) || list[0];
  return prefer(exact) || prefer(VOICES.filter((v) => v.lang.startsWith(base))) ||
    (base !== "en" ? null : prefer(VOICES.filter((v) => v.lang.startsWith("en"))));
}

function micLang() {
  const v = $("#micLang").value;
  return v === "auto" ? agentLang : v;
}

function setMic(state, label) {
  const m = $("#micBtn");
  m.classList.remove("listening", "thinking", "speaking");
  if (state) m.classList.add(state);
  $("#micLabel").textContent = label;
  $("#callState").textContent = { listening: "Listening", thinking: "Thinking", speaking: "Agent speaking" }[state] || (CALL && CALL.ended ? "Call ended" : "Your turn");
}

function speak(text, lang) {
  return new Promise((resolve) => {
    if (!$("#voiceOut").checked || !window.speechSynthesis || !text) return resolve();
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.replace(/₹/g, ""));
    u.lang = lang;
    const v = pickVoice(lang);
    if (v) u.voice = v;
    u.rate = 1.02;
    speaking = true;
    setMic("speaking", "Agent speaking… tap to interrupt");
    u.onend = u.onerror = () => { speaking = false; resolve(); };
    speechSynthesis.speak(u);
  });
}

function listen() {
  if (!SR || !CALL || CALL.ended || busy) return;
  if (speaking) { speechSynthesis.cancel(); speaking = false; }
  rec = new SR();
  rec.lang = micLang();
  rec.interimResults = true;
  rec.continuous = false;
  rec.maxAlternatives = 1;
  let finalText = "", conf = null;
  rec.onstart = () => { listening = true; setMic("listening", "Listening… tap to stop"); };
  rec.onresult = (e) => {
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const t = e.results[i][0].transcript;
      if (e.results[i].isFinal) { finalText += t; const c = e.results[i][0].confidence; if (c > 0) conf = conf === null ? c : Math.min(conf, c); }
      else interim += t;
    }
    $("#interim").textContent = interim || finalText;
  };
  rec.onerror = (e) => {
    if (e.error === "not-allowed") banner("Microphone access was blocked. Allow the mic for this page, or type instead.");
  };
  rec.onend = () => {
    listening = false;
    $("#interim").textContent = "";
    if (finalText.trim()) sendText(finalText.trim(), conf);
    else setMic(null, "Tap to speak");
  };
  rec.start();
}

$("#micBtn").addEventListener("click", () => {
  if (!SR) return banner("Voice input needs Google Chrome. You can still type what the shopkeeper says.");
  if (speaking) { speechSynthesis.cancel(); speaking = false; return listen(); }
  if (listening && rec) { rec.stop(); return; }
  listen();
});

/* ------------------------------------------------------------------ call */
async function startCall(rid) {
  showTab("call");
  if (CALL && !CALL.ended) await hangup(true);
  $("#noCall").classList.add("hidden");
  $("#callUi").classList.remove("hidden");
  $("#transcript").innerHTML = `<div class="msg system">Dialling ${esc(rid)}…</div>`;
  $("#events").innerHTML = ""; $("#cart").innerHTML = ""; $("#waCard").classList.add("hidden");
  busy = true; setMic("thinking", "Connecting…");
  try {
    const d = await api("/api/retailers/" + rid);
    const r = d.retailer;
    $("#avatar").textContent = initials(r.owner_name || r.retailer_name);
    $("#whoName").textContent = r.owner_name || r.retailer_name;
    $("#whoShop").textContent = r.owner_name ? `${r.retailer_name} · ${r.city} · ${r.language}` : `${r.retailer_id} · ${r.city} · ${r.language}${r.phone ? " · " + r.phone : ""}`;
    $("#callCtx").innerHTML = `<div class="card-title small">Last orders</div><table class="mini">
      ${d.recommendations.slice(0, 5).map((x) => `<tr><td>${esc(x.product)}</td><td class="num">${x.last_qty}</td><td>${!x.in_stock ? '<span class="pill bad">Out</span>' : x.low_stock ? `<span class="pill warn">${x.available} left</span>` : ""}</td></tr>`).join("")}</table>`;
    $("#quick").innerHTML = ["हाँ, मैं ही बोल रहा हूँ", "हाँ बोलिए", "पिछली बार जैसा ही भेज दो", "2 box bhej do", "Pichhli baar se thoda zyada bhejo", "Can we talk in English?", "अभी busy हूँ, शाम 5 बजे call करो", "Pichhli baar galat maal aaya tha", "Discount milega kya?", "Stock full hai, competitor ka offer chal raha hai", "Dobara call mat karna", "Galat number hai", "हाँ, कन्फर्म कर दो"]
      .map((q) => `<button type="button">${esc(q)}</button>`).join("");
    $$("#quick button").forEach((b) => b.onclick = () => sendText(b.textContent));
    const out = await api("/api/calls", { method: "POST", body: { retailer_id: rid } });
    CALL = { id: out.call_id, ended: false, start: Date.now() };
    $("#transcript").innerHTML = `<div class="msg system">Call connected · ${new Date().toLocaleTimeString()}</div>`;
    clearInterval(timerInt);
    timerInt = setInterval(() => {
      if (!CALL || CALL.ended) return;
      const s = Math.round((Date.now() - CALL.start) / 1000);
      $("#callTimer").textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
    }, 1000);
    await handleAgent(out);
  } catch (err) {
    busy = false; setMic(null, "Tap to speak");
    $("#transcript").innerHTML += `<div class="msg system">Could not start the call: ${esc(err.message)}</div>`;
    banner(err.message);
  }
}

async function sendText(text, confidence = null) {
  if (!CALL || CALL.ended || busy || !text) return;
  if (speaking) { speechSynthesis.cancel(); speaking = false; }
  addMsg("retailer", text, micLang() + (confidence !== null && confidence < 0.55 ? " · unsure " + confidence.toFixed(2) : ""));
  busy = true; setMic("thinking", "Saathi is thinking…");
  const typing = document.createElement("div"); typing.className = "typing"; typing.textContent = "Saathi is typing…";
  $("#transcript").appendChild(typing); scrollTranscript();
  try {
    const out = await api(`/api/calls/${CALL.id}/say`, { method: "POST", body: { text, confidence } });
    typing.remove();
    await handleAgent(out);
  } catch (err) {
    typing.remove(); busy = false; setMic(null, "Tap to speak");
    addMsg("system", "Error: " + err.message);
  }
}

$("#sayForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = $("#sayInput").value.trim();
  if (v) { $("#sayInput").value = ""; sendText(v); }
});

async function handleAgent(out) {
  agentLang = out.lang || agentLang;
  addMsg("agent", out.reply, out.lang, out.latency_ms);
  (out.events || []).forEach(addEvent);
  renderOrder(out.state);
  if (out.state.ended) CALL.ended = true;
  busy = false;
  await speak(out.reply, agentLang);
  if (CALL.ended) {
    setMic(null, "Call ended");
    $("#micBtn").disabled = true;
    addMsg("system", `Call ended · outcome: ${out.state.outcome || ""}`);
    return;
  }
  setMic(null, "Tap to speak");
  if ($("#handsFree").checked && SR) listen();
}

async function hangup(silent) {
  if (!CALL) return;
  try { if (speaking) speechSynthesis.cancel(); if (rec) rec.abort(); } catch (e) { /* ignore */ }
  const st = await api(`/api/calls/${CALL.id}/hangup`, { method: "POST" }).catch(() => null);
  CALL.ended = true;
  if (!silent) { addMsg("system", "Call ended by you"); if (st) renderOrder(st); setMic(null, "Call ended"); }
}
$("#hangupBtn").addEventListener("click", () => hangup(false));

function addMsg(role, text, lang, ms) {
  const el = document.createElement("div");
  el.className = "msg " + role;
  if (role === "system") el.textContent = text;
  else el.innerHTML = `${esc(text)}<div class="meta">${role === "agent" ? "Saathi" : "Retailer"} · ${esc(lang || "")}${ms ? " · " + (ms / 1000).toFixed(1) + "s" : ""}</div>`;
  $("#transcript").appendChild(el);
  scrollTranscript();
}
function scrollTranscript() { const t = $("#transcript"); t.scrollTop = t.scrollHeight; }

const TOOL_LABEL = {
  search_products: (a, r) => `Searched catalogue for “${a.query}”: ${r.ok ? r.matches.slice(0, 2).map((m) => m.product).join(", ") : "no match"}`,
  check_stock: (a, r) => r.ok ? `Stock check ${r.product}: ${r.available} available${r.low_stock_note ? " (low stock)" : ""}${r.substitutes && r.substitutes.length ? " · substitutes ready" : ""}` : r.error,
  add_or_update_item: (a, r) => r.ok ? `${r.action === "updated" ? "Updated" : "Added"} ${r.product}: ${r.units} pcs (${r.conversion})` : `Blocked: ${r.error}`,
  remove_item: (a, r) => r.ok ? `Removed ${r.removed}` : r.error,
  offer_cross_sell: (a, r) => r.ok ? `Cross-sell picked: ${r.product} · ${r.reason}` : r.error,
  read_back_order: (a, r) => r.ok ? `Read-back prepared: ${r.lines.length} lines, ${inr(r.order_total_inr)}` : r.error,
  confirm_order: (a, r) => r.ok ? `Order confirmed ${r.order_id} · ${inr(r.order_value_inr)} · WhatsApp sent` : `Blocked: ${r.error}`,
  schedule_callback: (a, r) => `Callback booked: ${a.when}`,
  log_complaint: (a, r) => `Complaint logged ${r.ticket_id}: ${a.details}`,
  escalate_to_human: (a, r) => `Escalated to a human (${a.category}) · ${r.ticket_id}`,
  set_do_not_call: (a) => `Do-not-call recorded: ${a.reason || ""}`,
  log_market_insight: (a) => `Market insight (${a.category}): ${a.details}`,
  end_call: (a) => `Call ended · ${a.outcome}`,
};
function addEvent(e) {
  const f = TOOL_LABEL[e.tool];
  const li = document.createElement("li");
  li.className = e.result && e.result.ok ? "ok" : "no";
  li.innerHTML = `<div>${esc(f ? f(e.args || {}, e.result || {}) : e.tool)}</div><div class="tool">${esc(e.tool)} · ${e.t}s</div>`;
  $("#events").prepend(li);
}

const SRC_PILL = { recommended: "accent", cross_sell: "warn", substitute: "warn", repeat_last_order: "accent", retailer: "" };
let lastLines = {};
function renderOrder(st) {
  const o = st.order;
  $("#orderMeta").textContent = o.order_id ? o.order_id : (o.lines.length ? `${o.lines.length} items` : "");
  if (!o.lines.length) { $("#cart").innerHTML = `<p class="muted small">Items appear here as the retailer orders.</p>`; lastLines = {}; }
  else {
    $("#cart").innerHTML = o.lines.map((l) => `
      <div class="cart-line ${lastLines[l.sku_id] !== l.qty ? "flash" : ""}">
        <div>${esc(l.product)}<div class="muted small">${l.qty} × ${inr(l.price)}</div></div>
        <div class="q">${inr(l.value)}</div>
        <div class="src"><span class="pill ${SRC_PILL[l.source] || ""}">${esc(l.source.replace(/_/g, " "))}</span><span class="pill">${esc(l.sku_id)}</span></div>
      </div>`).join("") + `
      <div class="cart-total"><span>Total</span><span>${inr(o.order_value_inr)}</span></div>
      <div class="cart-flags">
        <span class="pill ${o.read_back_done ? "good" : ""}">${o.read_back_done ? "✓ Read back" : "Not read back"}</span>
        <span class="pill ${o.status === "confirmed" ? "good" : ""}">${o.status === "confirmed" ? "✓ Confirmed" : "Awaiting confirmation"}</span>
        ${o.flags.map((f) => `<span class="pill warn">${esc(f.replace(/_/g, " "))}</span>`).join("")}
      </div>`;
    lastLines = Object.fromEntries(o.lines.map((l) => [l.sku_id, l.qty]));
  }
  if (st.whatsapp) { $("#waCard").classList.remove("hidden"); $("#waText").textContent = st.whatsapp; }
  $("#micBtn").disabled = !!st.ended;
}

/* ------------------------------------------------------------------ orders */
async function loadOrders() {
  const rows = await api("/api/orders");
  $("#ordersTable tbody").innerHTML = rows.map((o) => `<tr data-id="${esc(o.order_id)}">
    <td>${esc(o.order_id)}</td><td>${esc(o.retailer_name || o.retailer_id)}</td><td>${esc(o.distributor_id)}</td>
    <td class="num">${o.lines.length}</td><td class="num">${inr(o.order_value_inr)}</td>
    <td>${o.requires_review ? '<span class="pill warn">review</span>' : ""}</td><td class="small muted">${esc((o.confirmed_at || "").slice(11, 16))}</td></tr>`).join("")
    || `<tr><td colspan="7" class="muted">No orders yet. Make a call from the Call Planner.</td></tr>`;
  $$("#ordersTable tbody tr[data-id]").forEach((tr) => tr.onclick = async () => {
    $$("#ordersTable tbody tr").forEach((x) => x.classList.remove("sel")); tr.classList.add("sel");
    $("#orderJson").textContent = JSON.stringify(await api("/api/oms/orders/" + tr.dataset.id), null, 2);
  });
}

/* ------------------------------------------------------------------ command centre */
async function loadCommand() {
  const [d, t, h] = await Promise.all([api("/api/dashboard"), api("/api/tickets"), api("/api/health")]);
  $("#findings").innerHTML = ((h.findings || []).map((f) => `<li>${esc(f)}</li>`).join("") || `<li class="muted">No issues found.</li>`)
    + (h.data_notes || []).map((f) => `<li class="note">${esc(f)}</li>`).join("");
  const k = [
    ["Calls", d.calls, `${d.connected} connected`],
    ["Conversion", d.conversion_pct + "%", "orders ÷ connected calls"],
    ["Orders", d.orders, inr(d.order_value_inr) + " total"],
    ["Avg order value", inr(d.aov_inr), `${d.avg_lines_per_order} lines per order`],
    ["Cross-sell success", d.cross_sell_rate_pct + "%", `${d.cross_sell_accepted} of ${d.cross_sell_offered} offers`],
    ["Needs a human", d.escalations + d.complaints, `${d.escalations} escalations · ${d.complaints} complaints`],
  ];
  $("#kpis").innerHTML = k.map(([l, v, s]) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join("");
  const bars = (obj) => {
    const tot = Object.values(obj).reduce((a, b) => a + b, 0) || 1;
    return Object.entries(obj).sort((a, b) => b[1] - a[1]).map(([k2, v]) => `<div class="hbar"><span>${esc(k2.replace(/_/g, " "))}</span><span class="track"><i style="width:${(100 * v) / tot}%"></i></span><span class="num">${v}</span></div>`).join("") || `<p class="muted small">No calls yet.</p>`;
  };
  $("#outcomes").innerHTML = bars(d.by_outcome);
  $("#langs").innerHTML = bars(d.languages);
  $("#ticketTable tbody").innerHTML = t.tickets.map((x) => `<tr><td>${esc(x.id)}</td><td><span class="pill ${x.type === "complaint" ? "warn" : "bad"}">${esc(x.type)}</span></td>
    <td>${esc(x.retailer_id)}</td><td>${esc(x.category)}: ${esc(x.details)}</td><td class="small muted">${esc((x.created_at || "").slice(11, 16))}</td></tr>`).join("")
    || `<tr><td colspan="5" class="muted">Nothing waiting.</td></tr>`;
  $("#cbTable tbody").innerHTML = t.callbacks.map((c) => `<tr><td>${esc(c.retailer_id)}</td><td>${esc(c.when)}</td><td class="small">${esc(c.preferred_window || "")}</td></tr>`).join("")
    || `<tr><td colspan="3" class="muted">None.</td></tr>`;
  $("#insightTable tbody").innerHTML = [
    ...d.insights.slice().reverse().map((i) => `<tr><td>${esc(i.retailer_id)}</td><td><span class="pill accent">${esc(i.category.replace(/_/g, " "))}</span></td><td class="small">${esc(i.details)}</td></tr>`),
    ...d.dnc_requests.slice().reverse().map((i) => `<tr><td>${esc(i.retailer_id)}</td><td><span class="pill bad">do not call</span></td><td class="small">${esc(i.reason || "")}</td></tr>`),
  ].join("") || `<tr><td colspan="3" class="muted">None yet.</td></tr>`;
  $("#unmetTable tbody").innerHTML = d.unmet_demand.slice().reverse().map((u) => `<tr><td>${esc(u.retailer_id)}</td><td>${esc(u.sku_id)}${u.qty_requested ? " × " + u.qty_requested : ""}</td><td class="small">${esc(u.reason)}</td></tr>`).join("")
    || `<tr><td colspan="3" class="muted">None.</td></tr>`;
}
$("#resetBtn").addEventListener("click", async () => {
  if (!confirm("Clear all demo orders, calls, tickets and callbacks?")) return;
  await api("/api/reset", { method: "POST" }); loadCommand();
});

/* ------------------------------------------------------------------ test bench */
let SCEN = [], RESULTS = {};
async function loadBench() {
  if (!SCEN.length) SCEN = await api("/api/testbench/scenarios");
  renderBench();
}
function renderBench() {
  const done = Object.values(RESULTS).filter((r) => r && r.pass !== undefined);
  const pass = done.filter((r) => r.pass).length;
  $("#benchSummary").innerHTML = `<span class="chip">Scenarios <b>${SCEN.length}</b></span><span class="chip">Run <b>${done.length}</b></span>
    <span class="chip">Passed <b>${pass}</b></span><span class="chip">Failed <b>${done.length - pass}</b></span>`;
  $("#benchTable tbody").innerHTML = SCEN.map((s) => {
    const r = RESULTS[s.scenario_id];
    const res = r === "running" ? `<span class="spinner"></span>` : r ? (r.error ? `<span class="res-fail">Error</span>` : `<span class="${r.pass ? "res-pass" : "res-fail"}">${r.pass ? "Pass" : "Fail"}</span>`) : `<span class="muted small">not run</span>`;
    return `<tr data-id="${esc(s.scenario_id)}"><td>${esc(s.scenario_id)}</td><td><b>${esc(s.scenario_type)}</b><div class="small muted">${esc(String(s.description || "").replace("{oos_product}", "a product that is out of stock at their distributor"))}</div></td>
      <td class="small">${esc(s.expected)}</td><td><span class="pill ${s.source === "surprise" ? "warn" : ""}">${s.source === "surprise" ? "surprise" : "workbook"}</span></td>
      <td>${res}</td><td><button class="btn small ghost" data-run="${esc(s.scenario_id)}">Run</button></td></tr>`;
  }).join("");
  $$("#benchTable [data-run]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); runScenario(b.dataset.run); });
  $$("#benchTable tbody tr").forEach((tr) => tr.onclick = () => showResult(tr.dataset.id));
}
async function runScenario(id) {
  RESULTS[id] = "running"; renderBench();
  try { RESULTS[id] = await api("/api/testbench/run/" + encodeURIComponent(id), { method: "POST" }); }
  catch (err) { RESULTS[id] = { pass: false, error: err.message }; }
  renderBench();
}
$("#runAll").addEventListener("click", async () => {
  $("#runAll").disabled = true;
  for (const s of SCEN) await runScenario(s.scenario_id);
  $("#runAll").disabled = false;
});
function showResult(id) {
  const r = RESULTS[id];
  if (!r || r === "running") return;
  $("#benchDlgTitle").textContent = `${id} · ${r.scenario_type || ""} · ${r.pass ? "PASS" : "FAIL"}`;
  $("#benchDlgBody").innerHTML = r.error ? `<p class="res-fail">${esc(r.error)}</p>` : `
    <ul class="checks">${(r.checks || []).map((c) => `<li>${c.pass ? "✅" : "❌"} ${esc(c.check)} <span class="muted small">${esc(c.detail || "")}</span></li>`).join("")}
      <li>${r.judge && r.judge.pass ? "✅" : "❌"} AI reviewer: ${esc(r.judge ? r.judge.reason : "")}</li></ul>
    <div class="card-title">Transcript <span class="muted small">retailer ${esc(r.retailer_id)} · ${r.seconds || 0}s</span></div>
    <div class="transcript">${(r.transcript || []).map((t) => `<div class="msg ${t.role}">${esc(t.text)}<div class="meta">${t.role} · ${t.lang}</div></div>`).join("")}</div>
    ${r.order ? `<div class="card-title" style="margin-top:12px">Final order</div><pre class="json">${esc(JSON.stringify(r.order, null, 2))}</pre>` : ""}`;
  $("#benchDialog").showModal();
}

/* ------------------------------------------------------------------ boot */
loadHealth().then(loadPlanner).catch((e) => banner("Server not reachable: " + e.message));
