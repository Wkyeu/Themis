import { STATES, SOURCE_BADGE, displayState, fmtDuration, esc, subscribe, makeClock, isDemo, demoBar, storage, ensureDemo } from "./common.js";
import { icon } from "./icons.js";
import { renderAnalytics } from "./analytics.js";

const $ = (id) => document.getElementById(id);
const clock = makeClock();
let pass = "";
try { pass = sessionStorage.getItem("themis.staff") || ""; } catch {}
const DEMO = isDemo();
if (DEMO) { pass = storage.get("themis.staffToken", "") || pass; demoBar("staff"); }
let data = null;
let refreshing = false;

// ---- static decorations ----------------------------------------------------------
$("brand-mark").innerHTML = icon("logo");
$("student-link").insertAdjacentHTML("afterbegin", icon("arrowLeft"));
$("dl").insertAdjacentHTML("afterbegin", icon("download"));
$("qr-link").insertAdjacentHTML("afterbegin", icon("grid"));
$("signout").innerHTML = `${icon("logout")}Sign out`;
document.querySelectorAll("[data-icon]").forEach((el) => { el.innerHTML = icon(el.dataset.icon); });

const api = (path, opts = {}) =>
  fetch(path, { ...opts, headers: { ...(opts.headers || {}), "X-Staff-Passcode": pass } });

async function signIn(p) {
  const r = await fetch("/api/staff/login", { method: "POST", headers: { "X-Staff-Passcode": p } }).catch(() => null);
  if (!r?.ok) { $("login-err").textContent = r?.status === 401 ? "Wrong passcode." : "Server unreachable."; return false; }
  pass = p;
  try { sessionStorage.setItem("themis.staff", p); } catch {}
  const role = (await r.json().catch(() => ({}))).role;
  if (role === "demo") showDemoNote();
  return true;
}

function showApp(on) {
  $("login").hidden = on;
  $("app").hidden = !on;
  $("app").style.display = on ? "contents" : "none";
  $("ask-fab").hidden = !on;   // the assistant launcher belongs to the signed-in dashboard
  if (!on) setAskPanel(false); // never leave the side panel open without its launcher
}

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (await signIn($("pass").value)) { showApp(true); start(); }
});
$("signout").onclick = () => { try { sessionStorage.removeItem("themis.staff"); } catch {} location.reload(); };

async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const [r, l] = await Promise.all([api("/api/staff/seats"), fetch("/api/log?limit=30")]);
    if (r.status === 401) { showApp(false); return; }
    data = await r.json();
    clock.sync(data.server_time);
    render(await l.json());
  } catch { /* connection status shows the problem */ }
  finally { refreshing = false; }
}

const ACTIONS = {
  potentially_unattended: [["verify", "I'm checking it", "primary"]],
  under_verification: [["confirm", "Owner is here (in use)", ""], ["release", "Release seat", "danger"]],
};

const src = (s) => `<span class="src ${s.source === "Live" && !s.stale ? "live" : ""}">${SOURCE_BADGE[s.source] ?? esc(s.source)}</span>`;
const pill = (st) => `<span class="state-pill s-${st}">${STATES[st].icon} ${STATES[st].short}</span>`;
const facts = (s) => {
  const base = s.stale ? "Camera feed offline"
    : `Person ${s.person ? "detected" : "not detected"} · Belongings ${s.belongings ? "detected" : "not detected"}`;
  const extra = [s.checked_in && "Checked in", s.held && "Held for a student", s.waitlist && `${s.waitlist} waiting`].filter(Boolean);
  return extra.length ? `${base} · ${extra.join(" · ")}` : base;
};

function flagCard(s) {
  const st = displayState(s);
  const btns = s.stale ? "" : (ACTIONS[s.state] || [])
    .map(([a, label, cls]) => `<button class="btn ${cls}" data-act="${a}" data-seat="${esc(s.id)}">${label}</button>`).join("");
  return `<div class="flag-card s-${st}">
    <div class="top"><span class="nm">Seat ${esc(s.label)}</span>${src(s)}${pill(st)}</div>
    <div class="facts">${esc(s.floor)} · ${STATES[st].long} for <b>${fmtDuration(clock.now() - s.state_since)}</b></div>
    <div class="facts">${facts(s)}</div>
    ${btns ? `<div class="actions">${btns}</div>` : ""}
  </div>`;
}

function miniCard(s) {
  const st = displayState(s);
  return `<div class="mini">
    <div class="top"><span class="nm">${esc(s.label)}</span>${src(s)}</div>
    <div>${pill(st)}</div>
    <div class="facts">${facts(s)}</div>
  </div>`;
}

function render(log) {
  const seats = data.seats;
  const count = (f) => seats.filter(f).length;
  const flagged = seats
    .filter((s) => s.state === "potentially_unattended" || s.state === "under_verification")
    .sort((a, b) => a.state_since - b.state_since);
  $("stats").innerHTML = [
    ["s-potentially_unattended", count((s) => s.state === "potentially_unattended"), "Unattended?"],
    ["s-under_verification", count((s) => s.state === "under_verification"), "Staff checking"],
    ["s-available", count((s) => !s.stale && s.state === "available"), "Free"],
    ["s-occupied", count((s) => !s.stale && s.state === "occupied"), "In use"],
    ["s-stale", count((s) => s.stale), "No feed"],
  ].map(([c, n, l]) => `<div class="stat ${c}"><b>${n}</b><span>${l}</span></div>`).join("");

  $("flagged").innerHTML = flagged.length ? flagged.map(flagCard).join("")
    : `<p class="empty">Nothing flagged right now.</p>`;
  $("seats").innerHTML = seats.map(miniCard).join("");
  const label = (id) => seats.find((s) => s.id === id)?.label ?? id;
  const name = (st) => STATES[st]?.short ?? st;
  $("log").innerHTML = log.length ? log.map((r) => `<tr>
    <td>${new Date(r.ts * 1000).toLocaleTimeString()}</td><td><b>${esc(label(r.seat_id))}</b></td>
    <td>${esc(name(r.old_state))}</td><td>${esc(name(r.new_state))}</td><td>${esc(r.reason)}</td><td>${esc(r.source)}</td>
  </tr>`).join("") : `<tr><td colspan="6" class="empty">No changes yet.</td></tr>`;
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  b.disabled = true;
  const r = await api(`/api/staff/${encodeURIComponent(b.dataset.seat)}/${b.dataset.act}`, { method: "POST" }).catch(() => null);
  if (!r?.ok) toast((await r?.json().catch(() => null))?.detail ?? "Action failed.");
  refresh();
});

function toast(msg) {
  const t = $("toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), 3500);
}

// ---- camera panel (frames only exist while the laptop runs cv.run --stream) -----
const cam = { on: true, zone: null, list: [], url: null, busy: false };
try { cam.on = sessionStorage.getItem("themis.cam") !== "off"; } catch {}

function renderCamToggle() {
  $("cam-toggle").innerHTML = cam.on ? `${icon("eyeOff")}<span class="label-wide">Hide camera</span>`
                                     : `${icon("eye")}<span class="label-wide">Show camera</span>`;
}
$("cam-toggle").onclick = () => {
  cam.on = !cam.on;
  try { sessionStorage.setItem("themis.cam", cam.on ? "on" : "off"); } catch {}
  renderCamToggle();
  if (!cam.on) clearFrame("Camera hidden. Frames are not fetched while hidden.");
  else refreshCameras();
};
$("cam-tabs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-cam]");
  if (b) { cam.zone = b.dataset.cam; renderCamTabs(); fetchFrame(); }
});

function clearFrame(msg) {
  $("cam-img").hidden = true;
  $("cam-view").classList.add("collapsed");
  if (cam.url) { URL.revokeObjectURL(cam.url); cam.url = null; }
  $("cam-empty").hidden = false;
  $("cam-empty").innerHTML = msg;
  $("cam-meta").innerHTML = "";
}

function renderCamTabs() {
  $("cam-tabs").hidden = cam.list.length < 2;
  $("cam-tabs").innerHTML = cam.list.map((c) =>
    `<button class="seg" role="tab" data-cam="${esc(c.zone)}" aria-selected="${c.zone === cam.zone}">${esc(c.name)}</button>`).join("");
}

async function refreshCameras() {
  if (!cam.on) return;
  const r = await api("/api/staff/cameras").catch(() => null);
  if (!r?.ok) return;
  cam.list = await r.json();
  if (!cam.list.some((c) => c.zone === cam.zone)) cam.zone = cam.list[0]?.zone ?? null;
  renderCamTabs();
  if (!cam.zone) clearFrame(DEMO ? "The camera feed isn't shown in the demo."
    : "No camera connected. On the detector laptop, add <code>--stream</code> to <code>cv.run</code> in live or replay mode.");
}

async function fetchFrame() {
  if (!cam.on || !cam.zone || cam.busy || document.hidden) return;
  cam.busy = true;
  try {
    const r = await api(`/api/staff/cameras/${encodeURIComponent(cam.zone)}/frame`);
    if (r.status === 404) { refreshCameras(); return; }
    if (!r.ok) return;
    const age = parseFloat(r.headers.get("X-Frame-Age") || "0");
    const replay = r.headers.get("X-Frame-Source") === "Replay";
    const url = URL.createObjectURL(await r.blob());
    if (cam.url) URL.revokeObjectURL(cam.url);
    cam.url = url;
    $("cam-img").src = url;
    $("cam-img").hidden = false;
    $("cam-view").classList.remove("collapsed");
    $("cam-empty").hidden = true;
    const name = cam.list.find((c) => c.zone === cam.zone)?.name ?? cam.zone;
    const kind = replay ? "Replay · recorded footage" : age < 5 ? "Live camera" : "Live camera (delayed)";
    $("cam-meta").innerHTML = `<span class="src ${replay ? "" : "live"}">${replay ? "REPLAY" : "LIVE"}</span>
      <span class="${age < 5 ? "live" : "late"}">● ${kind} · ${age.toFixed(1)} s ago</span>
      <span>${esc(name)}</span><span>Kept in server memory only; never saved</span>`;
  } catch { /* next tick retries */ }
  finally { cam.busy = false; }
}

// ---- analytics ----------------------------------------------------------------------------
const viz = { hours: 24, data: null, tables: { line: false, bars: false }, busy: false };
try { viz.hours = Number(sessionStorage.getItem("themis.viz.hours") ?? 24); } catch {}

function renderRange() {
  document.querySelectorAll("#viz-range [data-hours]").forEach((b) =>
    b.setAttribute("aria-selected", String(Number(b.dataset.hours) === viz.hours)));
}
$("viz-range").addEventListener("click", (e) => {
  const b = e.target.closest("[data-hours]");
  if (!b) return;
  viz.hours = Number(b.dataset.hours);
  try { sessionStorage.setItem("themis.viz.hours", String(viz.hours)); } catch {}
  renderRange();
  refreshAnalytics();
});
document.querySelectorAll(".viz-toggle").forEach((b) => b.addEventListener("click", () => {
  const k = b.dataset.table;
  viz.tables[k] = !viz.tables[k];
  b.setAttribute("aria-pressed", String(viz.tables[k]));
  b.textContent = viz.tables[k] ? "Chart" : "Table";
  if (viz.data) renderAnalytics($("analytics"), viz.data, viz.tables);
}));

async function refreshAnalytics() {
  if (viz.busy || document.hidden) return;
  viz.busy = true;
  $("viz-body").classList.add("loading"); // keep the previous render, dimmed, while refetching
  try {
    const r = await api(`/api/staff/analytics?hours=${viz.hours}`);
    if (r.ok) { viz.data = await r.json(); renderAnalytics($("analytics"), viz.data, viz.tables); }
  } catch { /* keep the previous render */ }
  finally { viz.busy = false; $("viz-body").classList.remove("loading"); }
}
let vizResize;
new ResizeObserver(() => {
  clearTimeout(vizResize);
  vizResize = setTimeout(() => viz.data && renderAnalytics($("analytics"), viz.data, viz.tables), 120);
}).observe($("viz-body"));

// ---- analytics assistant ---------------------------------------------------------------
const SUGGESTIONS = [
  "Which floor has the highest number of confirmed unattended-seat incidents?",
  "What time of day do we experience the most seat hogging?",
  "Summarise this week's seating trend",
];
let askBusy = false;
const TOOL_NAMES = {
  flag_outcomes_by_zone: "flag outcomes by zone",
  unattended_by_hour: "flags by hour of day",
  staff_response_times: "staff response times",
  utilisation_by_zone: "utilisation by zone",
  current_seat_states: "current seat states",
  recent_state_changes: "recent state changes",
};

function askBubble(role, html) {
  const el = document.createElement("div");
  el.className = `ask-msg ${role}`;
  el.innerHTML = html;
  $("ask-thread").appendChild(el);
  $("ask-empty")?.remove();
  return el;
}

// Conversations live on this device (demo-scoped by the storage helper): reloads and
// navigation keep them, and "New" archives the current chat instead of erasing it.
const CHATS_KEY = "themis.ask.chats";
const chats = () => storage.get(CHATS_KEY, []);
const saveChats = (list) => storage.set(CHATS_KEY, list);
let chat = null;   // the conversation currently shown: { id, title, started, messages: [{role, html}] }

function renderThread() {
  $("ask-thread").innerHTML = "";
  if (chat && chat.messages.length) {
    chat.messages.forEach((m) => {
      const el = document.createElement("div");
      el.className = `ask-msg ${m.role}`;
      el.innerHTML = m.html;
      $("ask-thread").appendChild(el);
    });
  } else {
    $("ask-thread").innerHTML = `<p class="empty" id="ask-empty">Ask a question below — e.g. "Which floor has the most seat hogging?"</p>`;
  }
  // Suggestions start open on an empty chat and fold away once there's a conversation.
  $("ask-suggest-fold").open = !chat?.messages.length;
  $("ask-thread").scrollTop = $("ask-thread").scrollHeight;
}

function remember(role, html) {
  chat.messages.push({ role, html });
  saveChats(chats().map((c) => (c.id === chat.id ? chat : c)));
}

function openChat(id) {
  chat = chats().find((c) => c.id === id) ?? null;
  renderThread();
  renderHistory();
}

function titleFrom(q) {   // first question becomes the conversation's title
  return q.length > 48 ? q.slice(0, 45) + "…" : q;
}

function renderHistory() {
  const list = chats();
  $("ask-history").hidden = list.length === 0;
  $("ask-history-count").textContent = list.length;
  $("ask-history-list").innerHTML = list.map((c) =>
    `<button type="button" class="ask-history-item ${chat?.id === c.id ? "current" : ""}" data-chat="${c.id}">
       <span class="ask-history-title">${esc(c.title)}</span>
       <span class="ask-history-date">${new Date(c.started).toLocaleDateString()}</span>
     </button>`).join("");
}

$("ask-history-list").addEventListener("click", (e) => {
  const b = e.target.closest("[data-chat]");
  if (!b) return;
  openChat(b.dataset.chat);
  $("ask-history").open = false;   // fold the list so the opened chat gets the room
});

// ---- assistant side panel ------------------------------------------------
// The floating button shows the Themis logo; a small sparkle badge marks it as the AI entry point.
$("ask-fab-logo").innerHTML = icon("logo");
$("ask-fab-spark").innerHTML = icon("sparkles");
$("ask-new").innerHTML = `${icon("plus")}<span class="label-wide">New</span>`;
$("ask-close").innerHTML = icon("x");

const askPanel = $("ask-panel");
function setAskPanel(open) {
  askPanel.classList.toggle("open", open);   // visibility is CSS-driven so the slide animation runs
  $("ask-fab").setAttribute("aria-expanded", String(open));
  if (open) $("ask-input").focus();
}
$("ask-fab").addEventListener("click", () => setAskPanel(!askPanel.classList.contains("open")));
$("ask-close").addEventListener("click", () => setAskPanel(false));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && askPanel.classList.contains("open")) { setAskPanel(false); $("ask-fab").focus(); }
});

// Starting a new conversation archives the current one in History instead of erasing it.
$("ask-new").addEventListener("click", () => {
  chat = { id: crypto.randomUUID?.() ?? String(Date.now()), title: "New conversation", started: Date.now(), messages: [] };
  saveChats([chat, ...chats().filter((c) => c.id !== chat.id)]);
  renderThread();
  renderHistory();
  $("ask-input").value = "";
  $("ask-form").reset();
  $("ask-input").focus();
});

function askSources(calls) {
  if (!calls?.length) return "";
  const names = calls.map((c) => TOOL_NAMES[c.name] ?? c.name).join(" · ");
  return `<div class="ask-data">Based on: ${esc(names)}</div>`;
}

$("ask-suggest").innerHTML = SUGGESTIONS.map((q) =>
  `<button type="button" class="chip" data-ask="${esc(q)}">${esc(q)}</button>`).join("");
$("ask-suggest").addEventListener("click", (e) => {
  const b = e.target.closest("[data-ask]");
  if (b) { $("ask-input").value = b.dataset.ask; $("ask-form").requestSubmit(); }
});

$("ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (askBusy) return;
  const q = $("ask-input").value.trim();
  if (!q) return;
  if (!chat) {
    chat = { id: crypto.randomUUID?.() ?? String(Date.now()), title: titleFrom(q), started: Date.now(), messages: [] };
    saveChats([chat, ...chats()]);
    renderHistory();
  } else if (chat.title === "New conversation") {
    // any first real question titles the chat, even if an earlier attempt failed before persisting
    chat.title = titleFrom(q);
    saveChats(chats().map((c) => (c.id === chat.id ? chat : c)));
    renderHistory();
  }
  askBusy = true;
  $("ask-btn").disabled = true;
  $("ask-input").value = "";
  remember("user", esc(q));
  askBubble("user", esc(q));
  $("ask-suggest-fold").open = false;
  const thinking = askBubble("bot", '<span class="ask-wait">Checking the state log…</span>');
  try {
    const r = await api("/api/staff/ask", { method: "POST", headers: { "Content-Type": "application/json" },
                                             body: JSON.stringify({ question: q }) });
    const out = await r.json().catch(() => ({}));
    if (r.status === 429) {
      thinking.innerHTML = esc(out.detail || "Demo limit reached — the assistant answers a limited number of questions per demo.");
    } else if (!r.ok) {
      thinking.innerHTML = esc(out.detail || "The assistant is unavailable right now. Try again in a moment.");
    } else if (!out.ok) {
      thinking.innerHTML = esc(out.answer || out.detail || "The assistant could not answer that.");
    } else {
      thinking.innerHTML = `${esc(out.answer).replace(/\n/g, "<br>")}${askSources(out.tool_calls)}`;
    }
  } catch {
    thinking.innerHTML = "Could not reach the server.";
  } finally {
    remember("bot", thinking.innerHTML);
    askBusy = false;
    $("ask-btn").disabled = false;
    $("ask-thread").scrollTop = $("ask-thread").scrollHeight;
  }
});

// Restore the most recent conversation on load; an empty thread greets a first-time user.
openChat(chats()[0]?.id);

let started = false;
const CONN = { live: "Live updates", polling: "Updating every 3 s", reconnecting: "Reconnecting…", offline: "Offline" };
function start() {
  if (started) return;
  started = true;
  subscribe(() => refresh(), (status) => { $("conn").className = `status ${status}`; $("conn-text").textContent = CONN[status]; });
  setInterval(refresh, 5000);
  refresh();
  renderCamToggle();
  if (cam.on) refreshCameras(); else clearFrame("Camera hidden. Frames are not fetched while hidden.");
  setInterval(refreshCameras, 5000);
  setInterval(fetchFrame, 1000);
  renderRange();
  refreshAnalytics();
  setInterval(refreshAnalytics, 15000);
}

function showDemoNote() {
  $("qr-link").hidden = true;
  if (document.getElementById("demo-note")) return;
  const note = document.createElement("div");
  note.id = "demo-note";
  note.className = "callout";
  note.innerHTML = `${icon("info")}<div><b>Demo staff view</b><p>You can verify, confirm and release
    <b style="display:inline">simulated</b> seats, explore analytics, and try Ask the data
    (a limited number of questions). The camera feed and printable check-in QR codes need the real staff passcode.</p></div>`;
  $("app").prepend(note);
}

(async () => {
  if (DEMO) await ensureDemo();                        // the server forgets demos when it restarts
  if (pass && (await signIn(pass))) { showApp(true); start(); }
  else showApp(false);
})();
